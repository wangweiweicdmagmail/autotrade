'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {createPinePriceEvents}=require('../service/pine_price_events');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const version=require('../package-lock.json').packages['node_modules/pinets'].version;
const symbol='NASDAQ:QQQ',stamp=Math.floor(Date.now()/300000)*300;
const infos={timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'regular'};
const session={accepted:true,requested:'regular',resolved:'regular'};
const baseline=Array.from({length:420},(_,i)=>({time:stamp-(419-i)*300,open:100,high:101,low:99,close:100,volume:100}));
function input(close){const bars=[...baseline.slice(0,-1),{...baseline.at(-1),high:102,low:98,close}];return {bars,raw:{bar:bars.at(-1),bar_c:bars.at(-2)},periods:[...bars].reverse()};}
async function until(check){for(let i=0;i<500;i++){if(check())return;await new Promise(resolve=>setTimeout(resolve,10));}throw Error('price events timed out');}

test('rapid updates are FIFO: the touch survives a rebound before a display tick',async t=>{
  const events=[],errors=[],pool=createPinePriceEvents({workers:1,onEvent:e=>events.push(e),onError:(...e)=>errors.push(e)});
  t.after(()=>pool.close());
  const feed=close=>{const i=input(close);pool.observe(symbol,i.periods,infos,i.raw,session);return i;};
  feed(100.8);await until(()=>events.some(e=>e.sequence===1));
  const touched=feed(99.8),bounce=feed(100.8);feed(100.8);
  await until(()=>events.some(e=>e.sequence===4));
  const rows=events.filter(e=>e.type==='pine_price_event');
  assert.deepEqual(rows.map(e=>e.sequence),[1,2,3,4]);
  assert.deepEqual(rows.map(e=>e.output.long_signal),[0,1,0,0]);
  assert.equal(rows[0].initial,true);assert.equal(rows[1].initial,false);
  assert.equal(rows[3].observed_at,rows[2].observed_at);
  assert.equal(rows[1].calculation.engine,'pinets');assert.equal(rows[1].calculation.source_sha256.length,64);
  assert.equal(rows[1].bar.close,99.8);assert.equal(rows[1].quote.bar.close,100.8);
  const metadata={timezone:infos.timezone,minmove:1,pricescale:100,session:'regular'};
  const calc=createCalculator(getDefinition('e9pb'),{version});
  assert.deepEqual(rows[1].output,(await calc({symbol,bars:touched.bars,metadata})).at(-1));
  assert.notEqual(rows[1].output.long_stop,(await calc({symbol,bars:bounce.bars,metadata})).at(-1).long_stop);
  assert.deepEqual(errors,[]);
});

class HeldWorker extends EventEmitter{
  constructor(){super();this.jobs=[];}
  postMessage(job){this.jobs.push(job);}
  terminate(){return Promise.resolve();}
  reply(){const job=this.jobs.shift(),last=job.dataset.bars.at(-1),previous=job.dataset.bars.at(-2);
    this.emit('message',{results:{e9pb:[{time:last.time,long_signal:1},{time:previous.time}]}});}
}

test('overflow invalidates queued work and requires fresh warm-up',async t=>{
  const worker=new HeldWorker(),events=[],errors=[];
  const pool=createPinePriceEvents({workers:1,maxPending:2,makeWorker:()=>worker,onEvent:e=>events.push(e),onError:(...e)=>errors.push(e)});
  t.after(()=>pool.close());
  const i=input(100),feed=()=>pool.observe(symbol,i.periods,infos,i.raw,session);
  feed();feed();feed();feed();
  assert.equal(errors.length,1);assert.match(errors[0][1],/overflow/);assert.equal(events.at(-1).generation,2);
  worker.reply();assert.equal(events.filter(e=>e.type==='pine_price_event').length,0);
  feed();worker.reply();assert.equal(events.at(-1).initial,true);assert.equal(events.at(-1).generation,2);
  feed();worker.reply();assert.equal(events.at(-1).initial,false);assert.equal(events.at(-1).sequence,2);
});

test('chart reset and worker failure cannot publish old touches as new events',async t=>{
  const workers=[],events=[],errors=[];
  const pool=createPinePriceEvents({workers:1,makeWorker:()=>{const w=new HeldWorker();workers.push(w);return w;},
    onEvent:e=>events.push(e),onError:(...e)=>errors.push(e)});
  t.after(()=>pool.close());
  const i=input(100),feed=()=>pool.observe(symbol,i.periods,infos,i.raw,session);
  feed();pool.reset(symbol);workers[0].reply();assert.equal(events.filter(e=>e.type==='pine_price_event').length,0);
  feed();workers[0].emit('error',Error('test worker failure'));
  assert.equal(errors.length,1);assert.equal(events.at(-1).type,'pine_price_reset');
  feed();workers[1].reply();assert.equal(events.at(-1).initial,true);
});

test('fast events include the matching Pine Attack confirmation for the existing opening gate',async t=>{
  const events=[],errors=[],pool=createPinePriceEvents({workers:1,onEvent:e=>events.push(e),onError:(...e)=>errors.push(e)});
  t.after(()=>pool.close());const i=input(100);
  const daily=Array.from({length:25},(_,n)=>({...baseline[0],time:stamp-(25-n)*86400,high:110,low:90}));
  pool.observe(symbol,i.periods,infos,i.raw,session,daily);
  await until(()=>events.some(e=>e.sequence===1));
  assert.equal(events.at(-1).attack_c.time,i.raw.bar_c.time);assert.deepEqual(errors,[]);
});

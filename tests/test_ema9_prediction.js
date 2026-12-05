'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {createMinuteIndicators}=require('../service/minute_indicators');
const {executionView,createQuotePriceEvents}=require('../service/quote_execution');
const version=require('../package-lock.json').packages['node_modules/pinets'].version;
const start=Date.parse('2026-11-24T14:30:00Z')/1000,symbol='NASDAQ:QQQ';
const infos={timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'extended'};
const metadata={timezone:infos.timezone,minmove:1,pricescale:100,session:'extended'};
const session={accepted:true,requested:'extended',resolved:'extended'};
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-9,`${a} != ${b}`);
function fixture(side=1){
 const closed=Array.from({length:45},(_,i)=>({time:start+i*300,open:100,high:101,low:99,close:100,volume:100}));
 closed[44]={...closed[44],close:100+side,high:102,low:98};
 const current={...closed[44],time:closed[44].time+300,open:100+side,close:100+side*1.5};
 return {closed,current,bars:[...closed,current]};
}
const calculate=inputs=>createCalculator(getDefinition('e9pb'),{version,inputs});

test('EMA8 name/default change preserves the model identity and independent EMA9 reference',async()=>{
 const definition=getDefinition('e9pb');
 assert.equal(definition.version,'2.1');
 assert.equal(definition.model.id,'ema9_pullback');
 assert.equal(definition.model.name,'EMA8');
 for(const side of [1,-1]){
  const {bars}=fixture(side);
  const current=await calculate({})({symbol,metadata,bars});
  const legacy=await calculate({emaLength:9})({symbol,metadata,bars});
  assert.deepEqual(current.map(r=>r.ema_9),legacy.map(r=>r.ema_9));
  near(legacy.at(-1).quote_ema,legacy.at(-1).ema_9);
  near(legacy.at(-1).quote_touch_price,100+side*.4);
  assert.equal(legacy.at(-1).quote_ema_period,9);
  assert.notEqual(current.at(-1).quote_touch_price,legacy.at(-1).quote_touch_price);
  assert.deepEqual(current.map(r=>[r.atr,r.long_stop,r.short_stop]),legacy.map(r=>[r.atr,r.long_stop,r.short_stop]));
 }
});

for(const side of [1,-1]){
 test(`prediction uses exactly two completed EMA8 values; side ${side}`,async()=>{
  const {bars}=fixture(side),rows=await calculate({})({symbol,metadata,bars});
  const r=rows.at(-1),e0=rows.at(-2).quote_ema,e1=rows.at(-3).quote_ema;
  assert.equal(r.quote_prediction_factor,1);
  near(r.quote_prediction_base,e0);near(r.quote_prediction_previous,e1);
  near(r.quote_touch_price,e0+(e0-e1));near(r.quote_touch_price,100+side*4/9);
  near(r.quote_ema,(2/9)*bars.at(-1).close+(7/9)*e0);
  assert.equal(r.quote_ema_period,8);
  near(r.ema_9,.2*bars.at(-1).close+.8*rows.at(-2).ema_9); // Reference EMA9 stays 9.
  assert.equal(Math.sign(r.quote_touch_price-e0),side);
  assert.ok(Math.abs((r.entry_price-r.long_stop)-2*r.atr)<=.005001);
  assert.ok(Math.abs((r.short_stop-r.entry_price)-2*r.atr)<=.005001);
 });
 test(`forming prices cannot move the target; next closed bar updates it once; side ${side}`,async()=>{
  const {bars}=fixture(side),calc=calculate({}),open=await calc.open({symbol,metadata,bars});
  const original=open.read().at(-1),prior=open.read().at(-2);
  for(const close of [100+side*3,100-side*2,100+side*.8]){
   const current={...bars.at(-1),close,high:105,low:95};
   const output=await open.replaceLast(current);
   near(output.at(-1).quote_touch_price,original.quote_touch_price);
   assert.deepEqual(output.at(-2),prior);
   assert.deepEqual(output,await calc({symbol,metadata,bars:[...bars.slice(0,-1),current]},{tail:2}));
  }
  const final={...bars.at(-1),close:100+side*.8,high:105,low:95};
  const next={...final,time:final.time+300,close:100+side*4};
  const nextBars=[...bars.slice(0,-1),final,next];
  const output=await open.advance(nextBars,2),e0=output[0].quote_ema;
  near(output[1].quote_touch_price,e0+(e0-prior.quote_ema));
  assert.notEqual(output[1].quote_touch_price,original.quote_touch_price);
  assert.deepEqual(output,await calc({symbol,metadata,bars:nextBars},{tail:2}));
  assert.deepEqual((await calc({symbol,metadata,bars:nextBars})).slice(0,-1),await calc({symbol,metadata,bars:nextBars.slice(0,-1)}));
 });
 test(`Quote crosses the predicted target before returning to old EMA; side ${side}`,async()=>{
  const {bars}=fixture(side),r=(await calculate({})({symbol,metadata,bars})).at(-1),time=bars.at(-1).time;
  const plan={...r,indicator_basis_time:time,indicator_known_at:time+60};
  const row={bar:bars.at(-1),bar_c:bars.at(-2),e9pb:plan},original=JSON.stringify(row),target=r.quote_touch_price;
  const before={price:target+side*.3,price_time:time+61,observed_at:time+61};
  const touch={price:target-side*.02,price_time:time+62,observed_at:time+62};
  const output=executionView(row,touch,before).e9pb;
  assert.ok(side*(touch.price-r.quote_prediction_base)>0);
  assert.equal(output[side===1?'long_signal':'short_signal'],1);
  assert.equal(output[side===1?'short_signal':'long_signal'],0);
  near(output.quote_touch_price,target);assert.equal(output.entry_price,touch.price);
  near(output[side===1?'long_stop':'short_stop'],Math.round((touch.price-side*(side===1?r.entry_price-r.long_stop:r.short_stop-r.entry_price))*100)/100);
  assert.equal(JSON.stringify(row),original);
  assert.equal(executionView(row,touch,null).e9pb[side===1?'long_signal':'short_signal'],0);
  assert.equal(executionView(row,{...touch,price_time:time+90},before).e9pb[side===1?'long_signal':'short_signal'],0);
  assert.equal(executionView({...row,e9pb:{...plan,indicator_known_at:time+63}},touch,before).e9pb[side===1?'long_signal':'short_signal'],0);
  const events=[],stream=createQuotePriceEvents(e=>events.push(e));
  stream.observe(symbol,row,before,null,session);stream.observe(symbol,row,touch,before,session);
  stream.observe(symbol,row,{...before,price_time:time+63,observed_at:time+63},touch,session);
  const prices=events.filter(e=>e.model==='ema9_pullback'&&e.type==='pine_price_event');
  assert.deepEqual(prices.map(e=>e.output[side===1?'long_signal':'short_signal']),[0,1,0]);
  near(prices[1].output.quote_prediction_base,r.quote_prediction_base);
  assert.equal(prices[1].calculation.source_version,'2.1');
 });
}

for(const invalidate of ['history','metadata','error','reset','window']){
 test(`retained execution plan is invalidated by ${invalidate}`,async()=>{
  const {EventEmitter}=require('node:events');
  class Worker extends EventEmitter{postMessage(job){this.job=job;}terminate(){return Promise.resolve();}}
  const worker=new Worker(),{bars,current,closed}=fixture();
  const computed=await calculate({})({symbol,metadata,bars});
  const adapter=createMinuteIndicators({minBars:10,workers:1,indicatorKeys:['e9pb'],refreshMs:0,makeWorker:()=>worker});
  const raw={bar:current,bar_c:closed.at(-1),confirmed_through:current.time+60};
  const read=r=>adapter.snapshot(symbol,r).outputs.e9pb?.[0];
  try{
   adapter.observe(symbol,[...bars].reverse(),infos,raw);
   worker.emit('message',{results:{e9pb:[...computed].reverse()}});
   assert.ok(read(raw));
   const changed={...current,volume:200};
   let next={...raw,bar:changed,confirmed_through:current.time+120};
   adapter.observe(symbol,[...closed,changed].reverse(),infos,next);
   assert.equal(read(next).execution_plan_retained,true);
   if(invalidate==='history'){
    adapter.observe(symbol,[...closed.map((b,i)=>i===0?{...b,close:b.close+.01}:b),changed].reverse(),infos,next);
   }else if(invalidate==='metadata'){
    adapter.observe(symbol,[...closed,changed].reverse(),{...infos,subsession_id:'regular'},next);
   }else if(invalidate==='error'){
    worker.emit('message',{errors:{e9pb:'calculation failed'}});
   }else if(invalidate==='reset')adapter.reset(symbol);
   else next={...next,bar:{...changed,time:current.time+300},confirmed_through:current.time+300};
   assert.ok(!read(next));
  }finally{await adapter.close();}
 });
}

test('prediction coefficient is a Pine parameter, with zero and fractional extrapolation',async()=>{
 const {bars}=fixture();
 for(const predictionFactor of [0,.5,1.5,2]){
  const rows=await calculate({predictionFactor})({symbol,metadata,bars}),r=rows.at(-1);
  near(r.quote_touch_price,rows.at(-2).quote_ema+predictionFactor*(rows.at(-2).quote_ema-rows.at(-3).quote_ema));
  assert.equal(r.quote_prediction_factor,predictionFactor);
 }
});

test('unready or nonpositive forecasts cannot become executable plans',async()=>{
 const {bars}=fixture();
 const early=await calculate({emaLength:1,atrLength:1})({symbol,metadata,bars:bars.slice(0,2)});
 assert.equal(early[0].quote_long_ready,0);assert.equal(early[1].quote_long_ready,0);
 const rows=await calculate({predictionFactor:1000})({symbol,metadata,bars:fixture(-1).bars});
 const r=rows.at(-1);assert.ok(r.quote_touch_price<0);
 assert.equal(r.quote_long_ready,0);assert.equal(r.quote_short_ready,0);assert.equal(r.entry_signal,0);
});

test('closed-bar next plan is immediately available and identical throughout the next five-minute window',async()=>{
 for(const side of [1,-1]){
  const {closed,current}=fixture(side),results=[],errors=[];
  const adapter=createMinuteIndicators({minBars:10,workers:1,indicatorKeys:['e9pb'],
   onResult:(_s,r)=>results.push(r),onError:(_s,_k,e)=>errors.push(e)});
  async function observe(bars,raw,duringCompute){
   const before=results.length;
   adapter.observe(symbol,[...bars].reverse(),infos,raw);
   duringCompute?.();
   for(let i=0;i<500&&results.length===before&&!errors.length;i++)await new Promise(r=>setTimeout(r,10));
   assert.deepEqual(errors,[]);assert.ok(results.length>before,'PineTS calculation timed out');
   return results.at(-1);
  }
  try{
   const raw={bar:closed.at(-1),bar_c:closed.at(-2),confirmed_through:current.time};
   const computed=await observe(closed,raw),head=computed.outputs.e9pb[0];
   const base=adapter.snapshot(symbol,{bar:current,bar_c:closed.at(-1),calculation_bar:closed.at(-1),confirmed_through:current.time}).outputs.e9pb[0];
   near(base.quote_touch_price,head.quote_ema+(head.quote_ema-computed.outputs.e9pb[1].quote_ema));
   near(base.quote_prediction_base,head.quote_ema);near(base.quote_prediction_previous,computed.outputs.e9pb[1].quote_ema);
   assert.equal(base.entry_price,head.entry_price);assert.equal(base.long_stop,head.long_stop);assert.equal(base.short_stop,head.short_stop);
   const q={price:base.quote_touch_price-side*.01,price_time:current.time+1,observed_at:current.time+1};
   assert.equal(executionView({bar:current,e9pb:base},q,{price:q.price+side*.1,price_time:current.time}).e9pb[side===1?'long_signal':'short_signal'],1);
   for(let minute=1;minute<=4;minute++){
    const partial={...current,close:100+side*(minute+2),high:108,low:92};
    const raw={bar:partial,bar_c:closed.at(-1),confirmed_through:current.time+minute*60};
    await observe([...closed,partial],raw,()=>{
     const retained=adapter.snapshot(symbol,raw).outputs.e9pb[0];
     assert.equal(retained.execution_plan_retained,true);
     near(retained.quote_touch_price,base.quote_touch_price);
     const q={price:retained.quote_touch_price,price_time:raw.confirmed_through+1,observed_at:raw.confirmed_through+1};
     assert.equal(executionView({bar:partial,e9pb:retained},q,{price:q.price+side*.1,price_time:raw.confirmed_through}).e9pb[side===1?'long_signal':'short_signal'],1);
    });
    const plan=adapter.snapshot(symbol,raw).outputs.e9pb[0];
    near(plan.quote_touch_price,base.quote_touch_price);
    near(plan.quote_prediction_base,base.quote_prediction_base);near(plan.quote_prediction_previous,base.quote_prediction_previous);
    assert.equal(plan.indicator_known_at,raw.confirmed_through);
    assert.ok(Math.abs(plan.entry_price-plan.long_stop-2*plan.atr)<=.005001);
   }
  }finally{await adapter.close();}
 }
});

test('new optional Quote plots preserve replay of archived sources without prediction exports',async()=>{
 const fs=require('node:fs'),path=require('node:path'),definition=getDefinition('e9pb');
 const old=fs.readFileSync(path.join(__dirname,'../indicators/ema9-pullback-2atr.pine'),'utf8')
  .replace(/^plot\([^\n]*"Quote_(?:Prediction|Next_|EMA)[^\n]*\n/gm,'');
 const rows=await createCalculator(definition,{version,source:old})({symbol,metadata,bars:fixture().bars});
 assert.equal(rows.at(-1).quote_prediction_base,undefined);
 assert.equal(rows.at(-1).quote_next_touch_price,undefined);
 assert.equal(rows.at(-1).quote_ema,undefined);
 assert.ok(rows.at(-1).ema_9>0);
});

for(const side of [1,-1]){
 test(`exact theoretical target triggers with numerical tolerance only; side ${side}`,async()=>{
  const {bars}=fixture(side);bars[bars.length-2].close=100+side*.45;
  const plan=(await calculate({})({symbol,metadata,bars})).at(-1),price=100+side*.2;
  const time=bars.at(-1).time,field=side===1?'long_signal':'short_signal';
  const previous={price:price+side*.1,price_time:time+1};
  near(plan.quote_touch_price,price);
  const view=p=>executionView({bar:bars.at(-1),e9pb:plan},{price:p,price_time:time+2},previous).e9pb;
  assert.equal(view(price)[field],1);
  assert.equal(view(price+side*.0000001)[field],0); // No tick/price-sized early trigger.
  assert.equal(view(price-side*.01)[field],1);
 });
 test(`fixed plan survives a delayed forming-bar calculation without losing touch; side ${side}`,async()=>{
  const {EventEmitter}=require('node:events');
  class Worker extends EventEmitter{postMessage(job){this.job=job;}terminate(){return Promise.resolve();}}
  const worker=new Worker(),{bars,current,closed}=fixture(side);
  const calculated=await calculate({})({symbol,metadata,bars});
  const adapter=createMinuteIndicators({minBars:10,workers:1,indicatorKeys:['e9pb'],refreshMs:0,makeWorker:()=>worker});
  const raw={bar:current,bar_c:closed.at(-1),confirmed_through:current.time+60};
  const read=r=>({...r,e9pb:adapter.snapshot(symbol,r).outputs.e9pb?.[0]});
  try{
   adapter.observe(symbol,[...bars].reverse(),infos,raw);
   worker.emit('message',{results:{e9pb:[...calculated].reverse()}});
   const ready=read(raw),target=ready.e9pb.quote_touch_price;
   const events=[],stream=createQuotePriceEvents(e=>{if(e.model==='ema9_pullback'&&e.type==='pine_price_event')events.push(e);});
   const before={price:target+side*.2,price_time:current.time+119.9,observed_at:current.time+119.9};
   stream.observe(symbol,ready,before,null,session);
   const changed={...current,close:current.close+side*.1,volume:200};
   const next={...raw,bar:changed,confirmed_through:current.time+120};
   adapter.observe(symbol,[...closed,changed].reverse(),infos,next);
   const held=read(next);
   assert.equal(held.e9pb.execution_plan_retained,true);
   const projected=require('../service/local_snapshot').localSnapshot(adapter,symbol,next);
   assert.equal(projected.e9pb.execution_plan_retained,true);
   assert.equal(projected.e9pb.ema_9,null);
   assert.equal(projected.e9pb.atr,null);
   near(projected.e9pb.quote_touch_price,target);
   assert.equal(held.e9pb.indicator_known_at,ready.e9pb.indicator_known_at);
   const touch={price:target,price_time:current.time+120.01,observed_at:current.time+120.01};
   stream.observe(symbol,held,touch,before,session);
   stream.observe(symbol,held,{...before,price_time:current.time+120.1},touch,session);
   assert.deepEqual(events.map(e=>e.output[side===1?'long_signal':'short_signal']),[0,1,0]);
   const future={price:target-side*.1,price_time:current.time+300,observed_at:current.time+300};
   assert.equal(executionView(held,future,{...before,price_time:current.time+299}).e9pb[side===1?'long_signal':'short_signal'],0);
   const corrected=closed.map((b,i)=>i===closed.length-1?{...b,close:b.close+.01}:b);
   adapter.observe(symbol,[...corrected,changed].reverse(),infos,next);
   assert.ok(!read(next).e9pb); // Corrections are not a forming-bar-only revision.
   adapter.reset(symbol);
   assert.ok(!read(next).e9pb);
  }finally{await adapter.close();}
 });
}

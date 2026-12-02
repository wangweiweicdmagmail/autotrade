'use strict';
// Lossless execution stream; display snapshots keep their existing throttling.
const {Worker}=require('node:worker_threads');
const {randomUUID,createHash}=require('node:crypto');
const path=require('node:path');
const {candle,BAR_LIMIT}=require('./pinets_live');
const {attackFromPeriod}=require('./local_snapshot');
const {getDefinition}=require('./pinets_runtime');

function createPinePriceEvents({onEvent=()=>{},onError=()=>{},workers=2,maxPending=128,
  timeoutMs=12000,minBars=401,clock=Date.now,
  makeWorker=()=>new Worker(path.join(__dirname,'pinets_live_worker.js'))}={}) {
  const source=randomUUID(),states=new Map();
  const definition=getDefinition('e9pb');
  const digest=value=>createHash('sha256').update(value).digest('hex');
  const calculation={engine:'pinets',pinets_version:require('../package-lock.json').packages['node_modules/pinets'].version,
    source_version:definition.version,source_sha256:digest(definition.source),
    model_sha256:digest(JSON.stringify(definition.model)),inputs:{}};
  const slots=Array.from({length:workers},()=>({queue:[]}));
  let closed=false;

  function reset(symbol,reason='chart_reset') {
    const previous=states.get(symbol),slot=previous?.slot??slots[states.size%slots.length];
    slot.queue=slot.queue.filter(job=>job.symbol!==symbol);
    const state={slot,generation:(previous?.generation??0)+1,sequence:0,historyKey:null};
    states.set(symbol,state);
    onEvent({type:'pine_price_reset',contract:1,model:'ema9_pullback',symbol,source,generation:state.generation,reason});
    return state;
  }
  function fail(job,reason) {
    if(states.get(job.symbol)!==job.state||closed)return;
    reset(job.symbol,reason);onError(job.symbol,reason);
  }
  function observe(symbol,periods,infos,raw,session,daily=[],observedAt=clock()) {
    if(closed||!raw.bar||!raw.bar_c||periods.length<minBars)return;
    const metadata={timezone:infos?.timezone,minmove:infos?.minmov??infos?.minmove,
      pricescale:infos?.pricescale,session:infos?.subsession_id,type:infos?.type};
    if(!metadata.timezone||!(metadata.minmove>0)||!(metadata.pricescale>0))return;
    const state=states.get(symbol)??reset(symbol);
    const bars=periods.slice(0,BAR_LIMIT).reverse().map(candle);
    if(bars.at(-1).time!==raw.bar.time||bars.at(-2)?.time!==raw.bar_c.time)return;
    const current=candle(raw.bar),priceKey=JSON.stringify(current);
    if(state.priceKey!==priceKey){state.priceKey=priceKey;state.priceObservedAt=observedAt;}
    state.latest={bar:current,bar_c:candle(raw.bar_c),observed_at:state.priceObservedAt/1000};
    if(state.slot.queue.filter(job=>job.state===state).length>=maxPending){
      fail({symbol,state},'price_event_queue_overflow');return;
    }
    const job={symbol,state,sequence:++state.sequence,observedAt:state.priceObservedAt,receivedAt:observedAt,
      session:{...session},bar:candle(raw.bar),bar_c:candle(raw.bar_c),
      historyKey:JSON.stringify([metadata,bars.slice(0,-1),daily.slice(0,-1),daily.at(-1)?.time]),
      dataset:{symbol,metadata,bars,daily,intervalSeconds:300,indicatorKeys:daily.length?['e9pb','attack']:['e9pb'],historyTail:2}};
    state.slot.queue.push(job);pump();
  }
  function start(slot) {
    const worker=slot.worker=makeWorker();
    worker.on('message',result=>{if(slot.worker===worker)finish(slot,result);});
    worker.on('error',error=>lose(slot,worker,error.message));
    worker.on('exit',code=>lose(slot,worker,`price_worker_exit:${code}`));
  }
  function lose(slot,worker,reason) {
    if(slot.worker!==worker)return;
    slot.worker=null;void worker.terminate();finish(slot,{errors:{e9pb:reason}});
  }
  function pump() {
    if(closed)return;
    for(const slot of slots){
      if(slot.job)continue;
      const job=slot.job=slot.queue.shift();if(!job)continue;
      try{
        if(!slot.worker)start(slot);
        slot.worker.postMessage({dataset:job.dataset,history:job.state.historyKey!==job.historyKey,advance:false,
          definitionOverrides:{e9pb:definition}});
        slot.timer=setTimeout(()=>lose(slot,slot.worker,'price_worker_timeout'),timeoutMs);
      }catch(error){
        if(slot.worker)lose(slot,slot.worker,error.message);else finish(slot,{errors:{e9pb:error.message}});
      }
    }
  }
  function finish(slot,{results={},errors={}}) {
    clearTimeout(slot.timer);const job=slot.job;slot.job=null;if(!job)return;
    if(!closed&&states.get(job.symbol)===job.state){
      const rows=results.e9pb;
      if(Object.keys(errors).length||rows?.[0]?.time!==job.bar.time||rows?.[1]?.time!==job.bar_c.time||
        (job.dataset.daily.length&&results.attack?.[1]?.time!==job.bar_c.time)){
        fail(job,Object.values(errors).join(';')||'price_event_output_misaligned');
      }else{
        job.state.historyKey=job.historyKey;
        onEvent({type:'pine_price_event',contract:1,model:'ema9_pullback',symbol:job.symbol,
          source,generation:job.state.generation,sequence:job.sequence,initial:job.sequence===1,calculation,
          observed_at:job.observedAt/1000,update_received_at:job.receivedAt/1000,computed_at:clock()/1000,session:job.session,
          bar:job.bar,bar_c:job.bar_c,output:rows[0],confirmed:rows[1],quote:job.state.latest,
          attack_c:results.attack?.[1]?attackFromPeriod({...results.attack[1],$time:results.attack[1].time}):{}});
      }
    }
    pump();
  }
  async function close() {
    closed=true;
    await Promise.all(slots.map(slot=>{
      clearTimeout(slot.timer);slot.queue=[];const worker=slot.worker;slot.worker=null;return worker?.terminate();
    }));
  }
  return {observe,reset,close};
}
module.exports={createPinePriceEvents};

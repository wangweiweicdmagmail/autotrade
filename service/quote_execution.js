'use strict';
const {randomUUID,createHash}=require('node:crypto');
const {loadPineModels}=require('./pine_models');
const {getDefinition}=require('./pinets_runtime');
const models=loadPineModels();
// Numerical equality only, not a tick-sized early-entry allowance.
const atOrBelow=(a,b)=>a<=b||Math.abs(a-b)<=8*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b));
const calculations=new Map(models.filter(m=>m.quote_trigger).map(model=>{
  const definition=getDefinition(model.id),hash=value=>createHash('sha256').update(value).digest('hex');
  return [model.id,{engine:'pinets',pinets_version:require('../package-lock.json').packages['node_modules/pinets'].version,
    source_version:definition.version,source_sha256:hash(definition.source),model_sha256:hash(JSON.stringify(model)),
    input_contract:'closed_minute_v1',quote_trigger:model.quote_trigger}];
}));
function quoteBar(bar,quote,seconds){
  const time=Math.floor(quote.price_time/seconds)*seconds;
  const usable=bar?.time===time&&['open','high','low'].every(k=>Number.isFinite(bar[k])&&bar[k]>0);
  const base=usable?bar:{time,open:quote.price,high:quote.price,low:quote.price,volume:0,candle_extremes_valid:false};
  return {...base,close:quote.price,high:Math.max(base.high,quote.price),low:Math.min(base.low,quote.price),
    quote_execution_view:true};
}
function executionView(row,quote,previous){
  if(!(quote.price>0)||!(quote.price_time>0))return row;
  const result={...row,bar:quoteBar(row.bar,quote,300),price_observed_at:quote.price_time,quote};
  if(row.market_1m)result.market_1m={...row.market_1m,bar:quoteBar(row.market_1m.bar,quote,60),price_observed_at:quote.price_time};
  for(const model of models){
    const config=model.quote_trigger,basis=row[model.realtime_key];
    if(!config||!basis)continue;
    const seconds=model.interval_seconds??300,time=Math.floor(quote.price_time/seconds)*seconds;
    const plan={...basis,time,entry_signal:0,long_signal:0,short_signal:0,touch:0};
    const target=basis.quote_touch_price;
    const liveBasis=basis.indicator_basis_time??basis.time;
    const knownAt=basis.indicator_known_at??liveBasis;
    const sameWindow=config.fixed_window===true?basis.time===time:
      Math.floor(liveBasis/seconds)*seconds===time||liveBasis+seconds===time;
    const fresh=previous&&quote.price_time>=previous.price_time&&quote.price_time-previous.price_time<=15;
    if(sameWindow&&fresh&&target>0&&quote.price_time>=knownAt){
      let long=basis.quote_long_ready===1&&atOrBelow(target,previous.price)&&atOrBelow(quote.price,target);
      let short=basis.quote_short_ready===1&&atOrBelow(previous.price,target)&&atOrBelow(target,quote.price);
      if(config.require_open_side){
        const candle=seconds===60?result.market_1m?.bar:result.bar;
        long=long&&candle?.candle_extremes_valid!==false&&candle?.open>=target;
        short=short&&candle?.candle_extremes_valid!==false&&candle?.open<=target;
      }
      if(config.reanchor_stops){
        const tick=row.price_tick_size>0?row.price_tick_size:.01;
        const rounded=value=>Math.round(value/tick)*tick;
        plan.entry_price=quote.price;
        plan.long_stop=rounded(quote.price-(basis.entry_price-basis.long_stop));
        plan.short_stop=rounded(quote.price+(basis.short_stop-basis.entry_price));
      }
      long=long&&plan.long_stop>0&&quote.price>plan.long_stop;
      short=short&&plan.short_stop>quote.price;
      plan.long_signal=long?1:0;plan.short_signal=short?1:0;
      plan.entry_signal=(plan.direction===1?long:plan.direction===-1?short:false)?1:0;
      plan[model.fields.entry_signal]=plan.entry_signal;
    }
    result[model.realtime_key]=plan;
  }
  return result;
}
// Reuse the existing lossless execution event contract without running PineTS
// on Quote. Pine publishes eligibility/levels; this adapter only detects touch.
function createQuotePriceEvents(emit){
  const source=randomUUID(),states=new Map();
  function reset(symbol){const generation=(states.get(symbol)?.generation??0)+1;
    states.set(symbol,{generation,sequences:new Map()});
    for(const model of models.filter(m=>m.quote_trigger))
      emit({type:'pine_price_reset',contract:1,model:model.id,symbol,source,generation,reason:'quote_subscription'});}
  return {reset,observe(symbol,row,quote,previous,session){
    if(!states.has(symbol))reset(symbol);
    const s=states.get(symbol),view=executionView(row,quote,previous);
    if(!(quote.price>0)||!view.bar)return;
    for(const model of models.filter(m=>m.quote_trigger)){
    const output=view[model.realtime_key];
    const prices=model.interval_seconds===60?view.market_1m:view;
    if(!prices?.bar||!output)continue;
    const sequence=(s.sequences.get(model.id)??0)+1;s.sequences.set(model.id,sequence);
    emit({type:'pine_price_event',contract:1,model:model.id,symbol,source,generation:s.generation,
      sequence,initial:sequence===1,observed_at:quote.price_time,computed_at:quote.observed_at,
      session,bar:prices.bar,bar_c:prices.bar_c,attack_c:view.attack_c,output,
      quote:{bar:prices.bar,bar_c:prices.bar_c,observed_at:quote.price_time},
      calculation:{...calculations.get(model.id),indicator_basis_time:output.indicator_basis_time,
        indicator_known_at:output.indicator_known_at,price_tick_size:row.price_tick_size}});
    }
  }};
}
module.exports={quoteBar,executionView,createQuotePriceEvents};

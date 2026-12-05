'use strict';
const {createLocalIndicators,candle,BAR_LIMIT}=require('./pinets_live');
const {loadPineModels}=require('./pine_models');
const fixedKeys=new Set(loadPineModels().filter(m=>m.quote_trigger?.fixed_window===true).map(m=>m.realtime_key));
// Compatibility projection around a minute-clocked PineTS input. Quote never
// reaches this worker; indicator basis and observation price remain distinct.
function createMinuteIndicators(options={}){
  const completed=new Map();
  const expectedHistory=new Map();
  const inputs=new Map(),fixedPlans=new Map();
  const interval=options.intervalSeconds??300;
  const pool=createLocalIndicators({...options,onError(symbol,key,error){
    completed.delete(symbol);fixedPlans.delete(symbol);
    options.onError?.(symbol,key,error);
  },onResult(symbol,result){
    completed.set(symbol,result);options.onResult?.(symbol,result);}});
  return {
    reset(symbol){completed.delete(symbol);expectedHistory.delete(symbol);inputs.delete(symbol);fixedPlans.delete(symbol);pool.reset(symbol);},
    observe(symbol,periods,infos,raw,daily=[],now){
      const bars=periods.slice(0,options.barLimit??BAR_LIMIT).reverse().map(candle);
      const dailyKey=JSON.stringify([daily.slice(0,-1),daily.at(-1)?.time]);
      const metadata=JSON.stringify([infos?.timezone,infos?.minmov??infos?.minmove,infos?.pricescale,infos?.subsession_id,infos?.type]);
      if(inputs.has(symbol)&&inputs.get(symbol).metadata!==metadata){
        completed.delete(symbol);fixedPlans.delete(symbol);pool.reset(symbol);
      }
      expectedHistory.set(symbol,JSON.stringify(bars.slice(0,-1))+dailyKey);
      inputs.set(symbol,{bars,dailyKey,metadata});
      pool.observe(symbol,periods,infos,raw,daily,now);
    },close:pool.close,
    snapshot(symbol,raw,now=Date.now()){
      const result=completed.get(symbol),outputs={};
      if(!result)return {base:raw,outputs,observedAt:null};
      const basis=result.raw;
      // Do not publish a result for a different latest input revision.
      const historyCoherent=result.historyKey===expectedHistory.get(symbol);
      const coherent=historyCoherent&&JSON.stringify(candle(basis.bar))===JSON.stringify(candle(raw.calculation_bar??raw.bar));
      const cutoff=raw.confirmed_through??now/1000;
      const lastClosed=basis.bar.time+interval<=cutoff;
      for(const [key,rows]of Object.entries(result.outputs)){
        const head=rows[0];
        let live=head&&coherent?{...head,time:raw.bar.time,indicator_basis_time:head.time,
          indicator_known_at:result.raw.confirmed_through??head.time+interval,
          indicator_revision:result.revision,
          entry_signal:0,long_signal:0,short_signal:0,touch:0}:null;
        if(live&&lastClosed&&head.quote_next_direction!=null){
          Object.assign(live,{direction:head.quote_next_direction,entry_price:head.quote_next_entry_price??head.quote_next_touch_price,
            long_stop:head.quote_next_long_stop,short_stop:head.quote_next_short_stop,
            quote_touch_price:head.quote_next_touch_price,quote_long_ready:head.quote_next_long_ready,
            quote_short_ready:head.quote_next_short_ready});
          // Optional prediction evidence follows the promoted target. Older
          // models retain their original target-as-entry-reference behavior.
          for(const field of ['prediction_base','prediction_previous']){
            if(Object.hasOwn(head,'quote_next_'+field))live['quote_'+field]=head['quote_next_'+field];
          }
        }
        if(fixedKeys.has(key)){
          const current=inputs.get(symbol),window=raw.bar.time;
          const saved=fixedPlans.get(symbol);
          const closed=current?.bars.filter(b=>b.time<window);
          const eligible=live&&window===(lastClosed?head.time+interval:head.time)
            &&Number.isFinite(live.quote_prediction_base)&&Number.isFinite(live.quote_prediction_previous)
            &&live.quote_touch_price>0&&live.entry_price>0
            &&(live.quote_long_ready===1||live.quote_short_ready===1);
          if(coherent){
            if(eligible)fixedPlans.set(symbol,{key,window,plan:{...live},closed,dailyKey:current.dailyKey,metadata:current.metadata});
            else fixedPlans.delete(symbol);
          }else if(saved?.key===key){
            // Only a forming-bar revision may reuse a fixed plan. Historical
            // corrections, missing bars, session changes and a new window fail
            // closed. One leading bar may roll off the bounded input buffer.
            const trimmed=saved.closed.length-closed.length;
            const sameHistory=(trimmed===0||(trimmed===1&&current.bars.length===(options.barLimit??BAR_LIMIT)))&&closed.length>0
              &&JSON.stringify(saved.closed.slice(trimmed))===JSON.stringify(closed);
            if(saved.window===window&&saved.dailyKey===current.dailyKey&&saved.metadata===current.metadata
                &&sameHistory&&raw.confirmed_through>=saved.plan.indicator_known_at){
              // Only the execution levels are retained, never an old realtime
              // EMA/ATR disguised as the current display calculation.
              live={...saved.plan,time:window,ema_9:null,quote_ema:null,atr:null,execution_plan_retained:true};
            }else fixedPlans.delete(symbol);
          }
        }
        let confirmed=(lastClosed?rows:rows.slice(1)).filter(p=>{
          if(!raw.bar_c||p.time>raw.bar_c.time)return false;
          if(p.time<raw.bar_c.time)return true;
          const input=result.dataset.bars.find(b=>b.time===p.time);
          return input&&JSON.stringify(candle(input))===JSON.stringify(candle(raw.bar_c));
        });
        if(!historyCoherent||confirmed[0]?.time!==raw.bar_c?.time)confirmed=[];
        if(live||confirmed.length)outputs[key]=[live,...confirmed];
      }
      return {base:raw,outputs,observedAt:null};
    },
    confirmedHistory(symbol,raw,key='trend'){
      const r=completed.get(symbol);if(!r)return null;
      if(r.historyKey!==expectedHistory.get(symbol))return null;
      const rows=(r.outputs[key]||[]).filter(p=>p.time+interval<=(raw.confirmed_through??0));
      const input=r.dataset.bars.find(b=>b.time===raw.bar_c?.time);
      if(rows[0]?.time!==raw.bar_c?.time||!input||JSON.stringify(candle(input))!==JSON.stringify(candle(raw.bar_c)))return null;
      return rows.length?{historyKey:r.historyKey,bars:r.dataset.bars,rows}:null;
    },
  };
}
module.exports={createMinuteIndicators};

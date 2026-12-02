'use strict';
const {priorBodyEma10, priorRegularEngulfing4} = require('./candle_metrics');
const {emaFromPeriods} = require('./ema');

function isPriceUpdate(changes) {
  return !Array.isArray(changes) || changes.includes('$prices');
}

// The daemon emits once per second. Coalesce expensive minute-indicator work
// during quote bursts, while the caller retains every received candle revision.
function createCoalescedUpdater(run, {clock=Date.now,schedule=setTimeout,cancel=clearTimeout,intervalMs=1000,onError=error=>{throw error;}}={}) {
  let timer=null,last=-Infinity,notBefore=0;
  function execute(){
    timer=null;
    // TV can send the next minute just before the local minute boundary.
    // Recheck a newer barrier even when this timer was already queued.
    if(clock()<notBefore){timer=schedule(execute,notBefore-clock());return;}
    notBefore=0;last=clock();
    try{run();}catch(error){onError(error);}
  }
  return {
    notify(earliest=0){
      if(Number.isFinite(earliest))notBefore=Math.max(notBefore,earliest);
      if(timer!==null)return;
      timer=schedule(execute,Math.max(0,intervalMs-(clock()-last),notBefore-clock()));
    },
    cancel(){if(timer!==null)cancel(timer);timer=null;notBefore=0;},
  };
}

// Closed history changes only at a new candle or a historical correction.
// Keep live OHLC/ATR current without rebuilding 160 historical rows per tick.
function createPriceUpdater(atr) {
  let previousHistory = null;
  let bodyBaseline = null;
  let engulfing = null;
  return function update(snapshot, periods, closedLast = false) {
    if (!periods.length) return;
    const confirmedStart=closedLast?0:1;
    const history = confirmedStart+':'+periods.slice(confirmedStart).map(p =>
      [p.time,p.open,p.max,p.min,p.close,p.volume].join(',')).join(';');
    const b = periods[0];
    if (history !== previousHistory) {
      previousHistory = history;
      snapshot.breakoutBars = periods.slice(confirmedStart,confirmedStart+160).map((p,i) => [
        p.time,p.open,p.max??p.high,p.min??p.low,p.close,atr(periods,i+confirmedStart),
        priorBodyEma10(periods,i+confirmedStart),priorRegularEngulfing4(periods,i+confirmedStart),
      ]);
      snapshot.closedPrices = new Map(periods.slice(confirmedStart,confirmedStart+20).map(p => [p.time,p.close]));
      snapshot.ema_9_c = emaFromPeriods(periods,confirmedStart,9);
      const bc = periods[confirmedStart];
      snapshot.bar_c = bc ? {
        time:bc.time,open:bc.open,high:bc.max,low:bc.min,close:bc.close,volume:bc.volume,
        atr_sma10:atr(periods,1),body_ema10:priorBodyEma10(periods,1),
        prior_engulfing4:priorRegularEngulfing4(periods,1),
      } : null;
      const b2 = periods[confirmedStart+1];
      snapshot.bar_c2 = b2 ? {time:b2.time,open:b2.open,high:b2.max,low:b2.min,close:b2.close,volume:b2.volume} : null;
      bodyBaseline = priorBodyEma10(periods,0);
      engulfing = priorRegularEngulfing4(periods,0);
    }
    snapshot.breakoutChartPeriods = periods.slice(0,175);
    snapshot.ema_9 = emaFromPeriods(periods,0,9);
    snapshot.bar = {
      time:b.time,open:b.open,high:b.max,low:b.min,close:b.close,volume:b.volume,
      atr_sma10:atr(periods,0),body_ema10:bodyBaseline,prior_engulfing4:engulfing,
    };
  };
}
function chartSession(infos, requested, error = null) {
  const resolved = infos?.subsession_id || null;
  const symbol = infos?.full_name || infos?.name || null;
  const accepted = requested === 'default' ? Boolean(symbol) : resolved === requested;
  return {
    requested, resolved, error,
    symbol,
    timezone: infos?.timezone || null,
    accepted: !error && accepted,
  };
}

const easternDay = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
});

function previousRegularRange(daily, barTime, {anchors} = {}) {
  if (!daily?.length || !Number.isFinite(barTime)) return null;
  const day = easternDay.format(barTime * 1000);
  if(anchors?.length){
    const current=anchors.findLast(b=>b.time<=barTime)?.time;
    const prior=anchors.findLast(b=>b.time<current)?.time;
    const value=daily.find(b=>b.time===prior&&b.coverage?.complete);
    return value&&value.high>value.low&&value.low>0?
      {day,date:easternDay.format(value.time*1000),high:value.high,low:value.low}:null;
  }
  for (let i = daily.length - 1; i >= 0; i--) {
    const { time, high, low } = daily[i];
    const date = easternDay.format(time * 1000);
    if (date >= day) continue;
    if (!Number.isFinite(high) || !Number.isFinite(low) || low <= 0 || high <= low) return null;
    return { day, date, high, low };
  }
  return null;
}

module.exports = {createPriceUpdater,createCoalescedUpdater,isPriceUpdate,chartSession,previousRegularRange};

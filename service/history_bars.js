'use strict';
// Shared read-only K-line request. No cloud indicator metadata or Study API.
const {isPriceUpdate,chartSession}=require('./chart_snapshot');
const {candle}=require('./pinets_live');
const {STOCK_SESSION}=require('./market_session');

async function fetchChart(client,symbol,{timeframe='5',range=601,to=0,session=STOCK_SESSION,timeout=25000,replay=false}={}) {
  const chart=new client.Session.Chart();
  let timer;
  try {
    return await new Promise((resolve,reject)=>{
      timer=setTimeout(()=>reject(new Error('TradingView K线请求超时或历史不足')),timeout);
      chart.onError(()=>reject(new Error('TradingView K线订阅失败')));
      chart.onUpdate(changes=>{
        if(!isPriceUpdate(changes))return;
        const periods=chart.periods;
        if(periods.length<range)return;
        const infos=chart.infos||{};
        if(!chartSession(infos,session).accepted){reject(new Error('TradingView 未确认所请求的行情时段'));return;}
        resolve({metadata:{resolved_symbol:infos.full_name||infos.pro_name||symbol,timezone:infos.timezone,minmove:infos.minmov??infos.minmove,
          pricescale:infos.pricescale,type:infos.type,session:infos.subsession_id},
          bars:periods.slice(0,range).map(candle).sort((a,b)=>a.time-b.time)});
      });
      chart.setMarket(symbol,{timeframe,range,session:session==='default'?undefined:session,
        adjustment:'splits',
        adjustment:'splits',...(to>0?(replay?{replay:to}:{to}):{})});
    });
  } finally {clearTimeout(timer);chart.delete();}
}

async function fetchDataset(client,symbol,options={}) {
  const {buildMinuteView}=require('./minute_candles');
  options={...options,session:symbolSession(symbol,options)};
  const target=options.timeframe??'5',range=Number(options.range??601);
  if(!['1','5'].includes(String(target)))throw Error('本地计算仅支持一分钟或派生五分钟输入');
  const limit=Math.max(4000,Math.min(5000,range*(String(target)==='5'?5:1)+10));
  const to=options.to>0?options.to+(String(target)==='5'?240:0):0;
  const minute=await fetchChart(client,symbol,{...options,timeframe:'1',range:limit,to});
  const byTime=new Map(minute.bars.map(b=>[b.time,b]));
  const maxPages=Math.ceil(range*(String(target)==='5'?5:1)/limit)+2;
  for(let page=1;page<maxPages;page++){
    const current=[...byTime.values()].sort((a,b)=>a.time-b.time);
    const available=String(target)==='5'?require('./minute_candles').fiveMinutes(current):current;
    if(available.length>=range)break;
    const previous=await fetchChart(client,symbol,{...options,timeframe:'1',range:limit,to:current[0].time-60});
    const before=byTime.size;for(const b of previous.bars)byTime.set(b.time,b);
    if(before===byTime.size)break;
  }
  minute.bars=[...byTime.values()].sort((a,b)=>a.time-b.time);
  let anchors=[];
  if(options.session==='default'){
    const days=Math.max(20,Math.ceil((minute.bars.at(-1).time-minute.bars[0].time)/86400)+10);
    const reference=await fetchChart(client,symbol,{timeframe:'D',range:Math.min(5000,days),to,
      session:'default',timeout:options.timeout});
    anchors=reference.bars.map(b=>({time:b.time}));
  }
  const view=buildMinuteView(minute.bars,Date.now()/1000,{session:options.session,anchors,
    timezone:minute.metadata.timezone});
  const bars=(String(target)==='5'?view.five:view.minutes).filter(b=>!options.to||b.time<=options.to).slice(-range);
  if(bars.length<range)throw Error('真实一分钟历史不足，无法组成所需计算历史');
  return {symbol,metadata:{...minute.metadata,input_contract:'closed_minute_v1',
    source_timeframe:'1',aggregation_version:'derived_1m_v1'},bars,daily:view.daily,
    minute_bars:view.minutes,coverage:view.coverage};
}

function symbolSession(symbol,options={}){
  return (options['default-session-symbols']||'').split(',').includes(symbol)?'default':options.session??STOCK_SESSION;
}
module.exports={fetchChart,fetchDataset,symbolSession};

'use strict';
const crypto=require('node:crypto');
const {createLocalIndicators}=require('./pinets_live');
const {getDefinition}=require('./pinets_runtime');
const {valid:validMinute,fiveMinutes}=require('./minute_candles');
const {MINUTE_HISTORY}=require('./market_session');

function touchDataset(context,now){
 if(!context||context.sourceMinute!==context.current?.time||!validMinute(context.current)||context.current.time>now||now>=context.current.time+60
   ||!Number.isFinite(context.receivedAt)||context.receivedAt>now||now-context.receivedAt>15)return null;
 const start=Math.floor(context.current.time/300)*300;
 const minutes=(context.minutes||[]).filter(b=>b.time>=start&&b.time<context.current.time);
 const forming=fiveMinutes([...minutes,context.current])[0];
 const bars=[...(context.five||[]).filter(b=>b.time<start),forming].slice(-Math.ceil(MINUTE_HISTORY/5));
 if(bars.length<9)return null;
 return {bars,forming};
}
function createEma9TouchAlerts({symbols,read,emit,onError=()=>{},clock=()=>Date.now()/1000,makeLocal=createLocalIndicators}){
 const universe=new Set(symbols),owners=new Map(),records=new Map(),queues=new Map(),busy=new Set(),lastInput=new Map();
 const sourceHash=crypto.createHash('sha256').update(getDefinition('ema9_touch').source).digest('hex');
 const stream=crypto.randomUUID();
 const audience=symbol=>[...owners].filter(([,v])=>v.expires_at>clock()&&v.symbols.includes(symbol)).map(([key])=>key);
 function publish(symbol){
  const record=records.get(symbol),now=clock();if(!record||now>=record.event.bar_time+300)return;
  const next=audience(symbol).filter(owner=>!record.sent.has(owner));
  if(!next.length)return;
  next.forEach(owner=>record.sent.add(owner));
  emit({type:'ema9_touch_alert',contract:1,stream_id:stream,delivered_at:now,event:record.event,audiences:next});
 }
 const local=makeLocal({intervalSeconds:300,barLimit:Math.ceil(MINUTE_HISTORY/5),minBars:9,workers:1,
  indicatorKeys:['ema9_touch'],historyTail:2,refreshMs:0,
  onError(symbol,key,error){queues.delete(symbol);busy.delete(symbol);lastInput.delete(symbol);local.reset(symbol);onError(symbol,key,error);},
  onResult(symbol,{outputs,dataset,receivedAt,completedAt}){
   try{
   const bar=dataset.bars.at(-1),point=outputs.ema9_touch?.[0],now=clock(),observed=receivedAt/1000;
   if(!point||point.time!==bar.time||point.touch!==1||!(point.ema9>0)||!(point.price>0)
     ||bar.time>now||now>=bar.time+300||observed>now||now-observed>15||!audience(symbol).length)return;
   if(!records.has(symbol)||records.get(symbol).event.bar_time!==bar.time){
    records.set(symbol,{sent:new Set(),event:{id:'ema9:'+symbol+':'+bar.time,symbol,bar_time:bar.time,
     observed_at:observed,computed_at:completedAt/1000,ema9:point.ema9,price:point.price,
     direction:[-1,0,1].includes(point.reference_direction)?point.reference_direction:0,
     bar:{...bar},source:'pinets:ema9_touch',source_sha256:sourceHash,interval_seconds:300,
     session:dataset.metadata.session,pinets_version:require('../package.json').dependencies.pinets}});
   }
   publish(symbol);
   }finally{busy.delete(symbol);pump(symbol);}
  }});
 function prune(){
  const now=clock();for(const [id,value] of owners)if(value.expires_at<=now)owners.delete(id);
  for(const [symbol,record] of records)if(record.event.bar_time+300<=now)records.delete(symbol);
 }
 function pump(symbol){
  if(busy.has(symbol))return;
  if(!audience(symbol).length){queues.delete(symbol);return;}
  const job=queues.get(symbol)?.shift();if(!job)return;
  if(clock()-job.context.receivedAt>15){pump(symbol);return;}
  busy.add(symbol);
  local.observe(symbol,[...job.input.bars].reverse(),job.context.infos,
   {bar:job.input.forming,bar_c:job.input.bars.at(-2)},[],job.context.receivedAt*1000);
 }
 function observe(symbol){
  prune();if(!audience(symbol).length)return;
  const context=read(symbol),input=touchDataset(context,clock());if(!input)return;
  const infos=context.infos;
  if(!infos?.timezone||!((infos.minmov??infos.minmove)>0)||!(infos.pricescale>0))return;
  const key=JSON.stringify(input.bars);if(lastInput.get(symbol)===key)return;
  const queue=queues.get(symbol)||[];
  if(queue.length>=128){queue.length=0;onError(symbol,'ema9_touch','提醒计算队列溢出，等待新实时更新');}
  lastInput.set(symbol,key);queue.push({context,input});queues.set(symbol,queue);pump(symbol);
 }
 return {
  request(message){
   prune();const now=clock();
   if(typeof message.owner!=='string'||!/^[a-zA-Z0-9:_-]{1,100}$/.test(message.owner)
     ||!Array.isArray(message.symbols)||message.symbols.length>32||message.symbols.some(s=>!universe.has(s)))return false;
   if(!message.symbols.length||!(message.expires_at>now)){owners.delete(message.owner);return true;}
   if(message.expires_at>now+60||!owners.has(message.owner)&&owners.size>=64)return false;
   owners.set(message.owner,{symbols:[...new Set(message.symbols)],expires_at:message.expires_at});
   for(const symbol of message.symbols){observe(symbol);publish(symbol);}return true;
  },
  observe,reset(symbol){local.reset(symbol);records.delete(symbol);queues.delete(symbol);busy.delete(symbol);lastInput.delete(symbol);},close:()=>local.close(),
 };
}
module.exports={touchDataset,createEma9TouchAlerts};

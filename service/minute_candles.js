'use strict';

// The only authoritative intraday input is real, closed TV minute OHLCV.
const {stockSession}=require('./market_session');
const {rankingDay}=require('./ranking_session');
const VERSION='closed_minute_v1';
const valid=b=>b&&Number.isInteger(b.time)&&b.time%60===0&&
  ['open','high','low','close','volume'].every(k=>Number.isFinite(b[k]))&&
  b.low>0&&b.volume>=0&&b.low<=Math.min(b.open,b.close)&&b.high>=Math.max(b.open,b.close);
function closedMinutes(rows,now){
  const byTime=new Map();
  for(const b of rows){
    if(Number.isFinite(b?.time)&&b.time+60>now)continue;
    if(!valid(b))throw Error('Invalid minute OHLCV');
    byTime.set(b.time,{...b});}
  return [...byTime.values()].sort((a,b)=>a.time-b.time);
}
function combine(rows,time){
  return {time,open:rows[0].open,high:Math.max(...rows.map(b=>b.high)),
    low:Math.min(...rows.map(b=>b.low)),close:rows.at(-1).close,
    volume:rows.reduce((n,b)=>n+b.volume,0)};
}
function fiveMinutes(rows){
  const groups=new Map();
  for(const b of rows){const time=Math.floor(b.time/300)*300;
    if(!groups.has(time))groups.set(time,[]);groups.get(time).push(b);}
  return [...groups].map(([time,group])=>({...combine(group,time),
    source_minutes:group.length,source_end:group.at(-1).time+60}));
}
// Convert a wall clock to UTC without assuming 24h days across DST.
function wallTime(day,minute,timezone='America/New_York'){
  const target=Date.parse(day+'T00:00:00Z')/1000+minute*60;
  const formatter=new Intl.DateTimeFormat('en-CA',{timeZone:timezone,year:'numeric',month:'2-digit',
    day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  let value=target;
  for(let i=0;i<3;i++){const p=Object.fromEntries(formatter.formatToParts(value*1000).map(x=>[x.type,x.value]));
    const displayed=Date.parse(`${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:00Z`)/1000;
    value+=target-displayed;}
  return value;
}
function nextDailyAnchor(time,timezone='America/New_York'){
  const p=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:timezone,year:'numeric',month:'2-digit',
    day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(time*1000).map(x=>[x.type,x.value]));
  const day=new Date(Date.parse(`${p.year}-${p.month}-${p.day}T00:00:00Z`)+86400000).toISOString().slice(0,10);
  return wallTime(day,+p.hour*60 + +p.minute,timezone);
}
function dailyMinutes(rows,{session='extended',anchors=[],timezone='America/New_York'}={}){
  const groups=new Map(),ordered=[...anchors].sort((a,b)=>a.time-b.time);
  for(const b of rows){
    let time;
    if(session==='default'){
      // Default-session providers define their own daily boundary. Anchors are
      // fetched once as metadata; prices below always come from minute bars.
      time=ordered.findLast(a=>a.time<=b.time)?.time;if(time==null)continue;
    }else{
      const s=stockSession(b.time,'regular'),day=rankingDay(s.day);
      if(!s.regular||day.closed||s.minute>=day.closeMinute)continue;
      time=s.opening;
    }
    if(!groups.has(time))groups.set(time,[]);groups.get(time).push(b);
  }
  return [...groups].map(([time,group])=>{
    const bar=combine(group,time),s=stockSession(group[0].time,'regular');
    const end=session==='default'?(ordered.find(a=>a.time>time)?.time??nextDailyAnchor(time,timezone))
      :wallTime(s.day,rankingDay(s.day).closeMinute,timezone);
    const expected=session==='default'?null:(end-time)/60;
    return {...bar,close_time:end,coverage:{source:'derived_1m_v1',minutes:group.length,
      complete:session==='default'?group[0].time===time&&group.at(-1).time+60===end:
        group.length===expected&&group[0].time===time&&group.at(-1).time+60===end}};
  });
}
function buildMinuteView(rows,now,options={}){
  const minutes=closedMinutes(rows,now),five=fiveMinutes(minutes);
  const watermark=minutes.at(-1)?.time+60;
  const daily=dailyMinutes(minutes,options);
  // An incomplete *historical* day is never offered as yesterday's range.
  let first=0;
  for(let i=0;i<daily.length;i++)if(!daily[i].coverage.complete&&daily[i].close_time<=now)first=i+1;
  let reference=daily.slice(first);
  const coverage=daily.map(b=>({time:b.time,...b.coverage}));
  if(options.session!=='default'&&minutes.length){
    const asOf=stockSession(minutes.at(-1).time,'regular').day;
    let date=new Date(asOf+'T12:00:00Z');
    do {date=new Date(date.getTime()-86400000);} while([0,6].includes(date.getUTCDay())||rankingDay(date.toISOString().slice(0,10)).closed);
    const previousDay=date.toISOString().slice(0,10),previousTime=wallTime(previousDay,570,options.timezone);
    if(!daily.some(b=>b.time===previousTime)){
      reference=reference.filter(b=>stockSession(b.time,'regular').day>=asOf);
      coverage.push({time:previousTime,source:'derived_1m_v1',minutes:0,complete:false,reason:'missing_previous_session'});
    }
  }
  return {contract:VERSION,minutes,five,daily:reference,coverage,
    watermark,closedFive:five.filter(b=>b.time+300<=watermark)};
}
module.exports={VERSION,valid,closedMinutes,fiveMinutes,dailyMinutes,buildMinuteView,wallTime,nextDailyAnchor};

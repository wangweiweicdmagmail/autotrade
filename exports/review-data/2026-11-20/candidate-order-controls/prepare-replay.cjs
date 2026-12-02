'use strict';
// Local historical inputs only. Closed references and current-minute OPEN are
// deliberately separated from the minute's high/low used by the simulated STOP.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../../../..');
const {emaFromPeriods}=require(root+'/service/ema');
const {candidateProtectionSnapshot}=require(root+'/service/vwap_1m');
const read=n=>JSON.parse(fs.readFileSync(path.join(__dirname,'inputs',n)));
const rhythm=read('rhythm.json'),fives=read('five-minute.json'),rankings=read('rankings.json');
const START=Date.parse('2026-11-20T14:30:00Z')/1000,END=START+390*60;
const symbols=[...new Set(rankings.flatMap(r=>r.ranks.map(s=>s.symbol)))].sort();
const frames={},bars={},selection=[];let observations=0;
for(const symbol of symbols){
 const track=rhythm.series[symbol];
 const minutes=track.points.map(p=>({time:p[0],open:p[4],high:p[5],low:p[6],close:p[7],volume:0}));
 const by=new Map(minutes.map(r=>[r.time,r])),points=new Map(track.points.map(p=>[p[0],p]));
 const raw=(fives[symbol]||[]).map(r=>({time:r[0],open:r[1],high:r[2],low:r[3],close:r[4],atr:r[6]})).sort((a,b)=>b.time-a.time);
 const five=raw.map((r,i)=>({...r,ema:emaFromPeriods(raw,i,9)})).reverse();
 frames[symbol]={};bars[symbol]=minutes;
 for(let t=START+3600;t<END;t+=60){
  const open=by.get(t),previous=by.get(t-60),p=points.get(t-60);
  const closed=five.filter(r=>r.time+300<=t),last=closed.at(-1);
  if(!open||!previous||!p||!last||last.time+300!==Math.floor(t/300)*300||!(last.atr>0))continue;
  const stamp=Math.floor(t/300)*300,known=minutes.filter(b=>b.time>=stamp&&b.time<t);
  const past=minutes.filter(b=>b.time+60<=t);
  const data={bar:{time:stamp,open:known[0]?.open??open.open,close:open.open,
    high:Math.max(open.open,...known.map(b=>b.high)),low:Math.min(open.open,...known.map(b=>b.low))},
    price_observed_at:t,bar_c:{time:last.time,open:last.open,high:last.high,low:last.low,close:last.close},
    ts_c:{time:last.time,ema_9:last.ema,atr:last.atr},ts:{time:stamp,ema_9:.8*last.ema+.2*open.open},
    market_1m:{bar:{time:t,open:open.open,close:open.open},bar_c:previous},
    candidate_st_1m_c:candidateProtectionSnapshot(past,t)};
  assert(data.bar_c.time+300<=t);assert(data.market_1m.bar_c.time+60<=t);
  assert(!data.candidate_st_1m_c||data.candidate_st_1m_c.time+60<=t);
  const td=track.td.counts.find(r=>r[0]===t-60)?.[1];
  frames[symbol][t]={data,point:p,td};observations++;
 }
}
for(const ranked of rankings){
 if(ranked.as_of<START+3600||ranked.as_of>START+330*60||ranked.as_of%1800)continue;
 for(const d of [1,-1]){
  for(const row of ranked.ranks){
   const f=frames[row.symbol]?.[ranked.as_of];if(!f||row.direction_sign!==d||f.point[10]!==d)continue;
   const price=f.data.bar.close,ema=f.data.ts.ema_9,mid=f.point[2],sigma=f.point[3];
   if(!(d*f.td>=1&&d*(price-ema)>0&&d*(price-mid)>sigma))continue;
   selection.push({symbol:row.symbol,entry_at:ranked.as_of,side:d===1?'long':'short',rank:row.rank});break;
  }
 }
}
assert(selection.length>=10);
fs.writeFileSync(path.join(__dirname,'prepared.json'),JSON.stringify({day:rhythm.day,observations,symbols,selection,frames,bars}));
console.log(JSON.stringify({day:rhythm.day,stocks:symbols.length,observations,cases:selection.length,selection}));

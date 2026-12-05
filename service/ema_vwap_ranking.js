'use strict';
const {stockSession}=require('./market_session');
const EMA_VWAP_CONTRACT=Object.freeze({model:'ema9_vwap_persistence_5m_v4',version:4,
 source:'pinets:e9pb',price_source:'confirmed_5m_ema9',interval_seconds:60,ema_interval_seconds:300,ema_period:9,
 normalization:'(confirmed_5m_ema9-vwap_1m)/sigma_1m',score_method:'outer_tier_duration_2sigma_count_v1',
 inner_position_scale:50,outer_base_score:100,outer_minute_score:1,
 outer_two_sigma_score:0.05,outer_position_tiebreak_scale:0.025,
 two_sigma_window_bars:10,two_sigma_interval_seconds:300,two_sigma_threshold:2,
 two_sigma_price_source:'confirmed_5m_close',two_sigma_rails_source:'last_confirmed_1m_in_5m',
 two_sigma_scope:'current_extended_session',
 reset:'04:00 America/New_York',sort:'outside_first_duration_desc_2sigma_count_desc_position_desc_symbol',
 views:Object.freeze(['mixed','long','short'])});

function emaVwapScope(cutoff){
 const opening=stockSession(cutoff-60,'regular').opening,premarket=cutoff<=opening;
 return {opening:opening-19800,cashOpening:opening,premarket};
}
function ema9Evidence(outputs,bars,session,cutoff){
 const {opening}=emaVwapScope(cutoff);
 const input=new Set(bars.map(b=>b.time));
 const values=outputs.filter(r=>input.has(r.time)&&r.time+300<=cutoff&&Number.isFinite(r.ema_9)&&r.ema_9>0)
  .map(r=>({time:r.time,known_at:r.time+300,value:r.ema_9})).sort((a,b)=>a.time-b.time);
 const anchor=values.findLast(r=>r.known_at<=opening);
 return {version:1,source:'pinets:e9pb',period:9,interval_seconds:300,session,as_of:cutoff,
  values:[...(anchor?[anchor]:[]),...values.filter(r=>r.known_at>opening)]};
}
function twoSigmaFacts(points,asOf,opening,direction,cashOpening){
 const byTime=new Map(points.filter(p=>p[0]>=opening&&p[0]+60<=asOf).map(p=>[p[0],p]));
 const buckets=new Map();
 for(const p of [...byTime.values()].sort((a,b)=>a[0]-b[0])){
  const time=Math.floor(p[0]/300)*300;
  if(time+300<=asOf)buckets.set(time,p);
 }
 const closes=[...buckets.values()].sort((a,b)=>a[0]-b[0]).slice(-10);
 let up=0,down=0;
 for(const p of closes){
  const end=Math.floor(p[0]/300)*300+300;
  if(end>cashOpening&&!Array.from({length:5},(_,i)=>end-300+i*60).every(t=>byTime.has(t))
    ||![p[2],p[3],p[7]].every(Number.isFinite)||p[2]<=0||p[3]<0||p[7]<=0)return null;
  // Classify each completed five-minute close with its own contemporaneous rails.
  // A zero sigma is a collapsed band, not a division-by-zero or invented sample.
  if(p[7]>p[2]+2*p[3])up++;
  if(p[7]<p[2]-2*p[3])down++;
 }
 return {two_sigma_count:direction===1?up:direction===-1?down:0,
  two_sigma_up_count:up,two_sigma_down_count:down,two_sigma_samples:closes.length,
  two_sigma_window_start:closes.length?Math.floor(closes[0][0]/300)*300:null,
  two_sigma_window_end:closes.length?Math.floor(closes.at(-1)[0]/300)*300+300:null};
}
function scoreEmaVwap(row,history,asOf){
 const pending=reason=>({ready:false,reason});
 if(!row||row.issue||row.points?.at(-1)?.[0]+60!==asOf)return pending('ema_vwap_minute_pending');
 if(history?.version!==1||history.source!=='pinets:e9pb'||history.period!==9||history.interval_seconds!==300
   ||!Array.isArray(history.values)||!history.values.length)return pending('ema9_pinets_pending');
 const {opening,cashOpening,premarket}=emaVwapScope(asOf);
 const completedEnds=[...new Set(row.points.map(p=>Math.floor(p[0]/300)*300+300))].sort((a,b)=>a-b);
 let completedIndex=-1;
 let start=null,side=0,last=null,previousDuration=0,latest;
 for(const p of row.points){
  const at=p[0]+60;if(p[0]<opening||at>asOf)continue;
  const ema=history.values.findLast(r=>r.known_at<=at);
  const expected=Math.floor(at/300)*300;
  // Pine may need several real bars before its first EMA. Initial premarket
  // warmup is not missing history; after the cash session starts, require the
  // same complete five-minute confirmation schedule as before.
  if(!ema&&expected<cashOpening+300){start=null;side=0;last=at;latest=null;continue;}
  if(!ema||at>cashOpening&&expected>=cashOpening+300&&ema.known_at!==expected)return pending('ema9_history_pending');
  while(completedIndex+1<completedEnds.length&&completedEnds[completedIndex+1]<=at)completedIndex++;
  if(completedIndex>=0&&ema.known_at<completedEnds[completedIndex])return pending('ema9_history_pending');
  if(!Number.isFinite(ema.value)||ema.value<=0||ema.known_at!==ema.time+300||ema.time%300!==0)
   return pending('ema9_history_invalid');
  const vwap=p[2],sigma=p[3];
  if(!Number.isFinite(vwap)||!Number.isFinite(sigma)||!(vwap>0)||!(sigma>Math.max(1e-10,Math.abs(vwap)*1e-12))){
   start=null;side=0;last=at;latest=null;continue;
  }
  const z=(ema.value-vwap)/sigma,direction=Math.sign(z),outer=Math.abs(z)>1;
  if(last!=null&&at!==last+60){start=null;side=0;}
  if(outer){
   if(start==null||side!==direction){
    if(start!=null)previousDuration=(last-start)/60;
    start=at;side=direction;
   }
  }else{
   if(start!=null)previousDuration=(last-start)/60;
   start=null;side=0;
  }
  const minutes=start==null?0:(at-start)/60;
  latest={ready:true,
   ema_vwap_position:z,ema9:ema.value,ema_bar_time:ema.time,ema_known_at:ema.known_at,
   vwap,sigma,outer,outside_minutes:minutes,outside_start:start,previous_outside_minutes:previousDuration,
   direction_sign:direction,direction_price:p[7],direction_vwap:vwap,bar_time:p[0],confirmed_at:at,
   source:'pinets:e9pb',price_source:'confirmed_5m_ema9'};
  last=at;
 }
 if(!latest)return pending('ema_vwap_sigma_pending');
 const counts=twoSigmaFacts(row.points,asOf,opening,latest.direction_sign,cashOpening);
 if(!counts)return pending('two_sigma_history_pending');
 const excess=Math.max(Math.abs(latest.ema_vwap_position)-1,0),outer=latest.outer;
 const tier=outer?EMA_VWAP_CONTRACT.outer_base_score:0;
 const position=outer?EMA_VWAP_CONTRACT.outer_position_tiebreak_scale*excess/(1+excess)
   :EMA_VWAP_CONTRACT.inner_position_scale*Math.abs(latest.ema_vwap_position);
 const persistence=outer?latest.outside_minutes*EMA_VWAP_CONTRACT.outer_minute_score:0;
 const breakout=outer?counts.two_sigma_count*EMA_VWAP_CONTRACT.outer_two_sigma_score:0;
 return {...latest,...counts,score_version:4,ranking_phase:premarket?'premarket':'regular',session_start:opening,
  score:tier+persistence+breakout+position,
  score_parts:{tier,persistence,breakout,position}};
}
function compareEmaVwap(a,b){
 return Number(b.outer)-Number(a.outer)||(a.outer?b.outside_minutes-a.outside_minutes:0)
  ||(a.outer?b.two_sigma_count-a.two_sigma_count:0)
  ||Math.abs(b.ema_vwap_position)-Math.abs(a.ema_vwap_position)||a.symbol.localeCompare(b.symbol);
}
module.exports={EMA_VWAP_CONTRACT,ema9Evidence,scoreEmaVwap,compareEmaVwap};

'use strict';
const {stockSession}=require('./market_session');
const EMA_VWAP_CONTRACT=Object.freeze({model:'ema9_vwap_persistence_5m_v1',version:1,
 source:'pinets:e9pb',price_source:'confirmed_5m_ema9',interval_seconds:60,ema_interval_seconds:300,ema_period:9,
 normalization:'(confirmed_5m_ema9-vwap_1m)/sigma_1m',weights:Object.freeze({position:60,persistence:40}),
 time_scale_minutes:10,reset:'09:30 America/New_York',sort:'outside_first_score_desc_position_desc_symbol',
 views:Object.freeze(['mixed','long','short'])});

function ema9Evidence(outputs,bars,session,cutoff){
 const opening=stockSession(cutoff-60,'regular').opening;
 const input=new Set(bars.map(b=>b.time));
 const values=outputs.filter(r=>input.has(r.time)&&r.time+300<=cutoff&&Number.isFinite(r.ema_9)&&r.ema_9>0)
  .map(r=>({time:r.time,known_at:r.time+300,value:r.ema_9})).sort((a,b)=>a.time-b.time);
 const anchor=values.findLast(r=>r.known_at<=opening);
 return {version:1,source:'pinets:e9pb',period:9,interval_seconds:300,session,as_of:cutoff,
  values:[...(anchor?[anchor]:[]),...values.filter(r=>r.known_at>opening)]};
}
function scoreEmaVwap(row,history,asOf){
 const pending=reason=>({ready:false,reason});
 if(!row||row.issue||row.points?.at(-1)?.[0]+60!==asOf)return pending('ema_vwap_minute_pending');
 if(history?.version!==1||history.source!=='pinets:e9pb'||history.period!==9||history.interval_seconds!==300
   ||!Array.isArray(history.values)||!history.values.length)return pending('ema9_pinets_pending');
 const opening=stockSession(asOf-60,'regular').opening;
 let start=null,side=0,last=null,previousDuration=0,latest;
 for(const p of row.points){
  const at=p[0]+60;if(p[0]<opening||at>asOf)continue;
  const ema=history.values.findLast(r=>r.known_at<=at);
  const expected=Math.floor(at/300)*300;
  if(!ema&&expected<opening+300){start=null;side=0;last=at;latest=null;continue;}
  if(!ema||expected>=opening+300&&ema.known_at!==expected)return pending('ema9_history_pending');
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
  const minutes=start==null?0:(at-start)/60,excess=Math.max(Math.abs(z)-1,0);
  const positionScore=60*excess/(1+excess),timeScore=40*minutes/(minutes+10);
  latest={ready:true,score:positionScore+timeScore,score_parts:{position:positionScore,persistence:timeScore},
   ema_vwap_position:z,ema9:ema.value,ema_bar_time:ema.time,ema_known_at:ema.known_at,
   vwap,sigma,outer,outside_minutes:minutes,outside_start:start,previous_outside_minutes:previousDuration,
   direction_sign:direction,direction_price:p[7],direction_vwap:vwap,bar_time:p[0],confirmed_at:at,
   source:'pinets:e9pb',price_source:'confirmed_5m_ema9'};
  last=at;
 }
 return latest??pending('ema_vwap_sigma_pending');
}
function compareEmaVwap(a,b){
 return Number(b.outer)-Number(a.outer)||(a.outer?b.score-a.score:0)
  ||Math.abs(b.ema_vwap_position)-Math.abs(a.ema_vwap_position)||a.symbol.localeCompare(b.symbol);
}
module.exports={EMA_VWAP_CONTRACT,ema9Evidence,scoreEmaVwap,compareEmaVwap};

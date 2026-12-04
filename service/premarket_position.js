'use strict';
const {stockSession}=require('./market_session');
const PREMARKET_SCORE_CONTRACT=Object.freeze({model:'premarket_midpoint_position_1m_v1',version:1,
 interval_seconds:60,price_source:'close',source:'pinets:premarket_position',
 window_start:'04:00',window_end:'09:30',timezone:'America/New_York',
 normalization:'(close-(premarket_high+premarket_low)/2)/((premarket_high-premarket_low)/2)',
 sort:'abs_position_desc_then_symbol',score_unit:'premarket_half_width',views:Object.freeze(['mixed','long','short'])});
const UNAVAILABLE=Object.freeze({'-1':'premarket_no_bars','-2':'premarket_zero_width','-3':'premarket_history_truncated'});
function scorePremarketPosition(row,output,asOf,{allowPremarket=false}={}){
 const p=row?.points?.at(-1),scope=p&&stockSession(p[0],'regular');
 const pending=reason=>({ready:false,reason});
 const validSession=scope&&(scope.regular||allowPremarket&&scope.minute>=240&&scope.minute<570&&stockSession(p[0],'extended').active);
 if(!p||p[0]+60!==asOf||!validSession||row.issue)return pending('premarket_minute_pending');
 if(!output||output.time!==p[0])return pending('premarket_position_pinets_pending');
 const {high,low,width,midpoint,position,bars,status,history_ready:history}=output;
 if(output.start!==scope.opening-330*60||output.end!==scope.opening
   ||!Number.isSafeInteger(bars)||bars<0||bars>330)return pending('premarket_reference_invalid');
 const reason=UNAVAILABLE[status];
 if(reason){
  const valid=output.ready===0&&(status===-3?history===0:history===1)
   &&(status===-1?bars===0:status===-2?bars>0&&high>0&&high===low&&width===0:true);
  return valid?{ready:false,excluded:true,reason}:pending('premarket_reference_invalid');
 }
 if(status!==1||output.ready!==1||history!==1||!bars
   ||![high,low,width,midpoint].every(n=>Number.isFinite(n)&&n>0)||high<=low
   ||Math.abs(width-(high-low))>1e-7||Math.abs(midpoint-(high+low)/2)>1e-7
   ||!Number.isFinite(position)||Math.abs(position-(p[7]-midpoint)/(width/2))>Math.max(1e-6,Math.abs(position)*1e-8)
   ||output.direction!==Math.sign(position))return pending('premarket_position_invalid');
 return {ready:true,score:Math.abs(position),score_parts:{premarket_position:Math.abs(position)},
  premarket_position:position,premarket_high:high,premarket_low:low,premarket_width:width,premarket_midpoint:midpoint,
  premarket_bars:bars,premarket_start:output.start,premarket_end:output.end,opening_start:scope.opening,
  direction_sign:Math.sign(position),direction_price:p[7],direction_vwap:p[2],price_source:'close',
  bar_time:p[0],confirmed_at:asOf,source:'pinets:premarket_position',
  outside_range:p[7]>high?'above':p[7]<low?'below':'inside'};
}
module.exports={PREMARKET_SCORE_CONTRACT,UNAVAILABLE,scorePremarketPosition};

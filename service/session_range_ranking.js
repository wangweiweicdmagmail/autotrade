'use strict';
const {stockSession}=require('./market_session');
const {scoreTrend}=require('./rhythm_score');
const {scorePremarketPosition}=require('./premarket_position');
const SESSION_RANGE_MODEL='session_range_midpoint_v8';
const SESSION_RANGE_CONTRACT=Object.freeze({model:SESSION_RANGE_MODEL,version:8,interval_seconds:60,
 publication_seconds:300,price_source:'close',source:'pinets:session_range',
 normalization:'(close-reference_midpoint)/(reference_width/2)',score_unit:'reference_half_width',
 sort:'abs_position_desc_then_symbol',views:Object.freeze(['mixed','long','short']),
 reference_policy:'premarket_until_0945_then_opening15',opening_window_minutes:15});
function sessionRangeState(asOf){
 const scope=stockSession(asOf-60,'regular'),opening=scope.opening;
 const premarket=scope.minute<570;
 return {version:1,publication_seconds:300,input_seconds:60,
  reference_kind:asOf<opening+900?'premarket':'opening15',
  reference_status:asOf<opening?'forming':asOf<opening+900?'locked_premarket':'locked_opening15',
  switch_at:opening+900,phase:premarket?'premarket':'regular',
  active_sortings:premarket?['premarket_position','ema_vwap']:asOf<opening+900
   ?['st_consistency','dc_breakout','premarket_position','ema_vwap']
   :['st_consistency','dc_breakout','premarket_position','opening_boundary','ema_vwap']};
}
function scoreSessionRange(row,openingOutput,premarketOutput,asOf){
 if(row?.issue)return {ready:false,reason:'session_range_'+row.issue};
 const state=sessionRangeState(asOf),scope=stockSession(asOf-60,'regular'),opening=scope.opening;
 const facts=state.reference_kind==='opening15'?scoreTrend(row,openingOutput,asOf)
  :scorePremarketPosition(row,premarketOutput,asOf,{allowPremarket:true});
 if(!facts.ready)return facts;
 const pm=state.reference_kind==='premarket';
 return {...facts,opening_position:pm?facts.premarket_position:facts.opening_position,
  range_position:pm?facts.premarket_position:facts.range_position,
  reference_kind:state.reference_kind,reference_status:state.reference_status,
  reference_high:pm?facts.premarket_high:facts.opening_high,
  reference_low:pm?facts.premarket_low:facts.opening_low,
  reference_width:pm?facts.premarket_width:facts.opening_width,
  reference_midpoint:pm?facts.premarket_midpoint:facts.opening_midpoint,
  reference_start:pm?opening-19800:opening,
  reference_end:pm?Math.min(asOf,opening):opening+900,
  reference_bars:pm?facts.premarket_bars:15};
}
module.exports={SESSION_RANGE_MODEL,SESSION_RANGE_CONTRACT,sessionRangeState,scoreSessionRange};

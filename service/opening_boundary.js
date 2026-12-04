'use strict';
// Cross-sectional ordering of the existing Pine opening-range observation.
// No new indicator calculation, market subscription or execution instruction.
const BOUNDARY_SCORE_CONTRACT=Object.freeze({model:'opening15_boundary_distance_1m_v1',version:1,
 interval_seconds:60,price_source:'close',source:'pinets:opening_position',opening_window_minutes:15,
 normalization:'min(abs(close-opening_high),abs(close-opening_low))/(opening_width/2)',
 sort:'boundary_distance_asc_then_symbol',score_unit:'opening_range_half_width',views:Object.freeze(['mixed'])});
function boundaryFromPosition(facts){
 if(!facts?.ready)return facts;
 const price=facts.direction_price,high=facts.opening_high,low=facts.opening_low;
 const up=Math.abs(price-high),down=Math.abs(price-low),upper=up<=down;
 const distance=Math.min(up,down)/(facts.opening_width/2);
 return {...facts,score:-distance,score_parts:{boundary_distance:distance},boundary_distance:distance,
  boundary_price_distance:Math.min(up,down),boundary_target:upper?high:low,boundary_target_side:upper?'upper':'lower'};
}
function boundaryRankings(rows){
 // Include midpoint/neutral rows; neither edge is a trading direction filter.
 const mixed=[...rows].sort((a,b)=>a.boundary_distance-b.boundary_distance||a.symbol.localeCompare(b.symbol))
  .map((row,i)=>({...row,rank:i+1}));
 return {mixed,long:[],short:[]};
}
module.exports={BOUNDARY_SCORE_CONTRACT,boundaryFromPosition,boundaryRankings};

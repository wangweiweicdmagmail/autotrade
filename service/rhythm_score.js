'use strict';

const {emaFromPeriods}=require('./ema');
const {stockSession}=require('./market_session');
const SCORE_MODEL='opening15_midpoint_v7';
const SCORE_CONTRACT=Object.freeze({model:SCORE_MODEL,version:7,price_source:'close',interval_seconds:60,
  normalization:'(close-(opening15_high+opening15_low)/2)/((opening15_high-opening15_low)/2)',sort:'abs_position_desc_then_symbol',score_unit:'opening_range_half_width',
  weights:Object.freeze({opening_position:1}),direction_rule:'close_vs_opening_midpoint',zero_anchor:'opening15_midpoint',
  opening_window_minutes:15,opening_range_unit:'half_width',source:'pinets:opening_position',
  views:Object.freeze(['mixed','long','short'])});
const ST_SCORE_CONTRACT=Object.freeze({model:'st_direction_count_1m_v1',version:1,interval_seconds:60,
  atr_period:10,multiplier:3,reset:'09:30 America/New_York',source:'pinets:st_consistency',
  direction_rule:'confirmed_st_direction',sort:'abs_count_desc_then_symbol',score_unit:'closed_minutes',
  views:Object.freeze(['mixed','long','short'])});
const DC_SCORE_CONTRACT=Object.freeze({model:'dc_breakout_count_position_1m_v3',version:3,interval_seconds:60,
  channel_length:60,window_minutes:10,source:'pinets:dc_breakout',score_unit:'breakout_minutes',
  direction_rule:'dominant_count_then_dc_position',
  sort:'count_desc_directional_position_desc_symbol',views:Object.freeze(['mixed','long','short'])});
const positive=n=>Number.isFinite(n)&&n>0;

// Raw TV periods are newest first. ATR is the existing confirmed PineTS output.
// No new subscription and no local replacement of the Pine ATR calculation.
function fiveMinuteHistory(periods,atrByTime,now){
  if(!Array.isArray(periods))return [];
  const unique=new Map();
  for(const p of periods)if(Number.isFinite(p?.time)&&p.time%300===0&&!unique.has(p.time))unique.set(p.time,p);
  const sorted=[...unique.values()].sort((a,b)=>b.time-a.time),out=[],warm=[];
  for(let i=sorted.length-1,count=0;i>=0;i--){count=positive(sorted[i].close)?count+1:0;warm[i]=count;}
  for(let i=0;i<sorted.length&&out.length<32;i++){
    const p=sorted[i];if(p.time+300>now||!positive(p.close)||warm[i]<30)continue;
    const ema9=emaFromPeriods(sorted,i,9),atr=atrByTime?.get(p.time);
    if(positive(ema9))out.push({time:p.time,known_at:p.time+300,ema9,atr:positive(atr)?atr:null});
  }
  return out.sort((a,b)=>a.time-b.time);
}


// Consume the same confirmed Z plotted in the perception series. No episode,
// five-minute EMA/ATR, cross-section percentile or persistence window is needed.
function scorePosition(point,asOf){
  if(!Array.isArray(point)||point.length!==11||!Number.isFinite(asOf)||asOf%60!==0
    ||point[0]+60!==asOf||!positive(point[7])||!positive(point[2])||!positive(point[3])
    ||point[3]<=Math.max(1e-10,Math.abs(point[2])*1e-12)||!Number.isFinite(point[8]))return null;
  const z=point[8];if(z===0)return null;
  return {ready:true,z,score:Math.abs(z),score_parts:{vwap:Math.abs(z)},
    direction_sign:z>0?1:-1,direction_price:point[7],direction_vwap:point[2],
    price_source:SCORE_CONTRACT.price_source,phase:point[9],bar_time:point[0],confirmed_at:asOf};
}
// EMA5 is read from the existing PineTS trend worker, never recomputed in JS/Python.
function fiveMinuteEma5History(periods,emaByTime,now){
  if(!Array.isArray(periods)||!(emaByTime instanceof Map))return [];
  const unique=new Map();
  for(const p of periods){
    const value=emaByTime.get(p?.time);
    if(Number.isFinite(p?.time)&&p.time%300===0&&p.time+300<=now&&positive(value)
      &&positive(p.close)&&!unique.has(p.time))unique.set(p.time,{time:p.time,known_at:p.time+300,ema5:value});
  }
  return [...unique.values()].sort((a,b)=>a.time-b.time);
}

const distanceScore=x=>{const n=Math.max(0,x);return 100*(1-1/(1+n));};
function scoreTrend(row,output,asOf){
  const point=row?.points?.findLast(p=>p[0]+60<=asOf);
  if(!point||point[0]+60!==asOf||!positive(point[7]))return {ready:false,reason:'opening_position_minute_pending'};
  const scope=stockSession(point[0],'regular'),opening=point[0]-(scope.minute-570)*60;
  if(!scope.regular)return {ready:false,reason:'opening_range_regular_only'};
  if(asOf<opening+900)return {ready:false,reason:'opening_range_forming',completed_minutes:Math.max(0,(asOf-opening)/60)};
  if(!output||output.time!==point[0])return {ready:false,reason:'opening_position_pinets_pending'};
  if(output.ready!==1)return {ready:false,reason:'opening_range_incomplete'};
  const {day_open:open,opening_high:high,opening_low:low,width,position}=output;
  if(![open,high,low,width].every(positive)||high<open||low>open||high<=low
    ||!Number.isFinite(position)||output.opening_start!==opening||output.range_confirmed_at!==opening+900
    ||output.range_bars!==15||Math.abs(width-(high-low))>Math.max(1e-7,width*1e-9)
    ||!Number.isFinite(output.range_position)||Math.abs(output.range_position-position)>1e-7
    ||Math.abs(position-(point[7]-(high+low)/2)/(width/2))>Math.max(1e-6,Math.abs(position)*1e-8))
      return {ready:false,reason:'opening_position_invalid'};
  const direction=Math.sign(position);
  if(output.direction!==direction)return {ready:false,reason:'opening_position_direction_mismatch'};
  return {ready:true,score:Math.abs(position),score_parts:{opening_position:Math.abs(position)},
    opening_position:position,range_position:output.range_position,from_open_position:output.from_open_position,day_open:open,opening_high:high,opening_low:low,opening_width:width,
    opening_midpoint:output.midpoint,opening_start:opening,range_confirmed_at:opening+900,
    direction_sign:direction,direction_price:point[7],direction_open:open,direction_midpoint:(high+low)/2,
    direction_vwap:point[2],z:point[8],price_source:'close',bar_time:point[0],confirmed_at:asOf,
    source:'pinets:opening_position',outside_range:point[7]>high?'above':point[7]<low?'below':'inside'};
}
function scoreStConsistency(row,output,asOf){
  const point=row?.points?.at(-1);
  if(!point||point[0]+60!==asOf)return {ready:false,reason:'st_count_minute_pending'};
  const scope=stockSession(point[0],'regular'),opening=scope.opening;
  if(!scope.regular)return {ready:false,reason:'st_count_regular_only'};
  if(!output||output.time!==point[0])return {ready:false,reason:'st_count_pinets_pending'};
  if(output.ready!==1)return {ready:false,reason:'st_count_incomplete'};
  const {count,direction,signed_count:countSigned,streak_start:streakStart,price}=output;
  if(!Number.isSafeInteger(count)||count<=0||![-1,1].includes(direction)||countSigned!==direction*count
    ||output.opening_start!==opening||!Number.isSafeInteger(streakStart)||streakStart<opening
    ||streakStart!==point[0]-(count-1)*60||!positive(price)||row.issue)
      return {ready:false,reason:'st_count_invalid'};
  return {ready:true,score:count,score_parts:{st_consistency:count},st_count:countSigned,st_bars:count,
    st_price:price,streak_start:streakStart,opening_start:opening,direction_sign:direction,
    direction_price:point[7],direction_vwap:point[2],bar_time:point[0],confirmed_at:asOf,
    source:'pinets:st_consistency',atr_period:10,multiplier:3};
}
function scoreDcBreakout(row,output,asOf){
  const p=row?.points?.at(-1);
  if(!p||p[0]+60!==asOf)return {ready:false,reason:'dc_count_minute_pending'};
  const scope=stockSession(p[0],'regular'),opening=scope.opening;
  if(!scope.regular)return {ready:false,reason:'dc_count_regular_only'};
  if(!output||output.time!==p[0])return {ready:false,reason:'dc_count_pinets_pending'};
  if(output.ready!==1)return {ready:false,reason:'dc_count_warmup_or_gap'};
  const n=Math.min(10,(p[0]-opening)/60+1),start=p[0]-(n-1)*60;
  const {up_count:u,down_count:d,up_run:ur,down_run:dr,last_up:ul,last_down:dl,first_up:uf,first_down:df,upper,lower}=output;
  const stamp=t=>Number.isSafeInteger(t)&&t%60===0&&t>=opening&&t<=p[0];
  const validSide=(count,run,last,first)=>{
    if(!Number.isSafeInteger(count)||count<0||count>n||!Number.isSafeInteger(run)||run<0||run>(p[0]-opening)/60+1)return false;
    if(run>0)return count>=Math.min(n,run)&&last===p[0]&&stamp(first)&&first<=last;
    return (count===0?last==null:stamp(last)&&last>=start&&last<p[0])
      &&(first==null?count===0:stamp(first)&&(last==null||first<=last));
  };
  const position=upper>lower?(p[7]-(upper+lower)/2)/((upper-lower)/2):0;
  const direction=u>d?1:u<d?-1:u>0?Math.sign(position):0;
  if(row.issue||output.length!==60||output.window_minutes!==10||output.opening_start!==opening
    ||output.window_start!==start||output.window_bars!==n||!validSide(u,ur,ul,uf)||!validSide(d,dr,dl,df)
    ||!positive(upper)||!positive(lower)||upper<lower||!positive(output.midpoint)
    ||Math.abs(output.midpoint-(upper+lower)/2)>Math.max(1e-7,upper*1e-10)||output.direction!==direction)
      return {ready:false,reason:'dc_count_invalid'};
  if(!Number.isFinite(output.position)||Math.abs(output.position-position)>1e-7||Math.abs(position)>1+1e-7)
    return {ready:false,reason:'dc_position_invalid'};
  const rankingDirection=direction||Math.sign(position);
  const count=rankingDirection===1?u:rankingDirection===-1?d:0;
  return {ready:true,score:count,score_parts:{dc_breakout:count},direction_sign:rankingDirection,
    dc_position:output.position,dc_position_strength:rankingDirection*output.position,dc_direction:rankingDirection,dc_count:count,dc_up_count:u,dc_down_count:d,dc_run:rankingDirection===1?ur:rankingDirection===-1?dr:0,
    dc_last_at:rankingDirection===1?ul:rankingDirection===-1?dl:null,dc_first_at:rankingDirection===1?uf:rankingDirection===-1?df:null,
    dc_upper:upper,dc_lower:lower,dc_midpoint:output.midpoint,window_start:start,window_bars:n,opening_start:opening,
    direction_price:p[7],direction_vwap:p[2],bar_time:p[0],confirmed_at:asOf,source:'pinets:dc_breakout'};
}
function compareDcScores(a,b){return b.score-a.score||b.dc_position_strength-a.dc_position_strength||a.symbol.localeCompare(b.symbol);}
function rankingViews(candidates,limit=10,compare=compareScores){
  const all=[...candidates].filter(r=>r.direction_sign!==0).sort(compare);
  const select=sign=>all.filter(r=>sign===0||r.direction_sign===sign).slice(0,limit).map((r,i)=>({...r,rank:i+1}));
  return {mixed:select(0),long:select(1),short:select(-1)};
}
function compareScores(a,b){return b.score-a.score||a.symbol.localeCompare(b.symbol);}

module.exports={DC_SCORE_CONTRACT,scoreDcBreakout,compareDcScores,SCORE_MODEL,SCORE_CONTRACT,ST_SCORE_CONTRACT,scoreStConsistency,fiveMinuteHistory,fiveMinuteEma5History,scorePosition,scoreTrend,rankingViews,distanceScore,compareScores};

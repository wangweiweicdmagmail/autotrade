'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {EMA_VWAP_CONTRACT,ema9Evidence,scoreEmaVwap,compareEmaVwap}=require('../service/ema_vwap_ranking');
const {rankingViews}=require('../service/rhythm_score');
const {buildFrame,calculateSeries}=require('../service/market_rhythm');
const {fiveMinutes}=require('../service/minute_candles');
const {rankingInput}=require('../service/ranking_session');
const {createRankingObservers}=require('../service/ranking_observer');
const {replayRanking}=require('../service/replay_ranking');
const {MarketRhythm,RHYTHM_SORT_OPTIONS,rhythmSortedFrame,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const {OPEN,metadata,candles,fixture}=require('./ema_vwap_fixture');
function history(count=60){return {version:1,source:'pinets:e9pb',period:9,interval_seconds:300,session:'extended',
 as_of:OPEN+Math.floor(count/5)*300,values:Array.from({length:Math.floor(count/5)+1},(_,i)=>
  ({time:OPEN+(i-1)*300,known_at:OPEN+i*300,value:100}))};}
function row(zs){return {points:zs.map((z,i)=>[OPEN+i*60,100,100-z,1,100,101,99,100,z,'outer',Math.sign(z)])};}
function score(zs){return scoreEmaVwap(row(zs),history(zs.length),OPEN+zs.length*60);}
function closeCase(closes,{sign=1,tail=0,z=1.5}={}){
 const count=closes.length*5+tail,r=row(Array(count).fill(sign*z));
 for(const [i,p]of r.points.entries())p[7]=p[2]+sign*(i%5===4?closes[Math.floor(i/5)]:1);
 return {row:r,history:history(count),asOf:OPEN+count*60};
}
const scoreClose=c=>scoreEmaVwap(c.row,c.history,c.asOf);

test('2sigma counts completed five-minute closes using each historical band, with strict equality and mirrored direction',()=>{
 for(const sign of [1,-1]){
  const c=closeCase([2,2.1,-3,3],{sign}),r=scoreClose(c);
  assert(r.ready);assert.equal(r.two_sigma_count,2);assert.equal(r.two_sigma_samples,4);
  assert.equal(sign===1?r.two_sigma_up_count:r.two_sigma_down_count,2);
  assert.equal(sign===1?r.two_sigma_down_count:r.two_sigma_up_count,1);
  assert.equal(r.score_parts.breakout,.1);
  assert.equal(r.two_sigma_window_start,OPEN);assert.equal(r.two_sigma_window_end,OPEN+1200);
  // Current bands cannot be applied retroactively to the old closes.
  c.row.points.at(-1)[2]+=sign*.2;
  assert.equal(scoreClose(c).two_sigma_count,2);
 }
});
test('the last ten five-minute bars roll out old hits, grow honestly after open, and ignore incomplete bars',()=>{
 const c=closeCase([...Array(10).fill(3),1,1],{tail:4});
 const r=scoreClose(c);assert.equal(r.two_sigma_count,8);assert.equal(r.two_sigma_samples,10);
 assert.equal(r.two_sigma_window_start,OPEN+600);assert.equal(r.two_sigma_window_end,OPEN+3600);
 c.row.points.at(-1)[7]=c.row.points.at(-1)[2]+100;
 assert.equal(scoreClose(c).two_sigma_count,8);
 const early=scoreClose(closeCase([3,3]));assert.equal(early.two_sigma_samples,2);assert.equal(early.two_sigma_count,2);
 const none=scoreClose(closeCase([],{tail:4}));assert.equal(none.two_sigma_samples,0);assert.equal(none.two_sigma_window_start,null);
});
test('count is a tie-break after duration but before distance, and never lifts an inside EMA above an outside EMA',()=>{
 const a={symbol:'A',...scoreClose(closeCase([3,3],{z:1.1}))};
 const b={symbol:'B',...scoreClose(closeCase([1,1],{z:5}))};
 assert(a.outside_minutes===b.outside_minutes&&a.two_sigma_count>b.two_sigma_count);
 assert(compareEmaVwap(a,b)<0);assert(a.score>b.score);
 const older={symbol:'old',...scoreClose(closeCase([1,1],{tail:1,z:1.01}))};
 assert(compareEmaVwap(older,a)<0);assert(older.score>a.score);
 const inside={symbol:'inside',...scoreClose(closeCase([3,3],{z:.99}))};
 assert.equal(inside.two_sigma_count,2);assert.equal(inside.score_parts.breakout,0);
 assert(inside.score<=50&&a.score>=100);
});
test('partial five-minute source bars or invalid historical rails cannot fabricate counts; expired bad samples roll out',()=>{
 const partial=closeCase([3,3]);partial.row.points.splice(1,1);
 assert.equal(scoreClose(partial).reason,'two_sigma_history_pending');
 const bad=closeCase([3,3]);bad.row.points[4][3]=-1;
 assert.equal(scoreClose(bad).reason,'two_sigma_history_pending');
 const old=closeCase(Array(11).fill(3));old.row.points[4][3]=-1;
 assert.equal(scoreClose(old).two_sigma_count,10);
 const zero=closeCase([3,3]);zero.row.points[4][3]=0;zero.row.points[4][7]=zero.row.points[4][2];
 assert.equal(scoreClose(zero).two_sigma_count,1);
});

test('tiered score separates inside from outside and gives each elapsed minute priority, symmetrically',()=>{
 for(const [z,t,expected] of [[2,15,115.0125],[-2.5,3,103.015],[3,1,101+1/60],[1.05,45,145+1/840]]){
  const r=score(Array(t+1).fill(z));assert(r.ready);assert.equal(r.outside_minutes,t);
  assert(Math.abs(r.score-expected)<1e-10);assert.equal(r.direction_sign,Math.sign(z));
  assert.equal(r.score,score(Array(t+1).fill(-z)).score);
 }
 assert.equal(score([2]).outside_minutes,0);assert.equal(EMA_VWAP_CONTRACT.ema_period,9);
 assert.equal(score([2]).score_version,4);assert.equal(EMA_VWAP_CONTRACT.version,4);
 assert.equal(score([1]).score,50);assert.equal(score([-1]).score,50);
 assert.equal(score([.5]).score,25);
});
test('even a fresh outer segment outranks the boundary and an older inside segment earns no persistence points',()=>{
 for(const sign of [1,-1]){
  const inside=score(Array(100).fill(2*sign).concat(sign));
  const fresh=score([sign*(1+1e-8)]);
  assert.equal(inside.outer,false);assert.equal(inside.score,50);
  assert.equal(inside.score_parts.tier,0);assert.equal(inside.score_parts.persistence,0);
  assert.equal(fresh.outside_minutes,0);assert(fresh.score>=100&&fresh.score>inside.score);
  assert(compareEmaVwap({symbol:'fresh',...fresh},{symbol:'inside',...inside})<0);
 }
});
test('outside duration beats arbitrary distance; equal durations use absolute position then symbol',()=>{
 const records=[['far',[-1000]],['old',Array(2).fill(-1.0001)],['same',Array(2).fill(2)],
   ['tie',Array(2).fill(-2)],['inside',[.999]]].map(([symbol,zs])=>({symbol,...score(zs)}));
 const sorted=records.sort(compareEmaVwap);
 assert.deepEqual(sorted.map(r=>r.symbol),['same','tie','old','far','inside']);
 for(let i=1;i<sorted.length;i++)assert(sorted[i-1].score>=sorted[i].score);
});
test('score order and explicit priority order agree over long, short, boundary and duration combinations',()=>{
 const records=[];
 for(const z of [-100,-2,-1.000001,-1,-.99,.1,.99,1,1.000001,2,99])
  for(const t of [0,1,10,120])records.push({symbol:'S'+records.length,...score(Array(t+1).fill(z))});
 const ordered=records.sort(compareEmaVwap);
 for(let i=1;i<ordered.length;i++)assert(ordered[i-1].score>=ordered[i].score);
 const views=rankingViews(records,Infinity,compareEmaVwap);
 for(const rows of Object.values(views)){
  let inside=false;
  for(const r of rows){if(!r.outer)inside=true;else assert(!inside);}
 }
});
test('strict outer boundary, re-entry and direction switch reset the current segment',()=>{
 assert.equal(score([1,1,1]).outer,false);assert.equal(score([-1]).outer,false);
 assert.equal(score([2,2,2,1]).previous_outside_minutes,2);
 assert.equal(score([2,2,1,2]).outside_minutes,0);
 const flipped=score([2,2,-2]);assert.equal(flipped.outside_minutes,0);
 assert.equal(flipped.previous_outside_minutes,1);assert.equal(flipped.direction_sign,-1);
});
test('unknown sigma and missing minutes never extend the streak',()=>{
 const r=row([2,2,2,2]);r.points.splice(2,1);
 assert.equal(scoreEmaVwap(r,history(4),OPEN+240).outside_minutes,0);
 const s=row([2,2,2,2]);s.points[1][3]=0;
 assert.equal(scoreEmaVwap(s,history(4),OPEN+240).outside_minutes,1);
 s.points.at(-1)[3]=0;assert.equal(scoreEmaVwap(s,history(4),OPEN+240).ready,false);
});
test('previous day is excluded, premarket continues, and regular cold start begins at first five-minute close',()=>{
 const r=row(Array(6).fill(2));r.points.unshift([OPEN-60,100,98,1,100,101,99,100,2,'outer',1]);
 r.points.unshift([OPEN-86400,100,98,1,100,101,99,100,2,'outer',1]);
 assert.equal(scoreEmaVwap(r,history(6),OPEN+360).outside_minutes,6);
 const h=history(6);h.values.shift();
 assert.equal(scoreEmaVwap(row(Array(6).fill(2)),h,OPEN+360).outside_minutes,1);
 const missing=history(10);missing.values.pop();
 assert.equal(scoreEmaVwap(row(Array(10).fill(2)),missing,OPEN+600).reason,'ema9_history_pending');
});
test('five-minute EMA is usable exactly at close; a forming or future value is never substituted',()=>{
 const h=history(6);h.values[1].value=110;
 assert.equal(scoreEmaVwap(row(Array(4).fill(2)),h,OPEN+240).ema9,100);
 assert.equal(scoreEmaVwap(row(Array(5).fill(2)),h,OPEN+300).ema9,110);
 const raw=[{time:OPEN-300,ema_9:100},{time:OPEN,ema_9:110},{time:OPEN+300,ema_9:900}];
 const bars=raw.map(r=>({time:r.time}));
 assert.equal(ema9Evidence(raw,bars,'extended',OPEN+359).values.length,2);
 assert.equal(ema9Evidence(raw,bars,'extended',OPEN+359).values.at(-1).value,110);
});
test('outer stocks precede inside fill; duration, absolute position and symbol provide deterministic views',()=>{
 const records=[['A',[1.9]],['B',Array(21).fill(-1.5)],['C',[.9]],['D',[-.7]],['E',[.9]],['Z',[0]]]
  .map(([symbol,zs])=>({symbol,...score(zs)}));
 const v=rankingViews(records,Infinity,compareEmaVwap);
 assert.deepEqual(v.mixed.map(r=>r.symbol),['B','A','C','E','D']);
 assert.deepEqual(v.long.map(r=>r.symbol),['A','C','E']);assert.deepEqual(v.short.map(r=>r.symbol),['B','D']);
});
test('causal reconstruction at each closed minute equals restart reconstruction from complete history',()=>{
 const zs=[2,2,.8,2,2,2,-2,-2,-2,-.8,-2,-2,2,2,2];
 for(let n=1;n<=zs.length;n++){
  const h=history(zs.length),r=scoreEmaVwap(row(zs.slice(0,n)),h,OPEN+n*60);
  assert.deepEqual(r,score(zs.slice(0,n)));
 }
});
test('real Pine EMA9 integrates with the old frame unchanged and exposes held-stock evidence',async()=>{
 const {frame:f,ema9Five}=await fixture();
 const base=buildFrame(f.series,f.universe,f.generated_at,{}, {marketSession:'extended',openingPositions:Object.fromEntries(Object.entries(f.series).map(([s,r])=>[s,r.opening_position]))});
 assert.deepEqual(f.ranks,base.ranks);assert.deepEqual(f.rankings,base.rankings);
 assert.deepEqual(f.sortings.opening_boundary,base.sortings.opening_boundary);
 const newSort=f.sortings.ema_vwap;assert.deepEqual(newSort.scoring.pending,[]);
 for(const s of f.universe){assert.equal(f.series[s].ema_vwap.confirmed_at,f.as_of);assert.equal(f.series[s].ema_vwap.ema9,ema9Five[s].values.at(-1).value);}
 const after=OPEN+390*60,bars=[...candles(1,390),{time:after+600,open:900,high:901,low:899,close:900,volume:100}];
 assert.equal(rankingInput(bars,after+1200).at(-1).time,after-60);
 assert.deepEqual(calculateSeries('NASDAQ:AAA',bars,after+1200).points,calculateSeries('NASDAQ:AAA',bars,after).points);
});
test('real observer uses existing EMA9 Pine in a separate five-minute pool and stays causal',async t=>{
 const bars=candles(1,21),seen=[],errors=[];let resolve;
 const done=new Promise(r=>resolve=r),timer=setTimeout(()=>resolve(null),15000);t.after(()=>clearTimeout(timer));
 const no=()=>{},rhythm={observeOpeningPosition:no,observeStConsistency:no,observeDcBreakout:no,
  observeEma9Five:(symbol,h)=>{seen.push(h);resolve(h);}};
 const observers=createRankingObservers({rhythm,clock:()=>OPEN+1260,onError:(...r)=>errors.push(r)});
 t.after(()=>observers.close());
 observers.observe('NASDAQ:AAA',bars,{timezone:'America/New_York',minmov:1,pricescale:100,type:'stock',subsession_id:'extended'},OPEN+1260);
 const h=await done;assert(h,JSON.stringify(errors));assert.deepEqual(errors,[]);
 assert.equal(h.values.at(-1).known_at,OPEN+1200);assert.equal(h.session,'extended');
 const {ema9Five}=await fixture({asOf:OPEN+1200});
 assert.equal(h.values.at(-1).value,ema9Five['NASDAQ:AAA'].values.at(-1).value);
});
test('five-minute pool receives unchanged inputs until close, resets and closes independently',async()=>{
 const calls=[],factories=[],pools=[];
 const factory=options=>{factories.push(options);const pool={observe:(...args)=>calls.push({options,args}),reset:s=>calls.push({reset:s}),close:()=>calls.push({closed:true})};pools.push(pool);return pool;};
 let now=OPEN+1200;const observers=createRankingObservers({rhythm:{},clock:()=>now,makeLocal:factory});
 const bars=candles(1,21),infos={subsession_id:'extended'};
 observers.observe('NASDAQ:AAA',bars,infos,now);
 const first=calls.find(c=>c.options?.intervalSeconds===300);
 now+=60;observers.observe('NASDAQ:AAA',bars,infos,now);
 const second=calls.filter(c=>c.options?.intervalSeconds===300).at(-1);
 assert.deepEqual(first.args[1],second.args[1]);
 assert.deepEqual(factories[1].indicatorKeys,['e9pb']);assert.equal(factories[1].historyTail,0);
 const count=calls.filter(c=>c.options?.intervalSeconds===300).length;
 observers.observe('NASDAQ:QQQ',bars,infos,now);
 assert.equal(calls.filter(c=>c.options?.intervalSeconds===300).length,count);
 observers.reset('NASDAQ:AAA');await observers.close();
 assert.equal(calls.filter(c=>c.reset).length,2);assert.equal(calls.filter(c=>c.closed).length,2);
});
test('history replay shares EMA9 evidence and records the existing Pine source version',async()=>{
 const {frame,datasets}=await fixture();
 const replay=await replayRanking({adaptiveRanking:false,datasets,as_of:frame.as_of});
 assert.deepEqual(replay.sortings.ema_vwap,frame.sortings.ema_vwap);
 assert.equal(replay.ema9_indicator_source_sha256.length,64);
});
test('UI selection keeps mixed/long/short, shows duration and score, and rejects incomplete variants',async()=>{
 const {frame}=await fixture();frame.ranking_snapshot={id:'same',version:1,as_of:frame.as_of,day:frame.day};
 assert(RHYTHM_SORT_OPTIONS.some(r=>r.value==='ema_vwap'));
 const selected=rhythmSortedFrame(frame,'ema_vwap');assert(selected);assert.equal(selected.ranking_snapshot.id,'same');
 const state=rhythmDisplaySlots(null,frame,[],'short','ema_vwap');assert.equal(state.rankingSort,'ema_vwap');assert.equal(state.rankingView,'short');
 assert.deepEqual(state.candidates,selected.rankings.short.map(r=>r.symbol));
 const ctx={number:String,signed:String,clock:String,gridLocation:()=>''};
 assert.match(MarketRhythm.methods.scoreDescription.call(ctx,selected.ranks[0]),/最近10根已收盘五分钟K线.*2σ.*连续时间.*绝对位置/s);
 const bad=structuredClone(frame);bad.sortings.ema_vwap.scoring.outer_base_score=50;
 assert.equal(rhythmSortedFrame(bad,'ema_vwap'),null);
 const old=structuredClone(frame),contract=old.sortings.ema_vwap.scoring;
 for(const key of ['score_method','inner_position_scale','outer_base_score','outer_minute_score','outer_position_tiebreak_scale','outer_two_sigma_score','two_sigma_window_bars','two_sigma_interval_seconds','two_sigma_threshold','two_sigma_price_source','two_sigma_rails_source','two_sigma_scope'])delete contract[key];
 Object.assign(contract,{model:'ema9_vwap_persistence_5m_v1',version:1,weights:{position:60,persistence:40},time_scale_minutes:10,sort:'outside_first_score_desc_position_desc_symbol'});
 old.cache_display={display_only:true};assert(rhythmSortedFrame(old,'ema_vwap').cache_display.display_only);
 assert(MarketRhythm.computed.emaVwapRankingLegacy.call({frame:old}));
 assert.match(MarketRhythm.methods.scoreDescription.call(ctx,{...selected.ranks[0],score_version:undefined,score_parts:{position:10,persistence:20}}),/旧版v1缓存/);
 frame.sortings.ema_vwap.scoring.pending=[{symbol:'NASDAQ:AAA'}];assert.equal(rhythmSortedFrame(frame,'ema_vwap'),null);
});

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

test('60/40 bounded score combines position and elapsed outer duration, symmetrically',()=>{
 for(const [z,t,expected] of [[2,15,54],[-2.5,3,45.23076923076923],[3,1,43.63636363636363],[1.05,45,35.58441558441559]]){
  const r=score(Array(t+1).fill(z));assert(r.ready);assert.equal(r.outside_minutes,t);
  assert(Math.abs(r.score-expected)<1e-10);assert.equal(r.direction_sign,Math.sign(z));
  assert.equal(r.score,score(Array(t+1).fill(-z)).score);
 }
 assert.equal(score([2]).outside_minutes,0);assert.equal(EMA_VWAP_CONTRACT.ema_period,9);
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
test('previous day and premarket do not inflate duration; regular cold start begins at first five-minute close',()=>{
 const r=row(Array(6).fill(2));r.points.unshift([OPEN-60,100,98,1,100,101,99,100,2,'outer',1]);
 assert.equal(scoreEmaVwap(r,history(6),OPEN+360).outside_minutes,5);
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
test('outer stocks precede inside fill; score, absolute position and symbol provide deterministic views',()=>{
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
 assert.match(MarketRhythm.methods.scoreDescription.call(ctx,selected.ranks[0]),/位置.*60.*持续.*40/s);
 frame.sortings.ema_vwap.scoring.pending=[{symbol:'NASDAQ:AAA'}];assert.equal(rhythmSortedFrame(frame,'ema_vwap'),null);
});

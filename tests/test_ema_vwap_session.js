'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {MarketRhythm,RHYTHM_SORT_OPTIONS}=require('../console/static/market-rhythm');
const {scoreEmaVwap}=require('../service/ema_vwap_ranking');
const {fixture,OPEN}=require('./session_range_fixture');
const {rankingRecord}=require('../service/research_journal');
const START=OPEN-19800;
function steady(asOf){
 const points=Array.from({length:(asOf-START)/60},(_,i)=>[START+i*60,102,100,1,102,104,101,103,3,'outside_progress',1]);
 const history={version:1,source:'pinets:e9pb',period:9,interval_seconds:300,session:'extended',as_of:asOf,
  values:Array.from({length:Math.floor((asOf-START)/300)+1},(_,i)=>({time:START+(i-1)*300,known_at:START+i*300,value:102}))};
 return {row:{points},history,asOf};
}
const score=r=>scoreEmaVwap(r.row,r.history,r.asOf);
test('EMA9 is the first default and stays enabled in both phases, even against an older premarket cache',()=>{
 assert.equal(MarketRhythm.data().rankingSort,'ema_vwap');assert.equal(RHYTHM_SORT_OPTIONS[0].value,'ema_vwap');
 for(const phase of ['premarket','regular']){
  const ctx={frame:{ranking_cycle:{phase,active_sortings:['premarket_position']}}};
  assert(MarketRhythm.methods.sortEnabled.call(ctx,'ema_vwap'));
  assert(!MarketRhythm.methods.sortEnabled.call(ctx,'dc_breakout'));
 }
});
test('persistence and the last ten five-minute counts continue across 09:30 without a reset',()=>{
 const before=score(steady(OPEN)),after=score(steady(OPEN+300));
 assert(before.ready&&after.ready);assert.equal(before.outside_minutes,329);assert.equal(after.outside_minutes,334);
 assert.equal(before.outside_start,START+60);assert.equal(after.outside_start,before.outside_start);
 assert.equal(after.session_start,START);assert.equal(after.two_sigma_samples,10);assert.equal(after.two_sigma_count,10);
 assert.equal(before.ranking_phase,'premarket');assert.equal(after.ranking_phase,'regular');
 assert.equal(after.two_sigma_window_end,OPEN+300);assert.equal(after.two_sigma_window_start,OPEN-2700);
});
test('sparse premarket uses the last real close and its bands in each completed five-minute bucket',()=>{
 const r=steady(START+600);r.row.points=r.row.points.filter(p=>[START,START+180,START+360,START+540].includes(p[0]));
 const actual=score(r);assert(actual.ready);assert.equal(actual.two_sigma_samples,2);assert.equal(actual.two_sigma_count,2);
 assert.equal(actual.outside_minutes,0); // Missing minutes never extend persistence.
 assert.equal(actual.two_sigma_window_start,START);assert.equal(actual.two_sigma_window_end,START+600);
 const forming=steady(START+780);forming.row.points.at(-1)[7]=200;
 assert.equal(score(forming).two_sigma_samples,2);assert.equal(score(forming).two_sigma_count,2);
 const bad=steady(OPEN+300);bad.row.points=bad.row.points.filter(p=>p[0]!==OPEN+60);
 assert.equal(score(bad).reason,'two_sigma_history_pending'); // Regular-session gap protection remains strict.
 const missing=steady(START+900);missing.history.values.pop();
 assert.equal(score(missing).reason,'ema9_history_pending'); // A real premarket bar cannot use an older EMA.
 const empty=steady(START+900);empty.row.points=empty.row.points.filter(p=>p[0]<START+300||p[0]>=START+600);
 empty.history.values=empty.history.values.filter(v=>v.known_at!==START+600);
 assert(score(empty).ready); // A truly empty five-minute bucket needs no invented EMA.
});
test('real Pine frames expose EMA9 before open and preserve a separate all-day trace after open',async()=>{
 const before=(await fixture({asOf:OPEN-600})).frame;
 const after=(await fixture({asOf:OPEN+300})).frame;
 assert(before.ranking_cycle.active_sortings.includes('ema_vwap'));
 for(const f of [before,after]){
  const v=f.sortings.ema_vwap;
  assert.equal(v.scoring.version,4);assert.deepEqual(v.scoring.pending,[]);assert.equal(v.scoring.ready,3);
  for(const s of Object.values(f.series)){
   assert(s.ema_vwap_points[0][0]<OPEN);assert.equal(s.ema_vwap_points.at(-1)[0],f.as_of-60);
   assert.equal(s.ema_vwap.session_start,START);
  }
  const archived=rankingRecord(f);assert(archived.context[Object.keys(f.series)[0]].ema_vwap_points_sha256);
 }
 for(const s of Object.values(after.series))assert.equal(s.points[0][0],OPEN);
});
test('refresh does not silently replace the default EMA9 selection when an older server advertises premarket only',async t=>{
 const f=(await fixture({asOf:OPEN-600})).frame;
 f.ranking_cycle.active_sortings=['premarket_position'];f.status='ready';f.revision='test-default';
 f.ranking_snapshot={version:1,id:'isolated',as_of:f.as_of,day:f.day};
 const old=global.fetch;t.after(()=>{global.fetch=old;});
 global.fetch=async()=>({ok:true,json:async()=>f});
 const c={...MarketRhythm.methods,active:true,positions:[],positionsReady:true,requestId:0,rankingSort:'ema_vwap',
  selected:'',frame:null,locked:false,reconcileDisplay(){},publishGrid(){},$emit(){}};
 await c.refresh();assert.equal(c.rankingSort,'ema_vwap');assert.equal(c.frame,f);assert.equal(c.error,'');
});

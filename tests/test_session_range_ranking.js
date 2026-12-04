'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const {fixture,OPEN}=require('./session_range_fixture');
const {buildFrame,createMarketRhythm}=require('../service/market_rhythm');
const {rankingInput}=require('../service/ranking_session');
const {replayRanking}=require('../service/replay_ranking');
const {rankingRecord}=require('../service/research_journal');
const {MarketRhythm,rhythmSessionState}=require('../console/static/market-rhythm');
const options=r=>({adaptiveRanking:true,marketSession:'extended',openingPositions:r.outputs.opening_position,
 stConsistency:r.outputs.st_consistency,dcBreakout:r.outputs.dc_breakout,premarketPositions:r.outputs.premarket_position,ema9Five:r.ema9Five});

test('before opening and in the first fifteen minutes, use only genuine premarket range',async()=>{
 for(const offset of [-600,0,300,600]){
  const {frame:f}=await fixture({asOf:OPEN+offset});
  assert.equal(f.scoring.model,'session_range_midpoint_v8');assert.equal(f.as_of,OPEN+offset);
  assert.equal(f.ranking_cycle.reference_kind,'premarket');assert.deepEqual(f.scoring.pending,[]);
  for(const r of f.ranks){const raw=f.series[r.symbol].premarket_position;
   assert.equal(r.reference_high,raw.high);assert.equal(r.reference_low,raw.low);
   assert.equal(r.reference_end,Math.min(f.as_of,OPEN));
   assert.equal(r.score,Math.abs((r.direction_price-raw.midpoint)/(raw.width/2)));
  }
  assert(rankingRecord(f)?.ranking_cycle);
 }
});
test('09:45 switches wholly to opening fifteen-minute range, never merges premarket extremes',async()=>{
 const before=(await fixture({asOf:OPEN+600})).frame;
 const after=(await fixture({asOf:OPEN+900})).frame;
 assert.equal(before.ranking_cycle.reference_kind,'premarket');assert.equal(after.ranking_cycle.reference_kind,'opening15');
 for(const r of after.ranks){const raw=after.series[r.symbol].opening_position;
  assert.equal(r.reference_high,raw.opening_high);assert.equal(r.reference_low,raw.opening_low);
  assert.equal(r.reference_bars,15);assert.equal(r.reference_start,OPEN);assert.equal(r.reference_end,OPEN+900);
 }
 assert(after.sortings.opening_boundary);assert(!before.sortings.opening_boundary);
 assert(after.ranks.some(r=>r.reference_high!==before.ranks.find(a=>a.symbol===r.symbol)?.reference_high));
});
test('unavailable premarket reference is explicitly excluded only until the real opening range is ready',async()=>{
 const early=(await fixture({asOf:OPEN+300,missingPremarket:true})).frame;
 assert.deepEqual(early.scoring.excluded,[{symbol:'NASDAQ:CCC',reason:'premarket_no_bars'}]);
 assert(!early.ranks.some(r=>r.symbol==='NASDAQ:CCC'));
 const later=(await fixture({asOf:OPEN+900,missingPremarket:true})).frame;
 assert.deepEqual(later.scoring.excluded,[]);assert(later.ranks.some(r=>r.symbol==='NASDAQ:CCC'));
});
test('non-boundary minute input keeps the five-minute close and excludes even received future bars',async()=>{
 const {datasets}=await fixture({asOf:OPEN+1200,includeLate:true}),bars=datasets['NASDAQ:AAA'].bars;
 const at=now=>rankingInput(bars,now,{publicationSeconds:300,includePremarket:true}).at(-1).time+60;
 assert.equal(at(OPEN+299),OPEN);assert.equal(at(OPEN+300),OPEN+300);
 assert.equal(at(OPEN+479),OPEN+300);assert.equal(at(OPEN+599),OPEN+300);
 assert.equal(at(OPEN+600),OPEN+600);
});
test('live rank frame is five-minute clocked while confirmed TD and VWAP remain minute clocked',async t=>{
 const r=await fixture({asOf:OPEN+1200});
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'range-cadence-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const cachePath=path.join(dir,'frame.json');let now=OPEN+1200;
 const runtime=createMarketRhythm({symbols:Object.keys(r.datasets),cachePath,adaptiveRanking:true,clock:()=>now});
 for(const [s,data] of Object.entries(r.datasets)){
  runtime.observe(s,data.bars,now);
  runtime.observeOpeningPosition(s,r.outputs.opening_position[s],now);
  runtime.observeStConsistency(s,r.outputs.st_consistency[s],now);
  runtime.observeDcBreakout(s,r.outputs.dc_breakout[s],now);
  runtime.observePremarketPosition(s,r.outputs.premarket_position[s],now);
  runtime.observeEma9Five(s,r.ema9Five[s],now);
 }
 await runtime.flush(now+11);const initial=JSON.parse(await fs.readFile(cachePath));
 assert.equal(initial.as_of,OPEN+1200);
 now+=60;
 for(const [s,data] of Object.entries(r.datasets)){
  const last=data.bars.at(-1),bar={...last,time:OPEN+1200,close:last.close+.1,high:last.high+.2};
  runtime.observe(s,[...data.bars,bar],now);
  assert.equal(runtime.confirmedState(s,now).time,OPEN+1200);
 }
 await runtime.flush(now+11);const unchanged=JSON.parse(await fs.readFile(cachePath));
 assert.equal(unchanged.as_of,initial.as_of);assert.deepEqual(unchanged.rankings,initial.rankings);assert.equal(unchanged.generated_at,initial.generated_at);
});
test('historical replay uses the same five-minute policy, including premarket and requested-minute rounding',async()=>{
 for(const offset of [-600,300,900]){
  const {frame:f,datasets}=await fixture({asOf:OPEN+offset});
  const replay=await replayRanking({datasets,as_of:f.as_of+120});
  assert.equal(replay.as_of,f.as_of);assert.equal(replay.requested_as_of,f.as_of+120);
  assert.equal(replay.complete,true,JSON.stringify(replay.errors));assert.deepEqual(replay.rankings,f.rankings);
  assert.deepEqual(replay.ranking_cycle,f.ranking_cycle);
 }
});
test('interface describes the actual range source and cadence without claiming premature opening-range confirmation',async()=>{
 const {frame}=await fixture({asOf:OPEN+300});
 const ctx={frame};assert.match(MarketRhythm.computed.rangeReferenceLabel.call(ctx),/盘前区间.*每5分钟/);
 const tip=MarketRhythm.methods.scoreDescription.call({number:String,signed:String,gridLocation:()=>''},frame.ranks[0]);
 assert.match(tip,/临时代替/);assert.match(tip,/09:45/);
});

test('five-minute ranking stays current throughout its scheduled interval without weakening minute or Quote checks',()=>{
 assert.equal(rhythmSessionState(OPEN+900,OPEN+1199,{phase:'regular'},300),'confirmed');
 assert.equal(rhythmSessionState(OPEN+900,OPEN+1261,{phase:'regular'},300),'stale');
 assert.equal(rhythmSessionState(OPEN+900,OPEN+1021,{phase:'regular'}),'stale');
});

 'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {frames,good,short,bad,reference,open,at}=require('./ranking_gap_fixture');
const {rankingRecord}=require('../service/research_journal');
const {MarketRhythm,rhythmSortedFrame}=require('../console/static/market-rhythm');

test('three complete rankings ignore an observed reference outside their declared universe',async()=>{
 const {frame:f,outputs}=await frames();
 const {buildFrame}=require('../service/market_rhythm');
 const oil={...f.series[good],symbol:'BLACKBULL:WTI'};
 const rebuilt=buildFrame({...f.series,[oil.symbol]:oil},f.universe,at,{},
  {openingPositions:outputs.opening_position,stConsistency:outputs.st_consistency,dcBreakout:outputs.dc_breakout});
 assert.deepEqual(rebuilt.coverage,f.coverage);
 assert.deepEqual(rebuilt.ranking_cohort,f.ranking_cohort);
 assert.deepEqual(rebuilt.ranks,f.ranks);assert.deepEqual(rebuilt.rankings,f.rankings);
 assert.deepEqual(rebuilt.sortings,f.sortings);
 assert.deepEqual(Object.keys(rebuilt.series).sort(),[...f.universe].sort());
 assert(rankingRecord(rebuilt));
});

test('verified source gaps exclude the same stock from all nine views without weakening raw minute alignment',async()=>{
 const {frame:f,outputs,make,datasets}=await frames();
 assert.equal(f.coverage.aligned,4);assert.equal(f.coverage.total,4);assert.deepEqual(f.coverage.missing,[]);
 assert.deepEqual(f.ranking_cohort.eligible,[good,short]);
 assert.deepEqual(f.ranking_cohort.excluded,[{symbol:bad,reason:'minute_gap',missing_minutes:[open+23*60]}]);
 assert.equal(f.series[bad].points.length,59);assert.equal(f.series[bad].issue,'minute_gap');
 for(const variant of [f,...Object.values(f.sortings)]){
  assert.equal(variant.scoring.eligible,2);assert.equal(variant.scoring.ready,2);assert.deepEqual(variant.scoring.pending,[]);
  assert(!Object.values(variant.rank_positions).some(v=>bad in v||reference in v));
  for(const rows of Object.values(variant.rankings))assert(rows.every(r=>[good,short].includes(r.symbol)));
 }
 // An unfinished calculator remains pending; it is not a source gap exclusion.
 outputs.st_consistency[good]=null;const pending=make();
 assert.deepEqual(pending.ranking_cohort,f.ranking_cohort);
 assert.deepEqual(pending.sortings.st_consistency.scoring.pending.map(r=>r.symbol),[good]);
 assert.equal(rankingRecord(pending),null);
 // A late current minute still prevents publication and cannot be hidden by this policy.
 datasets[short].bars.pop();const partial=make();assert(partial.coverage.missing.includes(short));
 assert.equal(rankingRecord(partial),null);assert(!partial.ranking_cohort.excluded.some(r=>r.symbol===short));
});

test('archive and all three display sorts retain exclusions and source issue evidence',async()=>{
 const {frame:f}=await frames();const record=rankingRecord(f);
 assert.deepEqual(record.ranking_cohort,f.ranking_cohort);assert.equal(record.context[bad].issue,'minute_gap');
 assert.equal(record.coverage.excluded.length,2);assert.equal(record.context[bad].point[0],at-60);
 for(const sort of ['position','st_consistency','dc_breakout'])assert(rhythmSortedFrame(f,sort));
 const ui={frame:f,ticker:s=>s.split(':').pop()};
 assert.match(MarketRhythm.computed.exclusionLabel.call(ui),/GAP（缺1根）.*2只有效股票/);
 ui.frame={...f,batch_progress:{minute_repair:{pending:[{symbol:bad,missing:1,state:'exhausted'},{symbol:reference,missing:1,state:'exhausted'}]}}};
 assert.equal(MarketRhythm.computed.repairLabel.call(ui),'');
 assert.match(MarketRhythm.template,/v-if="exclusionLabel"/);
});

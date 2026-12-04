'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {scorePremarketPosition}=require('../service/premarket_position');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {replayRanking}=require('../service/replay_ranking');
const {createRankingObservers}=require('../service/ranking_observer');
const {rankingRecord}=require('../service/research_journal');
const {RHYTHM_SORT_OPTIONS,MarketRhythm,rhythmSortedFrame,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const {OPEN,metadata,candle,candles,fixture}=require('./premarket_ranking_fixture');
const run=bars=>createCalculator(getDefinition('premarket_position'),{version:require('../package.json').dependencies.pinets})({symbol:'NASDAQ:AAA',metadata,bars,daily:[]});
test('real Pine fixes the 04:00–09:30 range and uses confirmed close with symmetric coordinates',async()=>{
 const bars=[candle(OPEN-86400,10),candle(OPEN-19860,200),candle(OPEN-19800,100,110,90),candle(OPEN-60,100),
  ...[100,110,90,120,80].map((p,i)=>candle(OPEN+i*60,p,200,1))];
 const rows=(await run(bars)).slice(-5);
 assert.deepEqual(rows.map(r=>r.position),[0,1,-1,2,-2]);
 for(const r of rows){assert.equal(r.high,110);assert.equal(r.low,90);assert.equal(r.bars,2);assert.equal(r.status,1);assert.equal(r.entry_signal,0);assert.equal(r.execution_direction,0);}
});
test('sparse real premarket is valid; truncated, absent and zero-width references are explicit',async()=>{
 const cases=[
  [candles(),1,1],
  [[candle(OPEN-60,100),candle(OPEN,101)],-3,0],
  [[candle(OPEN-86400,100),candle(OPEN,101)],-1,1],
  [[candle(OPEN-19800,100,100,100),candle(OPEN,101)],-2,1],
 ];
 for(const [bars,status,history] of cases){const r=(await run(bars)).at(-1);assert.equal(r.status,status);assert.equal(r.history_ready,history);assert.equal(r.ready,status===1?1:0);}
});
test('New York daily reset and DST use real timestamps without future or previous-day extremes',async()=>{
 const nextOpen=Date.parse('2026-12-03T14:30:00Z')/1000;
 const bars=[...candles(),candle(nextOpen-19800,200,202,198),candle(nextOpen,204)];
 const r=(await run(bars)).at(-1);assert.equal(r.position,2);assert.equal(r.bars,1);assert.equal(r.high,202);assert.equal(r.start,nextOpen-19800);
 const summer=Date.parse('2026-10-07T13:30:00Z')/1000;
 const s=(await run([candle(summer-19800,100,110,90),candle(summer,110)])).at(-1);
 assert.equal(s.position,1);assert.equal(s.end,summer);
 const before=(await run(candles().slice(0,-1))).at(-1),full=await run(candles());
 assert.deepEqual(before,full.at(-2));
});
test('score rejects stale or inconsistent Pine facts rather than changing price time',async()=>{
 const bars=candles(),asOf=bars.at(-1).time+60,row=calculateSeries('NASDAQ:AAA',bars,asOf,[],{marketSession:'extended'}),out=(await run(bars)).at(-1);
 const good=scorePremarketPosition(row,out,asOf);assert.equal(good.ready,true);assert.equal(good.premarket_position,(bars.at(-1).close-100)/10);
 for(const bad of [{time:asOf},{start:OPEN-60},{bars:331},{high:200},{position:9},{direction:-1},{status:0},{history_ready:0}])assert.equal(scorePremarketPosition(row,{...out,...bad},asOf).ready,false);
 const missing=scorePremarketPosition(row,{...out,status:-1,ready:0,bars:0},asOf);assert.equal(missing.excluded,true);
 assert.equal(scorePremarketPosition(row,null,asOf).excluded,undefined);
});
test('new board shares a complete minute and does not change original boards; unavailable references only exclude from new board',async()=>{
 const f=await fixture(),old=structuredClone(f);delete old.sortings.premarket_position;
 const pm=f.sortings.premarket_position;
 assert.deepEqual(pm.rankings.mixed.map(r=>r.symbol),['NASDAQ:AAA','NASDAQ:BBB']);
 assert.deepEqual(pm.rankings.long.map(r=>r.symbol),['NASDAQ:AAA']);assert.deepEqual(pm.rankings.short.map(r=>r.symbol),['NASDAQ:BBB']);
 assert.equal(pm.scoring.pending.length,0);assert.equal(pm.scoring.ready,2);
 const excluded=await fixture({unavailable:true});assert.deepEqual(excluded.sortings.premarket_position.scoring.excluded,[{symbol:'NASDAQ:BBB',reason:'premarket_no_bars'}]);
 assert.equal(excluded.sortings.premarket_position.scoring.pending.length,0);assert.equal(excluded.sortings.premarket_position.scoring.eligible,1);
 assert.equal(excluded.scoring.eligible,2);assert.equal(excluded.sortings.st_consistency.scoring.eligible,2);
 const noPm=buildFrame(f.series,f.universe,f.generated_at,{},{});assert.equal(noPm.sortings,undefined);
 const record=rankingRecord(f);assert(record.context['NASDAQ:AAA'].premarket_position);assert(record.sortings.premarket_position);
});
test('UI hides ST switch, exposes the new three views and preserves the shared snapshot and physical slots',async()=>{
 assert.deepEqual(RHYTHM_SORT_OPTIONS.map(o=>o.value),['position','premarket_position','dc_breakout','opening_boundary','ema_vwap']);
 assert.equal(MarketRhythm.computed.sortOptions(),RHYTHM_SORT_OPTIONS);
 const excluded=Array.from({length:20},(_,i)=>({symbol:'NASDAQ:S'+i,reason:'premarket_no_bars'}));
 const ctx={rankingSort:'premarket_position',frame:{sortings:{premarket_position:{scoring:{excluded}}}},ticker:s=>s};
 ctx.premarketExclusionDetails=MarketRhythm.computed.premarketExclusionDetails.call(ctx);
 assert.match(ctx.premarketExclusionDetails,/NASDAQ:S19/);assert.doesNotMatch(MarketRhythm.computed.premarketExclusionLabel.call(ctx),/NASDAQ:S19/);
 const f=await fixture();f.ranking_snapshot={version:1,id:'one-minute'};
 const pm=rhythmSortedFrame(f,'premarket_position');assert.equal(pm.ranking_snapshot.id,'one-minute');
 const state=rhythmDisplaySlots(null,f,[],'short','premarket_position');assert.equal(state.rankingSort,'premarket_position');assert.deepEqual(state.candidates,['NASDAQ:BBB']);
 const bad=structuredClone(f);bad.sortings.premarket_position.scoring.pending=[{symbol:'NASDAQ:AAA'}];
 assert.equal(rhythmSortedFrame(bad,'premarket_position'),null);
 assert.equal(rhythmSortedFrame(f,'st_consistency').scoring.model,'st_direction_count_1m_v1');
 assert.match(MarketRhythm.methods.scoreDescription.call({number:String,signed:String,gridLocation:()=>''},pm.ranks[0]),/04:00–09:30/);
});
test('ranking observer sends all calculations through PineTS and publishes the latest confirmed minute',()=>{
 let options;const seen=[];const rhythm=Object.fromEntries(['OpeningPosition','StConsistency','DcBreakout','PremarketPosition'].map(k=>['observe'+k,(s,r)=>seen.push([k,s,r])]));
 const observer=createRankingObservers({rhythm,clock:()=>OPEN+1200,makeLocal:o=>(options=o,{observe(){},reset(){},close(){}}),makeFiveLocal:()=>({observe(){},reset(){},close(){}})});
 assert(options.indicatorKeys.includes('premarket_position'));
 options.onResult('NASDAQ:AAA',{outputs:Object.fromEntries(options.indicatorKeys.map(k=>[k,[{time:OPEN+1140,ready:1}]]))});
 assert.equal(seen.at(-1)[0],'PremarketPosition');assert.equal(seen.at(-1)[2].time,OPEN+1140);observer.close();
});
test('local historical replay exposes premarket source version without adding trade instructions',async()=>{
 const bars=candles(),as_of=bars.at(-1).time+60;
 const result=await replayRanking({adaptiveRanking:false,datasets:{'NASDAQ:AAA':{metadata,bars,daily:[]}},as_of});
 assert.equal(result.sortings.premarket_position.ranks[0].premarket_position,(bars.at(-1).close-100)/10);
 assert.equal(result.premarket_indicator_source_sha256.length,64);
});
test('real worker keeps its coverage anchor and incremental updates match full Pine replay across days',async t=>{
 const {Worker}=require('node:worker_threads'),{once}=require('node:events');
 const worker=new Worker(require.resolve('../service/pinets_live_worker'));t.after(()=>worker.terminate());
 let bars=candles();
 for(const [i,next] of [bars,[...bars,candle(OPEN+1200,121)],
  [...bars,candle(OPEN+86400-19800,200,202,198),candle(OPEN+86400,204)]].entries()){
  const response=once(worker,'message',{signal:AbortSignal.timeout(6000)});
  worker.postMessage({dataset:{symbol:'NASDAQ:AAA',metadata,bars:next,intervalSeconds:60,indicatorKeys:['premarket_position'],historyTail:2},history:i===0,advance:i>0});
  const [message]=await response;
  assert.deepEqual(message.errors,{});
  assert.deepEqual(message.results.premarket_position,(await run(next)).slice(-2).reverse());
 }
});
test('missing current minute is pending, while explicit reference exclusions retain archival evidence',async()=>{
 const f=await fixture({unavailable:true});
 assert.equal(rankingRecord(f).context['NASDAQ:BBB'].premarket_position.status,-1);
 const pm=Object.fromEntries(Object.entries(f.series).map(([s,r])=>[s,r.premarket_position]));
 const partial=buildFrame({'NASDAQ:AAA':f.series['NASDAQ:AAA']},f.universe,f.generated_at,{}, {marketSession:'extended',premarketPositions:pm});
 assert(partial.sortings.premarket_position.scoring.pending.some(r=>r.symbol==='NASDAQ:BBB'));
 assert.equal(partial.sortings.premarket_position.scoring.excluded.length,0);
});

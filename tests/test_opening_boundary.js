'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {boundaryFromPosition,boundaryRankings}=require('../service/opening_boundary');
const {MarketRhythm,RHYTHM_SORT_OPTIONS,rhythmSortedFrame,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const {rankingRecord}=require('../service/research_journal');
const {fixture}=require('./opening_boundary_fixture');
const {fixture:otherBoards}=require('./premarket_ranking_fixture');
const {OPEN}=require('./premarket_ranking_fixture');
const facts=(symbol,price,scale=1)=>({symbol,ready:true,direction_price:price*scale,opening_high:110*scale,opening_low:90*scale,
 opening_width:20*scale,direction_sign:Math.sign(price-100),opening_position:(price-100)/10});
test('nearest upper/lower target uses absolute half-width distance inside and outside, including neutral midpoint',()=>{
 const rows=[110,90,109,91,111,89,100,120,80].map((p,i)=>boundaryFromPosition(facts(String(i),p)));
 assert.deepEqual(rows.map(r=>r.boundary_distance),[0,0,.1,.1,.1,.1,1,1,1]);
 assert.deepEqual(rows.map(r=>r.boundary_target),[110,90,110,90,110,90,110,110,90]);
 assert.equal(rows[6].direction_sign,0);assert.equal(rows[6].boundary_target_side,'upper');
 const views=boundaryRankings(rows);assert.equal(views.mixed.length,9);assert.deepEqual(views.long,[]);assert.deepEqual(views.short,[]);
 assert.deepEqual(views.mixed.map(r=>r.rank),[1,2,3,4,5,6,7,8,9]);
});
test('normalization makes high/low priced stocks comparable and ties are deterministically ordered by symbol',()=>{
 const rows=[boundaryFromPosition(facts('NASDAQ:Z',109)),boundaryFromPosition(facts('NASDAQ:A',109,10)),boundaryFromPosition(facts('NASDAQ:B',90))];
 assert.equal(rows[0].boundary_distance,rows[1].boundary_distance);
 assert.equal(rows[1].boundary_price_distance,10);assert.equal(rows[0].boundary_price_distance,1);
 assert.deepEqual(boundaryRankings(rows).mixed.map(r=>r.symbol),['NASDAQ:B','NASDAQ:A','NASDAQ:Z']);
});
test('real Pine references produce one mixed board with center stocks and retain original ranking unchanged',async()=>{
 const f=await fixture(),newBoard=f.sortings.opening_boundary;
 assert.equal(newBoard.scoring.ready,3);assert.equal(newBoard.scoring.pending.length,0);
 assert.deepEqual(newBoard.ranks.map(r=>r.symbol),['NASDAQ:AAA','NASDAQ:BBB','NASDAQ:CCC']);
 assert.deepEqual(newBoard.ranks.map(r=>r.boundary_distance),[0,0,1]);
 assert.deepEqual(newBoard.scoring.views,['mixed']);assert.deepEqual(newBoard.rankings.long,[]);
 assert.equal(f.ranks.length,2);assert.equal(f.rank_positions.mixed['NASDAQ:CCC'],undefined);
 assert.equal(newBoard.rank_positions.mixed['NASDAQ:CCC'],3);
 const record=rankingRecord(f);assert.deepEqual(record.sortings.opening_boundary,newBoard);
 assert(record.context['NASDAQ:CCC'].opening_position);
 const prior=await otherBoards();for(const key of ['st_consistency','premarket_position'])assert(prior.sortings[key].ranks.length);
});
test('before 09:45 no complete reference can be published or filled from future candles',async()=>{
 const f=await fixture({asOf:OPEN+840}),newBoard=f.sortings.opening_boundary;
 assert.equal(newBoard.scoring.ready,0);assert.equal(newBoard.scoring.pending.length,3);assert.deepEqual(newBoard.ranks,[]);
 assert.equal(rankingRecord(f),null);
});
test('UI has a fourth sorting entry, forces a single mixed view and preserves accepted snapshot and slots',async()=>{
 assert(RHYTHM_SORT_OPTIONS.some(r=>r.value==='opening_boundary'&&r.label==='小区间边界'));
 assert(!RHYTHM_SORT_OPTIONS.some(r=>r.value==='st_consistency'));
 const f=await fixture();f.ranking_snapshot={version:1,id:'same-minute',as_of:f.as_of,day:f.day};
 assert.equal(rhythmSortedFrame(f,'opening_boundary').ranking_snapshot.id,'same-minute');
 const state=rhythmDisplaySlots(null,f,[],'short','opening_boundary');
 assert.equal(state.rankingView,'mixed');assert.equal(state.candidateSnapshotId,'same-minute');assert.equal(state.candidates.length,3);
 const ctx={rankingSort:'opening_boundary',rankingView:'long',reconcileDisplay(){throw Error('must first normalize mixed view');}};
 MarketRhythm.watch.rankingSort.call(ctx);assert.equal(ctx.rankingView,'mixed');
 assert.match(MarketRhythm.template,/v-if="rankingSort!=='opening_boundary'"/);
 const text=MarketRhythm.methods.scoreDescription.call({number:String,gridLocation:()=>''},f.sortings.opening_boundary.ranks[0]);
 assert.match(text,/上沿 110/);assert.match(text,/不限定交易方向/);
 const incomplete=structuredClone(f);incomplete.sortings.opening_boundary.scoring.pending=[{symbol:'NASDAQ:AAA'}];
 assert.equal(rhythmSortedFrame(incomplete,'opening_boundary'),null);
});

'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {scoreDcBreakout,compareDcScores,rankingViews}=require('../service/rhythm_score');
const {replayRanking}=require('../service/replay_ranking');
const {MarketRhythm,rhythmSortedFrame,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const {rankingRecord}=require('../service/research_journal');
const {createLocalIndicators}=require('../service/pinets_live');
const OPEN=Date.parse('2026-11-27T14:30:00Z')/1000;
const metadata={timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'};
const bar=(time,close=100,high=close+.1,low=close-.1)=>({time,open:close,high,low,close,volume:100});
const prefix=()=>Array.from({length:100},(_,i)=>bar(OPEN-19800+i*60));
const calculate=()=>createCalculator(getDefinition('dc_breakout'),{version:require('../package.json').dependencies.pinets});
const input=bars=>({symbol:'NASDAQ:TEST',metadata,bars,daily:[]});
const up=(n=30)=>[...prefix(),...Array.from({length:n},(_,i)=>bar(OPEN+i*60,101+i))];
const mirror=bars=>bars.map(b=>({...b,open:400-b.open,close:400-b.close,high:400-b.low,low:400-b.high}));

// Independent OHLC oracle: full 60-bar sliding extrema, strict edge advances,
// then actual timestamp windows. It does not import the production score code.
function events(bars){
 return bars.map((b,i)=>{
  if(i<60)return {up:false,down:false};
  const prior=bars.slice(i-60,i),current=bars.slice(i-59,i+1);
  return {up:Math.max(...current.map(x=>x.high))>Math.max(...prior.map(x=>x.high)),
   down:Math.min(...current.map(x=>x.low))<Math.min(...prior.map(x=>x.low))};
 });
}
test('60-bar channel and ten actual minutes match independent rolling extrema with mirrored shorts',async()=>{
 const original=up();original[111]=bar(original[111].time,109,111,108);
 original[115]=bar(original[115].time,115,116,114);
 for(const bars of [original,mirror(original)]){
  const out=await calculate()(input(bars)),expected=events(bars);
  for(let i=100;i<bars.length;i++){
   const r=out[i],lo=Math.max(100,i-9);
   assert.equal(r.ready,1);assert.equal(r.up_count,expected.slice(lo,i+1).filter(e=>e.up).length);
   assert.equal(r.down_count,expected.slice(lo,i+1).filter(e=>e.down).length);
   assert.equal(r.upper,Math.max(...bars.slice(i-59,i+1).map(b=>b.high)));
   assert.equal(r.lower,Math.min(...bars.slice(i-59,i+1).map(b=>b.low)));
   assert.equal(r.entry_signal,0);assert.equal(r.execution_direction,0);
  }
 }
 const first=(await calculate()(input(up())))[100];assert.equal(first.up_count,1);assert.equal(first.up_run,1);
 assert.equal(first.window_bars,1);assert.equal(first.first_up,OPEN);
});
test('unchanged extrema and expired historical extremes never count as new opposite breakouts',async()=>{
 const bars=prefix();bars[40]=bar(bars[40].time,100,200,50);
 bars.push(...Array.from({length:12},(_,i)=>bar(OPEN+i*60)));
 const rows=await calculate()(input(bars));
 assert.equal(rows[100].upper,100.1);assert.equal(rows[100].lower,99.9);
 for(const r of rows.slice(100)){assert.equal(r.up_count,0);assert.equal(r.down_count,0);assert.equal(r.direction,0);assert.equal(r.ready,1);}
});
test('only a confirmed closed minute enters ranking and intrabar recalculation does not double count',async()=>{
 let bars=up(21);const calc=calculate(),ctx=await calc.open(input(bars));
 for(const price of [125,126,124,126]){
  const last=bar(bars.at(-1).time,price);bars=[...bars.slice(0,-1),last];
  const updated=await ctx.replaceLast(last,2),batch=await calc(input(bars),{tail:2});
  assert.deepEqual(updated,batch);assert.equal(updated.at(-1).up_count,10);
 }
 const now=OPEN+20*60,row=calculateSeries('NASDAQ:TEST',bars,now);
 const current=(await calc(input(bars),{tail:1})).at(-1);
 assert.equal(scoreDcBreakout(row,current,now).ready,false);
 assert.equal((await calc(input(bars.slice(0,-1)),{tail:1})).at(-1).time,now-60);
});
test('a missing minute invalidates the time window rather than treating the last ten rows as ten minutes',async()=>{
 const bars=up(31).filter(b=>b.time!==OPEN+20*60),rows=await calculate()(input(bars));
 assert.equal(rows.find(r=>r.time===OPEN+25*60).ready,0);
 assert.equal(rows.find(r=>r.time===OPEN+30*60).ready,1);
 const tomorrow=up(1).map(b=>({...b,time:b.time+3*86400}));
 const resumed=await calculate()(input([...up(30),...tomorrow]));
 assert.equal(resumed.at(-1).window_bars,1);assert.equal(resumed.at(-1).up_run<=1,true);
});
test('warm-up is real, premarket is not counted, and outside bars may advance both edges once',async()=>{
 const bars=up(2);bars[100]=bar(OPEN,100,150,50);
 const rows=await calculate()(input(bars));assert(rows.slice(0,100).every(r=>r.ready===0));
 assert.equal(rows[100].up_count,1);assert.equal(rows[100].down_count,1);assert.equal(rows[100].direction,0);
 assert.equal((await calculate()(input(up().slice(100,120)))).at(-1).ready,0);
});
test('DC validation and sorting use counts, runs and timestamps without changing original sorts',async()=>{
 const bars=up(30),now=bars.at(-1).time+60,row=calculateSeries('NASDAQ:TEST',bars,now),output=(await calculate()(input(bars),{tail:1})).at(-1);
 const fact=scoreDcBreakout(row,output,now);assert.equal(fact.ready,true);assert.equal(fact.dc_count,10);assert.equal(fact.dc_run,30);
 for(const bad of [{time:now},{ready:0},{length:20},{window_minutes:20},{up_count:11},{up_run:-1},{first_up:OPEN-60},{window_start:OPEN},{last_up:now}])
  assert.equal(scoreDcBreakout(row,{...output,...bad},now).ready,false);
 const ranked=rankingViews([
  {...fact,symbol:'NASDAQ:Z',dc_position_strength:.2,dc_run:30},
  {...fact,symbol:'NASDAQ:B',dc_position_strength:.9,dc_run:0},
  {...fact,symbol:'NASDAQ:A',dc_position_strength:.5,dc_run:9},
  {...fact,symbol:'NASDAQ:C',score:2,dc_count:2,direction_sign:-1,dc_position_strength:.99}],10,compareDcScores);
 assert.deepEqual(ranked.mixed.map(r=>r.symbol),['NASDAQ:B','NASDAQ:A','NASDAQ:Z','NASDAQ:C']);
 assert.deepEqual(ranked.short.map(r=>r.symbol),['NASDAQ:C']);
 const tie=rankingViews(['Z','A'].map(symbol=>({...fact,symbol,dc_position_strength:.8})),10,compareDcScores);
 assert.deepEqual(tie.mixed.map(r=>r.symbol),['A','Z']);
});
test('production replay adds DC, archives its evidence and exposes all views under one minute',async()=>{
 const bars=up(30),as_of=bars.at(-1).time+60,datasets={'NASDAQ:TEST':{metadata,bars}};
 const actual=await replayRanking({adaptiveRanking:false,datasets,as_of,day:'2026-11-27',market_session:'extended'});
 assert.equal(actual.complete,true);assert.equal(actual.sortings.dc_breakout.ranks[0].dc_count,10);
 const extended=[...bars,bar(as_of,9999)];
 const causal=await replayRanking({adaptiveRanking:false,datasets:{'NASDAQ:TEST':{metadata,bars:extended}},as_of,day:'2026-11-27'});
 assert.deepEqual(causal.sortings,actual.sortings);assert.deepEqual(causal.ranks,actual.ranks);
 const [position]=await createCalculator(getDefinition('opening_position'),{version:require('../package.json').dependencies.pinets})(input(bars),{tail:1});
 const [st]=await createCalculator(getDefinition('st_consistency'),{version:require('../package.json').dependencies.pinets})(input(bars),{tail:1});
 const [dc]=await calculate()(input(bars),{tail:1});
 const frame=buildFrame({A:calculateSeries('NASDAQ:TEST',bars,as_of)},['NASDAQ:TEST'],as_of,{},
  {openingPositions:{'NASDAQ:TEST':position},stConsistency:{'NASDAQ:TEST':st},dcBreakout:{'NASDAQ:TEST':dc}});
 const record=rankingRecord(frame);assert(record.context['NASDAQ:TEST'].dc_breakout);
 const ui={...frame,status:'ready',ranking_snapshot:{version:1,id:'nine-views',as_of,day:frame.day},tracks:Object.values(frame.series)};
 assert.equal(rhythmSortedFrame(ui,'dc_breakout').ranking_snapshot.id,'nine-views');
 const seats=rhythmDisplaySlots(null,ui,[],'mixed','dc_breakout');assert.equal(seats.candidateSnapshotId,'nine-views');
 assert.equal(seats.rankingSort,'dc_breakout');assert.equal(seats.candidateRows[0].dc_count,10);
 const description=MarketRhythm.methods.scoreDescription.call({clock:()=> '09:30',number:String,signed:String,gridLocation:()=> 'TV'},actual.sortings.dc_breakout.ranks[0]);
 assert.match(description,/一分钟DC（60）/);assert(MarketRhythm.computed.sortOptions().some(o=>o.value==='dc_breakout'&&o.label==='DC持续突破'));assert.match(description,/按DC方向开仓/);
});
test('real live minute worker publishes DC confirmed output alongside the existing models',async()=>{
 const {EventEmitter,once}=require('node:events'),events=new EventEmitter();
 const bars=up(21),last=bars.at(-1),raw={bar:last,bar_c:bars.at(-2)};
 const local=createLocalIndicators({intervalSeconds:60,barLimit:4000,minBars:10,workers:1,onResult:(...args)=>events.emit('result',...args)});
 try{
  const result=once(events,'result',{signal:AbortSignal.timeout(6000)});
  local.observe('NASDAQ:TEST',[...bars].reverse(),{...metadata,subsession_id:'extended',minmov:1},raw,[],(last.time+5)*1000);
  const [,{outputs}]=await result,rows=outputs.dc_breakout;
  assert(rows);assert.equal(rows[1].time,bars.at(-2).time);assert.equal(rows[1].up_count,10);
 }finally{await local.close();}
});

test('equal two-sided breakout counts use DC close position, without a run or timestamp bonus',async()=>{
 for(const close of [140,60]){
  const bars=[...prefix(),bar(OPEN,close,150,50)];
  const output=(await calculate()(input(bars),{tail:1})).at(-1);
  assert.equal(output.up_count,1);assert.equal(output.down_count,1);
  assert.equal(output.direction,close>100?1:-1);
  assert(Math.abs(output.position-(close-100)/50)<1e-10);
 }
});

test('zero-count stocks fill remaining places by DC position behind every positive count',async()=>{
 const bars=[...prefix(),...Array.from({length:20},(_,i)=>bar(OPEN+i*60,100.05,100.09,99.99))];
 const now=bars.at(-1).time+60,series=calculateSeries('NASDAQ:TEST',bars,now);
 const output=(await calculate()(input(bars),{tail:1})).at(-1);
 assert.equal(output.up_count,0);assert.equal(output.down_count,0);assert.equal(output.direction,0);
 const fact=scoreDcBreakout(series,output,now);
 assert.equal(fact.ready,true);assert.equal(fact.dc_count,0);assert.equal(fact.direction_sign,1);
 const shortBars=mirror(bars),shortOutput=(await calculate()(input(shortBars),{tail:1})).at(-1);
 const short=scoreDcBreakout(calculateSeries('NASDAQ:SHORT',shortBars,now),shortOutput,now);
 assert.equal(short.direction_sign,-1);assert.equal(short.dc_count,0);
 const candidates=Array.from({length:12},(_,i)=>({...fact,symbol:`NASDAQ:F${i}`,dc_position_strength:(i+1)/20}));
 candidates.push({...fact,symbol:'NASDAQ:BREAK',score:1,dc_count:1,dc_position_strength:.001});
 const ranked=rankingViews(candidates,10,compareDcScores);
 assert.equal(ranked.mixed.length,10);assert.equal(ranked.mixed[0].symbol,'NASDAQ:BREAK');
 assert.equal(ranked.mixed[1].symbol,'NASDAQ:F11');assert.equal(ranked.mixed[9].symbol,'NASDAQ:F3');
 assert.equal(output.direction,0); // preserve the Pine observation; fallback is ranking-only
});

'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {scoreStConsistency,ST_SCORE_CONTRACT,rankingViews}=require('../service/rhythm_score');
const {calculateSeries:sessionSeries,buildFrame:sessionFrame,createMarketRhythm:sessionFeed}=require('../service/market_rhythm');
const calculateSeries=(s,b,n,d=[])=>sessionSeries(s,b,n,d,{marketSession:'regular'});
const buildFrame=(s,u,n,h={},o={})=>sessionFrame(s,u,n,h,{marketSession:'regular',...o});
const createMarketRhythm=o=>sessionFeed({marketSession:'regular',...o});
const {MarketRhythm,rhythmSortedFrame,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const {rankingRecord}=require('../service/research_journal');
const {candidateProtectionSnapshot}=require('../service/vwap_1m');
const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const OPEN=Date.parse('2026-11-18T14:30:00Z')/1000,AT=OPEN+1200;
const metadata={timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'regular'};
const version=require('../package.json').dependencies.pinets;
const candle=(time,close)=>({time,open:close-.02,high:close+.1,low:close-.1,close,volume:100});
function dataset(){
 let price=100;const bars=[];
 for(const start of [OPEN-86400,OPEN])for(let i=0;i<50;i++){
  price+=start===OPEN&&i>=25?-.4:.3;bars.push(candle(start+i*60,price));
 }
 return {symbol:'NASDAQ:AAA',metadata,bars};
}
const calculator=()=>createCalculator(getDefinition('st_consistency'),{version});
function sample(symbol='NASDAQ:AAA',count=12){
 const bars=Array.from({length:20},(_,i)=>candle(OPEN+i*60,100+i*.1));
 return {row:calculateSeries(symbol,bars,AT),output:{time:AT-60,ready:1,direction:Math.sign(count),signed_count:count,count:Math.abs(count),
  price:count>0?98:110,opening_start:OPEN,streak_start:AT-Math.abs(count)*60}};
}
function frame(){
 const a=sample('NASDAQ:AAA',3),b=sample('NASDAQ:BBB',-12);
 const early=(s,x)=>({time:AT-60,ready:1,day_open:100,opening_high:102,opening_low:98,width:4,position:x,range_position:x,
  direction:Math.sign(x),opening_start:OPEN,range_confirmed_at:OPEN+900,range_bars:15,midpoint:100});
 a.row.points.at(-1)[7]=108;b.row.points.at(-1)[7]=102;
 return buildFrame({A:a.row,B:b.row},[a.row.symbol,b.row.symbol],AT,{},
  {openingPositions:{[a.row.symbol]:early(a,4),[b.row.symbol]:early(b,1)},stConsistency:{[a.row.symbol]:a.output,[b.row.symbol]:b.output}});
}

test('ST observer uses 10,3 Pine direction, resets only its count daily and counts closed bars',async()=>{
 const data=dataset(),rows=await calculator()(data);
 let previous=0;let reversals=0;
 for(let i=50;i<rows.length;i++){
  const r=rows[i];assert.equal(r.ready,1);assert.equal(r.opening_start,OPEN);assert.equal(r.execution_direction,0);assert.equal(r.entry_signal,0);
  if(i===50||r.direction!==rows[i-1].direction){assert.equal(r.count,1);if(i>50)reversals++;}
  else assert.equal(r.count,previous+1);
  assert.equal(r.signed_count,r.direction*r.count);
  assert.equal(r.streak_start,r.time-(r.count-1)*60);previous=r.count;
  const old=candidateProtectionSnapshot(data.bars.slice(0,i+1),r.time+60,{marketSession:'regular'});
  assert.equal(r.direction,old.direction);assert.ok(Math.abs(r.price-old.price)<1e-7);
 }
 assert(reversals>0);assert.equal(rows[50].count,1);assert(rows[49].count>1);
});

test('ST observer realtime replacements never double-count and agree with batch confirmed output',async()=>{
 const data=dataset(),calculate=calculator(),session=await calculate.open({...data,bars:data.bars.slice(0,-1)});
 const tail=data.bars.at(-1);const once=await session.advance(data.bars,3);
 for(let n=0;n<4;n++){
  const revised={...tail,close:tail.close-.01*n,low:tail.low-.01*n};
  const output=await session.replaceLast(revised,3),batch=await calculate({...data,bars:[...data.bars.slice(0,-1),revised]},{tail:3});
  assert.deepEqual(output,batch);assert.equal(output.at(-2).signed_count,once.at(-2).signed_count);
 }
});

test('missing opening, a same-day gap and out-of-hours bars never create an authoritative count',async()=>{
 const d=dataset();
 for(const bars of [d.bars.filter(b=>b.time!==OPEN),d.bars.filter(b=>b.time!==OPEN+600)]){
  const last=(await calculator()({...d,bars})).at(-1);assert.equal(last.ready,0);assert.equal(last.signed_count,null);
 }
 const rows=await calculator()({...d,bars:[...d.bars,candle(OPEN+390*60,110)]});
 assert.equal(rows.at(-1).ready,0);assert.equal(rows.at(-1).signed_count,null);
});

test('signed count ranking rejects wrong-minute, wrong-day, malformed and incomplete facts',()=>{
 const s=sample(),facts=scoreStConsistency(s.row,s.output,AT);
 assert.equal(facts.st_count,12);assert.equal(facts.score,12);assert.equal(facts.source,'pinets:st_consistency');
 assert.equal(ST_SCORE_CONTRACT.multiplier,3);assert.equal(ST_SCORE_CONTRACT.atr_period,10);
 for(const change of [{time:AT},{ready:0},{count:2.5},{count:0},{signed_count:-12},{direction:0},
  {opening_start:OPEN-86400},{streak_start:OPEN-60},{price:NaN}])assert(!scoreStConsistency(s.row,{...s.output,...change},AT).ready);
 assert(!scoreStConsistency({...s.row,issue:'minute_gap'},s.output,AT).ready);
});

test('two independent sorts produce three full-pool views without altering the original position score',()=>{
 const f=frame(),st=f.sortings.st_consistency;
 assert.deepEqual(f.ranks.map(r=>r.symbol),['NASDAQ:AAA','NASDAQ:BBB']);
 assert.deepEqual(st.ranks.map(r=>r.symbol),['NASDAQ:BBB','NASDAQ:AAA']);
 assert.deepEqual(st.rankings.long.map(r=>r.symbol),['NASDAQ:AAA']);
 assert.deepEqual(st.rankings.short.map(r=>r.symbol),['NASDAQ:BBB']);
 assert.equal(st.ranks[0].st_count,-12);assert.equal(st.ranks[0].rank,1);
 const tied=rankingViews(['Z','A'].map(symbol=>({symbol,score:9,direction_sign:-1}))).mixed;
 assert.deepEqual(tied.map(r=>r.symbol),['A','Z']);
});

test('a late ST Pine result marks the batch pending then wakes the same minute without reusing yesterday',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'st-sort-feed-')),s=sample();
 try{
  const file=path.join(dir,'frame.json'),feed=createMarketRhythm({symbols:[s.row.symbol],cachePath:file});
  const bars=s.row.points.map(p=>({time:p[0],open:p[4],high:p[5],low:p[6],close:p[7],volume:100}));
  feed.observe(s.row.symbol,bars,AT);await feed.flush(AT+4);
  let f=JSON.parse(await fs.readFile(file));assert.equal(f.sortings.st_consistency.scoring.pending.length,1);
  feed.observeStConsistency(s.row.symbol,s.output,AT+5);await feed.flush(AT+9);
  f=JSON.parse(await fs.readFile(file));assert.equal(f.sortings.st_consistency.ranks[0].st_count,12);
  feed.reset(s.row.symbol);feed.observe(s.row.symbol,bars,AT+10);await feed.flush(AT+14);
  f=JSON.parse(await fs.readFile(file));assert.equal(f.sortings.st_consistency.ranks.length,0);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});

test('UI algorithm switches retain the snapshot ID, use only server ranks and replace TV seats explicitly',()=>{
 const f={...frame(),status:'ready',ranking_snapshot:{version:1,id:'both-sorts',as_of:AT,day:'2026-11-18'}};
 const st=rhythmSortedFrame(f,'st_consistency');assert.equal(st.ranking_snapshot.id,f.ranking_snapshot.id);
 assert.equal(st.ranks[0].symbol,'NASDAQ:BBB');
 const first=rhythmDisplaySlots(null,f,[],'mixed','position');
 const next=rhythmDisplaySlots(first,f,[],'mixed','st_consistency');assert.equal(next.order[0],'NASDAQ:BBB');assert.equal(next.candidateSnapshotId,'both-sorts');
 assert.equal(next.rankingSort,'st_consistency');
 const short=rhythmDisplaySlots(next,f,[],'short','st_consistency');assert.deepEqual(short.order,['NASDAQ:BBB']);
 const legacy={...f};delete legacy.sortings;assert.equal(rhythmSortedFrame(legacy,'st_consistency'),null);
 assert.deepEqual(rhythmDisplaySlots(first,legacy,[],'mixed','st_consistency'),first);
 assert.match(MarketRhythm.template,/aria-label="趋势排序算法"/);assert(!MarketRhythm.computed.sortOptions().some(o=>o.value==='st_consistency'));
});

test('one archive record retains six lists, ST-only candidate context and no incomplete ST batch',()=>{
 const f=frame();const rec=rankingRecord(f);assert.deepEqual(rec.sortings,f.sortings);
 assert.deepEqual(Object.keys(rec.context).sort(),['CAPITALCOM:NAS100','CAPITALCOM:SPX500','NASDAQ:AAA','NASDAQ:BBB']);
 const broken=structuredClone(f);broken.sortings.st_consistency.scoring.pending=[{symbol:'NASDAQ:BBB'}];
 assert.equal(rankingRecord(broken),null);
});

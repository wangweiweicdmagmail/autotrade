'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {rankingSession,rankingInput}=require('../service/ranking_session');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {createRankingObservers}=require('../service/ranking_observer');
const {calculateVwap1m}=require('../service/vwap_1m');
const {findMinuteGaps,createMinuteRepair}=require('../service/minute_repair');
const {EventEmitter,once}=require('node:events');
const at=text=>Date.parse(text)/1000;
const OPEN=at('2026-11-27T14:30:00Z'),CLOSE=at('2026-11-27T18:00:00Z');
const bar=(time,p=100)=>({time,open:p,high:p+.2,low:p-.2,close:p,volume:100});
const prefix=Array.from({length:100},(_,i)=>bar(OPEN-19800+i*60));
const rth=Array.from({length:210},(_,i)=>bar(OPEN+i*60,101+i*.01));
const post=Array.from({length:80},(_,i)=>bar(CLOSE+i*180,300+i));
const all=[...prefix,...rth,...post],now=all.at(-1).time+65;

test('ranking calendar recognizes early close, ordinary close, holiday and unknown reference years',()=>{
 assert.equal(rankingSession(CLOSE-60).regular,true);assert.equal(rankingSession(CLOSE).regular,false);
 const normal=at('2026-11-25T21:00:00Z');assert.equal(rankingSession(normal-60).regular,true);assert.equal(rankingSession(normal).regular,false);
 assert.equal(rankingSession(at('2026-11-26T16:00:00Z')).regular,false);
 assert.equal(rankingSession(at('2026-11-28T16:00:00Z')).regular,false);
 assert.equal(rankingSession(at('2029-01-02T16:00:00Z')).schedule_verified,false);
});
test('afterhours perception and observer input share the last cash close and preserve its warmup',()=>{
 const input=rankingInput(all,now);assert.equal(input.at(-1).time,CLOSE-60);assert.equal(input[0].time,prefix[0].time);
 const after=calculateSeries('NASDAQ:TEST',all,now),closed=calculateSeries('NASDAQ:TEST',input,now);
 assert.equal(after.issue,null);assert.equal(after.last_closed,CLOSE-60);assert.equal(after.points.length,210);
 assert.deepEqual(after.points,closed.points);assert.deepEqual(after.td,closed.td);
 // Realtime distribution continues consuming its own untouched extended bars.
 assert.equal(calculateVwap1m(all).time,post.at(-1).time);
});
test('forming candles cannot advance the closed observer and normal-session close is retained',()=>{
 const data=[...prefix,...rth];const time=rth.at(-1).time+5;
 assert.equal(rankingInput(data,time).at(-1).time,rth.at(-2).time);
 const normalOpen=at('2026-11-25T14:30:00Z'),normal=Array.from({length:400},(_,i)=>bar(normalOpen+i*60));
 assert.equal(rankingInput(normal,normalOpen+24000).at(-1).time,normalOpen+389*60);
});
test('real observer pool publishes the 12:59 confirmed row, not a 16:59 postmarket row',async()=>{
 const events=new EventEmitter(),outputs={},errors=[];
 const store=key=>(symbol,value)=>{outputs[key]=value;if(Object.keys(outputs).length===3)events.emit('ready');};
 const pool=createRankingObservers({clock:()=>now,rhythm:{observeOpeningPosition:store('position'),observeStConsistency:store('st'),observeDcBreakout:store('dc')},onError:(...a)=>errors.push(a)});
 try{
  const ready=once(events,'ready',{signal:AbortSignal.timeout(6000)});
  pool.observe('NASDAQ:TEST',all,{timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'extended',type:'stock'},now-1);
  await ready;assert.deepEqual(errors,[]);
  for(const value of Object.values(outputs)){assert.equal(value.time,CLOSE-60);assert.equal(value.ready,1);}
  assert.equal(outputs.st.opening_start,OPEN);assert.equal(outputs.dc.window_minutes,10);
  const series={'NASDAQ:TEST':calculateSeries('NASDAQ:TEST',all,now)};
  const f=buildFrame(series,['NASDAQ:TEST'],now,{}, {openingPositions:{'NASDAQ:TEST':outputs.position},stConsistency:{'NASDAQ:TEST':outputs.st},dcBreakout:{'NASDAQ:TEST':outputs.dc}});
  assert.equal(f.as_of,CLOSE);assert.equal(f.scoring.pending.length,0);
  assert.equal(f.sortings.st_consistency.scoring.pending.length,0);assert.equal(f.sortings.dc_breakout.scoring.pending.length,0);
 }finally{await pool.close();}
});
test('repair detects only cash-session gaps on an early-close day without retrying sparse afterhours',async()=>{
 const broken=all.filter(b=>b.time!==OPEN+120),infos={subsession_id:'extended',full_name:'NASDAQ:TEST',timezone:'America/New_York',minmov:1,pricescale:100};
 assert.deepEqual(findMinuteGaps(broken,CLOSE),[OPEN+120]);
 let requested;
 const repair=createMinuteRepair({clock:()=>now,graceSeconds:0,fetch:async(symbol,options)=>{requested=options;return {metadata:{session:'extended',resolved_symbol:symbol,timezone:infos.timezone,minmove:1,pricescale:100},bars:all};}});
 repair.observe('NASDAQ:TEST',broken,infos,'extended');await repair.pump();
 assert.equal(requested.to,CLOSE);assert.equal(requested.session,'extended');assert.deepEqual(repair.status().pending,[]);
});

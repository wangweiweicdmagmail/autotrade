'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {buildMinuteView,wallTime,fiveMinutes}=require('../service/minute_candles');
const {createDemandQuotes}=require('../service/demand_quotes');
const {executionView,createQuotePriceEvents}=require('../service/quote_execution');
const {createMinuteIndicators}=require('../service/minute_indicators');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const minute=(time,close=100)=>({time,open:100,high:Math.max(101,close),low:Math.min(99,close),close,volume:10});
const start=wallTime('2026-11-30',570);

test('one-minute inputs close causally; five-minute OHLCV never consumes a forming price',()=>{
 const rows=Array.from({length:6},(_,i)=>minute(start+i*60,100+i));
 const view=buildMinuteView(rows,start+300);
 assert.equal(view.minutes.length,5);assert.equal(view.closedFive.length,1);
 assert.deepEqual(view.five[0],{time:start,open:100,high:104,low:99,close:104,volume:50,source_minutes:5,source_end:start+300});
 assert.equal(buildMinuteView(rows,start+299).closedFive.length,0);
 const brokenForming=[...rows.slice(0,-1),{...rows.at(-1),close:NaN}];
 assert.deepEqual(buildMinuteView(brokenForming,start+300).minutes,view.minutes);
});
test('missing minutes remain missing, revisions replace their own time, and invalid OHLCV fails',()=>{
 const rows=[minute(start),minute(start+120),minute(start+300)];
 assert.equal(buildMinuteView(rows,start+360).minutes.length,3);
 assert.equal(buildMinuteView(rows,start+360).five[0].source_minutes,2);
 const revised=buildMinuteView([...rows,minute(start,105)],start+360);
 assert.equal(revised.minutes.length,3);assert.equal(revised.minutes[0].close,105);
 assert.throws(()=>buildMinuteView([{...minute(start),volume:-1}],start+60),/Invalid/);
});
test('yesterday is derived only from a complete regular session, excluding pre/post-market',()=>{
 const yesterday=Array.from({length:390},(_,i)=>minute(start+i*60,100+i/100));
 const today=wallTime('2026-12-01',570);
 const rows=[minute(start-60,900),...yesterday,minute(start+390*60,800),minute(today)];
 const view=buildMinuteView(rows,today+60);
 assert.equal(view.daily[0].high,103.89);assert.equal(view.daily[0].volume,3900);
 assert.equal(view.daily[0].coverage.complete,true);
 const missing=buildMinuteView(rows.filter(b=>b.time!==start+60),today+60);
 assert.equal(missing.daily.some(b=>b.time===start),false);
 assert.equal(missing.coverage.find(b=>b.time===start).complete,false);
});
test('early close and DST use calendar/session boundaries rather than a fixed 390-minute day',()=>{
 const opening=wallTime('2026-11-27',570);
 const rows=Array.from({length:210},(_,i)=>minute(opening+i*60));
 const view=buildMinuteView(rows,opening+210*60);
 assert.equal(view.daily[0].coverage.complete,true);
 assert.equal(view.daily[0].close_time,wallTime('2026-11-27',780));
 assert.equal(wallTime('2026-10-30',570),Date.parse('2026-10-30T13:30:00Z')/1000);
 assert.equal(wallTime('2026-11-02',570),Date.parse('2026-11-02T14:30:00Z')/1000);
});
test('default-session daily aggregation follows supplied provider anchors',()=>{
 const rows=[minute(start),minute(start+60),minute(start+120)];
 const view=buildMinuteView(rows,start+180,{session:'default',anchors:[{time:start},{time:start+120}]});
 assert.equal(view.daily[0].time,start);assert.equal(view.daily[0].volume,20);
 assert.equal(view.daily[0].coverage.complete,true);
});
function quoteFixture(){
 const events=[],markets=[];let sessionCount=0,now=start+10;
 class Quote{constructor(){sessionCount++;}delete(){this.deleted=true;}
  Market=class{constructor(symbol,session){this.symbol=symbol;this.session=session;markets.push(this);}
   onData(fn){this.data=fn;}onError(fn){this.error=fn;}close(){this.closed=true;}};}
 const quotes=createDemandQuotes({Session:{Quote}},{symbols:['NASDAQ:QQQ'],sessionFor:()=> 'extended',
  emit:e=>events.push(e),clock:()=>now});
 return{quotes,events,markets,setNow:t=>{now=t;},count:()=>sessionCount};
}
function sdkQuoteFixture(){
 const makeMarket=require('@mathieuc/tradingview/src/quote/market');
 const sessions=[],events=[],states=[],errors=[];
 class Quote{
  constructor(){
   this.id=sessions.length+1;this.commands=[];this.symbolListeners={};sessions.push(this);
   this.Market=makeMarket({sessionID:`test_${this.id}`,symbolListeners:this.symbolListeners,
    send:(type,args)=>this.commands.push({type,args})});
  }
  delete(){this.deleted=true;}
  packet(symbol,values,error=false){
   const key=`=${JSON.stringify({session:'extended',symbol})}`;
   this.symbolListeners[key]?.forEach(fn=>fn({type:'qsd',data:[`test_${this.id}`,
    {s:error?'error':'ok',v:values}]}));
  }
 }
 const quotes=createDemandQuotes({Session:{Quote}},{symbols:['NASDAQ:QQQ','NASDAQ:MSFT','NASDAQ:AAPL'],
  sessionFor:()=> 'extended',clock:()=>start+10,emit:e=>events.push(e),
  onState:(symbol,event,details)=>states.push({symbol,event,...details}),onError:(...args)=>errors.push(args)});
 return{quotes,sessions,events,states,errors};
}
test('real SDK reopens a retired quote without resetting a held symbol or inheriting its listener hole',()=>{
 const f=sdkQuoteFixture(),holding='NASDAQ:QQQ',card='NASDAQ:MSFT';
 f.quotes.request({symbol:holding,owner:'execution'});
 f.quotes.request({symbol:card,owner:'card'});
 assert.equal(f.sessions.length,1);
 f.sessions[0].packet(holding,{lp:100,lp_time:start+9});
 f.sessions[0].packet(card,{lp:478,lp_time:start+9});
 f.quotes.request({symbol:card,owner:'card',ttl:0});
 assert.equal(f.sessions[0].deleted,undefined);
 // The installed SDK retains this empty array after close(). Reusing this
 // session for MSFT would silently skip quote_add_symbols.
 const key=`=${JSON.stringify({session:'extended',symbol:card})}`;
 assert.equal(f.sessions[0].symbolListeners[key].length,1);
 assert.equal(0 in f.sessions[0].symbolListeners[key],false);
 for(let i=0;i<4;i++){
  f.quotes.request({symbol:card,owner:'card'});
  const session=f.sessions.at(-1);
  assert.notEqual(session,f.sessions[0]);
  assert.equal(session.commands.filter(c=>c.type==='quote_add_symbols').length,1);
  f.quotes.request({symbol:card,owner:'other-card'});
  assert.equal(f.quotes.status().session_count,2);
  session.packet(card,{lp:479+i,lp_time:start+10});
  assert.equal(f.events.at(-1).symbol,card);assert.equal(f.events.at(-1).price,479+i);
  f.quotes.request({symbol:card,owner:'card',ttl:0});
  assert.equal(session.deleted,undefined);
  f.quotes.request({symbol:card,owner:'other-card',ttl:0});
  assert.equal(session.deleted,true);assert.equal(f.quotes.status().session_count,1);
 }
 f.sessions[0].packet(holding,{lp:101,lp_time:start+10});
 assert.equal(f.events.at(-1).price,101);
 assert.equal(f.sessions[0].commands.some(c=>c.type==='quote_remove_symbols'&&c.args[1].includes(holding)),false);
 assert.equal(f.events.some(e=>e.type==='quote_reset'&&e.symbol===holding),false);
 assert.equal(f.states.filter(e=>e.symbol===card&&e.event==='first_data').length,5);
 f.quotes.close();assert.equal(f.quotes.status().session_count,0);
 assert.equal(f.sessions.every(s=>s.deleted),true);
});
test('real SDK quote errors retry in a usable session while unrelated symbols keep their streams',()=>{
 const f=sdkQuoteFixture();
 f.quotes.request({symbol:'NASDAQ:QQQ',owner:'holding'});
 f.quotes.request({symbol:'NASDAQ:MSFT',owner:'card'});
 f.sessions[0].packet('NASDAQ:MSFT',{},true);
 assert.equal(f.errors.length,1);assert.deepEqual(f.quotes.status().symbols,['NASDAQ:QQQ']);
 f.quotes.request({symbol:'NASDAQ:MSFT',owner:'card'});
 f.sessions[1].packet('NASDAQ:MSFT',{lp:478,lp_time:start+9});
 assert.equal(f.events.at(-1).price,478);
 f.quotes.request({symbol:'NASDAQ:AAPL',owner:'card2'});
 assert.equal(f.sessions.length,2); // A never-used symbol can still share a session.
 f.sessions[0].packet('NASDAQ:AAPL',{lp:250,lp_time:start+9});
 assert.equal(f.events.at(-1).symbol,'NASDAQ:AAPL');
 f.quotes.close();assert.equal(f.sessions.every(s=>s.deleted),true);
});
test('Quote is lazy, shared by owners, expires, and cannot subscribe an arbitrary symbol',()=>{
 const f=quoteFixture();assert.equal(f.count(),0);
 assert.equal(f.quotes.request({symbol:'UNKNOWN',owner:'card'}),false);
 f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card',ttl:10});
 f.quotes.request({symbol:'NASDAQ:QQQ',owner:'holding',ttl:30});
 assert.equal(f.markets.length,1);assert.equal(f.count(),1);
 f.setNow(start+21);f.quotes.sweep();assert.equal(f.quotes.status().count,1);
 f.setNow(start+41);f.quotes.sweep();assert.equal(f.quotes.status().count,0);
 assert.equal(f.markets[0].closed,true);assert.equal(f.events.at(-1).type,'quote_reset');
});
test('bid-only patches never renew a stale trade; extended and delayed prices are explicit',()=>{
 const f=quoteFixture();f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card'});
 f.markets[0].data({lp:100,lp_time:start+9,bid:99,ask:101});
 assert.equal(f.events.at(-1).price_time,start+9);
 f.setNow(start+30);f.markets[0].data({lp:100,lp_time:start+9,bid:100,ask:101});
 assert.equal(f.events.at(-1).price,null);
 assert.equal(f.events.at(-1).last_price,100);
 assert.equal(f.events.at(-1).last_price_time,start+9);
 assert.equal(f.events.at(-1).bid_observed_at,start+30);
 f.markets[0].data({rtc:101,rtc_time:start+29,lp:100,lp_time:start+9});
 assert.equal(f.events.at(-1).price_field,'rtc');
 assert.equal(f.events.at(-1).last_price,101);
 f.markets[0].data({lp:102,lp_time:start+30,update_mode:'delayed_streaming_900'});
 assert.equal(f.events.at(-1).price,null);
 assert.equal(f.events.at(-1).last_price,102);
});
test('a clearing RTC or old regular close cannot replace a newer trade, even after its executable age expires',()=>{
 const f=quoteFixture();f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card'});
 f.markets[0].data({rtc:110,rtc_time:start+9,lp:99,lp_time:start-86400,bid:109,ask:111});
 f.setNow(start+11);
 f.markets[0].data({rtc:null,rtc_time:null,lp:99,lp_time:start-86400,bid:109.5,ask:111});
 assert.equal(f.events.at(-1).price,110);assert.equal(f.events.at(-1).last_price,110);
 assert.equal(f.events.at(-1).price_time,start+9);
 f.setNow(start+30);
 f.markets[0].data({lp:99,lp_time:start-86400,bid:109.6,ask:111});
 assert.equal(f.events.at(-1).price,null);assert.equal(f.events.at(-1).last_price,110);
 assert.equal(f.events.at(-1).last_price_time,start+9);
 f.markets[0].data({rtc:108,rtc_time:start+8,lp:99,lp_time:start-86400,bid:109.7,ask:111});
 assert.equal(f.events.at(-1).last_price,110);
 f.setNow(start+31);f.markets[0].data({lp:113,lp_time:start+31,rtc:108,rtc_time:start+8});
 assert.equal(f.events.at(-1).price,113);assert.equal(f.events.at(-1).price_field,'lp');
 f.setNow(start+32);f.markets[0].data({lp:113,lp_time:start+31,rtc:114,rtc_time:start+31});
 assert.equal(f.events.at(-1).last_price,114); // Same-second, newly updated field.
});

test('a new quote lease can show the latest known trade without resetting its timestamp to the old close or new receipt',()=>{
 const f=quoteFixture();f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card'});
 f.markets[0].data({rtc:110,rtc_time:start+9});
 f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card',ttl:0});
 f.setNow(start+30);f.quotes.request({symbol:'NASDAQ:QQQ',owner:'card'});
 f.markets[1].data({lp:99,lp_time:start-86400,bid:109,ask:111});
 assert.equal(f.events.at(-1).last_price,110);assert.equal(f.events.at(-1).last_price_time,start+9);
 assert.equal(f.events.at(-1).price,null);
});

test('Quote touch consumes Pine plans without mutating indicator inputs; stops use the model distance',()=>{
 const plan={time:start,indicator_basis_time:start,entry_price:102,long_stop:98,short_stop:106,
  quote_touch_price:100,quote_long_ready:1,quote_short_ready:1,long_direction:1,short_direction:-1,direction:1};
 const row={bar:minute(start),bar_c:minute(start-300),e9pb:plan};
 const original=JSON.stringify(row);
 const q={price:99.9,price_time:start+10,observed_at:start+10.1};
 const result=executionView(row,q,{price:101,price_time:start+9});
 assert.equal(result.e9pb.long_signal,1);assert.equal(result.e9pb.entry_price,99.9);
 assert.ok(Math.abs(result.e9pb.long_stop-95.9)<1e-8);
 assert.equal(JSON.stringify(row),original);
 assert.equal(executionView(row,q,null).e9pb.long_signal,0);
 const future={...row,e9pb:{...plan,indicator_known_at:start+60}};
 assert.equal(executionView(future,q,{price:101,price_time:start+9}).e9pb.long_signal,0);
 assert.equal(executionView(row,{...q,price:101},{price:99,price_time:start+9}).e9pb.short_signal,1);
});
test('Quote event counters are independent by model; no old wick or historical pulse is replayed',()=>{
 const events=[],stream=createQuotePriceEvents(e=>events.push(e));
 const row={bar:minute(start),e9pb:{time:start,indicator_basis_time:start,quote_touch_price:100,
  quote_long_ready:1,quote_short_ready:0,direction:1,entry_price:100,long_stop:98,short_stop:102}};
 stream.observe('NASDAQ:QQQ',row,{price:101,price_time:start+1,observed_at:start+1},null,{});
 stream.observe('NASDAQ:QQQ',row,{price:99,price_time:start+2,observed_at:start+2},{price:101,price_time:start+1},{});
 const prices=events.filter(e=>e.type==='pine_price_event');
 assert.deepEqual(prices.map(e=>e.sequence),[1,2]);assert.equal(prices[1].output.long_signal,1);
 assert.equal(prices[0].initial,true);
});
test('closed last bar is published as the latest confirmation without an extra-minute lag',async()=>{
 const rows=Array.from({length:30},(_,i)=>minute(start+i*60,100+i*.01));
 let done;
 const finished=new Promise(resolve=>{done=resolve;});
 const adapter=createMinuteIndicators({intervalSeconds:60,minBars:10,workers:1,indicatorKeys:['vwap_pullback'],
  onResult:done,onError:(_symbol,_key,error)=>done({error})});
 try{
  adapter.observe('NASDAQ:QQQ',[...rows].reverse(),{timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'extended'},
    {bar:rows.at(-1),bar_c:rows.at(-2)});
  const result=await finished;assert.equal(result.error,undefined);
  const view=adapter.snapshot('NASDAQ:QQQ',{bar:minute(start+1800),bar_c:rows.at(-1),
    calculation_bar:rows.at(-1),confirmed_through:start+1800});
  assert.equal(view.outputs.vwap_pullback[1].time,rows.at(-1).time);
  assert.equal(view.outputs.vwap_pullback[0].time,start+1800);
  assert.equal(view.outputs.vwap_pullback[0].entry_signal,0);
  assert.equal(view.outputs.vwap_pullback[0].indicator_basis_time,rows.at(-1).time);
 }finally{await adapter.close();}
});

test('opening-range Pine remains available when yesterday is incomplete, without inventing a daily bar',async()=>{
 const rows=Array.from({length:20},(_,i)=>minute(start+i*300));
 const calculate=createCalculator(getDefinition('attack'),{version:require('../package-lock.json').packages['node_modules/pinets'].version,
   inputs:{useDailyRange:false,showLargeRange:false,showSmallRange:false,showOpening3Range:false}});
 const result=await calculate({symbol:'NASDAQ:QQQ',bars:rows,daily:[],
  metadata:{timezone:'America/New_York',minmove:1,pricescale:100,session:'extended'}});
 assert.equal(result.at(-1).K,101);assert.equal(result.at(-1).K_2,99);
});

test('a just-closed golden candle publishes its next-window plan before another minute closes',async()=>{
 const rows=Array.from({length:25},(_,i)=>({...minute(start+i*300),high:100.1,low:99.9}));
 rows[24]={...rows[24],open:100,close:101,high:101.05,low:99.95};
 let finish;const done=new Promise(resolve=>{finish=resolve;});
 const adapter=createMinuteIndicators({minBars:10,workers:1,indicatorKeys:['golden'],
  onResult:finish,onError:(_s,_k,error)=>finish({error})});
 try{
  adapter.observe('NASDAQ:QQQ',[...rows].reverse(),{timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'extended'},
   {bar:rows.at(-1),bar_c:rows.at(-2)});
  const result=await done;assert.equal(result.error,undefined);
  const view=adapter.snapshot('NASDAQ:QQQ',{bar:minute(rows.at(-1).time+300),bar_c:rows.at(-1),
   calculation_bar:rows.at(-1),confirmed_through:rows.at(-1).time+300});
  assert.equal(view.outputs.golden[0].direction,1);
  assert.equal(view.outputs.golden[0].long_stop,99.95);
  assert.equal(view.outputs.golden[0].entry_price,100.65);
  assert.equal(view.outputs.golden[1].direction,0);
 }finally{await adapter.close();}
});

test('a wholly missing previous trading day cannot silently fall back to an older high/low',()=>{
 const old=Array.from({length:390},(_,i)=>minute(wallTime('2026-11-25',570)+i*60));
 const current=minute(wallTime('2026-11-30',570));
 const view=buildMinuteView([...old,current],current.time+60);
 assert.equal(view.daily.some(b=>b.time===old[0].time),false);
 assert.equal(view.coverage.find(b=>b.reason==='missing_previous_session').time,wallTime('2026-11-27',570));
});

test('daemon keeps one minute subscription and does not recalculate on forming-bar quote bursts',async()=>{
 const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
 const charts=[],calls=[],errors=[],pending=[];let now=(start+600)*1000;
 class Clock extends Date{static now(){return now;}}
 class Chart{
  constructor(){charts.push(this);this.infos={full_name:'NASDAQ:QQQ',subsession_id:'extended',
   timezone:'America/New_York',minmov:1,pricescale:100,type:'fund'};}
  onUpdate(fn){this.update=fn;}onError(){}setMarket(_symbol,options){this.options=options;}
 }
 const client={Session:{Chart},onConnected(){},onDisconnected(){},onError(){}};
 const filename=require.resolve('../service/tv_cloud_daemon');
 const original=require('node:module').createRequire(filename);
 const process={argv:['node','daemon','--symbols','NASDAQ:QQQ'],env:{},stdout:{write(){}},exit(){throw Error('daemon failed');}};
 const context=vm.createContext({process,__dirname:path.dirname(filename),Date:Clock,
  console:{error:(...a)=>errors.push(a.join(' '))},setTimeout:()=>({unref(){}}),clearTimeout(){},setInterval:()=>({unref(){}}),
  require:name=>name==='fs'?{readFileSync:()=>JSON.stringify({sessionid:'test',sessionid_sign:'test'})}:
   name==='@mathieuc/tradingview'?{}:name==='./tv_market_proxy'?{createMarketClient:async()=>client}:
   name==='./minute_indicators'?{createMinuteIndicators:options=>({reset(){},observe(...args){calls.push({seconds:options.intervalSeconds??300,args});}})}:
   (name==='./chart_snapshot'||name==='./chart_snapshot.js')?{...original(name),createCoalescedUpdater:(run,{onError})=>({notify(earliest=0){
     const execute=()=>{try{run();}catch(e){onError(e);}};
     if(earliest>now)pending.push(execute);else execute();},cancel(){}})}:
   name==='./minute_repair'?{createMinuteRepair:()=>({reset(){},observe:(_s,rows)=>rows,pump:async()=>{}})}:original(name)});
 vm.runInContext(fs.readFileSync(filename,'utf8').replace('main().catch','globalThis.done=main().catch'),context);
 await context.done;assert.equal(charts.length,1);assert.equal(charts[0].options.timeframe,'1');
 const chart=charts[0];chart.periods=Array.from({length:11},(_,i)=>minute(start+(10-i)*60));
 chart.update(['$prices']);assert.equal(calls.length,2,errors.join('\n'));
 for(let i=0;i<20;i++){chart.periods[0]={...chart.periods[0],close:100+i,high:101+i};chart.update(['$prices']);}
 assert.equal(calls.length,2);
 now+=60000;chart.periods.unshift(minute(start+660));chart.update(['$prices']);
 assert.equal(calls.length,4);
 const lastMinute=calls.filter(c=>c.seconds===60).at(-1).args[1][0];
 assert.equal(lastMinute.time,start+600);assert.equal(lastMinute.close,119);
 // TV can roll its series forward just before the local wall-clock boundary.
 now=(start+720)*1000-100;chart.periods.unshift(minute(start+720));chart.update(['$prices']);
 assert.equal(calls.length,4);assert.equal(pending.length,1);
 now+=100;pending.pop()();assert.equal(calls.length,6);
 assert.equal(calls.filter(c=>c.seconds===60).at(-1).args[1][0].time,start+660);
 assert.equal(errors.some(e=>e.includes('calculation_error')),false);
});

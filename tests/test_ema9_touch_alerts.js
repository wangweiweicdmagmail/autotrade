'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {touchDataset,createEma9TouchAlerts}=require('../service/ema9_touch_alerts');
const {MarketRhythm}=require('../console/static/market-rhythm');
const T=Date.parse('2026-12-03T15:00:00Z')/1000,S='NASDAQ:AAA';
const bar=(time,price=100)=>({time,open:price,high:price+.2,low:price-.2,close:price,volume:10});
function context(now=T+150){return {sourceMinute:T+120,receivedAt:now,
 infos:{timezone:'America/New_York',minmov:1,pricescale:100,type:'stock',subsession_id:'extended'},
 five:Array.from({length:30},(_,i)=>bar(T-(30-i)*300)),minutes:[bar(T,101),bar(T+60,101)],
 current:{...bar(T+120,100.2),open:101,high:101.5,low:99.5}};}
test('forming minute contributes to the current five-minute candle without inventing closed bars',()=>{
 const c=context(),d=touchDataset(c,T+150);
 assert.equal(d.forming.time,T);assert.equal(d.forming.open,101);assert.equal(d.forming.low,99.5);
 assert.equal(d.forming.close,100.2);assert.equal(d.bars.at(-2).time,T-300);
 assert.equal(touchDataset({...c,sourceMinute:T+60},T+150),null);
 assert.equal(touchDataset(c,T+181),null);assert.equal(touchDataset({...c,receivedAt:T+170},T+150),null);
});
test('actual Pine emits touch on an unclosed five-minute candle, with no executable order signal',async()=>{
 const d=touchDataset(context(),T+150),calc=createCalculator(getDefinition('ema9_touch'),{version:require('../package.json').dependencies.pinets});
 const rows=await calc({symbol:S,metadata:{timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'},bars:d.bars,daily:[]},{tail:2});
 assert.equal(rows.at(-1).time,T);assert.equal(rows.at(-1).touch,1);
 assert(Math.abs(rows.at(-1).ema9-100.04)<1e-10);
 const untouched=d.bars.map(b=>({...b}));untouched.at(-1).low=101;untouched.at(-1).close=101.2;
 const no=await calc({symbol:S,metadata:{timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'},bars:untouched,daily:[]},{tail:1});
 assert.equal(no.at(-1).touch,0);
 assert.match(getDefinition('ema9_touch').source,/plot\(0, "Entry_Signal"/);
});
test('ordered real updates preserve the first transient touch, de-duplicate per bar and isolate watch audiences',()=>{
 let now=T+150,c=context(now),options;const jobs=[],messages=[],errors=[];
 const feed=createEma9TouchAlerts({symbols:[S],read:()=>c,clock:()=>now,emit:m=>messages.push(m),onError:(...a)=>errors.push(a),
  makeLocal:o=>(options=o,{observe:(...a)=>jobs.push(a),reset(){},close(){}})});
 const request=owner=>feed.request({owner,symbols:[S],expires_at:now+30});
 assert(request('alice'));assert.equal(jobs.length,1);assert.equal(options.refreshMs,0);
 c={...c,current:{...c.current,close:101.4},receivedAt:now+.1};now+=.1;feed.observe(S);
 c={...c,current:{...c.current,close:101.3},receivedAt:now+.1};now+=.1;feed.observe(S);
 assert.equal(jobs.length,1);
 function complete(index,touch){const [symbol,periods,infos,raw,,receivedAt]=jobs[index];
  options.onResult(symbol,{outputs:{ema9_touch:[{time:T,ema9:100.04,price:raw.bar.close,touch,reference_direction:1}]},
   dataset:{bars:[...periods].reverse(),metadata:{session:infos.subsession_id}},receivedAt,completedAt:now*1000});}
 complete(0,1);assert.equal(jobs.length,2);complete(1,0);assert.equal(jobs.length,3);complete(2,0);
 assert.equal(messages.length,1);assert.deepEqual(messages[0].audiences,['alice']);assert.equal(messages[0].event.price,100.2);
 request('alice');assert.equal(messages.length,1);
 request('bob');assert.equal(messages.length,2);assert.deepEqual(messages[1].audiences,['bob']);
 assert.equal(messages[0].event.id,messages[1].event.id);assert.deepEqual(errors,[]);
 assert.equal(feed.request({owner:'outsider',symbols:['NASDAQ:NOPE'],expires_at:now+30}),false);
 feed.close();
});
test('real worker can notify before five-minute close using the same forming-minute input',async t=>{
 const now=Date.now()/1000,stamp=Math.floor(now/60)*60,start=Math.floor(stamp/300)*300;
 const c={...context(now),sourceMinute:stamp,receivedAt:now,current:{...bar(stamp,100),high:101,low:99},
  minutes:[],five:Array.from({length:30},(_,i)=>bar(start-(30-i)*300))};
 let resolve;const ready=new Promise(r=>resolve=r),errors=[];
 const observer=createEma9TouchAlerts({symbols:[S],read:()=>c,emit:resolve,onError:(...a)=>errors.push(a)});
 t.after(()=>observer.close());
 const timer=setTimeout(()=>resolve(null),10000);t.after(()=>clearTimeout(timer));
 observer.request({owner:'test',symbols:[S],expires_at:now+30});
 const message=await ready;assert(message,JSON.stringify(errors));assert.equal(message.event.bar_time,start);
 assert.equal(message.event.ema9,100);assert.equal(message.event.source,'pinets:ema9_touch');
});
test('switching ranking or direction publishes precisely the visible stocks, and empty rows release the watch',()=>{
 const events=[],panel={frame:{},positionsReady:true,displayState:{candidateSnapshotId:'one',candidateAsOf:T},
  rankingSort:'ema_vwap',rankingView:'long',visibleRankingRows:[{symbol:S},{symbol:'NASDAQ:BBB'},{symbol:S}],
  $emit:(name,scope)=>events.push({name,scope})};
 MarketRhythm.methods.publishTouchWatch.call(panel);
 assert.deepEqual(events[0].scope.symbols,[S,'NASDAQ:BBB']);assert.equal(events[0].scope.sort,'ema_vwap');
 panel.rankingView='short';panel.visibleRankingRows=[{symbol:'NASDAQ:CCC'}];
 MarketRhythm.methods.publishTouchWatch.call(panel);
 assert.deepEqual(events[1].scope.symbols,['NASDAQ:CCC']);
 panel.positionsReady=false;MarketRhythm.methods.publishTouchWatch.call(panel);
 assert.deepEqual(events[2].scope.symbols,[]);
});
test('expired leases do not compute or deliver and the next five-minute candle may produce a new signal',()=>{
 let now=T+150,c=context(now),options;const jobs=[],messages=[];
 const feed=createEma9TouchAlerts({symbols:[S],read:()=>c,clock:()=>now,emit:m=>messages.push(m),
  makeLocal:o=>(options=o,{observe:(...a)=>jobs.push(a),reset(){},close(){}})});
 feed.observe(S);assert.equal(jobs.length,0);
 feed.request({owner:'alice',symbols:[S],expires_at:now+5});
 now+=6;
 const done=index=>{const [symbol,periods,,raw,,receivedAt]=jobs[index];
  options.onResult(symbol,{outputs:{ema9_touch:[{time:raw.bar.time,ema9:100,price:100,touch:1,reference_direction:-1}]},
   dataset:{bars:[...periods].reverse(),metadata:{session:'extended'}},receivedAt,completedAt:now*1000});};
 done(0);assert.equal(messages.length,0);feed.observe(S);assert.equal(jobs.length,1);
 now=T+310;c={...context(now),sourceMinute:T+300,current:{...bar(T+300),high:101,low:99},minutes:[]};
 feed.request({owner:'alice',symbols:[S],expires_at:now+30});done(1);
 assert.equal(messages.length,1);assert.equal(messages[0].event.bar_time,T+300);
 feed.close();
});
function ui(globals={}){let options;
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app'),'utf8'),{Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},document:{visibilityState:'hidden'},localStorage:{getItem(){return null;},setItem(){}},...globals});
 const spoken=[],toasts=[],opened=[];
 const ctx={...options.data(),...options.methods,now:T+150,identity:'ok',demoMode:false,
  ema9WatchOwner:'alice',ema9WatchSymbols:[S],$message:{info:s=>toasts.push(s)},speak:s=>spoken.push(s),
  tickerOf:s=>s.split(':').pop(),$nextTick(){},openRhythmTrade:o=>opened.push(o)};
 return {options,ctx,spoken,toasts,opened};
}
test('UI shows and speaks each watched touch once, filters signal kinds, and only opens the existing manual card',()=>{
 const {ctx,options,spoken,toasts,opened}=ui();
 ctx.manualEntryPaused=false; // Retained card contract; the paused production UI is tested separately.
 const row={id:'ema9:'+S+':'+T,symbol:S,bar_time:T,observed_at:T+149,delivered_at:T+150,ema9:100,price:100.1,direction:1,audiences:['alice']};
 ctx.acceptEma9Touches({version:1,events:[row]},T+150);ctx.acceptEma9Touches({version:1,events:[row]},T+150);
 assert.equal(spoken.length,1);assert.equal(toasts.length,1);
 ctx.acceptEma9Touches({version:1,events:[{...row,id:'other',audiences:['bob']}]},T+150);
 assert.equal(Object.keys(ctx.ema9TouchHistory).length,1);
 const rows=options.computed.ema9TouchRows.call(ctx);assert.equal(rows[0].time,T);
 ctx.openEma9TouchEntry(rows[0]);assert.equal(opened.length,1);assert.equal(opened[0].symbol,S);
 assert.equal(opened[0].orderType,'EMA9_LMT');
 ctx.now=T+300;ctx.openEma9TouchEntry(rows[0]);assert.equal(opened.length,1);
 const groups=filter=>options.computed.entrySignalGroups.call({entrySignalFilter:filter,ema9TouchRows:rows,goldenFeedRows:[{time:T,id:'gold'}],openingBreakoutGroups:[]});
 assert.deepEqual(Array.from(groups('ema9')[0].rows,r=>r.kind),['ema9']);
 assert.deepEqual(Array.from(groups('golden')[0].rows,r=>r.kind),['golden']);assert.equal(groups('all')[0].rows.length,2);
});
test('view filtering changes only the signal list, with no route that automatically submits an EMA9 alert',()=>{
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/@ema9-watch="setEma9TouchWatch"/);
 assert.match(html,/@click="openEma9TouchEntry\(row\)"/);
 const {ctx}=ui();
 assert.doesNotMatch(ctx.openEma9TouchEntry.toString(),/fetch|place_limit_stop|placeGoldenEntry|placeOpeningBreakout/);
 assert.equal(ctx.entrySignalFilter,'all');
});
test('switching a watch while its API request is in flight immediately sends the latest selection after it settles',async()=>{
 const calls=[],release=[];
 const {ctx}=ui({fetch:(_,options)=>{calls.push(JSON.parse(options.body));return new Promise(r=>release.push(r));}});
 ctx.tradeHeaders=()=>({});
 const first=ctx.renewEma9TouchWatch(true);
 ctx.setEma9TouchWatch({symbols:['NASDAQ:BBB'],sort:'ema_vwap',view:'long'});
 assert.equal(calls.length,1);
 release[0]({ok:true,json:async()=>({enabled:true,owner:'alice',symbols:[S]})});await first;
 assert.equal(calls.length,2);assert.deepEqual(calls[1].symbols,['NASDAQ:BBB']);
 release[1]({ok:true,json:async()=>({enabled:true,owner:'alice',symbols:['NASDAQ:BBB']})});
 await new Promise(resolve=>setImmediate(resolve));assert.equal(ctx.ema9WatchPending,false);
});

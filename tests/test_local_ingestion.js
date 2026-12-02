'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createLocalIndicators}=require('../service/pinets_live');
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {fetchChart}=require('../service/history_bars');
const version=require('../package-lock.json').packages['node_modules/pinets'].version;

test('production daemon never accesses indicator registration, including obsolete environment settings',async()=>{
 const charts=[],factories=[],output=[],errors=[];
 class Chart{constructor(){charts.push(this);}onUpdate(fn){this.update=fn;}onError(){}setMarket(symbol,options){this.symbol=symbol;this.options=options;}get Study(){throw Error('cloud Study forbidden');}}
 const client={Session:{Chart},onConnected(){},onDisconnected(){},onError(){}};
 const fakeProcess={argv:['node','daemon','--symbols','NASDAQ:QQQ'],env:{AUTOTRADE_EMA7_SHADOW_LOG:'/ignored'},stdout:{write:s=>output.push(JSON.parse(s))},exit:c=>{fakeProcess.code=c;}};
 const source=fs.readFileSync(path.join(__dirname,'../service/tv_cloud_daemon.js'),'utf8');
 const originalRequire=require('node:module').createRequire(path.join(__dirname,'../service/tv_cloud_daemon.js'));
 const context=vm.createContext({process:fakeProcess,__dirname:path.join(__dirname,'../service'),console:{error:s=>errors.push(s)},
  setTimeout:()=>({unref(){}}),setInterval:()=>({unref(){}}),clearTimeout(){},Date,
  require:name=>name==='fs'?{readFileSync:()=>JSON.stringify({sessionid:'test',sessionid_sign:'test'})}:
   name==='@mathieuc/tradingview'?{get getIndicator(){throw Error('indicator metadata forbidden');}}:
   name==='./tv_market_proxy'?{createMarketClient:async()=>client}:
   name==='./pinets_live'?{BAR_LIMIT:601,candle:x=>x,createLocalIndicators:options=>{factories.push(options);return {reset(){}};}}:
   name==='./minute_indicators'?{createMinuteIndicators:options=>{factories.push(options);return {reset(){}};}}:originalRequire(name)});
 vm.runInContext(source.replace('main().catch','globalThis.done=main().catch'),context);
 await context.done;
 assert.equal(fakeProcess.code,undefined);
 assert.equal(charts.length,1);
 assert.equal(charts[0].options.range,4000);
 assert.equal(charts[0].options.timeframe,'1');
 assert.equal(factories.length,2);
 assert.match(errors.at(-1),/0 个 TV 指标订阅.*PineTS/);
 // Real, changed forming-minute packets travel separately from closed inputs.
 const chart=charts[0],barTime=Math.floor(Date.now()/60000)*60;
 chart.infos={subsession_id:'extended',timezone:'America/New_York'};
 chart.periods=[{time:barTime,open:100,high:101,low:99,close:100,volume:1}];
 chart.update(['$prices']);
 const prices=()=>output.filter(r=>r.type==='minute_price');
 assert.equal(prices().length,1);assert.equal(prices()[0].source,'tv_1m_update');
 assert.equal(prices()[0].symbol,'NASDAQ:QQQ');
 chart.update(['$prices']);assert.equal(prices().length,1); // No timer/identical-packet renewal.
 chart.periods[0]={...chart.periods[0],close:100.5};chart.update(['$prices']);
 assert.equal(prices().length,2);assert.equal(prices().at(-1).close,100.5);
 chart.periods[0]={...chart.periods[0],time:barTime-60};chart.update(['$prices']);
 assert.equal(prices().length,2); // Historical refresh cannot become a fresh price.
 fakeProcess.argv.push('--benchmark-study','USER;retired');
 const retired=vm.createContext({...context});
 vm.runInContext(source.replace('main().catch','globalThis.done=main().catch'),retired);
 await retired.done;
 assert.equal(fakeProcess.code,1);assert.equal(charts.length,1);
});

test('historical export uses local calculations and preserves per-bar strategy timestamps',async()=>{
 const {computeHistory}=require('../service/local_history');
 const symbol='NASDAQ:MSFT',last=Date.parse('2026-11-20T20:55:00Z')/1000;
 const bars=Array.from({length:420},(_,i)=>({time:last-(419-i)*300,open:100+i*.01,high:101+i*.01,low:99+i*.01,close:100.3+i*.01,volume:1000+i}));
 const daily=Array.from({length:25},(_,i)=>({time:last-(25-i)*86400,open:100,high:110,low:90,close:101,volume:10000}));
 const dataset={symbol,bars,daily,metadata:{timezone:'America/New_York',minmove:1,pricescale:100,session:'extended'}};
 const rows=await computeHistory(dataset);
 const expected=await createCalculator(getDefinition('e7v2'),{version})(dataset);
 assert.equal(rows.length,bars.length);
 assert.deepEqual(rows.at(-1).e7v2,expected.at(-1));
 for(const row of rows){assert.equal(row.ts.time,row.time);assert.equal(row.fvg.time,row.time);assert.equal(row.e9.time,row.time);}
});

test('bars-only history fetch waits for complete price data and always cleans up the chart',async()=>{
 let chart;
 class Chart{constructor(){chart=this;this.infos={subsession_id:'24h',timezone:'America/New_York',minmov:1,pricescale:100};}
  onUpdate(fn){this.update=fn;}onError(fn){this.error=fn;}setMarket(symbol,options){this.options=options;}
  delete(){this.deleted=true;}get Study(){throw Error('Study forbidden');}}
 const promise=fetchChart({Session:{Chart}},'NASDAQ:QQQ',{range:2,session:'24h'});
 chart.periods=[{time:300,open:1,max:2,min:1,close:2,volume:1}];chart.update(['$prices']);
 chart.periods.unshift({time:600,open:2,max:3,min:2,close:3,volume:2});chart.update(['$prices']);
 const data=await promise;
 assert.deepEqual(data.bars.map(x=>x.time),[300,600]);assert.equal(chart.deleted,true);
 const wrong=fetchChart({Session:{Chart}},'NASDAQ:QQQ',{range:1,session:'24h'});
 chart.infos.subsession_id='extended';chart.periods=[{time:300}];chart.update(['$prices']);
 await assert.rejects(wrong,/未确认/);assert.equal(chart.deleted,true);
});

test('paper worker computes only its selected model and matches shared PineTS realtime and confirmed values',async()=>{
 const symbol='NASDAQ:QQQ',last=Math.floor(Date.now()/300000)*300;
 const bars=Array.from({length:420},(_,i)=>({time:last-(419-i)*300,open:100+i*.02,high:101+i*.02,low:99+i*.02,close:100.5+i*.02,volume:100+i}));
 const metadata={timezone:'America/New_York',minmove:1,pricescale:100,session:'24h'};
 let finish;
 const done=new Promise(resolve=>{finish=resolve;});
 const errors=[];
 const pool=createLocalIndicators({workers:1,indicatorKeys:['e7v2'],historyTail:200,onResult:finish,onError:(...args)=>errors.push(args)});
 const raw={bar:bars.at(-1),bar_c:bars.at(-2)};
 const timer=setTimeout(()=>finish('timeout'),10000);
 try{
  pool.observe(symbol,[...bars].reverse(),{...metadata,minmov:1,subsession_id:'24h'},raw);
  assert.notEqual(await done,'timeout');
  const view=pool.snapshot(symbol,raw);
  const expected=(await createCalculator(getDefinition('e7v2'),{version})({symbol,bars,daily:[],metadata},{tail:200})).reverse();
  assert.deepEqual(Object.keys(view.outputs),['e7v2']);assert.deepEqual(errors,[]);
  assert.deepEqual(view.outputs.e7v2[0],expected[0]);assert.deepEqual(view.outputs.e7v2[1],expected[1]);
  assert.equal(view.outputs.e7v2.length,200);
 }finally{clearTimeout(timer);await pool.close();}
});

test('historical five-minute data pages only real minute inputs and derives daily references',async()=>{
 const requests=[];
 class Chart{
  constructor(){this.infos={subsession_id:'extended',timezone:'America/New_York',minmov:1,pricescale:100};}
  onUpdate(fn){this.update=fn;}onError(){}delete(){}
  setMarket(symbol,options){requests.push(options);const last=Math.floor((options.to||1796072400)/60)*60;
   this.periods=Array.from({length:options.range},(_,i)=>({time:last-i*60,open:100,max:101,min:99,close:100,volume:1}));
   this.update(['$prices']);}
 }
 const data=await require('../service/history_bars').fetchDataset({Session:{Chart}},'NASDAQ:QQQ',{range:2000,session:'extended',to:1796072400});
 assert.ok(requests.length>=2);assert.ok(requests.every(r=>r.timeframe==='1'));
 assert.equal(data.bars.length,2000);assert.equal(data.metadata.source_timeframe,'1');
 assert.ok(data.daily.some(d=>d.coverage.complete));
});

test('default-session indices keep their session and instrument type in historical exports',async()=>{
 const requests=[];
 class Chart{
  constructor(){this.infos={full_name:'CAPITALCOM:NAS100',type:'cfd',timezone:'America/New_York',minmov:1,pricescale:100};}
  onUpdate(fn){this.update=fn;}onError(){}delete(){}
  setMarket(symbol,options){requests.push(options);this.periods=Array.from({length:options.range},(_,i)=>({time:Math.floor(1700000000/60)*60-i*(options.timeframe==='D'?86400:60),open:100,max:101,min:99,close:100,volume:1}));this.update(['$prices']);}
 }
 const data=await require('../service/history_bars').fetchDataset({Session:{Chart}},'CAPITALCOM:NAS100',{
  range:2,session:'extended','default-session-symbols':'CAPITALCOM:NAS100,CAPITALCOM:SPX500'});
 assert.equal(data.metadata.type,'cfd');
 assert.equal(requests[0].session,undefined);assert.equal(requests[1].session,undefined);
 assert.equal(require('../service/history_bars').symbolSession('NASDAQ:MSFT',{session:'extended'}),'extended');
});

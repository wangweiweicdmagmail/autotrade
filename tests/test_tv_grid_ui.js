'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function setup(){let options;const document={visibilityState:'visible',documentElement:{dataset:{}}};
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app.js'),'utf8'),{
  Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},document,
  localStorage:{getItem(){return null;},setItem(){}},
 });
 return {batchRows:options.computed.sortedLots,markerSync:options.methods.syncTvEntryMarkers,ui:{...options.data(),...options.methods,identity:'ok',traderName:'alice',bottomTab:'rhythm',syncTvEntryMarkers(){}},document};
}
const symbols=['NASDAQ:S9','NASDAQ:S7','NASDAQ:S5','NASDAQ:S3','NASDAQ:S10','NASDAQ:S8','NASDAQ:S6','NASDAQ:S4'];
const success={ok:true,panes:Array.from({length:8},()=>({ok:true}))};
const {MarketRhythm,rhythmDisplaySlots}=require('../console/static/market-rhythm');
const OPEN=Date.parse('2026-12-02T14:30:00Z')/1000;
const pool=Array.from({length:10},(_,i)=>'NASDAQ:S'+i);
function fiveFrame(names=pool,asOf=OPEN+1200){
 const rows=names.map((symbol,i)=>({symbol,rank:i+1,direction_sign:1}));
 return {status:'ready',day:'2026-12-02',as_of:asOf,ranking_cycle:{publication_seconds:300,active_sortings:['premarket_position','opening_boundary','dc_breakout','ema_vwap']},
  ranking_snapshot:{version:1,id:'batch-'+asOf,as_of:asOf,day:'2026-12-02'},
  coverage:{total:10,aligned:10,missing:[]},ranks:rows,rankings:{mixed:rows,long:rows,short:[]}};
}
function selectionPanel(status='ready'){
 const frame=fiveFrame();frame.status=status;frame.cache_display={display_only:status==='cached'};
 const alternate=[...frame.ranks].reverse().map((r,i)=>({...r,rank:i+1}));
 frame.sortings={premarket_position:{scoring:{model:'premarket_midpoint_position_1m_v1',version:1,
  window_start:'04:00',window_end:'09:30',source:'pinets:premarket_position',excluded:[],pending:[]},
  ranks:alternate,rankings:{mixed:alternate,long:alternate,short:[]},rank_positions:{mixed:{},long:{},short:{}}}};
 const events=[];
 const panel={...MarketRhythm.data(),frame,active:true,positionsReady:true,positions:[],
  $nextTick:async()=>{},$emit:(name,detail)=>events.push({name,detail}),
  reconcileDisplay(){this.displayState=rhythmDisplaySlots(this.displayState,this.frame,[],this.rankingView,this.rankingSort);
   this.tvSymbols=this.displayState.chartSlots.candidates;
   const f=this.displayState.chartSlots.focus;this.focusSymbols=[f[0],'CAPITALCOM:NAS100','CAPITALCOM:SPX500',f[1],f[2],f[3]];},
  publishGrid(...args){return MarketRhythm.methods.publishGrid.call(this,...args);}};
 panel.reconcileDisplay();return {panel,events};
}

test('explicit ranking selection synchronizes TV immediately and can reassert an unchanged cached bridge target',async()=>{
 const {panel,events}=selectionPanel();
 await MarketRhythm.methods.selectRanking.call(panel,'premarket_position');
 assert.equal(panel.displayState.rankingSort,'premarket_position');
 assert.equal(events.length,1);assert.equal(events[0].name,'grid');assert.equal(events[0].detail.force,true);
 await MarketRhythm.methods.selectRanking.call(panel,'premarket_position');
 assert.equal(events.length,2);assert.equal(events[1].detail.force,true);
});

test('verified display-only cache remains automatic-readonly but explicit chart selection works without enabling entry',async()=>{
 const {panel,events}=selectionPanel('cached');panel.publishGrid();assert.equal(events.length,0);
 await MarketRhythm.methods.selectRanking.call(panel,'premarket_position');
 assert.equal(events.length,1);assert.equal(events[0].detail.force,true);
 assert.equal(panel.frame.status,'cached');assert.equal(panel.frame.cache_display.display_only,true);
 panel.publishGrid();assert.equal(events.length,1);assert.equal(panel.lastGridCutoff,undefined);
});

test('rapid ranking/view selections coalesce to the last intent and suppress intermediate auto-grid watchers',async()=>{
 const {panel,events}=selectionPanel(),ticks=[];
 panel.$nextTick=()=>new Promise(resolve=>ticks.push(resolve));
 const first=MarketRhythm.methods.selectRanking.call(panel,'premarket_position');panel.publishGrid();
 const last=MarketRhythm.methods.selectRanking.call(panel,'position','long');panel.publishGrid();
 assert.equal(events.length,0);
 ticks[0]();await first;assert.equal(events.length,0);
 ticks[1]();await last;
 assert.equal(events.length,1);assert.equal(panel.displayState.rankingSort,'position');
 assert.equal(panel.displayState.rankingView,'long');assert.equal(panel.selectionSyncPending,false);
});

test('five-minute production batches fully reorder both TV layouts at :55, not only the old ten-minute boundary',()=>{
 const held=['NASDAQ:H1','NASDAQ:H2','NASDAQ:H3'].map(symbol=>({symbol,qty:1,side:'long'}));
 const initial=rhythmDisplaySlots(null,fiveFrame(),held);
 const reversed=[...pool].reverse();
 const next=rhythmDisplaySlots(initial,fiveFrame(reversed,OPEN+1500),held);
 assert.deepEqual(next.chartSlots.rankOrder,reversed);
 assert.notEqual(next.bucket,initial.bucket);
 assert.deepEqual(next.chartSlots.focus,initial.chartSlots.focus);
 assert.deepEqual(next.chartSlots.focus,['NASDAQ:H1','NASDAQ:H2','NASDAQ:H3','NASDAQ:NVDA']);
 assert.equal(next.chartSlots.candidates[3],'NASDAQ:QQQ');
 assert.notDeepEqual(next.chartSlots.candidates,initial.chartSlots.candidates);
 assert.equal(new Set([...next.chartSlots.focus,...next.chartSlots.candidates].filter(Boolean)).size,12);
});

test('late five-minute data keeps the old TV arrangement until the complete boundary arrives',()=>{
 const initial=rhythmDisplaySlots(null,fiveFrame());
 const reversed=[...pool].reverse(),complete=fiveFrame(reversed,OPEN+1500);
 const pending={...complete,coverage:{total:10,aligned:9,missing:[pool[0]]}};
 const waiting=rhythmDisplaySlots(initial,pending);
 assert.deepEqual(waiting,initial);
 const next=rhythmDisplaySlots(waiting,complete);
 assert.deepEqual(next.chartSlots.rankOrder,reversed);assert.notEqual(next.bucket,initial.bucket);
});

test('each accepted five-minute cutoff forces one TV reconciliation even if all symbols stay identical',()=>{
 const requests=[],frame=fiveFrame(),state=rhythmDisplaySlots(null,frame);
 const panel={active:true,frame,displayState:state,rankingSort:'position',rankingView:'mixed',positionsReady:true,
  tvSymbols:state.chartSlots.candidates,focusSymbols:['NASDAQ:S0','CAPITALCOM:NAS100','CAPITALCOM:SPX500','NASDAQ:S1','NASDAQ:S2','NASDAQ:NVDA'],
  $emit:(name,detail)=>requests.push(detail)};
 const publish=()=>MarketRhythm.methods.publishGrid.call(panel);
 publish();publish();assert.deepEqual(requests.map(r=>r.force),[true,false]);
 panel.frame=fiveFrame(pool,OPEN+1500);panel.displayState=rhythmDisplaySlots(state,panel.frame);
 publish();publish();assert.deepEqual(requests.map(r=>r.force),[true,false,true,false]);
 MarketRhythm.methods.publishGrid.call(panel,true);assert.equal(requests.at(-1).force,true);
 panel.frame={...fiveFrame(pool,OPEN+1800),status:'cached'};publish();
 assert.equal(requests.length,5);assert.equal(panel.lastGridCutoff,OPEN+1500);
});

test('a queued return to the previous arrangement wins over a slower in-flight grid change',async()=>{
 const {ui}=setup();const requests=[],finish=[];
 ui.tvGridLastKey='candidates:'+symbols.join(',');
 ui.requestTvBridge=detail=>{requests.push(detail);return new Promise(resolve=>finish.push(resolve));};
 const b=[...symbols];b[5]='NYSE:UNH';
 const pending=ui.syncRhythmGrid({symbols:b});
 await ui.syncRhythmGrid({symbols});
 assert.equal(requests.length,1);
 finish[0](success);await pending;
 assert.equal(requests.length,2);assert.deepEqual(Array.from(requests[1].symbols),symbols);
 finish[1](success);await Promise.resolve();await Promise.resolve();
 assert.equal(ui.tvGridLastKey,'candidates:'+symbols.join(','));
 await ui.syncRhythmGrid({symbols});assert.equal(requests.length,2);
});

test('hidden or inactive four-panel pages never drive a chart',async()=>{
 const {ui,document}=setup();let calls=0;ui.requestTvBridge=async()=>{calls++;return success;};
 document.visibilityState='hidden';await ui.syncRhythmGrid({symbols});assert.equal(calls,0);
 document.visibilityState='visible';ui.bottomTab='orders';await ui.syncRhythmGrid({symbols});assert.equal(calls,0);
});

test('a stale six-pane response cannot confirm the new eight-pane layout',async()=>{
 const {ui}=setup();ui.requestTvBridge=async()=>({ok:true,panes:Array.from({length:6},()=>({ok:true}))});
 await ui.syncRhythmGrid({symbols});
 assert.equal(ui.tvGridLastKey,'');assert.match(ui.tvGridStatus,/八格尚未全部确认/);
});

test('global ticker clicks use the same single-cell route even in rhythm mode with another panel selected',async()=>{
 const {ui}=setup();const picked=[],switched=[];ui.$refs={rhythmPanel:{choose:s=>picked.push(s)}};
 ui.switchLocalTvChart=async symbol=>{switched.push(symbol);return{ok:true,shown:symbol,cell:5};};
 ui.$message={success(){},warning(){}};ui.syncTvEntryMarkers=()=>{};
 await ui.tvShow('NASDAQ:NVDA');assert.deepEqual(picked,[]);assert.deepEqual(switched,['NASDAQ:NVDA']);
 ui.selectRhythmStock('NASDAQ:AMD');assert.equal(ui.slots[0].symbol,'NASDAQ:AMD');
});

test('ticker clicks reuse confirmed focus charts and the fixed QQQ chart without duplicating them in the eight-grid',async()=>{
 const {ui}=setup(),switched=[],messages=[];
 ui.switchLocalTvChart=async symbol=>{switched.push(symbol);return{ok:true,shown:symbol,cell:5};};
 ui.$message={success:m=>messages.push(m),warning(){}};
 ui.tvGridLayoutKeys={focus:'NASDAQ:ANT,CAPITALCOM:NAS100,CAPITALCOM:SPX500,NASDAQ:META,NASDAQ:AMD,NASDAQ:NVDA',
  candidates:'NASDAQ:A,NASDAQ:B,NASDAQ:C,NASDAQ:QQQ,NASDAQ:D,NASDAQ:E,NASDAQ:F,NASDAQ:G'};
 await ui.tvShow('BATS:META');await ui.tvShow('NASDAQ:QQQ');
 assert.deepEqual(switched,[]);assert.match(messages[0],/auto_trade2/);assert.match(messages[1],/QQQ.*右上角/);
 // An unconfirmed/failed focus arrangement cannot claim its target is visible.
 delete ui.tvGridLayoutKeys.focus;
 await ui.tvShow('NASDAQ:META');assert.deepEqual(switched,['NASDAQ:META']);
});

 test('both TV windows receive independent targets and one failure does not suppress the other',async()=>{
 const {ui}=setup(),calls=[],focusSymbols=['NASDAQ:S1','CAPITALCOM:NAS100','CAPITALCOM:SPX500','NASDAQ:S2','NASDAQ:QQQ','NASDAQ:NVDA'];
 ui.requestTvBridge=async detail=>{calls.push(detail);return detail.layout==='candidates'?{ok:false,reason:'八格未打开'}:{ok:true,panes:Array.from({length:6},()=>({ok:true}))};};
 await ui.syncRhythmGrid({symbols,focusSymbols});
 assert.deepEqual(calls.map(c=>c.layout),['candidates','focus']);
 assert.deepEqual(calls[1].symbols,focusSymbols);
 assert.match(ui.tvGridStatus,/六格已确认/);assert.equal(ui.tvGridLastKey,'');
 const count=calls.length;await ui.syncRhythmGrid({symbols,focusSymbols});assert.equal(calls.length,count);
 await ui.syncRhythmGrid({symbols:[],focusSymbols,force:true});assert.equal(calls.length,count+1);
 });

test('flat positions are rechecked after a quiet interval and drawing failures do not permanently disable cleanup',async()=>{
 const {ui,markerSync}=setup();ui.syncTvEntryMarkers=markerSync;
 const calls=[];let ok=true;
 ui.requestTvBridge=async detail=>{calls.push(detail);return ok?{ok:true,marked:0}:{ok:false,reason:'绘图加载中'};};
 await ui.syncTvEntryMarkers();assert.equal(calls.length,2);assert(calls.every(c=>c.entries.length===0));
 await ui.syncTvEntryMarkers();assert.equal(calls.length,2);
 assert(Number.isFinite(ui.tvMarkersRetryAt));
 ui.tvMarkersRetryAt=0;await ui.syncTvEntryMarkers();assert.equal(calls.length,4);
 ui.tvEntryMarkers=[{id:'open-position'}];ok=false;await ui.syncTvEntryMarkers();
 assert.equal(calls.length,6);assert.equal(ui.tvMarkersRetries,1);
 await ui.syncTvEntryMarkers();assert.equal(calls.length,6);
 for(let i=0;i<3;i++){ui.tvMarkersRetryAt=0;await ui.syncTvEntryMarkers();}
 assert.equal(ui.tvMarkersRetries,4);const count=calls.length;
 ui.tvMarkersRetryAt=0;await ui.syncTvEntryMarkers();assert.equal(calls.length,count+2);
 ok=true;await ui.syncTvEntryMarkers(true);assert.equal(ui.tvMarkersRetries,0);assert.equal(calls.length,count+4);
});

test('a partially failed switch invalidates old success and cold chart readiness retries are bounded',async()=>{
 const {ui}=setup(),calls=[];let ready=false;
 ui.tvGridLastKey='candidates:'+symbols.join(',');
 ui.requestTvBridge=async d=>{calls.push(d);return ready?success:{ok:false,reason:'图表尚未就绪'};};
 const changed=[...symbols];changed[0]='NYSE:UNH';
 await ui.syncRhythmGrid({symbols:changed});assert.equal(ui.tvGridLastKey,'');
 await ui.syncRhythmGrid({symbols:changed});assert.equal(calls.length,1);
 ui.tvGridRetryAt=0;await ui.syncRhythmGrid({symbols:changed});assert.equal(calls.length,2);
 ready=true;await ui.syncRhythmGrid({symbols});assert.equal(calls.length,3);
 assert.equal(ui.tvGridLastKey,'candidates:'+symbols.join(','));
});

test('position management shows all batches for stock aliases and leaves entry controls collapsed',()=>{
 const {ui,batchRows}=setup();ui.deckCollapsed=false;ui.orderKindFilter='pyramid';
 ui.lots=[{symbol:'NASDAQ:NVDA',state:'ACTIVE',lot_id:'a'},{symbol:'BATS:NVDA',state:'ACTIVE',lot_id:'b'},
   {symbol:'NASDAQ:AMD',state:'ACTIVE',lot_id:'c'}];
 ui.manageRhythmPosition('NASDAQ:NVDA');
 assert(ui.deckCollapsed);assert.equal(ui.orderKindFilter,'all');
 assert.deepEqual(batchRows.call(ui).map(r=>r.lot_id),['a','b']);
 assert.equal(ui.sameOrderSymbol('CAPITALCOM:NAS100','OTHER:NAS100'),false);
});

test('a local candidate replacement never sends a grid request to the unchanged six-pane window',async()=>{
 const {ui}=setup(),calls=[],focusSymbols=['NASDAQ:S1','CAPITALCOM:NAS100','CAPITALCOM:SPX500','NASDAQ:S2','NASDAQ:QQQ','NASDAQ:NVDA'];
 ui.requestTvBridge=async detail=>{calls.push(detail);return{ok:true,panes:Array.from({length:detail.layout==='focus'?6:8},()=>({ok:true}))};};
 await ui.syncRhythmGrid({symbols,focusSymbols});assert.equal(calls.length,2);
 const next=[...symbols];next[5]='NYSE:UNH';
 await ui.syncRhythmGrid({symbols:next,focusSymbols});
 assert.equal(calls.length,3);assert.equal(calls[2].layout,'candidates');
 await ui.syncRhythmGrid({symbols:next,focusSymbols});assert.equal(calls.length,3);
 const newFocus=[...focusSymbols];newFocus[3]='NASDAQ:NEW';
 await ui.syncRhythmGrid({symbols:next,focusSymbols:newFocus});
 assert.equal(calls.length,4);assert.equal(calls[3].layout,'focus');
 await ui.syncRhythmGrid({symbols:next,focusSymbols:newFocus,force:true});assert.equal(calls.length,6);
});

test('a failed layout retries independently without reapplying the already confirmed window',async()=>{
 const {ui}=setup(),calls=[],focusSymbols=['NASDAQ:S1','CAPITALCOM:NAS100','CAPITALCOM:SPX500','NASDAQ:S2','NASDAQ:QQQ','NASDAQ:NVDA'];
 let ready=false;
 ui.requestTvBridge=async detail=>{calls.push(detail.layout);return detail.layout==='candidates'&&!ready?
   {ok:false,reason:'pending'}:{ok:true,panes:Array.from({length:detail.layout==='focus'?6:8},()=>({ok:true}))};};
 await ui.syncRhythmGrid({symbols,focusSymbols});assert.deepEqual(calls,['candidates','focus']);
 ready=true;ui.tvGridRetryAt=0;
 await ui.syncRhythmGrid({symbols,focusSymbols});assert.deepEqual(calls,['candidates','focus','candidates']);
 assert(ui.tvGridLastKey);assert.equal(ui.tvGridFailedKey,'');
});

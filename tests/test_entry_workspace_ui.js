'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const {MarketRhythm}=require('../console/static/market-rhythm');
function setup(storage=new Map()){
 let options;const requests=[],spoken=[],messages=[],charts=[];
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app.js'),'utf8'),{
  Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},
  localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
  fetch:async(url,r)=>{const body=r.body?JSON.parse(r.body):{};requests.push({url,body});return{ok:true,json:async()=>
   url.endsWith('/preview')?{model:'EMA8预测回踩',risk:800,symbols:body.symbols,directions:Object.fromEntries(body.symbols.map(s=>[s,body.params.direction]))}:
   url==='/api/auto/start'?{started:body.symbols,skipped:[]}:{ok:true}};},
 });
 const ui={...options.data(),...options.methods,tradeHeaders:()=>({}),checkWrite403(){},
  $message:Object.fromEntries(['success','warning','error','info'].map(k=>[k,x=>messages.push({k,x})])),
  $confirm:async()=>{},$notify:n=>messages.push(n),speak:(text,flags)=>spoken.push({text,flags}),
  tvShow:s=>charts.push(s)};
 for(const [k,f] of Object.entries(options.computed))Object.defineProperty(ui,k,{get:()=>f.call(ui),configurable:true});
 return{ui,options,requests,spoken,messages,storage,charts};
}
test('new page pauses manual cards even with a persisted expanded deck and defaults to predictive EMA8',()=>{
 const {ui}=setup(new Map([['deck_collapsed','0']]));
 assert(ui.manualEntryPaused);assert(ui.deckCollapsed);assert.equal(ui.autoModel,'ema9_pullback');assert.equal(ui.liveAutoModels[0].name,'EMA8');
 ui.autoModels.push({id:'vwap_outer_pullback'});
 assert.deepEqual(Array.from(ui.liveAutoModels,m=>m.id),['ema9_pullback']);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/v-if="!manualEntryPaused && !deckCollapsed"/);
 assert.match(html,/:manual-entry-paused="manualEntryPaused"/);
 assert.match(html,/v-for="model in liveAutoModels"/);
 assert.match(html,/app\.js\?v=ema8-entry-ui-voice-v2/);
});
test('all paused manual entry handlers return without sending orders or opening a card',async()=>{
 const {ui,requests}=setup();ui.deckCollapsed=false;
 ui.openRhythmTrade({symbol:'NASDAQ:AVGO'});ui.openEma9TouchEntry({symbol:'NASDAQ:AVGO',time:ui.now});
 await ui.placeOrder({ready:true,qty:1},true);await ui.chaseFvg({symbol:'NASDAQ:AVGO'},true);
 await ui.placeGoldenEntry({id:'gold'});await ui.rangeGoldenOrder();await ui.rangeStartAuto();
 await ui.prepareOpeningBreakout({id:'break',status:'preview'});
 await ui.placeOpeningBreakout({id:'break',status:'confirmed'});
 await ui.prepareOpeningVwap({id:'opening'});await ui.decideAutoProposal({proposal_id:'proposal'},'approve');
 assert(ui.deckCollapsed);assert.equal(requests.length,0);
});
test('an allowed EMA8 start still previews, confirms direction and starts through the unchanged APIs',async()=>{
 const {ui,requests}=setup();ui.autoSymbols='NASDAQ:AVGO';ui.autoDirection=-1;
 ui.entryRiskSelection=()=>({valid:true,requested:800});
 await ui.startAuto();
 assert.deepEqual(requests.map(r=>r.url),['/api/auto/start/preview','/api/auto/start']);
 for(const r of requests){assert.equal(r.body.strategy,'ema9_pullback');assert.equal(r.body.params.direction,-1);}
 assert.equal(requests[1].body.confirmed_directions['NASDAQ:AVGO'],-1);
 await ui.startAuto({strategy:'golden_strategy',symbols:['NASDAQ:AVGO']});assert.equal(requests.length,2);
});
test('existing position controls and reservation cancellations remain usable',async()=>{
 const {ui,requests}=setup();const lot={lot_id:'held',symbol:'NASDAQ:AVGO',side:'short',qty:10,filled_qty:10,state:'ACTIVE',avg_fill:330};
 await ui.breakevenLot(lot);await ui.closeHalf(lot);await ui.closeLot(lot);
 await ui.prepareOpeningVwap({id:'opening'},true);
 await ui.prepareOpeningBreakout({id:'break',status:'armed'});
 assert.deepEqual(requests.map(r=>r.url),['/api/lots/held/breakeven','/api/lots/held/close-half','/api/lots/held/close','/api/lots/opening-vwap/prepare','/api/lots/opening-breakout/prepare']);
 assert(requests.slice(-2).every(r=>r.body.cancel));
 const emitted=[],ctx={...MarketRhythm.methods,manualEntryPaused:true,$emit:(...v)=>emitted.push(v)};
 ctx.openRank({symbol:lot.symbol,direction_sign:-1});assert.equal(emitted.length,0);
 ctx.openRank({symbol:lot.symbol,isHeld:true});assert.deepEqual(emitted.map(r=>r[0]),['select','manage']);
});
test('entry lifecycle speech stays in event order, distinguishes success and pending, and is deduplicated',()=>{
 const a=setup(),{ui,spoken}=a;ui.autoNotices=[];ui.checkAutoNotices();
 ui.autoNotices=[
  {id:'fill',event:'pyramid_entry_filled',symbol:'NASDAQ:AVGO',side:'short',ts:3,qty:10,entry_px:330},
  {id:'trigger',event:'pyramid_entry_decision',symbol:'NASDAQ:AVGO',side:'short',ts:1},
  {id:'pending',event:'pyramid_entry_pending',symbol:'NASDAQ:AVGO',ts:2},
 ];
 ui.checkAutoNotices();ui.checkAutoNotices();assert.equal(spoken.length,1);
 assert(spoken[0].text.indexOf('策略触发')<spoken[0].text.indexOf('待核对'));
 assert(spoken[0].text.indexOf('待核对')<spoken[0].text.indexOf('开仓成功'));
 assert(spoken[0].flags.queue&&spoken[0].flags.priority);
 const b=setup(a.storage);b.ui.autoNoticesInitDone=true;b.ui.autoNotices=ui.autoNotices;b.ui.checkAutoNotices();assert.equal(b.spoken.length,0);
 ui.autoNotices.push({id:'rejected',event:'pyramid_order_failed',symbol:'NASDAQ:AVGO',error:'券商明确拒绝',ts:4},
  {id:'blocked',event:'pyramid_entry_blocked',symbol:'NASDAQ:AVGO',reason:'风险预算不足',ts:5},
  {id:'ended',event:'pyramid_entry_ended',symbol:'NASDAQ:AVGO',reason:'订单已撤销',ts:6});
 ui.checkAutoNotices();assert.match(spoken[1].text,/下单失败.*券商明确拒绝.*未通过.*风险预算不足.*未成交.*订单已撤销/);
});
test('historical notices are silent on first load, and accepting an order does not announce a fill',()=>{
 const {ui,spoken}=setup();ui.autoNotices=[{id:'old',event:'pyramid_entry_filled',symbol:'NASDAQ:AVGO'}];
 ui.checkAutoNotices();assert.equal(spoken.length,0);
 ui.autoNotices.push({id:'accepted',event:'pyramid_order_placed',symbol:'NASDAQ:AVGO',ts:1});
 ui.checkAutoNotices();assert.match(spoken[0].text,/等待成交/);assert.doesNotMatch(spoken[0].text,/开仓成功/);
 ui.autoNotices.push({id:'unknown',event:'pyramid_order_placed',submission_pending:true,symbol:'NASDAQ:AVGO',ts:2});
 ui.checkAutoNotices();assert.match(spoken[1].text,/待核对/);assert.doesNotMatch(spoken[1].text,/成功|失败/);
});

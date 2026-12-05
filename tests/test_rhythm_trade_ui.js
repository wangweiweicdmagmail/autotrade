'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {rhythmTradePreview,rhythmTdFact,rhythmVwapFact}=require('../console/static/market-rhythm');
const now=Date.parse('2026-11-18T15:15:05Z')/1000;
const minute=now-5;
function tdFact(count,at=minute){return {version:1,source:'confirmed_minute_v1',id:'fact-'+at+'-'+count,known:Number.isSafeInteger(count),ready:Number.isSafeInteger(count),bar_time:at-60,confirmed_at:at,quote_bar_time:at,observed_at:at+1,count};}
function directionFact(direction=1,vwap=direction===1?99:101){return {version:1,source:'confirmed_vwap_direction_v1',id:'vwap-'+minute,known:true,ready:true,bar_time:minute-60,confirmed_at:minute,quote_bar_time:minute,observed_at:now,close:100,vwap,direction};}
test('confirmed minute facts stay valid without a forming-bar quote, while expiry and misalignment still reject',()=>{
 const closed={input_contract:'closed_minute_v1',minute_confirmed_at:minute,confirmation_expires_at:minute+90,
   quote_bar_time:null,observed_at:null};
 assert(rhythmVwapFact({...directionFact(),...closed},now).ready);
 assert(rhythmTdFact({...tdFact(3),...closed},now).ready);
 assert(!rhythmVwapFact({...directionFact(),...closed},minute+91).ready);
 assert(!rhythmVwapFact({...directionFact(),...closed,minute_confirmed_at:minute-60},now).ready);
});

test('changing a visible manual card immediately requests Quote through the synchronous context watcher',async()=>{
 const {ui,requests,symbol}=setup();
 ui.demoMode=false;ui.deckCollapsed=false;ui.quoteLeaseClient='isolated-client';ui.slots[0].symbol=symbol;
 const code=fs.readFileSync(require.resolve('../console/static/app'),'utf8');
 assert.match(code,/manualTradeContexts:\s*\{\s*flush:\s*'sync',[\s\S]*?this\.refreshQuoteLeases\(\)/);
 ui.refreshQuoteLeases();
 const request=requests.find(r=>r.url==='/api/market/quote-lease');
 assert(request);assert.equal(request.body.symbol,symbol);assert.equal(request.body.ttl,30);
 ui.deckCollapsed=true;ui.refreshQuoteLeases();
 assert.equal(requests.filter(r=>r.url==='/api/market/quote-lease').at(-1).body.ttl,0);
});
function neutralBeta(td=1){return {data_contract_version:4,entry_policy:'stock_vwap_side_v1',direction_source:'confirmed_vwap_direction_v1',td_required:false,ema9_required:false,vwap_direction_required:true,td_source:'confirmed_minute_v1',evaluated_at:now,ranking_snapshot:{id:'test-minute'},beta_filter_required:false,
 beta_filter:{td_source:'confirmed_minute_v1',version:1,rule:'both_indices_absolute',ready:true,as_of:minute,snapshot_id:'test-minute',direction:0,
 absolute_ready:true,absolute_long_allowed:true,absolute_short_allowed:true,
 absolute_long_reason:'',absolute_short_reason:'',td_required:true,td_rule:'any_index_same_sign',td_ready:true,
 td_long_allowed:td>0,td_short_allowed:td<0,td_long_reason:td>0?'':'做多要求至少一个指数TD > 0',td_short_reason:td<0?'':'做空要求至少一个指数TD < 0',
 long_allowed:td>0,short_allowed:td<0,long_reason:td>0?'':'做多要求至少一个指数TD > 0',short_reason:td<0?'':'做空要求至少一个指数TD < 0',rows:[
 {symbol:'CAPITALCOM:NAS100',ready:true,direction:0,price:100,upper:102,lower:98,ema9:100,td_ready:true,td_count:td,td_fact:tdFact(td)},
 {symbol:'CAPITALCOM:SPX500',ready:true,direction:0,price:100,upper:102,lower:98,ema9:100,td_ready:true,td_count:td,td_fact:tdFact(td)}]}};}
test('manual card shows last trade, bid, ask and spread percent of last trade, independent of candle close',()=>{
 const {ui,symbol}=setup();
 ui.market[symbol].quote={contract:1,symbol,observed_at:now,price:200,price_time:now-1,
   bid:199.9,ask:200.1,bid_observed_at:now,ask_observed_at:now};
 const view=ui.manualQuoteView(symbol,now);
 assert.equal(view.price,'200.00');assert.equal(view.bid,'199.90');assert.equal(view.ask,'200.10');
 assert.equal(view.spread,'0.20');assert.equal(view.spreadPct,'0.100%');
 assert(view.fresh);assert(view.spreadFresh);
 ui.slots[0].symbol=symbol;
 assert.equal(ui.calcSlot(ui.slots[0]).quoteView.price,'200.00');
 ui.now=now-1;assert(ui.calcSlot(ui.slots[0]).quoteView.fresh); // Between UI clock ticks.
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/买一 Bid/);assert.match(html,/卖一 Ask/);assert.match(html,/slot.quoteView.spreadPct/);
 assert.match(html,/价差占比[\s\S]*?止损[\s\S]*?slot.stopPx[\s\S]*?slot.stopDistPct.toFixed\(2\)/);
 ui.slots[0].limitType='market';
 assert.equal(ui.calcSlot(ui.slots[0]).quoteView.price,'200.00');
 assert(!html.includes('class="price-value">{{ slot.close }}'));
});

test('stale last trade stays visible only as reference and does not become an entry quote through a bid/ask update',()=>{
 const {ui,symbol}=setup();ui.market[symbol].data_mode='closed_minute_v1';
 ui.market[symbol].quote_display={contract:1,symbol,display_only:true,observed_at:now,
   price:null,price_time:null,last_price:100,last_price_time:now-30,
   bid:99.5,ask:100.5,bid_observed_at:now,ask_observed_at:now};
 let view=ui.manualQuoteView(symbol,now);
 assert.equal(view.price,'100.00');assert.equal(view.spreadPct,'1.000%');
 assert(!view.fresh);assert(view.bidFresh);assert(view.askFresh);assert(!view.spreadFresh);
 assert.equal(view.status,'成交价已过期');assert(!ui.quoteEntryState(symbol,now).ready);
 view=ui.manualQuoteView(symbol,now+16);assert(!view.bidFresh);assert(!view.askFresh);
 ui.market[symbol].quote_display.update_mode='delayed_streaming_900';
 assert.equal(ui.manualQuoteView(symbol,now).status,'延迟报价');
});

test('missing, crossed, zero-spread and switched-symbol quote views never invent prices or percentages',()=>{
 const {ui,symbol}=setup();
 assert.equal(ui.manualQuoteView(symbol,now).price,'—');
 assert.equal(ui.manualQuoteView(symbol,now).spreadPct,'—');
 const q={contract:1,symbol,observed_at:now,bid:100,ask:99,bid_observed_at:now,ask_observed_at:now};
 ui.market[symbol].quote_display=q;
 let view=ui.manualQuoteView(symbol,now);assert(view.crossed);assert.equal(view.spread,'异常');assert.equal(view.spreadPct,'—');
 q.ask=100;q.last_price=100;q.last_price_time=now;
 view=ui.manualQuoteView(symbol,now);assert.equal(view.spread,'0.00');assert.equal(view.spreadPct,'0.000%');
 q.last_price=Infinity;assert.equal(ui.manualQuoteView(symbol,now).price,'—');
 ui.market['NASDAQ:AAPL']={quote_display:q};
 assert.equal(ui.manualQuoteView('NASDAQ:AAPL',now).bid,'—');
 assert.equal(ui.manualQuoteView('NASDAQ:GOOGL',now).price,'—');
});

test('waiting strategy monitor displays target distance R, ages quotes and stops reusing old plan distances',()=>{
 const {ui}=setup();
 const instance={quote_monitor:{version:1,state:'ready',subscribed:true,price:102,price_time:now-1,
   target_price:100,planned_stop_price:99,risk_distance:1,distance_r:2,
   plan_ready:true,indicator_known_at:minute,plan_valid_until:minute+300}};
 let view=ui.autoQuoteMonitor(instance,now);
 assert(view.fresh);assert.equal(view.price,'102');assert.equal(view.distance,'2.00R');
 assert.equal(view.target,'100');assert.equal(view.stop,'99');assert.equal(view.risk,'1');
 view=ui.autoQuoteMonitor(instance,now+16);assert(!view.fresh);assert.equal(view.tone,'stale');assert.equal(view.distance,'—');
 instance.quote_monitor.distance_r=-.3;
 assert.equal(ui.autoQuoteMonitor(instance,now).distanceLabel,'已越过目标');
 instance.quote_monitor.plan_valid_until=now;
 assert.equal(ui.autoQuoteMonitor(instance,now).distance,'—');
 assert.equal(ui.autoQuoteMonitor({},now).tone,'waiting');
});

test('live Quote moves from unfilled strategy monitor to filled order batch, including partial fills but not closed history',()=>{
 const {ui}=setup();ui.demoMode=false;
 assert(ui.lotHasLiveQuote({state:'ACTIVE',filled_qty:1}));
 assert(ui.lotHasLiveQuote({state:'PENDING',filled_qty:1}));
 assert(ui.lotHasLiveQuote({state:'CLOSING',filled_qty:1}));
 assert(!ui.lotHasLiveQuote({state:'PENDING',filled_qty:0}));
 assert(!ui.lotHasLiveQuote({state:'CLOSED',filled_qty:100}));
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/!instanceHasPosition\(i\)[^>]*[\s\S]*?class="strategy-quote-strip"/);
 assert.match(html,/lotHasLiveQuote\(row\)[\s\S]*?manualQuoteView\(row.symbol\)[\s\S]*?aria-label="持仓实时报价"/);
 ui.demoMode=true;assert(!ui.lotHasLiveQuote({state:'ACTIVE',filled_qty:1}));
});

test('Quote subscription, executable price, confirmation and trading session have independent checklist results',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 const d=ui.market[symbol];d.data_mode='closed_minute_v1';
 d.quote_status={symbols:[symbol]};
 d.quote_display={contract:1,symbol,observed_at:now,last_price:100,last_price_time:now-30,bid:99.9,ask:100.1};
 const row={...ui.slots[0],side:'long',limitPx:100,stopPx:98};
 let checks=ui.manualEntryChecks(row);
 assert(checks.find(c=>c.key==='data').ok);
 assert(!checks.find(c=>c.key==='price').ok);
 assert(checks.find(c=>c.key==='confirmed').ok);
 assert(checks.find(c=>c.key==='session').ok);
 d.quote={contract:1,symbol,price:100,price_time:now-1,observed_at:now};
 d.quote_display=d.quote;d.bar={time:minute-600,close:90};
 assert(ui.quoteEntryState(symbol,now).ready); // No candle, session or direction predicate here.
 ui.entryCandidates.rows[0].direction_fact.ready=false;
 checks=ui.manualEntryChecks(row);
 assert(checks.find(c=>c.key==='data').ok);assert(checks.find(c=>c.key==='price').ok);
 assert(!checks.find(c=>c.key==='confirmed').ok);
 ui.manualEntryWindow=()=>({ready:false,reason:'常规盘外'});
 checks=ui.manualEntryChecks(row);assert(checks.find(c=>c.key==='data').ok);assert(!checks.find(c=>c.key==='session').ok);
 d.quote_status.symbols=[];assert(!ui.quoteSubscriptionState(symbol,now).ready);
});

test('trading window follows Eastern time, configured opening gate and session boundaries independently of Quote',()=>{
 const {ui}=setup();const at=t=>Date.parse('2026-11-18T'+t+'-05:00')/1000;
 const snapshot={entry_timing:{version:1,entry_start:'09:30'}};
 assert(!ui.manualEntryWindow(snapshot,at('09:29:59')).ready);
 assert(ui.manualEntryWindow(snapshot,at('09:30:00')).ready);
 assert(!ui.manualEntryWindow(snapshot,at('16:00:00')).ready);
 snapshot.entry_timing.entry_start='09:45';assert(!ui.manualEntryWindow(snapshot,at('09:44:59')).ready);
 assert(ui.manualEntryWindow(snapshot,at('09:45:00')).ready);
 assert(!ui.manualEntryWindow(snapshot,Date.parse('2026-11-21T10:00:00-05:00')/1000).ready);
});

test('manual 20 dollar selection changes sizing and the submitted budget, not system defaults',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.status.risk_per_trade_usd=800;ui.riskUsd=800;ui.status.entry_risk_override_version=1;
 assert.equal(ui.calcSlot(ui.slots[0]).riskBudget,800);
 ui.setManualRisk(0,20);
 const row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.qty,10);assert.equal(row.risk,20);
 assert(ui.manualEntryChecks(row).every(c=>c.ok));
 await ui.placeOrder(row);
 assert.equal(requests[0].body.risk_usd,20);assert.equal(requests[0].body.qty,10);
 assert.equal(ui.status.risk_per_trade_usd,800);
});

test('changed risk during confirmation, cleared risk and an old server cannot submit a default-sized order',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.status.risk_per_trade_usd=500;ui.status.entry_risk_override_version=1;
 ui.setManualRisk(0,20);const row=ui.calcSlot(ui.slots[0]);
 ui.confirmSlowMarketEntry=async()=>{ui.slots[0].riskBudget=10;return true;};
 await ui.placeOrder(row);assert.equal(requests.length,0);
 ui.setManualRisk(0,undefined);assert(!ui.calcSlot(ui.slots[0]).ready);
 ui.setManualRisk(0,20);delete ui.status.entry_risk_override_version;
 assert(!ui.calcSlot(ui.slots[0]).ready);
 assert.match(ui.calcSlot(ui.slots[0]).blockReason,/重启/);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert.match(html,/\['LMT','EMA9_LMT'\]\.includes\(slot.orderType\)" class="tile-quote"/);
 assert.equal((html.match(/class="stop quote-val"/g)||[]).length,0);
});

function setup(storage={}){
  let options;const requests=[],charts=[];
  class Clock extends Date{constructor(...args){super(...(args.length?args:[now*1000]));}static now(){return now*1000;}}
  vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app.js'),'utf8'),{
    Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},
    localStorage:{getItem(k){return storage[k]??null;},setItem(k,v){storage[k]=v;}},Date:Clock,rhythmTradePreview,rhythmTdFact,rhythmVwapFact,
    fetch:async(url,r)=>{const body=JSON.parse(r.body);requests.push({url,body});return{ok:true,json:async()=>url==='/api/settings'?{candidate_order_protection:body.candidate_order_protection,intelligent_exit:body.intelligent_exit}:{lot:{}}};},
  });
  const symbol='NASDAQ:NVDA';
  const ui={...options.data(),...options.methods,equity:100000,riskUsd:500,
    market:{[symbol]:{bar:{time:minute,close:100,low:99,high:101},ts_c:{atr:2},ts:{atr:50,ema_9:99},price_observed_at:now,
      market_1m:{bar_c:{time:minute-60}},candidate_st_1m_c:{version:1,time:minute-60,price:98,direction:1,atr_period:10,multiplier:3,interval_seconds:60,session:'regular'}}},
    status:{candidate_beta_filter_version:1,intelligent_exit_version:2,candidate_protection_live_version:1,candidate_order_policy_version:1,max_order_qty:100000,manual_stop_modes:['atr_1','atr_2','vwap_sigma'],connected:true,market_running:true,market_stale:false,total_risk_usd:0,long_risk_usd:0,short_risk_usd:0,max_total_risk_usd:2200,max_direction_risk_usd:1100},lots:[],tvShow:s=>charts.push(s),
    $message:{success(){},warning(){},error(e){throw Error(e);}},tradeHeaders:()=>({}),checkWrite403(){},
    confirmSlowMarketEntry:async()=>true};
  // Existing tests isolate their original gates; the new filter has explicit coverage below.
  ui.manualEntryPaused=false; // Legacy card contracts remain testable; paused UI has its own coverage.
  ui.slots[0].vwapOutsideOnly=false;
  // Existing ATR scenarios choose ATR explicitly; the default sigma is covered below.
  ui.slots[0].stopMode='atr_1';
  const frame={tracks:[{symbol,aligned:true,points:[[minute-60,100,99,2,100,101,99,100,2,'outside_progress',1]]}]};
  return{ui,frame,symbol,requests,charts,options};
}

test('recent minute reference enables manual sizing without Quote and expires without renewing its time',()=>{
 const {ui,symbol}=setup();allSymbolManual(ui,symbol);ui.status.manual_entry_price_version=1;
 const data=ui.market[symbol];data.data_mode='closed_minute_v1';
 data.entry_reference={version:1,policy:'manual_recent_price_60s_v1',symbol,ready:true,
   source:'minute_close',price:100,at:now-59,
   bar:{time:minute-60,open:99,high:101,low:98,close:100}};
 const before=JSON.stringify(data),q=ui.quoteEntryState(symbol,now);
 assert(q.ready);assert.equal(q.reason,'');assert.equal(q.price,100);
 assert(!ui.quoteSubscriptionState(symbol,now).ready);
 const view=ui.manualPricingData(symbol,now);
 assert.equal(view.bar.close,100);assert.equal(view.price_observed_at,now-59);
 assert.equal(JSON.stringify(data),before);
 const display=ui.manualQuoteView(symbol,now);
 assert.equal(display.price,'100.00');assert.equal(display.priceLabel,'价格参考');assert(display.fresh);
 assert.equal(display.bid,'—');assert.equal(display.ask,'—');
 ui.status.market_stale=true; // Unrelated whole-pool health must not delay this stock.
 const card=ui.calcSlot(ui.slots[0]);assert(card.ready,card.blockReason);
 assert(ui.manualEntryChecks(card).every(check=>check.ok));
 assert.equal(card.qty,250);assert.equal(card.stopPx,98);
 assert(!ui.quoteEntryState(symbol,now+2).ready);
 assert(!ui.manualQuoteView(symbol,now+2).fresh);
});

test('panel open previews a five-minute 1ATR stop and submits only after the manual action',async()=>{
  const {ui,frame,symbol,requests,charts}=setup();
  ui.deckCollapsed=true;
  ui.openRhythmTrade({symbol,frame});
  assert.equal(ui.deckCollapsed,false);
  assert.equal(ui.slots[0].limitType,'rhythm_market');
  assert.equal(ui.slots[0].symbol,symbol);
  assert.equal(requests.length,0);
  assert.deepEqual(charts,[]);
  const row=ui.calcSlot(ui.slots[0]);
  assert(row.ready);assert.equal(row.stopPx,98);assert.equal(row.qty,250);assert.equal(row.atr,2);
  await ui.placeOrder(row);
  assert.equal(requests.length,1);
  assert.equal(requests[0].url,'/api/lots/limit-stop');
  assert.equal(requests[0].body.limit_type,'market');
  assert.equal(requests[0].body.entry_mode,'rhythm_atr');
  assert.equal(requests[0].body.side,'long');
  assert.equal(requests[0].body.stop_px,98);
  assert.match(requests[0].body.reason,/5分钟1×ATR/);
});

test('rhythm pricing follows updated five-minute ATR and ignores VWAP width, neutral plans cannot submit',async()=>{
  const {ui,frame,symbol,requests}=setup();
  ui.openRhythmTrade({symbol,frame});
  ui.market[symbol].bar.close=103;
  ui.market[symbol].bar.low=101;
  ui.market[symbol].bar.high=104;
  ui.market[symbol].ts_c.atr=1.5;
  frame.tracks[0].points[0][3]=300;
  const row=ui.calcSlot(ui.slots[0]);
  assert.equal(row.limitPx,103);assert.equal(row.stopPx,100.99);
  frame.tracks[0].points[0][10]=0;
  const neutral=ui.calcSlot(ui.slots[0]);assert.equal(neutral.ready,false);
  await ui.placeOrder(neutral);
  assert.equal(requests.length,0);
});

test('rhythm card uses the ordinary market stop outside the five-minute candle on both sides',()=>{
  const {ui,frame,symbol}=setup();ui.openRhythmTrade({symbol,frame});
  ui.market[symbol].bar.low=95;ui.market[symbol].bar.high=105;
  let row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.stopPx,94.99);assert.equal(row.qty,99);
  frame.tracks[0].points[0][10]=-1;
  row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.stopPx,105.01);assert.equal(row.qty,99);
  ui.market[symbol].ts_c.atr=null;
  assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
});

test('manual entries take only candidate direction and can choose sigma without changing the ATR default',async()=>{
 const {ui,symbol,requests}=setup();ui.status.candidate_entry_required=true;
 ui.entryCandidates={...neutralBeta(),ready:true,vwap_direction_required:true,td_threshold:1,ema9_period:9,ema9_interval_seconds:300,as_of:minute,rows:[{symbol,side:'long',direction:1,close:100,direction_fact:directionFact(),vwap:99,sigma:2,rank:1,td_count:3,td_fact:tdFact(3),td_ready:true,bar_time:minute-60,confirmed_at:minute}]};
 ui.slots[0].symbol=symbol;ui.slots[0].limitType='market';
 ui.market[symbol].ts.direction=-1; // ST cannot reverse the selected candidate trend.
 ui.market[symbol].bar.low=95;ui.market[symbol].bar.high=105;
 let row=ui.calcSlot(ui.slots[0]);assert.equal(row.side,'long');assert.equal(row.stopPx,94.99);
 ui.slots[0].stopMode='vwap_sigma';row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.stopPx,98);assert.equal(row.qty,250);
 await ui.placeOrder(row);assert.equal(requests[0].body.manual_stop_mode,'vwap_sigma');
 assert.equal(requests[0].body.market_direction_mode,'candidate');
 ui.entryCandidates.rows=[];assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
});

test('two-ATR manual cards price and submit both sides while preserving the outside-bar bound',async()=>{
 for(const sign of [1,-1]){
  const {ui,symbol,requests}=setup();productionAdmission(ui,symbol,sign,sign);
  ui.status.manual_stop_modes=['atr_1','atr_2','vwap_sigma'];ui.slots[0].stopMode='atr_2';
  const row=ui.calcSlot(ui.slots[0]);
  assert(row.ready,row.blockReason);assert.equal(row.stopPx,sign===1?96:104);assert.equal(row.qty,125);
  await ui.placeOrder(row);
  assert.equal(requests.length,1);assert.equal(requests[0].body.manual_stop_mode,'atr_2');
  assert.equal(requests[0].body.stop_px,row.stopPx);assert.equal(requests[0].body.qty,125);
  Object.assign(ui.market[symbol].bar,{low:94,high:106});
  assert.equal(ui.calcSlot(ui.slots[0]).stopPx,sign===1?93.99:106.01);
 }
});

test('candidate reversal during confirmation cancels a manual order',async()=>{
 const {ui,symbol,requests}=setup();ui.status.candidate_entry_required=true;
 ui.entryCandidates={...neutralBeta(),ready:true,vwap_direction_required:true,td_threshold:1,ema9_period:9,ema9_interval_seconds:300,as_of:minute,rows:[{symbol,side:'long',direction:1,close:100,direction_fact:directionFact(),vwap:99,sigma:2,td_count:3,td_fact:tdFact(3),td_ready:true,bar_time:minute-60,confirmed_at:minute}]};ui.slots[0].symbol=symbol;
 ui.confirmSlowMarketEntry=async()=>{ui.entryCandidates.rows[0].side='short';return true;};
 await ui.placeOrder(ui.calcSlot(ui.slots[0]));assert.equal(requests.length,0);
});

test('an old server cannot silently accept the new sigma stop choice',()=>{
 const {ui,symbol}=setup();delete ui.status.manual_stop_modes;
 ui.slots[0].symbol=symbol;ui.slots[0].stopMode='vwap_sigma';
 const row=ui.calcSlot(ui.slots[0]);assert.equal(row.ready,false);assert.match(row.blockReason,/重启控制台/);
});

function productionAdmission(ui,symbol,td=1,direction=1){
 ui.market[symbol].candidate_st_1m_c.direction=direction;
 ui.market[symbol].ts.ema_9=direction===1?99:101;
 ui.status.candidate_entry_required=true;ui.slots[0].symbol=symbol;
 ui.entryCandidates={...neutralBeta(direction),ready:true,vwap_direction_required:true,td_threshold:1,ema9_period:9,ema9_interval_seconds:300,as_of:minute,rows:[{symbol,rank:1,side:direction===1?'long':'short',direction,close:100,direction_fact:directionFact(direction),vwap:direction===1?99:101,sigma:2,
   td_count:td,td_fact:tdFact(td),td_ready:td!=null,bar_time:minute-60,confirmed_at:minute}]};
}

test('retired TD board cannot open a card or reuse saved preferences',()=>{
 const {ui,symbol,frame}=setup();ui.deckCollapsed=true;
 ui.openRhythmTrade({symbol,frame,ranking:'td'});
 assert.equal(ui.deckCollapsed,true);assert.equal(ui.slots[0].candidateRanking,'trend');
});
test('policy changes while confirming and old backend versions cannot submit',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.confirmSlowMarketEntry=async()=>{ui.candidateProtection.breakeven_minutes=10;return true;};
 await ui.placeOrder(ui.calcSlot(ui.slots[0]));assert.equal(requests.length,0);
 delete ui.status.candidate_order_policy_version;
 assert(!ui.calcSlot(ui.slots[0]).ready);
 assert.match(ui.calcSlot(ui.slots[0]).blockReason,/重启控制台/);
});

test('top toolbar saves shared controls independently of opening the trade card',async()=>{
 const {ui,requests}=setup();ui.deckCollapsed=true;
 await ui.saveCandidateProtection('trailing_enabled',true);
 assert.equal(ui.deckCollapsed,true);assert.equal(requests.length,1);assert.equal(requests[0].url,'/api/settings');
 assert.equal(ui.candidateProtection.trailing_enabled,true);
 assert.equal(ui.candidateOrderOptions({}).trailing_enabled,true);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 const card=html.slice(html.indexOf('<div v-if="!deckCollapsed" class="deck">'),html.indexOf('<!-- 自动策略主工作区 -->'));
 assert(!card.includes('timedBreakevenEnabled'));assert(!card.includes('saveCandidateProtection'));
 assert(html.includes('#protection-controls'));
});

test('successful automatic breakeven speaks once and stays deduplicated after a page refresh',()=>{
 const storage={},first=setup(storage).ui,spoken=[];
 first.speak=s=>spoken.push(s);first.$notify=()=>{};
 const lot={lot_id:'historical-test',symbol:'NASDAQ:NVDA',breakeven_reached:false,
  signal_snapshot:{candidate_order_protection:{timed_breakeven_done:true,breakeven_trigger:'timed_breakeven',breakeven_minutes_applied:5}}};
 first.lots=[lot];first.checkBreakeven();assert.equal(spoken.length,0);
 lot.breakeven_reached=true;first.checkBreakeven();first.checkBreakeven();
 assert.equal(spoken.length,1);assert.match(spoken[0],/持仓5分钟，已自动保本/);
 const refreshed=setup(storage).ui;refreshed.speak=s=>spoken.push(s);refreshed.$notify=()=>{};refreshed.lots=[lot];
 refreshed.checkBreakeven();assert.equal(spoken.length,1);
});

test('underwater timed exit speaks after actual closure without claiming a cost-price fill',()=>{
 const {ui}=setup(),spoken=[];ui.speak=s=>spoken.push(s);ui.$notify=()=>{};
 const lot={lot_id:'timed-loss',symbol:'NASDAQ:NVDA',state:'CLOSING',close_reason:'candidate_timed_breakeven_stop',
  signal_snapshot:{candidate_order_protection:{breakeven_trigger:'timed_breakeven_exit',breakeven_minutes_applied:5}}};
 ui.lots=[lot];ui.checkBreakeven();assert.equal(spoken.length,0);
 lot.state='CLOSED';lot.exit_reason=lot.close_reason;ui.checkBreakeven();ui.checkBreakeven();
 assert.equal(spoken.length,1);assert.match(spoken[0],/持仓5分钟，已按保本规则平仓/);
 assert.match(ui.exitReasonLabel(lot.exit_reason),/定时保本退出/);
});

test('the default track market card works from live admission without opening the candidate tab first',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 assert.equal(ui.slots[0].limitType,'rhythm_market');assert.equal(ui.rhythmFrame,null);
 let row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.tdCount,1);
 assert.equal(row.limitPx,100);assert.equal(row.stopPx,98);
});

test('TD counts do not gate either direction or either stop mode',()=>{
 for(const [direction,td,allowed] of [[1,0,true],[1,1,true],[1,2,true],[1,-1,true],[-1,0,true],[-1,-1,true],[-1,-2,true],[-1,1,true],[1,null,true]]){
  const {ui,symbol}=setup();productionAdmission(ui,symbol,td,direction);
  for(const mode of ['atr_1','vwap_sigma']){
   ui.slots[0].stopMode=mode;const row=ui.calcSlot(ui.slots[0]);assert.equal(row.ready,allowed);
   if(!allowed){assert.equal(row.qty,0);assert.match(row.blockReason,/TD/);}
  }
 }
});

test('VWAP direction change while confirming cancels submission; old contract is blocked',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.confirmSlowMarketEntry=async()=>{ui.entryCandidates.rows[0].direction_fact.vwap=101;return true;};
 await ui.placeOrder(ui.calcSlot(ui.slots[0]));assert.equal(requests.length,0);
 ui.entryCandidates.data_contract_version=3;
 assert(!ui.calcSlot(ui.slots[0]).ready);
});
test('track market sizing respects the configured 140 percent cap on both sides',()=>{
 for(const direction of [1,-1]){
  const {ui,symbol}=setup();productionAdmission(ui,symbol,3*direction,direction);
  ui.market[symbol].ts_c.atr=.05;ui.market[symbol].bar.low=99.95;ui.market[symbol].bar.high=100.05;
  const row=ui.calcSlot(ui.slots[0]);assert(row.ready);assert.equal(row.qty,1400);
  assert.equal(row.amount,140000);assert.equal(row.equityRatio,140);
 }
});



test('budget excess blocks entry, while an existing same-symbol batch permits a separate addition',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 const row=ui.calcSlot(ui.slots[0]);assert(ui.manualEntryChecks(row).every(c=>c.ok));
 ui.status.long_risk_usd=1000;
 assert(!ui.manualEntryChecks(row).find(c=>c.key==='risk').ok);
 await ui.placeOrder(row);assert.equal(requests.length,0);
 ui.status.long_risk_usd=0;ui.lots=[{symbol,state:'PENDING',filled_qty:0}];
 assert(ui.manualEntryChecks(row).find(c=>c.key==='position').ok);
 await ui.placeOrder(row);assert.equal(requests.length,1);
});

test('the order card uses server-wide direction slots even when risk is zero and local lots are filtered',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.status.max_direction_positions=1;
 ui.status.direction_position_counts={long:1,short:0};
 const row=ui.calcSlot(ui.slots[0]);
 assert.equal(ui.lots.length,0);assert.equal(ui.status.long_risk_usd,0);
 const check=ui.manualEntryChecks(row).find(c=>c.key==='direction_position');
 assert(!check.ok);assert.match(check.detail,/1\/1.*保本不释放/);
 await ui.placeOrder(row);assert.equal(requests.length,0);
 ui.status.direction_position_counts.long=0;
 assert(ui.manualEntryChecks(row).find(c=>c.key==='direction_position').ok);
 delete ui.status.direction_position_counts;
 assert(!ui.manualEntryChecks(row).find(c=>c.key==='direction_position').ok);
});

test('with the direction count limit disabled, the order card has no slot blocker and can submit',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.status.max_direction_positions=0;
 ui.status.direction_position_counts={long:3,short:2};
 const row=ui.calcSlot(ui.slots[0]);
 assert(!ui.manualEntryChecks(row).some(c=>c.key==='direction_position'));
 delete ui.status.direction_position_counts;
 assert(ui.manualEntryChecks(row).every(c=>c.ok));
 await ui.placeOrder(row);assert.equal(requests.length,1);
});

test('only actual opposite unfinished orders block entry; TD and closed history do not block additions',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.status.single_direction_only=true;ui.status.max_direction_positions=0;
 ui.status.max_direction_risk_usd=2200;ui.status.long_risk_usd=1000;ui.status.total_risk_usd=1000;
 ui.status.direction_position_counts={long:2,short:1};
 ui.lots=[{symbol,state:'ACTIVE',side:'long',filled_qty:10,trader:'auto',signal_snapshot:{strategy_id:'fixture'}}];
 const row=ui.calcSlot(ui.slots[0]);
 assert(!ui.manualEntryChecks(row).find(c=>c.key==='direction_consistency').ok);
 await ui.placeOrder(row);assert.equal(requests.length,0);
 ui.status.direction_position_counts.short=0;
 ui.lots.push({symbol:'NASDAQ:HISTORY',state:'CLOSED',side:'short',filled_qty:100});
 assert(ui.manualEntryChecks(row).every(c=>c.ok));
 await ui.placeOrder(row);assert.equal(requests.length,1);
 delete ui.status.direction_position_counts;
 assert(!ui.manualEntryChecks(row).find(c=>c.key==='direction_consistency').ok);
});





test('intelligent breakeven master switch is saved separately and does not open an entry card',async()=>{
 const {ui,requests}=setup();ui.deckCollapsed=true;
 assert.equal(ui.intelligentExit.enabled,false);
 await ui.saveIntelligentExit('enabled',true);
 assert.equal(ui.intelligentExit.enabled,true);assert.equal(ui.deckCollapsed,true);
 assert.deepEqual(Object.keys(requests[0].body),['intelligent_exit']);
 assert.equal(requests[0].body.intelligent_exit.breakeven_minutes,5);
 await ui.saveIntelligentExit('enabled',false);assert.equal(ui.intelligentExit.enabled,false);
 assert.equal(requests.length,2);assert(requests.every(r=>r.url==='/api/settings'));
});

test('intelligent breakeven saves timer and distance trail independently while preserving the deadline',async()=>{
 const {ui,requests}=setup();
 await ui.saveIntelligentExit('enabled',true);
 await ui.saveIntelligentExit('timed_breakeven_enabled',false);
 await ui.saveIntelligentExit('trailing_enabled',false);
 assert.equal(requests.length,3);
 assert.equal(ui.intelligentExit.version,2);
 assert.equal(ui.intelligentExit.enabled,true);
 assert.equal(ui.intelligentExit.timed_breakeven_enabled,false);
 assert.equal(ui.intelligentExit.trailing_enabled,false);
 assert.equal(ui.intelligentExit.breakeven_minutes,5);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert(html.includes('满十分钟强制保本'));
 assert(html.includes('止损到成本即完成'));
 assert(!html.includes('个股确认一分钟TD反向达3'));
});

test('an older server cannot accept the new intelligent breakeven switch',async()=>{
 const {ui,requests}=setup();delete ui.status.intelligent_exit_version;
 await ui.saveIntelligentExit('enabled',true);
 assert.equal(requests.length,0);assert.equal(ui.intelligentExit.enabled,false);
});


test('trend entry ignores TD, indices, EMA9 and ST but requires close and VWAP',async()=>{
 for(const sign of [1,-1]){
  const {ui,symbol,requests}=setup();productionAdmission(ui,symbol,-sign,sign);
  delete ui.entryCandidates.beta_filter;delete ui.market[symbol].ts.ema_9;delete ui.market[symbol].candidate_st_1m_c;
  ui.candidateProtection.trailing_enabled=true;ui.candidateProtection.trailing_source='st_1m_10_3';
  const row=ui.calcSlot(ui.slots[0]);assert(row.ready,row.blockReason);
  const checks=ui.manualEntryChecks(row);assert(checks.every(c=>c.ok));
  assert(!checks.some(c=>['td','beta','beta_td','ema9','trailing_st'].includes(c.key)));
  await ui.placeOrder(row);assert.equal(requests.length,1);
  assert.equal(requests[0].body.side,sign===1?'long':'short');
  ui.entryCandidates.rows[0].vwap=null;assert(!ui.calcSlot(ui.slots[0]).ready);
 }
});
test('the checklist retains quote, risk, stop and account checks while allowing same-symbol additions',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 let row=ui.calcSlot(ui.slots[0]);assert(ui.manualEntryChecks(row).every(c=>c.ok));
 ui.status.total_risk_usd=2100;ui.status.halted=true;ui.lots=[{symbol,state:'PENDING'}];
 const checks=ui.manualEntryChecks(row);
 for(const key of ['risk','account'])assert.equal(checks.find(c=>c.key===key).ok,false);
 assert(checks.find(c=>c.key==='position').ok);
 assert(checks.find(c=>c.key==='vwap_direction').ok);
 assert(checks.find(c=>c.key==='stop').ok);
 const html=fs.readFileSync(require.resolve('../console/static/index.html'),'utf8');
 assert(html.includes("check.ok ? '✓' : '✗'"));
});

test('EMA9 and index changes do not block an unchanged VWAP side',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.confirmSlowMarketEntry=async()=>{ui.market[symbol].ts.ema_9=110;ui.entryCandidates.beta_filter={ready:false};return true;};
 await ui.placeOrder(ui.calcSlot(ui.slots[0]));assert.equal(requests.length,1);
});
test('simple entry still rejects wrong contract, stale stock TD, stale quote, zero and changed source',async()=>{
 for(const fault of ['contract','policy','flags','td_stale','quote','zero','source']){
  const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
  const slot=ui.calcSlot(ui.slots[0]);assert(slot.ready);
  ui.confirmSlowMarketEntry=async()=>{
   const snapshot=ui.entryCandidates,row=snapshot.rows[0];
   if(fault==='contract')snapshot.data_contract_version=2;
   else if(fault==='policy')delete snapshot.entry_policy;
   else if(fault==='flags')snapshot.beta_filter_required=true;
   else if(fault==='td_stale')row.direction_fact.observed_at=now-46;
   else if(fault==='quote')ui.market[symbol].price_observed_at=now-46;
   else if(fault==='zero'){row.direction_fact.vwap=row.vwap=100;row.direction_fact.direction=row.direction=0;}
   else ui.slots[0].candidateRanking='td';
   return true;
  };
  await ui.placeOrder(slot);assert.equal(requests.length,0,fault);
 }
});

test('unrelated aggregate stale state does not override fresh selected-stock evidence',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 ui.status.market_stale=true;
 const row=ui.calcSlot(ui.slots[0]);assert(row.ready);
 assert(ui.manualEntryChecks(row).find(c=>c.key==='data').ok);
 ui.market[symbol].price_observed_at=now-46;
 assert(!ui.calcSlot(ui.slots[0]).ready);
});

test('ATR stop does not require sigma while choosing sigma does',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 ui.entryCandidates.rows[0].sigma=null;
 assert(ui.calcSlot(ui.slots[0]).ready);
 ui.slots[0].stopMode='vwap_sigma';assert(!ui.calcSlot(ui.slots[0]).ready);
 ui.entryCandidates.rows[0].sigma=2;assert(ui.calcSlot(ui.slots[0]).ready);
});

test('VWAP limit choices mirror long and short and submit LMT intent with fixed level',async()=>{
 for(const sign of [1,-1])for(const level of ['vwap',sign===1?'upper':'lower']){
  const {ui,symbol,requests}=setup();productionAdmission(ui,symbol,-sign,sign);
  ui.setCandidateOrderType(0,'LMT');ui.slots[0].limitLevel=level;
  const row=ui.calcSlot(ui.slots[0]);assert(row.ready,row.blockReason);
  const price=level==='vwap'?(sign===1?99:101):(sign===1?101:99);
  assert.equal(row.limitPx,price);assert.equal(row.qty,Math.floor(500/Math.abs(price-row.stopPx)));
  await ui.placeOrder(row);assert.equal(requests.length,1);
  assert.equal(requests[0].body.limit_type,'vwap_limit');assert.equal(requests[0].body.vwap_limit_level,level);
  assert.equal(requests[0].body.limit_px,price);
 }
});

test('wrong-side level, missing sigma, or changing order type during confirmation never sends',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.setCandidateOrderType(0,'LMT');ui.slots[0].limitLevel='lower';
 assert(!ui.calcSlot(ui.slots[0]).ready);
 ui.slots[0].limitLevel='upper';ui.entryCandidates.rows[0].sigma=null;
 assert(!ui.calcSlot(ui.slots[0]).ready);
 ui.entryCandidates.rows[0].sigma=2;const row=ui.calcSlot(ui.slots[0]);assert(row.ready);
 ui.confirmSlowMarketEntry=async()=>{ui.setCandidateOrderType(0,'MKT');return true;};
 await ui.placeOrder(row);assert.equal(requests.length,0);
});

test('manual side-view orders retain their source and use VWAP even when ranking direction is opposite',async()=>{
 const {ui,symbol,requests}=setup();ui.status.candidate_entry_required=true;
 const row={symbol,side:'short',direction:-1,ranking_direction:1,rank:7,close:100,vwap:101,sigma:2,direction_fact:directionFact(-1,101),
  td_fact:tdFact(1),bar_time:minute-60,confirmed_at:minute};
 ui.entryCandidates={...neutralBeta(),ready:true,rows:[]};
 ui.entryCandidateViews={long:{...neutralBeta(),ready:true,ranking_view:'long',rows:[row]}};
 ui.openRhythmTrade({symbol,frame:{},view:'long'});
 assert.equal(ui.slots[0].candidateView,'long');
 const preview=ui.calcSlot(ui.slots[0]);assert(preview.ready,preview.blockReason);assert.equal(preview.side,'short');
 assert.equal(preview.candidateView,'long');await ui.placeOrder(preview);
 assert.equal(requests.length,1);assert.equal(requests[0].body.candidate_view,'long');assert.equal(requests[0].body.side,'short');
});


function allSymbolManual(ui,symbol,direction=1) {
 productionAdmission(ui,symbol,1,direction);
 ui.status.manual_entry_scope='manual_all_symbols_v1';
 ui.manualEntryCandidates={...ui.entryCandidates,entry_scope:'manual_all_symbols_v1',candidate_membership_required:false,
   ranking_snapshot:null,rows:ui.entryCandidates.rows.map(row=>({...row,rank:null,entry_scope:'manual_all_symbols_v1'}))};
 ui.entryCandidates={ready:false,reason:'榜单未齐',rows:[]};
}

function userSideManual(ui,symbol){
 allSymbolManual(ui,symbol);
 ui.status.manual_entry_direction_version=1;
 Object.assign(ui.manualEntryCandidates,{data_contract_version:5,entry_policy:'manual_user_side_v1',
  direction_source:'user_selected_v1',user_direction_allowed:true,vwap_direction_required:false});
 ui.manualEntryCandidates.rows.forEach(row=>Object.assign(row,{recommended_side:row.side,recommended_direction:row.direction,
  recommendation_fact:row.direction_fact}));
}

function ema9Manual(ui,symbol){
 userSideManual(ui,symbol);
 ui.status.manual_entry_types=['market','vwap_limit','ema9_limit'];
 const window=Math.floor(now/300)*300;
 Object.assign(ui.market[symbol],{e9pb:{time:window,ema_9:100.234,indicator_basis_time:window-300,indicator_known_at:window},
  e9pb_c:{time:window-300,atr:2},bar_c:{time:window-300}});
}

test('EMA9 touch opens a limit draft without sending, using one ATR and the real nine-period model',async()=>{
 for(const side of ['long','short']){
  const {ui,symbol,requests}=setup();ema9Manual(ui,symbol);
  const time=Math.floor(now/300)*300;
  ui.now=now;ui.ema9WatchSource={};ui.deckCollapsed=true;ui.demoMode=false;
  ui.openEma9TouchEntry({symbol,time});
  const draft=ui.slots[0];assert.equal(draft.orderType,'EMA9_LMT');assert(!ui.deckCollapsed);
  assert.equal(requests.length,0);
  draft.stopMode='vwap_sigma';ui.setManualEntrySide(0,side);
  ui.market[symbol].bar.low=80;ui.market[symbol].bar.high=120;
  ui.market[symbol].ts.ema_9=777;ui.market[symbol].ts_c.atr=999;
  const row=ui.calcSlot(draft);assert(row.ready,row.blockReason);
  assert.equal(row.limitPx,100.23);assert.equal(row.stopPx,side==='long'?98.23:102.23);
  assert.equal(row.qty,250);assert.equal(row.manualStopMode,'atr_1');
  assert(ui.manualEntryChecks(row).every(c=>c.ok));
  await ui.placeOrder(row);
  assert.equal(requests.length,1);const body=requests[0].body;
  assert.equal(body.limit_type,'ema9_limit');assert.equal(body.manual_stop_mode,'atr_1');
  assert.equal(body.entry_mode,'rhythm_atr');assert.equal(body.side,side);
  assert.match(body.reason,/EMA9限价.*1×ATR止损/);
  ui.openRhythmTrade({symbol});assert.equal(draft.orderType,'MKT');
 }
});

test('EMA9 limit never silently falls back when the model, ATR or backend support is missing',()=>{
 for(const fault of ['model','atr','stale','future','wrong_window','backend']){
  const {ui,symbol}=setup();ema9Manual(ui,symbol);
  const draft=ui.slots[0];draft.symbol=symbol;ui.setCandidateOrderType(0,'EMA9_LMT');
  if(fault==='model')delete ui.market[symbol].e9pb;
  if(fault==='atr')delete ui.market[symbol].e9pb_c;
  if(fault==='stale')ui.market[symbol].e9pb.indicator_known_at-=180;
  if(fault==='future')ui.market[symbol].e9pb.indicator_known_at+=60;
  if(fault==='wrong_window')ui.market[symbol].e9pb.indicator_basis_time-=300;
  if(fault==='backend')ui.status.manual_entry_types=['market','vwap_limit'];
  const row=ui.calcSlot(draft);assert(!row.ready,fault);assert.equal(row.qty,0,fault);
  assert.equal(row.orderType,'EMA9_LMT');
 }
});

test('EMA9 limit with ATR does not depend on VWAP rails and changing type during confirmation sends nothing',async()=>{
 const {ui,symbol,requests}=setup();ema9Manual(ui,symbol);
 const draft=ui.slots[0];draft.symbol=symbol;ui.setCandidateOrderType(0,'EMA9_LMT');
 ui.setManualEntrySide(0,'short');ui.manualEntryCandidates.rows[0].direction_fact={ready:false};
 const row=ui.calcSlot(draft);assert(row.ready,row.blockReason);
 ui.confirmSlowMarketEntry=async()=>{ui.setCandidateOrderType(0,'MKT');return true;};
 await ui.placeOrder(row);assert.equal(requests.length,0);
});

test('new manual cards default to one ATR with mirrored 800-dollar sizing and submit that exact stop mode',async()=>{
 for(const side of ['long','short'])for(const orderType of ['MKT','LMT']){
  const {ui,symbol,options,requests}=setup();userSideManual(ui,symbol);
  const slot=ui.slots[0],fresh=options.data().slots[0];
  assert.equal(fresh.stopMode,'atr_1');slot.stopMode=fresh.stopMode;slot.orderType=orderType;
  ui.status.risk_per_trade_usd=800;ui.riskUsd=800;ui.market[symbol].bar.low=99;ui.market[symbol].bar.high=101;
  ui.manualEntryCandidates.rows[0].sigma=1.25;
  ui.setManualEntrySide(0,side);
  let row=ui.calcSlot(slot);assert(row.ready,row.blockReason);
  const atrStop=row.limitPx+(side==='long'?-2:2);
  const outside=side==='long'?98.99:101.01;
  assert.equal(row.stopPx,side==='long'?Math.min(atrStop,outside):Math.max(atrStop,outside));
  assert.equal(row.qty,Math.floor(800/Math.abs(row.limitPx-row.stopPx)));
  assert(row.risk>0&&row.risk<=800);
  delete slot.stopMode; // A missing draft field uses the same page default.
  row=ui.calcSlot(slot);assert(row.ready,row.blockReason);assert.equal(row.manualStopMode,'atr_1');
  await ui.placeOrder(row);
  assert.equal(requests.length,1);assert.equal(requests[0].body.manual_stop_mode,'atr_1');
  slot.stopMode='atr_2';assert.equal(ui.calcSlot(slot).manualStopMode,'atr_2');
 }
});

test('user can override the suggestion with mirrored sizing; later advice never replaces the selected side',async()=>{
 const {ui,symbol,requests}=setup();userSideManual(ui,symbol);
 const slot=ui.slots[0];assert.equal(ui.calcSlot(slot).side,'long');
 ui.setManualEntrySide(0,'short');assert.equal(requests.length,0);
 const row=ui.calcSlot(slot);assert(row.ready,row.blockReason);
 assert.equal(row.side,'short');assert.equal(row.recommendedSide,'long');
 assert.equal(row.stopPx,102);assert.equal(row.qty,250);
 assert(ui.manualEntryChecks(row).every(c=>c.ok));
 ui.manualEntryCandidates.rows[0].recommended_side='short';
 assert.equal(ui.calcSlot(slot).side,'short');
 ui.manualEntryCandidates.rows[0].recommended_side='long';
 assert.equal(ui.calcSlot(slot).side,'short');
 await ui.placeOrder(ui.calcSlot(slot));
 assert.equal(requests.length,1);assert.equal(requests[0].body.side,'short');
 assert.equal(requests[0].body.market_direction_mode,'manual');assert.equal(requests[0].body.range_direction_confirmed,false);
 ui.setManualEntrySide(0,'long');const long=ui.calcSlot(slot);
 assert.equal(long.side,'long');assert.equal(long.stopPx,98);assert.equal(long.qty,250);
});

test('selected side controls limit rails, and a direction change during confirmation prevents submission',async()=>{
 const {ui,symbol,requests}=setup();userSideManual(ui,symbol);
 const slot=ui.slots[0];slot.orderType='LMT';slot.limitLevel='upper';
 ui.setManualEntrySide(0,'short');assert.equal(slot.limitLevel,'lower');
 let row=ui.calcSlot(slot);assert(row.ready,row.blockReason);assert.equal(row.limitPx,97);
 ui.confirmSlowMarketEntry=async()=>{slot.manualDirection={symbol,side:'long'};return true;};
 await ui.placeOrder(row);assert.equal(requests.length,0);
});

test('missing advice and an unavailable DC board cannot block a priced user-directed ATR market order',()=>{
 const {ui,symbol}=setup();userSideManual(ui,symbol);
 const candidate=ui.manualEntryCandidates.rows[0];
 candidate.direction_fact={ready:false};candidate.side=null;candidate.recommended_side=null;
 const slot=ui.slots[0];slot.candidateSort='dc_breakout';ui.manualDcEntryViews={};
 assert(!ui.calcSlot(slot).ready);
 ui.setManualEntrySide(0,'short');const row=ui.calcSlot(slot);
 assert(row.ready,row.blockReason);assert(ui.manualEntryChecks(row).every(c=>c.ok));
 slot.stopMode='vwap_sigma';assert(!ui.calcSlot(slot).ready);
});

test('manual ticker input covers the full available pool and uses exact case-insensitive symbols',()=>{
 const {ui,symbol,options}=setup();allSymbolManual(ui,symbol);
 ui.market['NASDAQ:MSFT']={};
 ui.confirmedVwap={rows:{'NASDAQ:NVDA':{},'NASDAQ:AMD':{}}};
 Object.defineProperty(ui,'watchlist',{get:()=>options.computed.watchlist.call(ui)});
 Object.defineProperty(ui,'manualSymbols',{get:()=>options.computed.manualSymbols.call(ui)});
 assert.deepEqual(Array.from(ui.manualSymbols),['NASDAQ:AMD','NASDAQ:MSFT','NASDAQ:NVDA']);
 ui.normalizeManualSymbol(0,'msft');assert.equal(ui.slots[0].symbol,'NASDAQ:MSFT');
 ui.normalizeManualSymbol(0,'newticker');assert.equal(ui.slots[0].symbol,'NEWTICKER');
 ui.selectRefs[0]={query:' nvda '};ui.confirmSelect(0);assert.equal(ui.slots[0].symbol,symbol);
 ui.selectRefs[0]={query:'NV'};ui.confirmSelect(0);assert.equal(ui.slots[0].symbol,'NV');
});

test('manual card can submit an off-board stock with either order type while retaining VWAP side',async()=>{
 for(const direction of [1,-1])for(const orderType of ['MKT','LMT']){
  const {ui,symbol,requests}=setup();allSymbolManual(ui,symbol,direction);
  ui.slots[0].orderType=orderType;
  ui.slots[0].limitLevel=direction===1?'upper':'lower';
  const row=ui.calcSlot(ui.slots[0]);assert(row.ready,row.blockReason);
  assert.equal(row.side,direction===1?'long':'short');
  assert(ui.manualEntryChecks(row).every(check=>check.ok));
  assert.equal(ui.manualEntryChecks(row).find(c=>c.key==='candidate').label,'手动标的');
  await ui.placeOrder(row);assert.equal(requests.length,1);
  assert.equal(requests[0].body.limit_type,orderType==='MKT'?'market':'vwap_limit');
 }
});

test('off-board manual cards retain data, risk and confirmation-time direction checks',async()=>{
 const {ui,symbol,requests}=setup();allSymbolManual(ui,symbol);
 const row=ui.calcSlot(ui.slots[0]);assert(row.ready);
 ui.status.total_risk_usd=2200;
 assert.equal(ui.manualEntryChecks(row).find(c=>c.key==='risk').ok,false);
 ui.status.total_risk_usd=0;
 ui.confirmSlowMarketEntry=async()=>{
  const candidate=ui.manualEntryCandidates.rows[0];
  candidate.direction_fact.vwap=candidate.vwap=101;
  candidate.direction_fact.direction=candidate.direction=-1;
  candidate.side='short';return true;
 };
 await ui.placeOrder(row);assert.equal(requests.length,0);
 ui.market[symbol].price_observed_at=now-46;
 assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
});


test('a missing or mismatched manual scope cannot fall back to an unrestricted card',()=>{
 const {ui,symbol}=setup();allSymbolManual(ui,symbol);
 ui.manualEntryCandidates.entry_scope='old-rule';
 assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
 delete ui.status.manual_entry_scope;
 assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
});


test('the two-ATR card waits for matching server support instead of submitting to an old server',async()=>{
 const {ui,symbol,requests}=setup();productionAdmission(ui,symbol);
 ui.slots[0].stopMode='atr_2';ui.status.manual_stop_modes=['atr_1','vwap_sigma'];
 const row=ui.calcSlot(ui.slots[0]);
 assert.equal(row.ready,false);assert.match(row.blockReason,/加载2×ATR/);
 await ui.placeOrder(row);assert.equal(requests.length,0);
});


test('ten-minute forced exit voice uses the deadline instead of the five-minute early setting',()=>{
 const {ui}=setup(),speech=[];ui.speak=t=>speech.push(t);ui.$notify=()=>{};
 ui.lots=[{lot_id:'forced',symbol:'NASDAQ:TEST',state:'CLOSED',exit_reason:'intelligent_ten_minute_breakeven',
  signal_snapshot:{intelligent_exit:{last_decision:{breakeven_minutes:5}}}}];
 ui.checkBreakeven();ui.checkBreakeven();
 assert.equal(speech.length,1);assert(speech[0].includes('10分钟'));assert(!speech[0].includes('5分钟'));
});

test('intelligent trail exit is not announced as an achieved cost stop',()=>{
 const {ui}=setup(),speech=[],notices=[];ui.speak=t=>speech.push(t);ui.$notify=t=>notices.push(t);
 ui.lots=[{lot_id:'trail',symbol:'NASDAQ:TEST',state:'CLOSED',exit_reason:'intelligent_initial_risk_trailing',breakeven_reached:false,
  signal_snapshot:{intelligent_exit:{last_decision:{breakeven_minutes:5}}}}];
 ui.checkBreakeven();ui.checkBreakeven();
 assert.equal(speech.length,1);assert(speech[0].includes('跟踪规则平仓'));
 assert(notices[0].message.includes('跟踪保护目标'));assert(!speech[0].includes('已自动保本'));
});

test('successful forced cost stop announces ten minutes only once',()=>{
 const {ui}=setup(),speech=[];ui.speak=t=>speech.push(t);ui.$notify=()=>{};
 ui.lots=[{lot_id:'cost',symbol:'NASDAQ:TEST',state:'ACTIVE',breakeven_reached:true,
  signal_snapshot:{intelligent_exit:{breakeven_completed:true,timed_breakeven_done:true,completion_source:'ten_minute_deadline',breakeven_minutes:5}}}];
 ui.checkBreakeven();ui.checkBreakeven();
 assert.equal(speech.length,1);assert(speech[0].includes('持仓10分钟，已自动保本'));
});


test('manual preview uses the remaining daily allowance and never falls back to 500 when exhausted',()=>{
 const {ui,frame,symbol,options}=setup();
 ui.status={...ui.status,daily_loss_halt_enabled:true,risk_per_trade_usd:500,available_entry_risk_usd:200};
 ui.riskUsd=options.computed.riskUsd.call(ui);assert.equal(ui.riskUsd,200);
 ui.openRhythmTrade({symbol,frame});const row=ui.calcSlot(ui.slots[0]);
 assert.equal(row.qty,100);assert.equal(row.risk,200);
 ui.status.available_entry_risk_usd=0;assert.equal(options.computed.riskUsd.call(ui),0);
 delete ui.status.available_entry_risk_usd;assert.equal(options.computed.riskUsd.call(ui),0);
});


test('server-disabled single-direction guard permits opposite holdings without a card blocker',()=>{
 const {ui,symbol}=setup();productionAdmission(ui,symbol);
 ui.status.single_direction_only=false;
 ui.status.direction_position_counts={long:0,short:1};
 const row=ui.calcSlot(ui.slots[0]);
 assert(row.ready&&row.qty>0);
 const checks=ui.manualEntryChecks(row);
 assert(!checks.some(c=>c.key==='direction_consistency'));
 assert(checks.every(c=>c.ok));
});

test('DC card previews and submits the accepted DC side even when VWAP is opposite, including position fills',async()=>{
 for(const direction of [1,-1])for(const count of [0,2]){
  const {ui,symbol,requests}=setup();allSymbolManual(ui,symbol,-direction);
  ui.status.manual_dc_entry_version=1;
  const base=ui.manualEntryCandidates,row=base.rows[0];
  const snapshot={...base,entry_scope:'manual_dc_breakout_v1',candidate_membership_required:true,
   entry_policy:'dc_breakout_side_v1',direction_source:'confirmed_dc_breakout_v1',vwap_direction_required:false,
   candidate_sort:'dc_breakout',ranking_snapshot:{id:'dc-test',as_of:minute},as_of:minute,
   rows:[{...row,rank:1,direction,side:direction===1?'long':'short',price_fact:row.direction_fact,
    entry_allowed:true,quote_ready:true,direction_fact:{version:1,source:'confirmed_dc_breakout_v1',ready:true,known:true,
     direction,count,position:.8*direction,bar_time:minute-60,confirmed_at:minute,snapshot_id:'dc-test'}}]};
  ui.manualDcEntryViews={mixed:snapshot};ui.slots[0].candidateSort='dc_breakout';
  const preview=ui.calcSlot(ui.slots[0]);assert(preview.ready,preview.blockReason);
  assert.equal(preview.side,direction===1?'long':'short');
  assert(ui.manualEntryChecks(preview).every(c=>c.ok));
  assert(ui.manualEntryChecks(preview).some(c=>c.key==='dc_direction'));
  await ui.placeOrder(preview);assert.equal(requests.length,1);
  assert.equal(requests[0].body.candidate_sort,'dc_breakout');assert.equal(requests[0].body.side,preview.side);
  delete ui.status.manual_dc_entry_version;
  assert.equal(ui.calcSlot(ui.slots[0]).ready,false);
 }
});

'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const source=fs.readFileSync(require.resolve('../extensions/autotrade-tv/signal-highlights'),'utf8');
const address='https://cn.tradingview.com/chart/test/',T=Date.parse('2026-12-03T15:00:00Z')/1000;
const signal=(symbol='NASDAQ:QQQ')=>({symbol,id:'ema9:'+symbol+':'+T,bar_time:T,ema9:100});
function fixture(){
 let now=T+120;const intervals=new Map(),timeouts=new Map(),listeners=new Map();let sequence=0,appends=0;
 class Element{constructor(){this.style={};this.dataset={};this.children=[];this.isConnected=false;}
  append(...nodes){for(const node of nodes){node.parent=this;node.isConnected=true;this.children.push(node);appends++;}}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);this.isConnected=false;}
  setAttribute(){} }
 const document={head:new Element(),body:new Element(),createElement:()=>new Element(),
  addEventListener:(k,fn)=>listeners.set(k,fn),removeEventListener:k=>listeners.delete(k)};
 const widgets=['NASDAQ:QQQ','NASDAQ:NVDA','CAPITALCOM:NAS100'].map((shown,i)=>({shown,loaded:shown,
  rect:{left:i*400,top:50,width:390,height:300},_mainDiv:{getBoundingClientRect(){return widgets[i].rect;}},
  symbol(){return{value:()=>this.shown};},model(){return{mainSeries:()=>({symbol:()=>this.loaded})};},
  setSymbol(){assert.fail('Signal display must never switch symbols');}}));
 const window={TradingViewApi:{_chartWidgetCollection:{getAll:()=>widgets}},
  addEventListener:(k,fn)=>listeners.set(k,fn),removeEventListener:k=>listeners.delete(k)};
 const location=new URL(address),context=vm.createContext({window,document,location,
  Date:{now:()=>now*1000},setInterval:fn=>{intervals.set(++sequence,fn);return sequence;},clearInterval:id=>intervals.delete(id),
  setTimeout:fn=>{timeouts.set(++sequence,fn);return sequence;},clearTimeout:id=>timeouts.delete(id)});
 vm.runInContext(source,context);
 const apply=(events,url=address)=>{context.args=[events,url];return vm.runInContext('highlightTradingViewSignals(...args)',context);};
 return{apply,widgets,document,location,intervals,timeouts,listeners,window,get appends(){return appends;},
  advance(time){now=time;for(const fn of [...intervals.values()])fn();},tick(){for(const fn of [...intervals.values()])fn();}};
}
test('only matching panes pulse and repeated identical events preserve the same overlay and animation',()=>{
 const f=fixture(),first=f.apply([signal()]);assert.deepEqual(Array.from(first.highlighted),['NASDAQ:QQQ']);
 assert.equal(f.document.body.children.length,1);const root=f.document.body.children[0],count=f.appends;
 assert.equal(root.style.pointerEvents,'none');assert.equal(root.style.left,'0px');
 assert.equal(root.children[1].textContent,'QQQ · EMA9 已触线');
 f.apply([signal()]);assert.equal(f.document.body.children[0],root);assert.equal(f.appends,count);
 assert.match(f.document.head.children[0].textContent,/2?prefers-reduced-motion/);
 assert.equal(root.style.border,'2px solid #ffd43b');
 assert.equal(root.children[0].style.background,'#ffd43b');
 assert.equal(root.children[0].style.animation,'autotradeEma9SignalPulse 6s ease-in-out infinite');
 assert.match(f.document.head.children[0].textContent,/50%\{opacity:.06\}/);
 f.apply([]);assert.equal(f.document.body.children.length,0);assert.equal(f.intervals.size,0);
});
test('an already open pane replaces the old fast renderer once, then preserves the gentle yellow animation',()=>{
 const f=fixture();f.apply([signal()]);const oldRoot=f.document.body.children[0],oldManager=f.window.__autotradeSignalHighlights;
 oldManager.renderRevision=4;
 f.apply([signal()]);const root=f.document.body.children[0];
 assert.notEqual(f.window.__autotradeSignalHighlights,oldManager);
 assert.equal(f.window.__autotradeSignalHighlights.renderRevision,5);
 assert.notEqual(root,oldRoot);assert(!oldRoot.isConnected);
 assert.equal(f.document.body.children.length,1);assert.equal(f.document.head.children.length,1);
 assert.equal(root.children[0].style.background,'#ffd43b');
 f.apply([signal()]);assert.equal(f.document.body.children[0],root);
 f.advance(T+300);assert.equal(f.document.body.children.length,0);
});
test('expiry removes overlays, CSS and all timers even without another console update',()=>{
 const f=fixture();f.apply([signal()]);f.advance(T+299.99);assert.equal(f.document.body.children.length,1);
 f.advance(T+300);assert.equal(f.document.body.children.length,0);assert.equal(f.document.head.children.length,0);
 assert.equal(f.intervals.size,0);assert.equal(f.timeouts.size,0);assert.equal(f.listeners.size,0);
});
test('symbols follow visible geometry and async switching never highlights a stale or unrelated symbol',()=>{
 const f=fixture();f.apply([signal()]);f.widgets[0].rect.left=30;f.tick();assert.equal(f.document.body.children[0].style.left,'30px');
 f.widgets[0].shown='NASDAQ:AMD';f.tick();assert.equal(f.document.body.children.length,0);
 f.widgets[1].shown='BATS:QQQ';f.tick();assert.equal(f.document.body.children.length,0); // loaded NVDA still old.
 f.widgets[1].loaded='BATS:QQQ';f.tick();assert.equal(f.document.body.children[0].style.left,'400px');
 f.widgets[1].rect.width=0;f.tick();assert.equal(f.document.body.children.length,0);
 f.widgets[1].rect.width=390;f.tick();assert.equal(f.document.body.children.length,1);
 f.location.pathname='/chart/other/';f.tick();assert.equal(f.document.body.children.length,0);assert.equal(f.intervals.size,0);
});
test('independent TV pages cannot alter each other; wrong address and malformed events produce no mutation',()=>{
 const a=fixture(),b=fixture();a.apply([signal()]);b.apply([signal('NASDAQ:NVDA')]);
 assert.equal(a.document.body.children[0].children[1].textContent,'QQQ · EMA9 已触线');
 assert.equal(b.document.body.children[0].children[1].textContent,'NVDA · EMA9 已触线');
 a.apply([]);assert.equal(b.document.body.children.length,1);
 assert.equal(a.apply([signal()],address+'wrong').ok,false);
 assert.equal(a.apply([{...signal(),id:'untrusted'}]).ok,false);assert.equal(a.document.body.children.length,0);
 assert.equal(a.apply([{...signal(),bar_time:T+300,id:'ema9:NASDAQ:QQQ:'+(T+300)}]).highlighted.length,0);
 const missing=a.apply([signal('NASDAQ:UNKNOWN')]);assert.equal(missing.missing[0],'NASDAQ:UNKNOWN');
});
function ui(globals={}){let options;
 const document={visibilityState:'visible',documentElement:{dataset:{}}};
 vm.runInNewContext(fs.readFileSync(require.resolve('../console/static/app'),'utf8'),{document,
  Vue:{createApp(o){options=o;return{use(){return this;},mount(){}};}},ElementPlus:{},localStorage:{getItem(){return null;},setItem(){}},...globals});
 const ctx={...options.data(),...options.methods,identity:'ok',now:T+120,traderName:'alice',
  ema9WatchSymbols:['NASDAQ:QQQ'],ema9TouchHistory:{one:{...signal(),time:T}},tradeHeaders:()=>({})};
 return{ctx,document};
}
test('client highlights use its local extension for both layouts, de-duplicate updates and exclude off-board or expired events',async()=>{
 const {ctx}=ui(),requests=[];ctx.requestTvBridge=async detail=>{requests.push(detail);return{ok:true,highlighted:['NASDAQ:QQQ']};};
 await ctx.syncTvSignalHighlights();assert.deepEqual(requests.map(r=>r.layout),['candidates','focus']);
 assert.equal(requests[0].type,'signal-highlights');assert.equal(ctx.tvTouchBusy,false);
 await ctx.syncTvSignalHighlights();assert.equal(requests.length,2);
 ctx.ema9WatchSymbols=[];await ctx.syncTvSignalHighlights();assert.equal(requests.length,4);assert.equal(requests[2].signals.length,0);
 ctx.ema9WatchSymbols=['NASDAQ:QQQ'];ctx.now=T+300;assert.equal(ctx.currentTvTouchSignals().length,0);
});
test('signal display yields to grid/marker work and drains a newer pending grid after settling',async()=>{
 const {ctx}=ui(),requests=[];let release;
 ctx.tvMarkersBusy=true;ctx.requestTvBridge=async()=>{requests.push(1);return{ok:true,highlighted:[]};};
 await ctx.syncTvSignalHighlights();assert.equal(requests.length,0);ctx.tvMarkersBusy=false;
 ctx.requestTvBridge=()=>new Promise(resolve=>{release=resolve;});const promise=ctx.syncTvSignalHighlights();
 ctx.tvGridPending={symbols:['new']};const grids=[];ctx.syncRhythmGrid=o=>grids.push(o);
 release({ok:false,reason:'test failure'});await new Promise(r=>setImmediate(r));
 release({ok:false,reason:'test failure'});await promise;
 assert.equal(grids.length,1);assert.equal(ctx.tvTouchBusy,false);assert.equal(ctx.tvGridPending,null);
});
test('the host sends only a client identity and scoped token; event prices always come from the server',async()=>{
 const calls=[],crypto=require('node:crypto').webcrypto;
 const {ctx,document}=ui({window:{crypto},fetch:async(url,options)=>{
  const body=JSON.parse(options.body);calls.push({url,body});assert.equal(document.documentElement.dataset.autotradeTvViewToken,body.source_token);
  return{ok:true,json:async()=>({ok:true,highlighted:['NASDAQ:QQQ'],missing:[]})};}});
 ctx.traderName='master';ctx.status.tv_signal_highlights_version=1;
 ctx.requestTvBridge=()=>assert.fail('Host must not address an unbound remote chart');
 await ctx.syncTvSignalHighlights();assert.equal(calls[0].url,'/api/tv/signal-highlights');
 assert.deepEqual(Object.keys(calls[0].body).sort(),['client_id','source_token']);
 assert.equal(document.documentElement.dataset.autotradeTvViewToken,undefined);
 assert.equal(ctx.tvTouchBusy,false);
});

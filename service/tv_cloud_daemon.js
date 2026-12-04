/**
 * 生产路径从 TradingView 分批订阅同一时段的 5 分钟、1 分钟 K 线和日线，在 PineTS worker
 * 中计算指标。stdout 每秒发布原有 Tick JSON；不提供 TV 指标注册或订阅模式。
 */
'use strict';

const fs = require('fs');
const path = require('path');
const TradingView = require('@mathieuc/tradingview');
const { createMarketClient } = require('./tv_market_proxy');
const {createPriceUpdater, createCoalescedUpdater, isPriceUpdate, chartSession, previousRegularRange} = require('./chart_snapshot.js');
const { chartRetryReason, retryDelay } = require('./chart_health.js');
const { breakoutContext, historicalBreakoutContext } = require('./candle_metrics.js');
const {PINE_MODELS,definitions,clearOutputs,localSnapshot}=require('./local_snapshot');
const { BAR_LIMIT, createLocalIndicators, candle } = require('./pinets_live');
const {createMinuteIndicators}=require('./minute_indicators');
const {buildMinuteView,fiveMinutes,nextDailyAnchor,valid:validMinute}=require('./minute_candles');
const {createDemandQuotes}=require('./demand_quotes');
const {executionView,createQuotePriceEvents}=require('./quote_execution');
const { calculateVwap1m, candidateProtectionSnapshot, createVwapMinuteBatch, openingVwapSnapshot } = require('./vwap_1m');
const { BETA, REFERENCES, createMarketRhythm, minuteSubscriptionOptions } = require('./market_rhythm');
const { startIpoWatch } = require('./ipo_watch');
const {STOCK_SESSION,MINUTE_HISTORY}=require('./market_session');
const {createRankingObservers}=require('./ranking_observer');
const {createEma9TouchAlerts}=require('./ema9_touch_alerts');
const {createMinuteRepair}=require('./minute_repair');
const {fetchChart}=require('./history_bars');

const {createTickTransport}=require('./tick_transport');
const PUSH_INTERVAL_MS = 1000;      // 输出节流：每秒一次
const {createResearchJournal,digest:researchDigest}=require('./research_journal');
const HEARTBEAT_MS = 30000;         // 心跳：每 30s

function parseArgs(argv) {
  const args = {
    symbols: [],
    creds: path.join(__dirname, 'creds.json'),
  };
  for (let i = 2; i < argv.length; i += 2) {
    const key = argv[i].replace(/^--/, '');
    const val = argv[i + 1];
    if (key === 'symbols') args.symbols = val.split(',');
    else args[key] = val;
  }
  return args;
}

const _args = parseArgs(process.argv);
// 分批订阅参数：一次性并发建几十个 chart 会被 TV 服务端限流（实测卡死
// 部分标的且不自愈），每批 6 个、批间 3s，51 标的约 30s 内全部发起
const BATCH_SIZE = Math.max(1, parseInt(_args['batch-size'] || '6', 10) || 6);
const BATCH_DELAY_MS = Math.max(0, parseInt(_args['batch-delay-ms'] || '3000', 10) || 0);
const INSPECT_INTERVAL_MS = 30000;    // 巡检间隔：死 chart 自愈检查
const READY_GRACE_MS = 90000;         // chart 创建超过 90s 仍无 bar → 重建
const REBUILD_STAGGER_MS = 1500;      // 重建逐个间隔（别一次性全砸）
const MAX_REBUILDS = 10;              // 单 chart 重建上限（防无限 thrash）

const finite = v => v !== undefined && v !== null && v < 1e99 ? v : null;

function closedAtrSma10(periods, start = 1) {
  if (periods.length < start + 11) return null;
  let total = 0;
  for (let i = start; i < start + 10; i++) {
    const bar = periods[i];
    const high = finite(bar.max);
    const low = finite(bar.min);
    const previousClose = finite(periods[i + 1].close);
    if (high === null || low === null || previousClose === null
        || low <= 0 || high < low || previousClose <= 0) return null;
    total += Math.max(high - low, Math.abs(high - previousClose), Math.abs(low - previousClose));
  }
  return total / 10;
}

async function main() {
  const args = _args;
  if (Object.keys(args).some(key => key.startsWith('ema7-shadow') || key === 'benchmark-study'))
    throw new Error('TV 云指标对照入口已退役；当前仅支持 K 线订阅与 PineTS 本地计算');
  const creds = JSON.parse(fs.readFileSync(args.creds, 'utf8'));

  const marketSession = args['market-session'] || STOCK_SESSION;
  if (!['regular', '24h', 'extended'].includes(marketSession)) throw new Error('不支持的 5 分钟行情时段');
  const defaultSessionSymbols = new Set((args['default-session-symbols'] || '').split(',').filter(Boolean));
  const research=createResearchJournal(args['research-spool'],{onError:message=>console.error('[research-archive]',message)});
  const researchDailyKeys=new Map();
  if(args['research-spool']){
    try{
    const series=args.symbols.flatMap(symbol=>{
      const session=defaultSessionSymbols.has(symbol)?'default':marketSession;
      return [{symbol,interval:'1m',session},{symbol,interval:'5m',session,derived_from:'1m'},
        {symbol,interval:'1d',session:session==='default'?'default':'regular',derived_from:'1m'}];
    });
    research.append('configuration',{symbols:args.symbols,series,market_session:marketSession,input_contract:'closed_minute_v1',derived_intervals:['5m','1d']});
    const {getDefinition}=require('./pinets_runtime');
    research.append('definition',{models:[...definitions.map(d=>getDefinition(({ts:'trend',ss:'smart'})[d.key]||d.key)),getDefinition('opening_position'),getDefinition('st_consistency'),getDefinition('premarket_position'),getDefinition('ema9_touch')],
      registry:JSON.parse(fs.readFileSync(path.join(__dirname,'pine_strategies.json'),'utf8')),
      dependency_lock:fs.readFileSync(path.join(__dirname,'..','package-lock.json'),'utf8'),
      scoring_source:fs.readFileSync(path.join(__dirname,'rhythm_score.js'),'utf8'),
      premarket_scoring_source:fs.readFileSync(path.join(__dirname,'premarket_position.js'),'utf8'),
      boundary_scoring_source:fs.readFileSync(path.join(__dirname,'opening_boundary.js'),'utf8'),
      session_range_scoring_source:fs.readFileSync(path.join(__dirname,'session_range_ranking.js'),'utf8'),
      ema_vwap_scoring_source:fs.readFileSync(path.join(__dirname,'ema_vwap_ranking.js'),'utf8'),
      perception_source:fs.readFileSync(path.join(__dirname,'market_rhythm.js'),'utf8')});
    }catch(error){console.error('[research-archive] 版本记录失败:',error.message);}
  }
  function archiveBars(symbol,interval,session,rows,infos,source='subscription'){
    if(!args['research-spool'])return;
    try{
    research.observeBars({symbol,resolved_symbol:infos.full_name||infos.pro_name||symbol,interval,session,
      provider:'tradingview',adjustment:'splits',timezone:infos.timezone||'unknown',
      input_contract:'closed_minute_v1',...(source==='derived_1m_v1'?{derived_from:'1m',aggregation_version:'derived_1m_v1'}:{}),
      minmove:infos.minmov??infos.minmove??null,pricescale:infos.pricescale??null,type:infos.type||'unknown'},rows,Date.now()/1000,source);
    }catch(error){console.error('[research-archive] K线记录失败:',error.message);}
  }
  const rhythm = args['rhythm-cache'] ? createMarketRhythm({
    symbols: args.symbols.filter(symbol => !defaultSessionSymbols.has(symbol) || BETA.includes(symbol)),
    cachePath: args['rhythm-cache'],marketSession,adaptiveRanking:true,onFrame:frame=>research.ranking(frame),
    onError:({symbol,message})=>console.error(`[market-rhythm/${symbol}] calculation_error: ${message}`),
  }) : null;
  let rhythmErrorAt = 0;
  const vwapMinuteBatch = createVwapMinuteBatch(args.symbols.filter(symbol => !defaultSessionSymbols.has(symbol)));
  let loaded = 0;
  const total = definitions.filter(d => d.model?.interval_seconds !== 60).length;
  const report = (event) => process.stdout.write(JSON.stringify({
    type: 'indicator_startup', loaded, total, ...event,
  }) + '\n');
  const localErrors = new Map();
  const local = createMinuteIndicators({
    onReady(key, count) {
      loaded = count;
      report({ name: key, source: 'pinets', tv_study_subscriptions: 0 });
    },
    onError(symbol, key, error) {
      const id = symbol + '/' + key;
      const now = Date.now();
      if (now - (localErrors.get(id) || 0) >= 30000) {
        localErrors.set(id, now);
        console.error(`[${id}] local_indicator_error: ${error}`);
      }
    },
  });
  const tickTransport=createTickTransport({output:process.stdout,
    acknowledged:process.env?.AUTOTRADE_TICK_ACK==='1',
    onError:error=>console.error('[tick-transport]',error.message)});
  let demandQuotes=null,ema9TouchAlerts=null;
  const pendingTouchControls=[];
  const pendingQuoteControls=[];
  if(process.env?.AUTOTRADE_TICK_ACK==='1'){
    const control=require('node:readline').createInterface({input:process.stdin});
    control.on('line',line=>{
      if(line.length>8192)return;
      try{const message=JSON.parse(line);if(message.type==='quote_lease'){
        if(demandQuotes)demandQuotes.request(message);
        else if(pendingQuoteControls.length<512)pendingQuoteControls.push(message);
      }else if(message.type==='ema9_touch_watch'){
        if(ema9TouchAlerts)ema9TouchAlerts.request(message);
        else if(pendingTouchControls.length<64)pendingTouchControls.push(message);
      }else tickTransport.acknowledge(message);}catch(_){}
    });
  }
  const minuteLocal = createMinuteIndicators({
    intervalSeconds: 60, barLimit: MINUTE_HISTORY, minBars: 10, workers: 2, indicatorKeys:['vwap_pullback'],
    onError(symbol, key, error) {
      const id = symbol + '/' + key;
      const now = Date.now();
      if (now - (localErrors.get(id) || 0) < 30000) return;
      localErrors.set(id, now);
      console.error(`[${id}] local_indicator_error: ${error}`);
    },
  });
  // Ranking observers consume only closed candles up to the cash-session
  // cutoff. Realtime VWAP strategy output above keeps its original input.
  const rankingLocal = rhythm ? createRankingObservers({rhythm,adaptiveRanking:true,
    onError(symbol,key,error){
      const id=symbol+'/'+key,now=Date.now();
      if(now-(localErrors.get(id)||0)<30000)return;
      localErrors.set(id,now);console.error(`[${id}] ranking_indicator_error: ${error}`);
    },
  }) : null;
  const client = await createMarketClient(TradingView, creds);

  const connectionTimer = setTimeout(() => {
    if (client.isOpen && client.isLogged) return;
    console.error('[connection] TradingView 行情连接或授权超时，退出以重新连接');
    process.exit(2);
  }, 20_000);
  connectionTimer.unref();
  client.onConnected(() => console.error('[connection] TradingView websocket connected'));
  client.onDisconnected(() => {
    console.error('[connection] TradingView websocket disconnected; exit for supervised reconnect');
    setTimeout(() => process.exit(2), 50);
  });
  client.onError((...errors) => console.error('[connection] TradingView error:',
    errors.map(String).join(' ').slice(0, 300)));

  // IPOs may have zero bars until their opening auction. This light subscription
  // shares the socket, but never joins the strategy/indicator readiness counts.
  if(args['ipo-watches']) startIpoWatch(client,{
    watches:JSON.parse(args['ipo-watches']),
    emit:record=>process.stdout.write(JSON.stringify(record)+'\n'),
  });

  const state = {};
  const entries = {};   // symbol -> K线会话、本地计算上下文和重建状态
  ema9TouchAlerts=createEma9TouchAlerts({symbols:args.symbols,
    read(symbol){const entry=entries[symbol];if(!entry?.ema9TouchContext||!entry.chart.periods.length)return null;
      return {...entry.ema9TouchContext,current:candle(entry.chart.periods[0]),infos:entry.chart.infos,receivedAt:entry.minuteReceivedAt};},
    emit:message=>process.stdout.write(JSON.stringify(message)+'\n'),
    onError:(symbol,key,error)=>console.error(`[${symbol}] ema9_touch_error: ${error}`)});
  for(const command of pendingTouchControls)ema9TouchAlerts.request(command);
  pendingTouchControls.length=0;
  const minuteRepair=createMinuteRepair({
    cachePath:args['rhythm-cache']?args['rhythm-cache']+'.minute-repair.json':null,
    fetch:(symbol,options)=>fetchChart(client,symbol,options),
    onStatus:status=>rhythm?.observeRepairStatus(status,Date.now()/1000),
    onRepair:(symbol,rows,infos)=>{
      archiveBars(symbol,'1m',infos.subsession_id,rows,infos,'live_gap_backfill');
      if(entries[symbol])entries[symbol].minuteKey=null;
      entries[symbol]?.minuteWork?.notify();
      console.error(`[minute-repair/${symbol}] 已核实补回 ${rows.length} 根收盘分钟，重算本地指标`);
    },
  });

  const quoteRows=new Map(),quoteViews=new Map();
  function executionSnapshot(symbol){
    const raw=localSnapshot(local,symbol,state[symbol]);
    const entry=entries[symbol],minute=entry.minuteRaw?minuteLocal.snapshot(symbol,entry.minuteRaw):null;
    if(minute){raw.market_1m={...minute.base,price_observed_at:null};
      raw.vwap_pullback=minute.outputs.vwap_pullback?.[0]??{};
      raw.vwap_pullback_c=minute.outputs.vwap_pullback?.[1]??{};}
    return raw;
  }
  const priceEvents=createQuotePriceEvents(event=>process.stdout.write(JSON.stringify(event)+'\n'));
  demandQuotes=createDemandQuotes(client,{symbols:args.symbols,
    onState:(symbol,event,details)=>console.error(`[quote/${symbol}] ${event} ${JSON.stringify(details)}`),
    sessionFor:symbol=>defaultSessionSymbols.has(symbol)?'default':marketSession,
    onError:(symbol,error)=>console.error(`[quote/${symbol}] ${String(error).slice(0,150)}`),
    emit:message=>{
      process.stdout.write(JSON.stringify(message)+'\n');
      if(message.type==='quote_reset'){quoteRows.delete(message.symbol);quoteViews.delete(message.symbol);priceEvents.reset(message.symbol);return;}
      if(!(message.price>0))return;
      const symbol=message.symbol,previous=quoteRows.get(symbol),entry=entries[symbol];
      if(previous&&message.price_time<previous.price_time)return;
      quoteRows.set(symbol,message);
      if(previous&&message.price_time===previous.price_time&&message.price===previous.price)return;
      if(!entry||!state[symbol]?.bar)return;
      const raw=executionSnapshot(symbol);
      const prior=quoteViews.get(symbol)?.bar;
      if(prior?.time===raw.bar?.time)raw.bar={...raw.bar,
        high:Math.max(raw.bar.high,prior.high),low:Math.min(raw.bar.low,prior.low)};
      quoteViews.set(symbol,executionView(raw,message,previous));
      priceEvents.observe(symbol,raw,message,previous,chartSession(entry.chart.infos,entry.requestedSession,entry.sessionError));
    }});
  for(const command of pendingQuoteControls)demandQuotes.request(command);
  pendingQuoteControls.length=0;
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  function spawnChart(symbol, rebuilds = 0) {
    const chart = new client.Session.Chart();
    const requestedSession = defaultSessionSymbols.has(symbol) ? 'default' : marketSession;
    const snapshot = state[symbol] = {};
    for (const definition of definitions) clearOutputs(snapshot, definition);
    const entry = entries[symbol] = {chart,minuteChart:chart,requestedSession,
      createdAt:Date.now(),rebuilds,rebuilding:false,gaveUp:false,anchors:[],daily:[]};
    const updatePrices=createPriceUpdater(closedAtrSma10);
    local.reset(symbol);minuteLocal.reset(symbol);rankingLocal?.reset(symbol);minuteRepair.reset(symbol);
    quoteViews.delete(symbol);priceEvents.reset(symbol);ema9TouchAlerts?.reset(symbol);
    const processMinutes=()=>{
      if(entries[symbol]!==entry||entry.gaveUp||!chart.periods.length)return;
      const now=Date.now()/1000;
      const liveRows=chart.periods.slice(0,MINUTE_HISTORY).reverse().map(candle);
      const signature=JSON.stringify([liveRows.filter(b=>b.time+60<=now),entry.anchors.map(b=>b.time)]);
      if(signature===entry.minuteKey){
        if(entry.ema9TouchContext)entry.ema9TouchContext.sourceMinute=liveRows.at(-1)?.time;
        ema9TouchAlerts?.observe(symbol);return;
      }
      const rows=requestedSession==='default'?liveRows:minuteRepair.observe(symbol,liveRows,chart.infos,requestedSession);
      const view=buildMinuteView(rows,now,{session:requestedSession,anchors:entry.anchors,timezone:chart.infos.timezone});
      if(view.minutes.length<2||!view.five.length)return;
      entry.minuteKey=signature;entry.confirmedThrough=view.watermark;
      entry.daily=view.daily;entry.dailyCoverage=view.coverage;
      entry.ema9TouchContext={five:view.five,minutes:view.minutes.slice(-5),sourceMinute:liveRows.at(-1)?.time};
      ema9TouchAlerts?.observe(symbol);
      if(args['research-spool']){
        const reference={symbol,daily:view.daily.map((b,i)=>i===view.daily.length-1?{time:b.time}:b),
          session_anchors:entry.anchors,daily_coverage:view.coverage,input_contract:'closed_minute_v1'};
        const key=researchDigest(reference);
        if(researchDailyKeys.get(symbol)!==key&&research.append('reference',reference))researchDailyKeys.set(symbol,key);
      }
      archiveBars(symbol,'1m',requestedSession,view.minutes,chart.infos);
      archiveBars(symbol,'5m',requestedSession,view.closedFive,chart.infos,'derived_1m_v1');
      const dailySession=requestedSession==='default'?'default':'regular';
      archiveBars(symbol,'1d',dailySession,view.daily.filter(b=>b.coverage.complete),chart.infos,'derived_1m_v1');
      const periods=[...view.five].reverse().map(b=>({...b,max:b.high,min:b.low})),calcBar=periods[0],calcPrevious=periods[1];
      updatePrices(snapshot,periods,calcBar.time+300<=view.watermark);
      const lastComplete=view.closedFive.at(-1),previousComplete=view.closedFive.at(-2);
      // This execution envelope may contain the forming source candle, but it
      // is never fed to indicators or archived as a closed bar.
      const executionBar={...fiveMinutes(liveRows.filter(validMinute)).at(-1),
        candle_extremes_valid:validMinute(liveRows.at(-1))};
      Object.assign(snapshot,{bar:executionBar,bar_c:lastComplete??null,bar_c2:previousComplete??null,
        calculation_bar:calcBar,confirmed_through:view.watermark,data_mode:'closed_minute_v1',
        price_tick_size:(chart.infos.minmov??chart.infos.minmove)/chart.infos.pricescale,
        minute_confirmed_at:view.watermark,price_observed_at:null});
      snapshot.breakoutChartPeriods=[executionBar,...[...view.closedFive].reverse()].map(b=>({...b,max:b.high,min:b.low}));
      local.observe(symbol,periods,chart.infos,{...snapshot,bar:calcBar,bar_c:calcPrevious},entry.daily,entry.minuteReceivedAt*1000);
      entry.minuteRaw={bar:liveRows.at(-1),bar_c:view.minutes.at(-1),bar_c2:view.minutes.at(-2),
        calculation_bar:view.minutes.at(-1),confirmed_through:view.watermark,price_observed_at:null};
      const minutePeriods=[...view.minutes].reverse();
      minuteLocal.observe(symbol,minutePeriods,chart.infos,{bar:view.minutes.at(-1),bar_c:view.minutes.at(-2)},[],entry.minuteReceivedAt*1000);
      const anchorReady=requestedSession!=='default'||entry.anchors.length&&
        liveRows.at(-1).time<nextDailyAnchor(entry.anchors.at(-1).time,chart.infos.timezone);
      if(anchorReady)rhythm?.observe(symbol,view.minutes,now,previousRegularRange(entry.daily,view.minutes.at(-1).time,
        {anchors:requestedSession==='default'?entry.anchors:undefined}),
        requestedSession==='default'?entry.anchors:entry.daily,entry.minuteReceivedAt);
      else if(requestedSession==='default'){rhythm?.reset(symbol);entry.refreshAnchors?.();}
      if(requestedSession!=='default'){
        entry.vwap1m=calculateVwap1m(view.minutes,{marketSession});
        entry.candidateSt1m=candidateProtectionSnapshot(view.minutes,now,{marketSession});
        entry.vwapOpening=openingVwapSnapshot(view.minutes,now,{marketSession});
        vwapMinuteBatch.observe(symbol,entry.vwap1m);
        rankingLocal?.observe(symbol,view.minutes,chart.infos,entry.minuteReceivedAt);
      }
      entry.rhythmPrice1m={bar:view.minutes.at(-1),price_observed_at:null};
    };
    entry.minuteWork=createCoalescedUpdater(processMinutes,{onError:error=>{
      entry.minuteKey=null;console.error(`[minute/${symbol}] calculation_error: ${error.message}`);
    }});
    chart.onUpdate(changes=>{
      if(entries[symbol]!==entry||entry.gaveUp||!isPriceUpdate(changes)||!chart.periods.length)return;
      if(!chartSession(chart.infos,requestedSession).accepted)return;
      entry.sessionError=null;entry.rebuilding=false;entry.minuteReceivedAt=Date.now()/1000;
      const current=candle(chart.periods[0]),priceKey=JSON.stringify(current);
      if(validMinute(current)&&current.time<=entry.minuteReceivedAt&&entry.minuteReceivedAt<current.time+60&&priceKey!==entry.minutePriceKey){
        entry.minutePriceKey=priceKey;
        process.stdout.write(JSON.stringify({type:'minute_price',contract:1,symbol,source:'tv_1m_update',
          ...current,observed_at:entry.minuteReceivedAt})+'\n');
        ema9TouchAlerts?.observe(symbol);
      }
      clearTimeout(entry.retryTimer);
      // Only a new closed minute / historical revision reaches processMinutes.
      // The timer also finalizes the last session candle without waiting for a
      // trade in the following minute. Later source revisions are versioned.
      entry.minuteWork.notify(chart.periods[0].time*1000);
      clearTimeout(entry.boundaryTimer);
      const next=Math.max(Date.now()+1000,(chart.periods[0].time+60)*1000+1000);
      entry.boundaryTimer=setTimeout(()=>entry.minuteWork.notify(),next-Date.now());
      entry.boundaryTimer.unref?.();
    });
    chart.onError((...error)=>{entry.sessionError=JSON.stringify(error).slice(0,150);
      console.error(`[${symbol}/1m/${requestedSession}] err:`,entry.sessionError);
      clearTimeout(entry.retryTimer);
      entry.retryTimer=setTimeout(()=>{
        if(entries[symbol]===entry&&!entry.gaveUp)void rebuildChart(symbol,'一分钟订阅失败');
      },retryDelay(entry.rebuilds+1));
      entry.retryTimer.unref?.();});
    chart.setMarket(symbol,{timeframe:'1',range:MINUTE_HISTORY,
      session:requestedSession==='default'?undefined:requestedSession,adjustment:'splits'});
    if(requestedSession==='default'){
      // One finite historical request obtains provider daily *boundaries*.
      // There is no live D series; all OHLCV is derived from real minutes.
      entry.refreshAnchors=()=>{
      if(entry.anchorLoading||Date.now()-(entry.anchorAttempt??0)<60000)return;
      entry.anchorLoading=true;entry.anchorAttempt=Date.now();
      fetchChart(client,symbol,{timeframe:'D',range:20,session:'default'}).then(data=>{
        if(entries[symbol]!==entry)return;
        entry.anchors=data.bars.map(b=>({time:b.time}));entry.minuteKey=null;entry.minuteWork.notify();
      }).catch(error=>console.error(`[${symbol}/session-anchor] ${error.message}`)).finally(()=>{entry.anchorLoading=false;});
      };
      entry.refreshAnchors();
    }
  }

  async function rebuildChart(symbol, why) {
    const e = entries[symbol];
    if (!e || e.gaveUp) return;
    if (e.rebuilding && Date.now() - e.createdAt <= READY_GRACE_MS) return;
    e.rebuilding = true;
    const n = e.rebuilds + 1;
    try { e.chart.delete(); } catch (_) { /* 旧 session 可能已死，忽略 */ }
    clearTimeout(e.minuteTimer);clearTimeout(e.boundaryTimer);clearTimeout(e.retryTimer);e.minuteWork?.cancel();
    try { e.minuteChart?.delete(); } catch (_) { /* socket already closed */ }
    clearTimeout(e.dailyTimer);
    try { e.dailyChart?.delete(); } catch (_) { /* socket already closed */ }
    if (n > MAX_REBUILDS) {
      e.gaveUp = true;
      e.rebuilding = false;
      console.error(`[${symbol}] 重建已达 ${MAX_REBUILDS} 次仍不就绪（${why}），放弃自动重建`);
      return;
    }
    console.error(`[${symbol}] 重建 chart（${why}，第 ${n}/${MAX_REBUILDS} 次）`);
    spawnChart(symbol, n);
    // spawnChart 会替换 entries[symbol]（rebuilding 被重置），重新标记，
    // 直到新 chart 首批数据到达（chart.onUpdate 里清除）
    const ne = entries[symbol];
    if (ne) ne.rebuilding = true;
  }

  // 每秒输出一次最新快照
  setInterval(() => {
    demandQuotes.sweep();
    void research.flush();
    void minuteRepair.pump().catch(error=>console.error('[minute-repair]',error.message));
    if (rhythm) void rhythm.flush(Date.now() / 1000).catch(error => {
      if (Date.now() - rhythmErrorAt >= 30000) {
        rhythmErrorAt = Date.now();
        console.error('[market-rhythm] 缓存写入失败:', error.message);
      }
    });
    if (!tickTransport.available()) return;
    const symbols = {};
    const sessions = {};
    const vwapOpening = {};
    for (const [sym, raw] of Object.entries(state)) {
      const entry = entries[sym];
      if (entry.vwapOpening) vwapOpening[sym] = entry.vwapOpening;
      const session = chartSession(entry.chart.infos, entry.requestedSession, entry.sessionError);
      sessions[sym] = { ...session, has_bars: !!raw.bar && session.accepted };
      if (!raw.bar || !session.accepted) continue;
      const calculated = executionSnapshot(sym);
      const q=quoteRows.get(sym);
      const currentQuote=quoteViews.get(sym);
      const s={...calculated};
      if(q&&Date.now()/1000-q.price_time<=15&&currentQuote){
        s.bar=currentQuote.bar;s.price_observed_at=q.price_time;
        for(const model of PINE_MODELS){
          const value=currentQuote[model.realtime_key],basis=calculated[model.realtime_key];
          if(value&&basis&&value.indicator_basis_time===basis.indicator_basis_time&&
              value.indicator_known_at===basis.indicator_known_at&&value.indicator_revision===basis.indicator_revision)
            s[model.realtime_key]=value;
        }
      }
      if(rhythm&&BETA.includes(sym)){
        const history=local?.confirmedHistory(sym,s,'trend');
        if(history&&entry.rhythmFiveKey!==history.historyKey){
          entry.rhythmFiveKey=history.historyKey;
          entry.rhythmFivePeriods=[...history.bars].reverse();
          entry.rhythmFiveAtr=new Map(history.rows.map(p=>[p.time,finite(p.Atr_Value)]));
          entry.rhythmFiveEma5=new Map(history.rows.map(p=>[p.time,finite(p.EMA_5)]));
        }else if(!history){
          entry.rhythmFiveKey=null;entry.rhythmFivePeriods=[];entry.rhythmFiveAtr=null;entry.rhythmFiveEma5=null;
        }
        rhythm.observeFiveMinute(sym,entry.rhythmFivePeriods||[],entry.rhythmFiveAtr,Date.now()/1000,entry.rhythmFiveEma5);
      }
      const minute = entry.minuteRaw ? minuteLocal.snapshot(sym, entry.minuteRaw) : null;
      // smart_stop（ss/ss_c 独立通道）推送时合并进 ts/ts_c，消费方无感知
      if (s.bar) symbols[sym] = {
        session, data_mode:'closed_minute_v1',minute_confirmed_at:entry.confirmedThrough,
        price_tick_size:s.price_tick_size,
        quote:q||null,quote_status:demandQuotes.status(),
        vwap_1m: entry.vwap1m || null,
        candidate_st_1m_c: entry.candidateSt1m || null,
        td_exit_1m_c: rhythm?.confirmedTd(sym, Date.now()/1000) || null,
        rhythm_confirmed_1m: rhythm?.confirmedState(sym, Date.now()/1000) || null,
        market_1m: minute ? { ...minute.base, price_observed_at: minute.observedAt / 1000 } : null,
        rhythm_price_1m: rhythm ? entry.rhythmPrice1m || null : undefined,
        previous_regular_range: previousRegularRange(entry.daily, s.bar.time,
          {anchors:entry.requestedSession==='default'?entry.anchors:undefined}),
        opening_breakout_history: (s.breakoutBars || []).flatMap((row, index) => {
          const time = row[0];
          const range = s.breakoutRanges?.get(time);
          if (!range || !s.breakoutAtr?.has(time)) return [];
          return [[...row.slice(0, 6), s.breakoutAtr.get(time), ...range, null, row[6], row[7],
            historicalBreakoutContext(s.breakoutChartPeriods || [], index + 1, s.breakoutModelPeriods)]];
        }),
        bar: { ...s.bar, ...breakoutContext(s.breakoutChartPeriods || [], 0, s.breakoutModelPeriods) },
        bar_c: s.bar_c ? { ...s.bar_c, ...breakoutContext(s.breakoutChartPeriods || [], 1, s.breakoutModelPeriods) } : null,
        bar_c2: s.bar_c2, price_observed_at: s.price_observed_at,
        ts: { ...s.ts, ...s.ss, ema_9: s.ema_9 }, ts_c: { ...s.ts_c, ...s.ss_c, ema_9: s.ema_9_c }, fvg: s.fvg, fvg_c: s.fvg_c, attack: s.attack, attack_c: s.attack_c, ema7_closed: (s.ema7_closed || []).map(row => ({ ...row, close: finite(s.closedPrices?.get(row.time)) })), ...Object.fromEntries(PINE_MODELS.flatMap(model => [
        [model.realtime_key, s[model.realtime_key] || {}],
        [model.confirmed_key, s[model.confirmed_key] || {}],
      ])) };
      if (symbols[sym] && minute) {
        symbols[sym].vwap_pullback = minute.outputs.vwap_pullback?.[0] ?? {};
        symbols[sym].vwap_pullback_c = minute.outputs.vwap_pullback?.[1] ?? {};
      }
    }
    const vwapDistribution = vwapMinuteBatch?.snapshot();
    if (Object.keys(symbols).length > 0 || marketSession === '24h' || vwapDistribution?.progress.time) {
      tickTransport.publish({
        data_mode:'closed_minute_v1',type: 'tick', ts: Date.now() / 1000, symbols, sessions,
        vwap_distribution: vwapDistribution, vwap_opening: vwapOpening,
      });
    }
  }, PUSH_INTERVAL_MS);

  for (let i = 0; i < args.symbols.length; i += BATCH_SIZE) {
    const batch = args.symbols.slice(i, i + BATCH_SIZE);
    for (const symbol of batch) spawnChart(symbol);
    const subscribed = Math.min(i + BATCH_SIZE, args.symbols.length);
    process.stdout.write(JSON.stringify({ type: 'startup_progress', subscribed }) + '\n');
    console.error(`[batch] 已发起 ${subscribed}/${args.symbols.length} 个 chart`);
    if (i + BATCH_SIZE < args.symbols.length) await sleep(BATCH_DELAY_MS);
  }

  // Only missing price data can rebuild a chart. Local calculation failures
  // retry in the PineTS worker pool, without discarding healthy price data.
  let sweeping = false;
  setInterval(() => {
    if (sweeping) return;
    sweeping = true;
    const now = Date.now();
    const dead = [];
    for (const [sym, entry] of Object.entries(entries)) {
      const session = chartSession(entry.chart.infos, entry.requestedSession, entry.sessionError);
      if (entry.requestedSession === '24h' && session.resolved && session.resolved !== '24h') continue;
      const bar = entry.requestedSession !== 'extended' && !session.accepted ? null : state[sym].bar;
      const why = chartRetryReason(entry, bar, now, READY_GRACE_MS);
      if (why) dead.push([sym, why]);
    }
    (async () => {
      try {
        for (const [sym, why] of dead) {
          await rebuildChart(sym, why);
          await sleep(REBUILD_STAGGER_MS);
        }
      } finally {
        sweeping = false;
      }
    })();
  }, INSPECT_INTERVAL_MS);

  // 心跳
  setInterval(() => {
    process.stdout.write(JSON.stringify({ type: 'heartbeat', ts: Date.now() / 1000 }) + '\n');
  }, HEARTBEAT_MS);

  const defaultCount = args.symbols.filter(symbol => defaultSessionSymbols.has(symbol)).length;
  console.error(`daemon K线订阅已发起: ${args.symbols.length} 个标的（1m ${marketSession}: ${args.symbols.length - defaultCount}，默认时段: ${defaultCount}）；0 个 TV 指标订阅；PineTS 本地计算`);
}

main().catch((e) => {
  console.error('FATAL:', e.message || e);
  process.exit(1);
});

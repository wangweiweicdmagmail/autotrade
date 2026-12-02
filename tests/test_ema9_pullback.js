'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {createCalculator, getDefinition} = require('../service/pinets_runtime');
const version = require('../package-lock.json').packages['node_modules/pinets'].version;
const start = Date.parse('2026-11-24T14:30:00Z') / 1000;
const base = Array.from({length: 45}, (_, i) => ({time: start + i * 300,
  open: 100, high: 101, low: 99, close: 100, volume: 1000}));
const frame = (bars, pricescale=100) => ({symbol:'NASDAQ:QQQ', bars,
  metadata:{timezone:'America/New_York', minmove:1, pricescale, session:'regular'}});
const calculate = inputs => createCalculator(getDefinition('e9pb'), {version, inputs});
const bar = changes => ({...base.at(-1), ...changes});

test('EMA9 pullback publishes two Pine plans, actual EMA9 and current ATR14 times two', async () => {
  for (const side of [1, -1]) {
    const current = bar({open:100, close:100-side, high:side===1?101:102, low:side===1?98:99});
    const row = (await calculate({displaySide:side===1?'Long':'Short'})(frame([...base.slice(0,-1),current]))).at(-1);
    assert.equal(row.ema_9, 100-side*.2);
    assert.ok(Math.abs(row.atr - (13*2+3)/14) < 1e-10);
    assert.equal(row.entry_price,current.close);
    assert.ok(Math.abs(row.long_stop-(current.close-2*row.atr))<=.005001);
    assert.ok(Math.abs(row.short_stop-(current.close+2*row.atr))<=.005001);
    assert.equal(row.direction,side);
    assert.equal(row.entry_signal,1);
    assert.equal(row.long_signal,side===1?1:0);
    assert.equal(row.short_signal,side===-1?1:0);
    assert.equal(row.long_direction,1);
    assert.equal(row.short_direction,-1);
  }
});

test('EMA9 signals wait for warm-up, a valid tick-rounded stop and price at the line', async () => {
  const calc=calculate({});
  assert.equal((await calc(frame(base.slice(0,8)))).at(-1).entry_signal,0);
  const flat=base.map(b=>({...b,high:100,low:100}));
  assert.equal((await calc(frame(flat))).at(-1).entry_signal,0);
  const tiny=base.map(b=>({...b,high:100.0001,low:99.9999}));
  const rounded=(await calc(frame(tiny))).at(-1);
  assert.equal(rounded.long_stop,rounded.entry_price);
  assert.equal(rounded.long_signal,0);assert.equal(rounded.short_signal,0);
  const outside=[...base.slice(0,-1),bar({open:102,high:103,low:101.5,close:102.5})];
  const missed=(await calc(frame(outside))).at(-1);
  assert.equal(missed.long_signal,0);assert.equal(missed.short_signal,0);
  const huge=[...base.slice(0,-1),bar({high:1000,low:99,close:100})];
  const invalid=(await calc(frame(huge))).at(-1);
  assert.ok(invalid.long_stop<0);
  assert.equal(invalid.long_signal,0);assert.equal(invalid.short_signal,1);
});

test('live touch and bounce do not replay an old wick; incremental confirmation matches batch', async () => {
  for (const side of [1,-1]) {
    const calc=calculate({});
    const field=side===1?'long_signal':'short_signal';
    const away=bar({open:100,high:102,low:98,close:100+side*.7});
    const input=frame([...base.slice(0,-1),away]);
    const session=await calc.open(input);
    assert.equal(session.read().at(-1)[field],0);
    const previous=session.read().at(-2);
    const touched={...away,close:100-side*.2};
    assert.equal((await session.replaceLast(touched)).at(-1)[field],1);
    const bounced={...away,close:100+side*.8};
    const output=await session.replaceLast(bounced);
    assert.equal(output.at(-1)[field],0);
    assert.deepEqual(output.at(-2),previous);
    const next={...bounced,time:bounced.time+300,open:bounced.close,close:100-side*.1};
    const nextInput=frame([...base.slice(0,-1),bounced,next]);
    const advanced=await session.advance(nextInput.bars,2);
    const expected=await calc(nextInput,{tail:2});
    assert.deepEqual(advanced,expected);
    const prefix=await calc(frame(nextInput.bars.slice(0,-1)));
    assert.deepEqual(prefix, (await calc(nextInput)).slice(0,-1));
  }
});

test('start and backtest UI carry the selected direction through preview and submission', async () => {
  const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
  let options;
  const requests=[],prompts=[];
  const symbol='NASDAQ:QQQ';
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../console/static/app.js'),'utf8'),{
    Vue:{createApp(value){options=value;return {use(){return {mount(){}};}};}},ElementPlus:{},
    fetch:async (url,request)=>{
      const body=JSON.parse(request.body);requests.push({url,body});
      return {ok:true,json:async()=>url.endsWith('/preview')?
        {model:'EMA9回踩 · 2ATR',symbols:[symbol],directions:{[symbol]:body.params.direction},risk:body.params.initial_risk_usd,
          quote_readiness:{version:1,state:'ready',rows:[{symbol,price:102.25,price_time:1800000000}]}}:
        {started:[symbol],skipped:[],done:true}};
    },
  });
  for(const direction of [1,-1]){
    const ui={...options.methods,autoModels:[{id:'ema9_pullback',manual_direction:true}],
      demoMode:false,autoModel:'ema9_pullback',autoInstanceId:'test',autoSymbols:symbol,autoDirection:direction,
      status:{risk_per_trade_usd:500,entry_risk_override_version:1},autoRiskBudget:20,
      tradeHeaders:()=>({}),$confirm:async message=>prompts.push(message),
      $message:{success(){},error(message){throw Error(message);}},
      wbModel:'ema9_pullback',wbSelectedModel:{manual_direction:true},wbDirection:direction,wb:null,
      wbSymbol:symbol,wbDay:'2026-11-24',wbStartTime:'09:45',wbRiskUsd:20,wbEquity:100000};
    await ui.startAuto();
    const [preview,start]=requests.slice(-2);
    assert.equal(preview.url,'/api/auto/start/preview');assert.equal(start.url,'/api/auto/start');
    assert.equal(preview.body.params.direction,direction);assert.equal(start.body.params.direction,direction);
    assert.equal(preview.body.params.initial_risk_usd,20);assert.equal(start.body.params.initial_risk_usd,20);
    assert.equal(start.body.confirmed_directions[symbol],direction);
    assert.match(prompts.at(-1),/方向由你指定并锁定/);
    assert.match(prompts.at(-1),/实时报价已就绪.*102.25/);
    await ui.wbRun();
    assert.equal(requests.at(-1).url,'/api/bt/run');
    assert.equal(requests.at(-1).body.params.direction,direction);
    assert.equal(requests.at(-1).body.params.initial_risk_usd,20);
  }
});

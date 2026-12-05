const assert=require('node:assert/strict');
const {createMinuteIndicators}=require(process.cwd()+'/service/minute_indicators');
const {createQuotePriceEvents}=require(process.cwd()+'/service/quote_execution');
const symbol='NASDAQ:QQQ',t=Date.parse('2026-12-04T14:30:00Z')/1000;
const infos={timezone:'America/New_York',minmov:1,pricescale:100,subsession_id:'extended'};
const sess={requested:'extended',resolved:'extended',accepted:true};
(async()=>{for(const side of [1,-1]){
 const bars=Array.from({length:45},(_,i)=>({time:t+i*300,open:100,high:101,low:99,close:100,volume:100}));
 bars[44].close=100+side;
 const current={time:bars.at(-1).time+300,open:100+side*.8,high:102,low:98,close:100+side*.8,volume:100};
 const full=[...bars,current],results=[],errors=[];
 const adapter=createMinuteIndicators({minBars:10,workers:1,indicatorKeys:['e9pb'],onResult:(_s,r)=>results.push(r),onError:(...r)=>errors.push(r)});
 const wait=async n=>{for(let i=0;i<500&&results.length<n&&!errors.length;i++)await new Promise(r=>setTimeout(r,10));if(results.length<n)throw Error(JSON.stringify(errors));};
 try{
 const raw={bar:current,bar_c:bars.at(-1),confirmed_through:current.time+60};
 adapter.observe(symbol,[...full].reverse(),infos,raw);await wait(1);
 const read=r=>{const out=adapter.snapshot(symbol,r).outputs.e9pb?.[0];return {...r,e9pb:out};};
 const ready=read(raw),target=ready.e9pb.quote_touch_price;
 const records=[],stream=createQuotePriceEvents(e=>{if(e.model==='ema9_pullback')records.push(e);});
 const before={price:target+side*.2,price_time:current.time+119.9,observed_at:current.time+119.9};
 stream.observe(symbol,ready,before,null,sess);
 const changed={...current,close:100+side*.7,volume:200},nextRaw={...raw,bar:changed,confirmed_through:current.time+120};
 adapter.observe(symbol,[...bars,changed].reverse(),infos,nextRaw);
 const gap=read(nextRaw);
 const touch={price:target-side*.01,price_time:current.time+120.01,observed_at:current.time+120.01};
 stream.observe(symbol,gap,touch,before,sess);
 await wait(2);
 const restored=read(nextRaw),bounce={price:target+side*.2,price_time:current.time+120.1,observed_at:current.time+120.1};
 stream.observe(symbol,restored,bounce,touch,sess);
 const {executionView}=require(process.cwd()+'/service/quote_execution');
 const positive=executionView(ready,touch,before).e9pb[side===1?'long_signal':'short_signal'];
 const observed=records.filter(r=>r.type==='pine_price_event').map(r=>r.output[side===1?'long_signal':'short_signal']);
 assert.equal(positive,1);assert.ok(!gap.e9pb);assert.equal(restored.e9pb.quote_touch_price,target);assert.deepEqual(observed,[0,0]);
 console.log(JSON.stringify({control_touch_signal:positive,side,target,before_ready:!!ready.e9pb,during_compute_ready:!!gap.e9pb,after_ready:!!restored.e9pb,target_unchanged:restored.e9pb.quote_touch_price===target,signals:records.filter(r=>r.type==='pine_price_event').map(r=>r.output[side===1?'long_signal':'short_signal'])}));
 }finally{await adapter.close();}
}})().catch(e=>{console.error(e);process.exitCode=1;});

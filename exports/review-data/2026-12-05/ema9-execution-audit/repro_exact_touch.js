// Audit of the current numerical boundary; synthetic PineTS bars, no network.
const assert=require('node:assert/strict');
const {createCalculator,getDefinition}=require(process.cwd()+'/service/pinets_runtime');
const {executionView}=require(process.cwd()+'/service/quote_execution');
const version=require(process.cwd()+'/package-lock.json').packages['node_modules/pinets'].version;
(async()=>{for(const side of [1,-1]){
 const t=Date.parse('2026-12-04T14:30:00Z')/1000;
 const bars=Array.from({length:45},(_,i)=>({time:t+i*300,open:100,high:101,low:99,close:100,volume:100}));
 bars[44].close=100+side*.5;const current={...bars[44],time:bars[44].time+300};
 const rows=await createCalculator(getDefinition('e9pb'),{version})({symbol:'NASDAQ:QQQ',metadata:{timezone:'America/New_York',minmove:1,pricescale:100,session:'extended'},bars:[...bars,current]});
 const plan=rows.at(-1),price=100+side*.2,target=plan.quote_touch_price;
 const before={price:price+side*.1,price_time:current.time+1};
 const q={price,price_time:current.time+2,observed_at:current.time+2};
 const field=side===1?'long_signal':'short_signal';
 const observed=executionView({bar:current,e9pb:plan},q,before).e9pb[field];
 const control=executionView({bar:current,e9pb:plan},{...q,price:price-side*.01},before).e9pb[field];
 assert(Math.abs(target-price)<1e-10);assert.notEqual(target,price);
 assert.equal(observed,0);assert.equal(control,1);
 console.log(JSON.stringify({side,target:target.toPrecision(18),quote:price.toPrecision(18),difference:target-price,exact_touch_signal:observed,one_cent_beyond_signal:control}));
}})().catch(e=>{console.error(e);process.exitCode=1;});

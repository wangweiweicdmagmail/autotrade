'use strict';
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const OPEN=Date.parse('2026-12-02T14:30:00Z')/1000;
const metadata={timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'};
const candle=(time,close,high=close+.2,low=close-.2)=>({time,open:close,high,low,close,volume:100});
function candles(price=105,count=20){return [candle(OPEN-86400,100),candle(OPEN-19800,100,110,90),candle(OPEN-60,100),
 ...Array.from({length:count},(_,i)=>candle(OPEN+i*60,price+i/10))];}
async function fixture({asOf=OPEN+1200,unavailable=false}={}){
 const series={},openingPositions={},stConsistency={},dcBreakout={},premarketPositions={};
 for(const [symbol,price] of [['NASDAQ:AAA',120],['NASDAQ:BBB',80]]){
  let bars=candles(price,(asOf-OPEN)/60);
  if(unavailable&&symbol==='NASDAQ:BBB')bars=bars.filter(b=>b.time<OPEN-19800||b.time>=OPEN);
  const data={symbol,metadata,bars,daily:[]};
  for(const [key,output] of [['opening_position',openingPositions],['st_consistency',stConsistency],['dc_breakout',dcBreakout],['premarket_position',premarketPositions]])
   output[symbol]=(await createCalculator(getDefinition(key),{version:require('../package.json').dependencies.pinets})(data,{tail:1})).at(-1);
  series[symbol]=calculateSeries(symbol,bars,asOf,[],{marketSession:'extended'});
 }
 // DC needs 60 historical bars; its standalone tests cover that model. This
 // fixture tests adding the new observer without revising the two old boards.
 return buildFrame(series,Object.keys(series),asOf+11,{}, {marketSession:'extended',openingPositions,stConsistency,premarketPositions});
}
module.exports={OPEN,metadata,candle,candles,fixture};
if(require.main===module)fixture({unavailable:process.argv.includes('--unavailable')}).then(f=>process.stdout.write(JSON.stringify(f))).catch(e=>{process.stderr.write(e.stack);process.exitCode=1;});

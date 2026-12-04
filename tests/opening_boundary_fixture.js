'use strict';
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {OPEN,metadata,candle}=require('./premarket_ranking_fixture');
async function fixture({asOf=OPEN+1200}={}){
 const series={},openingPositions={};
 for(const [symbol,price] of [['NASDAQ:AAA',110],['NASDAQ:BBB',90],['NASDAQ:CCC',100]]){
  const bars=[candle(OPEN-86400,100),candle(OPEN-19800,100,110,90),
   ...Array.from({length:(asOf-OPEN)/60},(_,i)=>candle(OPEN+i*60,i<15?100:price,i===0?110:(i<15?100:price),i===0?90:(i<15?100:price)))];
  openingPositions[symbol]=(await createCalculator(getDefinition('opening_position'),{version:require('../package.json').dependencies.pinets})({symbol,metadata,bars,daily:[]},{tail:1})).at(-1);
  series[symbol]=calculateSeries(symbol,bars,asOf,[],{marketSession:'extended'});
 }
 return buildFrame(series,Object.keys(series),asOf+11,{}, {marketSession:'extended',openingPositions});
}
module.exports={fixture};
if(require.main===module)fixture().then(f=>process.stdout.write(JSON.stringify(f))).catch(e=>{process.stderr.write(e.stack);process.exitCode=1;});

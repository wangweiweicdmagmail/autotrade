'use strict';
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {fiveMinutes}=require('../service/minute_candles');
const {ema9Evidence}=require('../service/ema_vwap_ranking');
const {OPEN,metadata,candle}=require('./premarket_ranking_fixture');
function candles(sign=1,count=40){return [candle(OPEN-86400,100),
 ...Array.from({length:330},(_,i)=>candle(OPEN-19800+i*60,100+Math.sin(i/15))),
 ...Array.from({length:count},(_,i)=>candle(OPEN+i*60,100+sign*i*.2))];}
async function fixture({asOf=OPEN+2400}={}){
 const series={},openingPositions={},ema9Five={},datasets={};
 for(const [symbol,sign] of [['NASDAQ:AAA',1],['NASDAQ:BBB',-1],['NASDAQ:CCC',.1]]){
  const bars=candles(sign,(asOf-OPEN)/60),data={symbol,metadata,bars,daily:[]};datasets[symbol]=data;
  openingPositions[symbol]=(await createCalculator(getDefinition('opening_position'),{version:require('../package.json').dependencies.pinets})(data,{tail:1})).at(-1);
  const five=fiveMinutes(bars).filter(b=>b.time+300<=asOf);
  const outputs=await createCalculator(getDefinition('e9pb'),{version:require('../package.json').dependencies.pinets})({...data,bars:five});
  ema9Five[symbol]=ema9Evidence(outputs,five,metadata.session,asOf);
  series[symbol]=calculateSeries(symbol,bars,asOf,[],{marketSession:metadata.session});
 }
 const frame=buildFrame(series,Object.keys(series),asOf+11,{}, {marketSession:metadata.session,openingPositions,ema9Five});
 return {frame,datasets,ema9Five};
}
module.exports={OPEN,metadata,candles,fixture};
if(require.main===module)fixture().then(r=>process.stdout.write(JSON.stringify(r.frame))).catch(e=>{process.stderr.write(e.stack);process.exitCode=1;});

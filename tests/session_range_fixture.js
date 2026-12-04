'use strict';
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const {fiveMinutes}=require('../service/minute_candles');
const {ema9Evidence}=require('../service/ema_vwap_ranking');
const {rankingInput}=require('../service/ranking_session');
const {OPEN,metadata,candle}=require('./premarket_ranking_fixture');
async function fixture({asOf=OPEN+900,missingPremarket=false,missingMinute=false,includeLate=false}={}){
 const series={},outputs=Object.fromEntries(['opening_position','st_consistency','dc_breakout','premarket_position'].map(k=>[k,{}]));
 const ema9Five={},datasets={};
 for(const [symbol,sign] of [['NASDAQ:AAA',1],['NASDAQ:BBB',-1],['NASDAQ:CCC',.1]]){
  let bars=[...Array.from({length:80},(_,i)=>candle(OPEN-86400+i*60,100)),...Array.from({length:330},(_,i)=>candle(OPEN-19800+i*60,100+sign*i*.01)),
   ...Array.from({length:Math.max(0,Math.ceil((asOf-OPEN)/60))},(_,i)=>candle(OPEN+i*60,100+sign*i*.3))];
  if(missingPremarket&&symbol==='NASDAQ:CCC')bars=bars.filter(b=>b.time<OPEN-19800||b.time>=OPEN);
  if(missingMinute&&symbol==='NASDAQ:CCC')bars=bars.filter(b=>b.time!==OPEN+420);
  if(includeLate)bars.push(candle(asOf+60,900));
  datasets[symbol]={symbol,metadata,bars,daily:[]};
  const minute=rankingInput(bars,asOf,{publicationSeconds:300,includePremarket:true});
  for(const key of Object.keys(outputs)){if(key==='opening_position'&&!minute.some(b=>b.time>=OPEN))continue;outputs[key][symbol]=(await createCalculator(getDefinition(key),{version:require('../package.json').dependencies.pinets})(
   {symbol,metadata,bars:key==='opening_position'?minute.filter(b=>b.time>=OPEN):minute,daily:[]},{tail:1})).at(-1);}
  const five=fiveMinutes(minute).filter(b=>b.time+300<=asOf);
  const ema=await createCalculator(getDefinition('e9pb'),{version:require('../package.json').dependencies.pinets})({symbol,metadata,bars:five,daily:[]});
  ema9Five[symbol]=ema9Evidence(ema,five,'extended',five.at(-1).time+300);
  series[symbol]=calculateSeries(symbol,minute,asOf,[],{marketSession:'extended'});
 }
 const frame=buildFrame(series,Object.keys(series),asOf+11,{}, {marketSession:'extended',
  openingPositions:outputs.opening_position,stConsistency:outputs.st_consistency,dcBreakout:outputs.dc_breakout,
  premarketPositions:outputs.premarket_position,ema9Five,adaptiveRanking:true});
 return {frame,datasets,outputs,ema9Five};
}
async function staggeredFixture(){
 const old=await fixture({asOf:OPEN+900}),next=await fixture({asOf:OPEN+1200});
 const symbols=Object.keys(next.frame.series),series={},outputs=Object.fromEntries(Object.keys(next.outputs).map(k=>[k,{}])),ema9Five={};
 for(const symbol of symbols){
  const source=symbol===symbols[0]?next:old;series[symbol]=source.frame.series[symbol];
  for(const key of Object.keys(outputs))outputs[key][symbol]=source.outputs[key][symbol];
  ema9Five[symbol]=source.ema9Five[symbol];
 }
 return {frame:buildFrame(series,symbols,OPEN+1211,{}, {marketSession:'extended',adaptiveRanking:true,
  openingPositions:outputs.opening_position,stConsistency:outputs.st_consistency,dcBreakout:outputs.dc_breakout,
  premarketPositions:outputs.premarket_position,ema9Five})};
}
module.exports={fixture,staggeredFixture,OPEN};
if(require.main===module)(process.argv.includes('--staggered')?staggeredFixture():fixture({asOf:OPEN+Number(process.argv[2]||900),missingPremarket:process.argv.includes('--missing-premarket')}))
 .then(r=>process.stdout.write(JSON.stringify(r.frame))).catch(e=>{process.stderr.write(e.stack);process.exitCode=1;});

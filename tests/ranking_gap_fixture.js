 'use strict';
const {createCalculator,getDefinition}=require('../service/pinets_runtime');
const {calculateSeries,buildFrame}=require('../service/market_rhythm');
const open=Date.parse('2026-11-27T14:30:00Z')/1000,at=open+3600;
const good='NASDAQ:GOOD',short='NASDAQ:SHORT',bad='NASDAQ:GAP',reference='AMEX:XLU';
async function frames(){
 const calculators=Object.fromEntries(['opening_position','st_consistency','dc_breakout'].map(key=>[key,createCalculator(getDefinition(key),{version:require('../package.json').dependencies.pinets})]));
 const datasets={},outputs={opening_position:{},st_consistency:{},dc_breakout:{}};
 const candle=(time,p)=>({time,open:p,high:p+.4,low:p-.4,close:p+.1,volume:100});
 for(const symbol of [good,short,bad,reference]){
  const sign=symbol===short?-1:1;
  const bars=[...Array.from({length:70},(_,i)=>candle(open-19800+i*60,100)),...Array.from({length:60},(_,i)=>candle(open+i*60,110+sign*i*.1))];
  if(symbol===bad||symbol===reference)bars.splice(bars.findIndex(b=>b.time===open+23*60),1);
  datasets[symbol]={symbol,bars,metadata:{timezone:'America/New_York',minmove:1,pricescale:100,type:'stock',session:'extended'}};
  for(const [key,calc] of Object.entries(calculators))outputs[key][symbol]=(await calc(datasets[symbol],{tail:1})).at(-1);
 }
 const make=(time=at)=>buildFrame(Object.fromEntries(Object.entries(datasets).map(([s,d])=>[s,calculateSeries(s,d.bars,time)])),Object.keys(datasets),time,{},
  {openingPositions:outputs.opening_position,stConsistency:outputs.st_consistency,dcBreakout:outputs.dc_breakout});
 return {frame:make(),datasets,outputs,make,open,at,good,short,bad,reference};
}
module.exports={frames,open,at,good,short,bad,reference};
if(require.main===module)frames().then(r=>process.stdout.write(JSON.stringify(r.frame))).catch(e=>{console.error(e);process.exitCode=1;});

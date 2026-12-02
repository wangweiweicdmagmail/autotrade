'use strict';
// Diagnostic feature comparison only; it does not define or deploy a new score.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {prepareFive}=require('./replay.cjs');
function diagnose(relative='inputs'){
  const dir=path.join(__dirname,relative),source=JSON.parse(fs.readFileSync(path.join(dir,'rhythm.json')));
  const five=prepareFive(JSON.parse(fs.readFileSync(path.join(dir,'five-minute.json')))),rows=[];
  for(const [symbol,bars]of Object.entries(five)){
    const closed=bars.filter(b=>b.known_at<=source.as_of),b=closed.at(-1),p=closed.at(-2),p3=closed.at(-4);
    if(!b||!p3||!Number.isFinite(b.ema9)||!(b.atr>0))continue;
    const d=Math.sign(b.ema9-p.ema9),success=n=>closed.length>=n?closed.slice(-n).filter(q=>d*(q.close-q.ema9)>0).length/n:null;
    let streak=0;for(const q of closed.toReversed()){if(d*(q.close-q.ema9)<=0)break;streak++;}
    const slope1=(b.ema9-p.ema9)/b.atr,bias=(b.close-b.ema9)/b.atr;
    assert(Math.abs(bias-4*slope1)<1e-8);
    rows.push({symbol,confirmed_at:b.known_at,current:Math.floor(source.as_of/300)*300===b.known_at,
      direction:d,slope1_atr:slope1,slope3_atr_per_bar:(b.ema9-p3.ema9)/(3*b.atr),bias_atr:bias,
      bias_pct:100*(b.close/b.ema9-1),same_side6:success(6),same_side20:success(20),consecutive_same_side:streak,
      old_raw_rank:source.ranks.find(r=>r.symbol===symbol)?.rank??null});
  }
  rows.sort((a,b)=>Math.abs(b.slope1_atr)-Math.abs(a.slope1_atr)||a.symbol.localeCompare(b.symbol));rows.forEach((r,i)=>r.abs_slope1_rank=i+1);
  const output={as_of:source.as_of,day:source.day,source:relative,classification:'Each historic closed5m close compared with its own causal EMA9; equality is not a success. Not trade win rate.',
    relation:'EMA9 alpha=0.2. C_t-EMA_t=4*(EMA_t-EMA_(t-1)); same ATR normalization preserves exact dependence. Do not double-score these features.',rows};
  fs.writeFileSync(path.join(dir,'ema9-diagnostics.json'),JSON.stringify(output,null,2)+'\n');
  console.log(relative,JSON.stringify({as_of:source.as_of,rows:rows.filter(r=>['NASDAQ:NVDA','NASDAQ:NFLX'].includes(r.symbol))}));
  return output;
}
diagnose('inputs');diagnose('current-check');

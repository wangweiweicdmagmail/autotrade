'use strict';
// Isolated, read-only historical collection. No studies, runtime or broker imports.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const root = process.cwd();
const TradingView = require(path.join(root, 'node_modules/@mathieuc/tradingview'));
const {createMarketClient} = require(path.join(root, 'service/tv_market_proxy'));
const dir = __dirname;
const request = JSON.parse(fs.readFileSync(path.join(dir, 'request.json')));
const credentials = JSON.parse(fs.readFileSync(path.join(root, 'service/creds.json')));
fs.mkdirSync(path.join(dir, 'raw'), {recursive:true});
const jobs = request.symbols.flatMap(symbol => request.intervals.map(interval => ({symbol, interval})));
const verifyRegular = process.argv.includes('--verify-regular');
const selected = verifyRegular
  ? JSON.parse(fs.readFileSync(path.join(dir,'cache-audit.json'))).series.filter(s => s.interval===1 && !s.rth_complete).map(s=>({symbol:s.symbol,interval:1,session:'regular'}))
  : process.argv[2] ? jobs.filter(j => j.symbol === process.argv[2]) : jobs;
const manifestName = verifyRegular ? 'regular-verification-manifest.json' : 'acquisition-manifest.json';
if (verifyRegular) fs.mkdirSync(path.join(dir,'regular-check'),{recursive:true});
const manifest = {request, started_at:new Date().toISOString(), results:[]};
let client, closed = false;
const pending = new Set();
function atomic(file, data) {
  fs.writeFileSync(file + '.tmp', JSON.stringify(data));
  fs.renameSync(file + '.tmp', file);
}
function validate(payload, symbol, interval) {
  if (payload.symbol !== symbol || payload.interval !== interval || payload.date !== request.date) throw Error('cache identity mismatch');
  const {bars, metadata} = payload;
  if (payload.requested_session === '24h' && metadata.subsession_id !== '24h') throw Error(`24h not confirmed: ${metadata.subsession_id}`);
  if (payload.requested_session === 'regular' && metadata.subsession_id !== 'regular') throw Error(`regular not confirmed: ${metadata.subsession_id}`);
  if (!bars.length || bars[0].time > request.start) throw Error('history does not reach calendar-day start');
  let previous = -1;
  for (const b of bars) {
    if (![b.time,b.open,b.high,b.low,b.close,b.volume].every(Number.isFinite) || b.time <= previous || b.time % (interval*60) || b.time > request.cutoff || b.low <= 0 || b.low > Math.min(b.open,b.close) || b.high < Math.max(b.open,b.close) || b.high < b.low || b.volume < 0) throw Error('invalid OHLCV or timestamp');
    previous = b.time;
  }
  if (!bars.some(b => b.time >= request.start && b.time < request.cutoff)) throw Error('no target-day bars');
}
async function fetch(job) {
  const {symbol, interval} = job;
  const filename = `${job.session==='regular'?'regular-check':'raw'}/${symbol.replace(':','_')}_${interval}m.json`;
  const file = path.join(dir, filename);
  if (fs.existsSync(file)) {
    const cached = JSON.parse(fs.readFileSync(file));
    validate(cached, symbol, interval);
    return {symbol,interval,file:filename,status:'cached',bars:cached.bars.length};
  }
  const chart = new client.Session.Chart();
  const started = Date.now();
  let timer, settle, rejectPending;
  try {
    const payload = await new Promise((resolve,reject) => {
      function fail(message) { clearTimeout(timer); clearTimeout(settle); pending.delete(rejectPending); reject(Error(message)); }
      rejectPending = fail;
      pending.add(fail);
      timer = setTimeout(() => fail('historical bars timeout'), 30000);
      chart.onError((...args) => fail(args.map(String).join(' ')));
      chart.onUpdate(changes => {
        if (!changes.includes('$prices') || !chart.periods.length) return;
        clearTimeout(settle);
        settle = setTimeout(() => {
          try {
            const payload = {
              symbol, interval, date:request.date, source:'TradingView native OHLCV',
              requested_session:job.session || (request.default_session_symbols.includes(symbol) ? 'default' : '24h'),
              adjustment:'splits', fetched_at:new Date().toISOString(),
              request_range:request.ranges[interval], request_cutoff:request.cutoff,
              completion:'price update settled 800ms; calendar coverage checked, no imputation',
              elapsed_ms:Date.now()-started, metadata:chart.infos,
              bars:chart.periods.map(b => ({time:b.time,open:b.open,high:b.max,low:b.min,close:b.close,volume:b.volume})).sort((a,b)=>a.time-b.time),
            };
            validate(payload, symbol, interval);
            clearTimeout(timer); pending.delete(fail); resolve(payload);
          } catch (e) { fail(e.message); }
        }, 800);
      });
      const options = {timeframe:String(interval), range:request.ranges[interval], to:request.cutoff, adjustment:'splits'};
      if (job.session) options.session=job.session;
      else if (!request.default_session_symbols.includes(symbol)) options.session = '24h';
      chart.setMarket(symbol, options);
    });
    atomic(file, payload);
    return {symbol,interval,file:filename,status:'downloaded',bars:payload.bars.length,elapsed_ms:payload.elapsed_ms,sha256:crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')};
  } finally {clearTimeout(timer); clearTimeout(settle); pending.delete(rejectPending); chart.delete();}
}
async function main() {
  client = await createMarketClient(TradingView, credentials);
  client.onError(() => {for (const fail of [...pending]) fail('historical connection error');});
  client.onDisconnected(() => {closed = true; for (const fail of [...pending]) fail('historical connection disconnected');});
  let index = 0;
  async function worker() {
    while (index < selected.length && !closed) {
      const job = selected[index++];
      let result;
      for (let attempt=1; attempt<=2; attempt++) {
        try {result = await fetch(job); break;}
        catch(e) {result={...job,status:'error',error:e.message,attempt}; if (closed) break;}
      }
      manifest.results.push(result);
      atomic(path.join(dir,manifestName), manifest);
      console.log(JSON.stringify({done:manifest.results.length,total:selected.length,...result}));
    }
  }
  try {await Promise.all([worker(), worker()]);}
  finally {manifest.finished_at=new Date().toISOString(); atomic(path.join(dir,manifestName),manifest); await client.end();}
  if (manifest.results.length !== selected.length || manifest.results.some(r=>r.status==='error')) process.exitCode=1;
}
main().catch(e => {console.error(e.message); process.exitCode=1; if(client) client.end();});

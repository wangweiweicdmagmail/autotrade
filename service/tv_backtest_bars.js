'use strict';
// One read-only historical chart. This process never creates TradingView studies.
const fs = require('node:fs');
const path = require('node:path');
const TradingView = require('@mathieuc/tradingview');
const {chartSession}=require('./chart_snapshot');

async function fetchBars(symbol, range, cutoff, creds, session=require('./market_session').STOCK_SESSION) {
  const {createMarketClient}=require('./tv_market_proxy');
  const {fetchDataset}=require('./history_bars');
  const client=await createMarketClient(TradingView,creds);
  try {return await fetchDataset(client,symbol,{timeframe:'5',range,to:cutoff,session});}
  finally {await client.end();}
}

async function main() {
  const [symbol, count, anchor, session=require('./market_session').STOCK_SESSION] = process.argv.slice(2);
  const range = Number(count);
  const cutoff = Number(anchor);
  if (!/^[A-Z0-9_]+:[A-Z0-9_.!\-]+$/.test(symbol || '') ||
      !Number.isSafeInteger(range) || range < 1 || range > 5001 ||
      !Number.isSafeInteger(cutoff) || cutoff <= 0 || !['regular','extended','24h','default'].includes(session)) throw new Error('历史 K 线请求参数无效');
  let creds;
  try {
    creds = JSON.parse(fs.readFileSync(path.join(__dirname, 'creds.json'), 'utf8'));
  } catch {
    throw new Error('缺少可用的 TradingView 登录凭据');
  }
  if (!creds.sessionid || !creds.sessionid_sign) throw new Error('TradingView 登录凭据不完整');
  const data = await fetchBars(symbol, range, cutoff, creds,session);
  process.stdout.write(JSON.stringify(data));
}

main().catch(error => {
  process.stderr.write(String(error.message) + '\n');
  process.exitCode = 1;
});

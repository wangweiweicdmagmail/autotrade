'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { loadPineModels, outputFromPeriod } = require('./pine_models');

const versions = {
  ema9_touch: '1.0', premarket_position: '1.1',
  e9: '13.0', e9pb: '2.1', e20: '1.1', e7v2: '3.1', golden: '1.1', trend: '28.0', fvg: '7.0',
  smart: '1.0', attack: '18.1', vwap_pullback: '1.3', opening_position: '2.0', st_consistency: '1.0', dc_breakout: '2.0',
};
const sourceFiles = { ema9_touch:'ema9-touch-alert.pine', premarket_position: 'premarket-range-position.pine', dc_breakout: 'dc-breakout-count-1m.pine', st_consistency: 'st-direction-count-1m.pine', e9pb: 'ema9-pullback-2atr.pine', opening_position: 'opening-range-position.pine', golden: 'large-candle-retracement.pine', vwap_pullback: 'vwap-outer-pullback-1m.pine' };
const supplementalPlots = {
  ema9_touch:{ema9:'EMA_9',touch:'Touch_EMA9',reference_direction:'Reference_Direction',price:'Touch_Price'},
  premarket_position: {position:'Premarket_Position',high:'Premarket_High',low:'Premarket_Low',midpoint:'Premarket_Midpoint',
    width:'Premarket_Width',bars:'Premarket_Bars',start:'Premarket_Start',end:'Premarket_End',history_ready:'Premarket_History_Ready',
    status:'Premarket_Status',ready:'Range_Ready',direction:'Position_Direction',entry_signal:'Entry_Signal',execution_direction:'Direction',
    entry_price:'Entry_Price',long_stop:'Long_Stop',short_stop:'Short_Stop',atr:'ATR'},
  dc_breakout: {ready:'DC_Ready',direction:'DC_Direction',up_count:'DC_Up_Count',down_count:'DC_Down_Count',
    upper:'DC_Upper',lower:'DC_Lower',midpoint:'DC_Midpoint',position:'DC_Close_Position',up_run:'DC_Up_Run',down_run:'DC_Down_Run',
    last_up:'DC_Last_Up',last_down:'DC_Last_Down',first_up:'DC_First_Up',first_down:'DC_First_Down',
    opening_start:'Session_Opening',window_start:'DC_Window_Start',window_bars:'DC_Window_Bars',length:'DC_Length',window_minutes:'DC_Window_Minutes',
    entry_signal:'Entry_Signal',execution_direction:'Direction',entry_price:'Entry_Price',long_stop:'Long_Stop',short_stop:'Short_Stop',atr:'ATR'},
  st_consistency: {signed_count:'ST_Signed_Count',direction:'ST_Direction',price:'ST_Price',count:'ST_Consecutive_Bars',
    streak_start:'ST_Streak_Start',opening_start:'Session_Opening',ready:'Count_Ready',
    entry_signal:'Entry_Signal',execution_direction:'Direction',entry_price:'Entry_Price',long_stop:'Long_Stop',short_stop:'Short_Stop',atr:'ATR'},
  opening_position: {position:'Opening_Range_Position',from_open_position:'Opening_From_Open',range_position:'Opening_Centered_Position',day_open:'Day_Open',opening_high:'Opening_High',opening_low:'Opening_Low',
    width:'Opening_Range_Width',ready:'Range_Ready',direction:'Position_Direction',midpoint:'Opening_Midpoint',
    high_position:'Opening_High_Position',low_position:'Opening_Low_Position',opening_start:'Opening_Start',
    range_confirmed_at:'Range_Confirmed_At',range_bars:'Opening_Range_Bars',
    entry_signal:'Entry_Signal',execution_direction:'Direction',entry_price:'Entry_Price',long_stop:'Long_Stop',short_stop:'Short_Stop',atr:'ATR'},
  trend: {
    EMA_5: 'Ranking_EMA5', Trend_State: 'Trend State', Atr_Value: 'Atr Value', ST_Duration_Bars: 'ST Duration Bars',
    ST_Push_Count: 'ST Push Count', EMA_Fast: 'EMA Fast', EMA_Slow: 'EMA Slow',
    Up_Trend: 'Up Trend', Down_Trend: 'Down Trend',
    Uptrend_Channel: 'Uptrend Channel', Downtrend_Channel: 'Downtrend Channel',
  },
  fvg: {
    STFVG: 'ST同向FVG累积计数', FVG: '最后FVG上沿', FVG_2: '最后FVG下沿',
    KFVG110: '当前K线FVG信号(1涨/-1跌/0无)',
  },
  smart: { Smart_Stop_Long: 'Smart Stop Long', Smart_Stop_Short: 'Smart Stop Short' },
  attack: {
    Bar_Color: 'barcolor#0', plot_1: '盘前高点', _2: '盘前低点',
    K: '开盘前三根K线高点', K_2: '开盘前三根K线低点', Opening3_Distance: 'Opening3_Distance',
  },
};

function getDefinition(id) {
  const model = loadPineModels().find(item => item.id === id || item.realtime_key === id);
  const key = model?.realtime_key ?? id;
  const plots = model?.plots ?? supplementalPlots[key];
  if (!plots || !Object.hasOwn(versions, key)) throw new Error(`未登记的本地指标: ${id}`);
  return {
    key, version: versions[key], model: model ?? (['opening_position','st_consistency','dc_breakout','premarket_position'].includes(key)?{interval_seconds:60}:undefined), plots,
    source: fs.readFileSync(path.join(__dirname, '..', 'indicators', sourceFiles[key] ?? `pinets/${key}.pine`), 'utf8'),
  };
}

function loadRuntime(version) {
  let pinets;
  let installedVersion;
  try {
    const dist = path.dirname(require.resolve('pinets'));
    installedVersion = JSON.parse(fs.readFileSync(path.join(dist, '..', 'package.json'), 'utf8')).version;
    pinets = require('pinets');
  } catch {
    throw new Error('PineTS 加载失败，请在项目目录运行 npm ci');
  }
  if (installedVersion !== version) throw new Error('PineTS 版本与锁文件不一致，请运行 npm ci');
  return pinets;
}

function candles(rows, seconds) {
  let previous = 0;
  return rows.map(({ time, close_time, ...ohlcv }) => {
    if (!Number.isSafeInteger(time) || time <= previous) throw new Error('PineTS 输入 K 线时间重复或乱序');
    previous = time;
    return { ...ohlcv, openTime: time * 1000, closeTime: (close_time ?? time + seconds) * 1000 };
  });
}

function createDatasetProvider({ symbol, metadata, bars, daily }, intervalSeconds) {
  const [prefix, ticker] = symbol.split(':');
  const { timezone, minmove, pricescale } = metadata;
  if (!timezone || !(minmove > 0) || !(pricescale > 0)) throw new Error('PineTS 缺少标的元数据');
  let intraday = candles(bars, intervalSeconds);
  const interval = String(intervalSeconds / 60);
  const dailyBars = daily && candles(daily, 86400);
  function checkSymbol(id) {
    // PineTS can pass the unqualified ticker for request.security(syminfo.tickerid, ...).
    if (![symbol, ticker].includes(id)) throw new Error(`PineTS 请求了未提供的标的: ${id}`);
  }
  return {
    configure() {},
    replaceLast(bar) {
      const [current] = candles([bar], intervalSeconds);
      if (current.openTime !== intraday.at(-1)?.openTime) throw new Error('盘中重算只能替换当前 K 线');
      intraday = [...intraday.slice(0, -1), current];
    },
    append(finalBar, currentBar) {
      const [final, current] = candles([finalBar, currentBar], intervalSeconds);
      if (final.openTime !== intraday.at(-1)?.openTime) throw new Error('换根时缺少上一根最终 K 线');
      intraday = [...intraday.slice(0, -1), final, current];
    },
    async getMarketData(id, timeframe, limit, start, end) {
      checkSymbol(id);
      if (String(timeframe) === interval) return start == null ? intraday : intraday.filter(bar => bar.openTime >= start);
      if (['D', '1D'].includes(timeframe) && dailyBars?.length) {
        // Include the preceding daily bar for [1] under lookahead_on.
        return end == null ? dailyBars : dailyBars.filter(bar => bar.openTime <= end);
      }
      throw new Error(`PineTS 请求了未提供的周期: ${timeframe}`);
    },
    async getSymbolInfo(id) {
      checkSymbol(id);
      return { tickerid: symbol, main_tickerid: symbol, prefix, ticker, timezone,
        minmove, pricescale, mintick: minmove / pricescale, type: metadata.type, session: metadata.session };
    },
  };
}

function plotValue(plot, { value, options }) {
  if (plot === 'barcolor#0') {
    if (options?.color === '#4CAF50') return 0;
    if (options?.color === '#F23645') return 1;
    return null;
  }
  return typeof value === 'boolean' ? Number(value) : value;
}

function createCalculator(definition, { version, source = definition.source, inputs = {} }) {
  const { PineTS, Indicator } = loadRuntime(version);
  // PineTS hoists security calls out of conditional branches. Without a real
  // daily reference, explicitly compile those two references as unavailable;
  // never create a fake daily candle just to initialize the opening range.
  const compiledSource=definition.key==='attack'&&inputs.useDailyRange===false
    ?source.replace(/request\.security\(\s*syminfo\.tickerid,\s*"D",\s*(?:high|low)\[1\],\s*lookahead=barmerge\.lookahead_on\)/g,'float(na)'):source;
  const indicator = new Indicator(compiledSource, inputs);
  function readOutput({ plots }, bars, tail, revised = false) {
    const selected = tail ? bars.slice(-tail) : bars;
    const periods = new Map(selected.map(({ time }) => [time * 1000, { $time: time }]));
    for (const [field,plot] of Object.entries(definition.plots)) {
      const values = plots[plot]?.data;
      if(field.startsWith('quote_')&&!values)continue; // old archived Pine remains replayable, never quote-eligible
      if (!values || (!revised && values.length !== bars.length)) throw new Error(`PineTS 输出不完整: ${plot}`);
      if (revised) {
        let remaining = periods.size;
        for (let i = values.length - 1; i >= 0 && remaining; i--) {
          const point = values[i];
          const row = periods.get(point.time);
          if (!row || Object.hasOwn(row, plot)) continue;
          row[plot] = plotValue(plot, point);
          remaining--;
        }
        if (remaining) throw new Error(`PineTS 盘中输出缺少 K 线: ${plot}`);
        continue;
      }
      const relevant = tail ? values.slice(-tail) : values;
      for (const point of relevant) {
        const row = periods.get(point.time);
        if (!row || Object.hasOwn(row, plot)) throw new Error(`PineTS 输出时间未对齐: ${plot}`);
        row[plot] = plotValue(plot, point);
      }
    }
    return [...periods.values()].map(row => outputFromPeriod(definition, row));
  }
  async function open(dataset) {
    if (definition.key === 'attack' && inputs.useDailyRange !== false && !dataset.daily?.length) throw new Error('5M 进攻区域需要日线');
    const { symbol, bars } = dataset;
    const intervalSeconds = definition.model?.interval_seconds ?? 300;
    const provider = createDatasetProvider(dataset, intervalSeconds);
    const pine = new PineTS(provider, symbol, String(intervalSeconds / 60), bars.length);
    const context = await pine.run(indicator);
    let outputBars = bars;
    let appended = 0;
    return {
      read(tail = 0) { return readOutput(context, outputBars, tail); },
      async replaceLast(bar, tail = 2) {
        provider.replaceLast(bar);
        if (!await pine.updateTail(context)) throw new Error('PineTS 未重算当前 K 线');
        return readOutput(context, outputBars, tail, true);
      },
      async advance(nextBars, tail) {
        // Bound how long a mutable PineTS context is kept across bars.
        if (appended >= 24) throw new Error('PineTS 需要重新预热');
        provider.append(nextBars.at(-2), nextBars.at(-1));
        if (!await pine.updateTail(context)) throw new Error('PineTS 未处理新 K 线');
        outputBars = nextBars;
        appended++;
        return readOutput(context, outputBars, tail, true);
      },
    };
  }
  const calculate = async (dataset, { tail = 0 } = {}) => (await open(dataset)).read(tail);
  calculate.open = open;
  return calculate;
}

module.exports = { createCalculator, getDefinition };

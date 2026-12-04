/* Display only. The same confirmed alert event drives console cards and TV panes. */
function highlightTradingViewSignals(signals, address) {
  if (location.origin + location.pathname !== address) return {ok:false,reason:'TV图表地址已变化，请重新绑定'};
  const now=Date.now()/1000;
  if (!Array.isArray(signals) || signals.length>32 || signals.some(s=>
    !s || typeof s.symbol!=='string' || !/^[A-Z0-9_.-]{1,24}:[A-Z0-9_.!+/-]{1,32}$/.test(s.symbol)
    || !Number.isSafeInteger(s.bar_time) || s.bar_time%300!==0
    || s.id!=='ema9:'+s.symbol+':'+s.bar_time || !(s.ema9>0) || !Number.isFinite(s.ema9))) {
    return {ok:false,reason:'EMA9图表提醒事件无效'};
  }
  let state=window.__autotradeSignalHighlights;
  if (state && (state.version!==1 || state.renderRevision!==4 || state.address!==address)) {state.close?.();state=null;}
  if (!state) {
    const records=new Map();let wanted=[],timer=null,deadline=null,style=null,listening=false;
    const read=w=>{
      const loaded=w.model?.()?.mainSeries?.()?.symbol?.(),raw=w.symbol?.();
      const requested=typeof raw?.value==='function'?raw.value():raw;
      return {loaded:typeof loaded==='string'&&loaded?loaded:requested,requested};
    };
    const matches=(a,b)=>typeof a==='string'&&(a.toUpperCase()===b
      || (['NASDAQ','NYSE','AMEX'].includes(b.split(':')[0])&&a.toUpperCase()==='BATS:'+b.split(':')[1]));
    const widgets=()=>[...new Set(window.TradingViewApi?._chartWidgetCollection?.getAll?.()
      || window._exposed_chartWidgetCollection?._chartWidgetsDefs?.map(d=>d.chartWidget)||[])];
    const remove=w=>{records.get(w)?.root.remove();records.delete(w);};
    const stop=()=>{
      if(timer!==null)clearInterval(timer);if(deadline!==null)clearTimeout(deadline);timer=deadline=null;
      if(listening){window.removeEventListener('resize',reconcile);window.removeEventListener('focus',reconcile);
        document.removeEventListener('visibilitychange',reconcile);listening=false;}
      style?.remove();style=null;
    };
    function reconcile() {
      const now=Date.now()/1000;
      wanted=wanted.filter(s=>s.bar_time<=now&&now<s.bar_time+300);
      if(location.origin+location.pathname!==address)wanted=[];
      const active=new Set(),shown=new Set();
      for(const widget of wanted.length?widgets():[]) {
        const symbol=read(widget),r=widget._mainDiv?.getBoundingClientRect?.();
        if(!r||r.width<50||r.height<50)continue;
        const event=wanted.find(s=>matches(symbol.loaded,s.symbol)&&matches(symbol.requested,s.symbol));
        if(!event)continue;
        active.add(widget);shown.add(event.symbol);
        let rec=records.get(widget);
        if(rec?.id!==event.id){
          remove(widget);
          const root=document.createElement('div'),glow=document.createElement('div'),badge=document.createElement('div');
          root.dataset.autotradeSignal=event.id;root.setAttribute('aria-hidden','true');
          Object.assign(root.style,{position:'fixed',zIndex:'499',pointerEvents:'none',overflow:'hidden',
            border:'2px solid #ffd43b',boxSizing:'border-box',borderRadius:'4px'});
          glow.className='autotrade-ema9-signal-glow';
          Object.assign(glow.style,{position:'absolute',inset:'0',background:'#ffd43b',pointerEvents:'none',
            animation:'autotradeEma9SignalPulse 1.2s steps(1,end) infinite'});
          Object.assign(badge.style,{position:'absolute',bottom:'54px',right:'66px',padding:'8px 12px',
            maxWidth:'calc(100% - 78px)',background:'rgba(70,49,6,.94)',border:'1px solid #ffd43b',
            borderRadius:'6px',color:'#fff0a3',font:'bold 18px -apple-system,sans-serif',pointerEvents:'none',
            textAlign:'right',boxShadow:'0 0 15px #ffd43b66'});
          badge.textContent=event.symbol.split(':').pop()+' · EMA9 已触线';
          root.append(glow,badge);document.body.append(root);
          rec={id:event.id,root,geometry:''};records.set(widget,rec);
        }
        const geometry=[r.left,r.top,r.width,r.height].join(',');
        if(rec.geometry!==geometry){Object.assign(rec.root.style,{left:r.left+'px',top:r.top+'px',width:r.width+'px',height:r.height+'px'});rec.geometry=geometry;}
      }
      for(const widget of records.keys())if(!active.has(widget))remove(widget);
      if(!wanted.length)stop();
      return {ok:true,highlighted:[...shown],missing:wanted.filter(s=>!shown.has(s.symbol)).map(s=>s.symbol)};
    }
    state={version:1,renderRevision:4,address,
      update(rows){
        wanted=rows.filter(s=>s.bar_time<=Date.now()/1000&&Date.now()/1000<s.bar_time+300).map(s=>({...s}));
        if(wanted.length){
          if(!style){style=document.createElement('style');style.textContent='@keyframes autotradeEma9SignalPulse{0%,100%{opacity:.025}50%{opacity:.25}} @media(prefers-reduced-motion:reduce){.autotrade-ema9-signal-glow{animation:none!important;opacity:.07!important}}';document.head.append(style);}
          if(timer===null)timer=setInterval(reconcile,250);
          if(deadline!==null)clearTimeout(deadline);
          deadline=setTimeout(reconcile,Math.max(1,Math.min(...wanted.map(s=>(s.bar_time+300)*1000))-Date.now()+1));
          if(!listening){window.addEventListener('resize',reconcile);window.addEventListener('focus',reconcile);
            document.addEventListener('visibilitychange',reconcile);listening=true;}
        }
        return reconcile();
      },
      close(){wanted=[];for(const widget of records.keys())remove(widget);stop();},
    };
    window.__autotradeSignalHighlights=state;
  }
  return state.update(signals.filter(s=>s.bar_time<=now&&now<s.bar_time+300));
}
if(typeof module!=='undefined')module.exports={highlightTradingViewSignals};

"""HTTP adapters; application logic lives in services."""

from fastapi import Depends
from typing import List
from typing import Optional
from console.schemas import LimitStopOrderRequest, OpeningBreakoutOrderRequest, OpeningBreakoutPrepareRequest, UpdateTrailRequest
from console.schemas import OpeningVwapPrepareRequest, RecordCleanupRequest
from console.dependencies import get_services, require_trader
from fastapi import APIRouter, Query
from fastapi import HTTPException
from console.schemas import QuoteLeaseRequest, Ema9TouchWatchRequest
from hashlib import sha256
from engine.ema9_touch_feed import watch_owner

router = APIRouter()


@router.post('/api/market/ema9-touch-watch')
async def api_ema9_touch_watch(req: Ema9TouchWatchRequest, trader: str = Depends(require_trader),
                               *, services=Depends(get_services)):
    context = services.trading.context
    feed = getattr(context.collector, 'ema9_touches', None)
    if feed is None:
        raise HTTPException(409, 'EMA9实时提醒尚未加载，请重启控制台')
    owner = watch_owner(trader, req.client_id)
    try:
        symbols = [context.auto_service.symbol(s) for s in req.symbols]
        return feed.request(owner, symbols, req.ttl)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.post('/api/market/quote-lease')
async def api_quote_lease(req: QuoteLeaseRequest, trader: str = Depends(require_trader),
                          *, services=Depends(get_services)):
    collector = services.trading.context.collector
    symbol = services.trading.context.auto_service.symbol(req.symbol)
    if getattr(collector, 'market_data_mode', None) != 'closed_minute_v1':
        return {'enabled': False}
    try:
        principal=sha256(str(trader).encode()).hexdigest()[:16]
        collector.quotes.request(symbol, 'card:'+principal+':'+req.owner, req.ttl)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {'enabled': req.ttl > 0, 'symbol': symbol}


@router.get("/api/lots")
async def api_lots(
    active_only: bool = False,
    symbol: Optional[str] = None,
    *,
    services=Depends(get_services),
) -> List[dict]:
    return await services.trading.api_lots(active_only=active_only, symbol=symbol)


@router.get("/api/positions")
async def api_positions(*, services=Depends(get_services)) -> List[dict]:
    return await services.trading.api_positions()


@router.get("/api/trades/history")
async def api_trade_history(
    symbol: Optional[str] = None,
    before: Optional[float] = Query(default=None, gt=0),
    limit: int = Query(default=100, ge=1, le=500),
    *,
    services=Depends(get_services),
) -> List[dict]:
    return await services.trading.api_trade_history(symbol=symbol, before=before, limit=limit)


@router.post("/api/lots/cleanup-preview")
async def api_record_cleanup_preview(trader: str = Depends(require_trader), *, services=Depends(get_services)) -> dict:
    return await services.trading.api_record_cleanup_preview(trader)


@router.post("/api/lots/cleanup")
async def api_record_cleanup(req: RecordCleanupRequest, trader: str = Depends(require_trader), *, services=Depends(get_services)) -> dict:
    return await services.trading.api_record_cleanup(req, trader)


@router.post("/api/lots/limit-stop")
async def api_place_limit_stop(
    req: LimitStopOrderRequest,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_place_limit_stop(req=req, trader=trader)


@router.post("/api/lots/opening-breakout")
async def api_place_opening_breakout(
    req: OpeningBreakoutOrderRequest,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_place_opening_breakout(req, trader)


@router.post("/api/lots/opening-breakout/prepare")
async def api_prepare_opening_breakout(
    req: OpeningBreakoutPrepareRequest,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return services.signals.prepare_opening_breakout(req, trader)


@router.post("/api/lots/opening-vwap/prepare")
async def api_prepare_opening_vwap(
    req: OpeningVwapPrepareRequest,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return services.opening_vwap.prepare(req, trader)


@router.post("/api/lots/{lot_id}/trail")
async def api_update_trail(
    lot_id: str,
    req: UpdateTrailRequest,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_update_trail(
        lot_id=lot_id, req=req, trader=trader
    )


@router.post("/api/lots/{lot_id}/cancel")
async def api_cancel_lot(
    lot_id: str,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_cancel_lot(lot_id=lot_id, trader=trader)


@router.post("/api/lots/{lot_id}/close")
async def api_close_lot(
    lot_id: str,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_close_lot(lot_id=lot_id, trader=trader)


@router.post("/api/lots/{lot_id}/breakeven")
async def api_breakeven_lot(
    lot_id: str,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_breakeven_lot(lot_id=lot_id, trader=trader)


@router.post("/api/lots/{lot_id}/close-half")
async def api_close_half(
    lot_id: str,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_close_half(lot_id=lot_id, trader=trader)


@router.post("/api/positions/{symbol}/close")
async def api_close_position(
    symbol: str,
    trader: str = Depends(require_trader),
    *,
    services=Depends(get_services),
) -> dict:
    return await services.trading.api_close_position(symbol=symbol, trader=trader)

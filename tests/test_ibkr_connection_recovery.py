"""Synthetic IB sessions only: no sockets, TWS, orders or production state."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import ib_async
import execution.ibkr as module
from execution.ibkr import IBKRGateway
from .conftest import run


class Event:
    def __init__(self):self.handlers=[]
    def __iadd__(self, fn):self.handlers.append(fn);return self
    def emit(self):
        for fn in self.handlers:fn()


class IB:
    def __init__(self, error=None):
        self.errorEvent=Event();self.disconnectedEvent=Event()
        self.reqCurrentTimeAsync=AsyncMock(side_effect=error,return_value=None)
        self.disconnect=Mock(side_effect=self.disconnectedEvent.emit)
        self.connectAsync=AsyncMock();self.managedAccounts=lambda:['TEST']


def gateway(monkeypatch, ib=None):
    gw=IBKRGateway('isolated',0,11,'TEST','TEST_GROUP',enabled=True)
    gw.ib=ib or IB();gw._connected=True
    gw.disconnect_callback=Mock()
    tasks=[]
    def schedule(coro):
        coro.close()  # Observe scheduling without running reconnects or heartbeats.
        task=SimpleNamespace(done=lambda:False,cancel=Mock());tasks.append(task);return task
    monkeypatch.setattr(module,'asyncio',SimpleNamespace(
        sleep=AsyncMock(),wait_for=asyncio.wait_for,create_task=schedule))
    gw.ib.disconnectedEvent += lambda:gw._on_disconnect(gw.ib)
    return gw,tasks


@pytest.mark.parametrize('error',[TimeoutError('probe timeout'),ConnectionError('lost response')])
def test_heartbeat_failure_closes_live_socket_and_schedules_one_reconnect(monkeypatch,error):
    gw,tasks=gateway(monkeypatch,IB(error))
    run(gw._heartbeat_loop())
    assert not gw._connected
    gw.ib.disconnect.assert_called_once()
    gw.disconnect_callback.assert_called_once()
    assert len(tasks)==1 and gw._reconnect_task is tasks[0]
    gw._start_reconnect();assert len(tasks)==1


def test_empty_heartbeat_response_is_not_a_healthy_zero_timestamp(monkeypatch):
    gw,tasks=gateway(monkeypatch)
    run(gw._heartbeat_loop())
    assert not gw._connected and len(tasks)==1
    gw.ib.disconnect.assert_called_once()


def test_heartbeat_cancel_is_shutdown_not_a_disconnect_or_reconnect(monkeypatch):
    gw,tasks=gateway(monkeypatch,IB(asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):run(gw._heartbeat_loop())
    assert gw._connected and not tasks
    gw.ib.disconnect.assert_not_called();gw.disconnect_callback.assert_not_called()


def test_success_updates_server_time_without_recovery(monkeypatch):
    gw,tasks=gateway(monkeypatch)
    stamp=datetime(2026,12,4,19,40,tzinfo=timezone.utc)
    gw.ib.reqCurrentTimeAsync.side_effect=[stamp,asyncio.CancelledError()]
    with pytest.raises(asyncio.CancelledError):run(gw._heartbeat_loop())
    assert gw._connected and gw.ibkr_time==stamp.timestamp() and not tasks
    gw.ib.disconnect.assert_not_called()


@pytest.mark.parametrize('error',[None,TimeoutError('old probe')])
def test_old_heartbeat_cannot_disconnect_or_change_replacement_session(monkeypatch,error):
    old=IB();gw,tasks=gateway(monkeypatch,old);current=IB()
    async def replaced():
        gw.ib=current
        if error:raise error
        return datetime.now(timezone.utc)
    old.reqCurrentTimeAsync.side_effect=replaced
    run(gw._heartbeat_loop())
    assert gw._connected and gw.ib is current and not tasks and gw.ibkr_time==0
    old.disconnect.assert_not_called();current.disconnect.assert_not_called()
    gw.disconnect_callback.assert_not_called()


def test_retired_disconnected_event_does_not_invalidate_current_session(monkeypatch):
    gw,tasks=gateway(monkeypatch);old=gw.ib;current=IB();gw.ib=current
    gw._on_disconnect(old)
    assert gw._connected and not tasks
    gw.disconnect_callback.assert_not_called()
    gw._on_disconnect(current);gw._on_disconnect(current)
    assert not gw._connected and len(tasks)==1
    gw.disconnect_callback.assert_called_once()


def test_connect_event_handler_is_bound_to_its_own_session(monkeypatch):
    old=IB();gw,tasks=gateway(monkeypatch,old);new=IB()
    monkeypatch.setattr(ib_async,'IB',lambda:new)
    assert run(gw.connect())
    new.connectAsync.assert_awaited_once_with('isolated',0,clientId=11,timeout=15.0,account='TEST')
    gw.ib=IB();new.disconnectedEvent.emit()
    assert gw._connected
    gw.disconnect_callback.assert_not_called()


@pytest.mark.parametrize('closed',['auto_reconnect','control'])
def test_shutdown_gates_prevent_any_reconnect(monkeypatch,closed):
    gw,tasks=gateway(monkeypatch,IB(TimeoutError()))
    if closed=='auto_reconnect':gw.auto_reconnect=False
    else:gw._control_allowed=False
    run(gw._heartbeat_loop());gw._start_reconnect()
    assert not gw._connected and not tasks


def test_socket_cleanup_error_still_schedules_recovery(monkeypatch):
    gw,tasks=gateway(monkeypatch,IB(TimeoutError()))
    gw.ib.disconnect.side_effect=RuntimeError('test cleanup failure')
    run(gw._heartbeat_loop())
    assert not gw._connected and len(tasks)==1


def test_already_offline_heartbeat_exits_and_reuses_reconnect_task(monkeypatch):
    gw,tasks=gateway(monkeypatch);gw._connected=False
    run(gw._heartbeat_loop());run(gw._heartbeat_loop())
    assert len(tasks)==1
    gw.ib.reqCurrentTimeAsync.assert_not_awaited()

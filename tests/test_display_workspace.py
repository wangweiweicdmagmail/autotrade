"""Display metadata and CDP stubs only; no native desktop or trading connections."""
from copy import deepcopy
import json

import pytest
from controller import display_workspace as display
from .conftest import run

URLS = {'console': 'http://127.0.0.1:8000/', 'eight': 'https://cn.tradingview.com/chart/eight/',
        'focus': 'https://cn.tradingview.com/chart/focus/'}
DISPLAYS = [{'uuid': name, 'bounds': {'left': left, 'top': 0, 'width': width, 'height': 900}}
            for name, left, width in [('A', 0, 1000), ('B', 1000, 1200), ('C', 2200, 1100)]]


def windows():
    return {role: {'address': URLS[role], 'target_id': role+'-target', 'windowId': i+1,
                   'bounds': {**d['bounds'], 'top': 30, 'height': 870, 'windowState': 'maximized'}}
            for i, (role, d) in enumerate(zip(display.ROLES, DISPLAYS))}


def saved():
    return display.capture_plan(DISPLAYS, windows())


def test_capture_uses_stable_display_identity_and_no_ephemeral_browser_ids():
    plan = saved()
    assert {r: v['display_uuid'] for r, v in plan['roles'].items()} == dict(zip(display.ROLES, 'ABC'))
    assert 'windowId' not in json.dumps(plan) and 'target_id' not in json.dumps(plan)
    assert plan['roles']['focus']['relative_bounds']['left'] == 0
    assert display.layout_plan(plan, list(reversed(DISPLAYS)), windows())['moves'] == []


def test_matching_windows_are_not_touched_and_single_screen_ignores_saved_mapping():
    p = display.layout_plan(saved(), DISPLAYS, windows())
    assert p['unchanged'] == list(display.ROLES) and p['moves'] == []
    assert display.layout_plan({'corrupt': True}, DISPLAYS[:1], {})['status'] == 'single_display'


def test_repositioned_or_rescaled_monitors_match_uuid_instead_of_position_or_enumeration():
    changed = deepcopy(DISPLAYS); changed[2]['bounds'] = {'left': -1600, 'top': -100, 'width': 1600, 'height': 1200}
    plan = display.layout_plan(saved(), changed[::-1], windows())
    assert len(plan['moves']) == 1
    move = plan['moves'][0]
    assert move['role'] == 'focus' and move['display_uuid'] == 'C'
    assert move['bounds'] == {'left': -1600, 'top': -60, 'width': 1600, 'height': 1160}


def test_disconnected_monitor_is_reported_without_reassigning_its_window():
    plan = display.layout_plan(saved(), DISPLAYS[:2], windows())
    assert plan['status'] == 'partial' and plan['missing'] == ['focus'] and plan['moves'] == []


def test_ambiguous_capture_does_not_save_three_roles_on_one_monitor():
    rows = windows(); rows['eight']['bounds'] = dict(rows['console']['bounds'])
    with pytest.raises(ValueError, match='分别放在三台'): display.capture_plan(DISPLAYS, rows)
    with pytest.raises(ValueError, match='三台独立'): display.capture_plan(DISPLAYS[:1], rows)
    rows = windows(); rows['console']['bounds']['width'] = 1800
    with pytest.raises(ValueError, match='跨屏'): display.capture_plan(DISPLAYS, rows)


@pytest.mark.parametrize('bad', [{'version': 2}, {'platform': 'linux'}, {'roles': {}}])
def test_invalid_saved_profile_fails_without_guessing_a_monitor(bad):
    plan = saved(); plan.update(bad)
    with pytest.raises(ValueError): display.layout_plan(plan, DISPLAYS, windows())


def test_invalid_geometry_or_page_identity_cannot_restore_an_unrelated_window():
    for key, value in [('address', 'https://example.com/'), ('relative_bounds', {'left': 0, 'top': 0, 'width': 3, 'height': 1})]:
        plan = saved(); plan['roles']['eight'][key] = value
        with pytest.raises(ValueError): display.layout_plan(plan, DISPLAYS, windows())


def metadata(monkeypatch, rows=None):
    from controller import tv_cdp, window_chart
    rows = rows or windows(); commands = []
    pages = [{'id': role+'-target', 'type': 'page', 'url': url} for role, url in URLS.items()]
    pages.append({'id': 'newtab', 'type': 'page', 'url': 'chrome://newtab/'})
    monkeypatch.setattr(window_chart, '_pages', lambda _endpoint: pages)

    class Page:
        def __init__(self, endpoint, *, target_id): self.role = target_id.removesuffix('-target')
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def _send_cdp(self, method, params):
            row = rows[self.role]
            if method == 'Browser.getWindowForTarget':
                return {'windowId': row['windowId'], 'bounds': dict(row['bounds'])}
            assert method == 'Browser.setWindowBounds'
            assert params['windowId'] == row['windowId']
            assert 'windowState' not in params['bounds'] or len(params['bounds']) == 1
            commands.append((self.role, deepcopy(params['bounds'])))
            row['bounds'].update(params['bounds'])
            return {}
    monkeypatch.setattr(tv_cdp, 'TradingViewCDPController', Page)
    monkeypatch.setattr(display, 'screen_inventory', lambda: deepcopy(DISPLAYS))
    return rows, commands, pages


def test_read_only_capture_and_noop_restore_never_issue_mutations(tmp_path, monkeypatch):
    rows, commands, _ = metadata(monkeypatch)
    path = tmp_path/'layout.json'
    captured = run(display.capture_layout('http://127.0.0.1:9222', URLS, path))
    assert path.exists() and captured['version'] == 1
    assert run(display.restore_layout('http://127.0.0.1:9222', URLS, path))['unchanged'] == list(display.ROLES)
    assert commands == []


def test_restore_one_misplaced_maximized_window_and_verify_readback(tmp_path, monkeypatch):
    path = tmp_path/'layout.json'; path.write_text(json.dumps(saved()))
    rows = windows(); rows['focus']['bounds'] = dict(rows['console']['bounds'])
    rows, commands, _ = metadata(monkeypatch, rows)
    checked = run(display.restore_layout('http://localhost:9222', URLS, path, check_only=True))
    assert checked['moves'][0]['role'] == 'focus' and commands == []
    result = run(display.restore_layout('http://localhost:9222', URLS, path))
    assert result['moved'] == ['focus'] and [role for role, _ in commands] == ['focus']*3
    assert commands[0][1] == {'windowState': 'normal'}
    assert commands[1][1]['left'] == 2200
    assert commands[-1][1] == {'windowState': 'maximized'}
    assert run(display.restore_layout('http://localhost:9222', URLS, path))['moves'] == []
    assert len(commands) == 3


def test_single_screen_does_not_even_read_windows_or_parse_corrupt_profile(tmp_path, monkeypatch):
    path = tmp_path/'layout.json'; path.write_text('broken')
    monkeypatch.setattr(display, 'screen_inventory', lambda: DISPLAYS[:1])
    async def forbidden(*_, **__): raise AssertionError('single screen must not touch Chrome')
    monkeypatch.setattr(display, 'read_windows', forbidden)
    assert run(display.restore_layout('http://localhost:9222', URLS, path))['status'] == 'single_display'


def test_missing_profile_does_not_read_native_state(tmp_path, monkeypatch):
    def forbidden(): raise AssertionError('not configured')
    monkeypatch.setattr(display, 'screen_inventory', forbidden)
    assert run(display.restore_layout('http://localhost:9222', URLS, tmp_path/'missing'))['status'] == 'not_configured'


def test_duplicate_page_shared_window_or_stale_target_refuses_any_mutation(tmp_path, monkeypatch):
    rows, commands, pages = metadata(monkeypatch)
    with pytest.raises(ValueError, match='本机'): run(display.read_windows('http://192.0.2.1:9222', URLS))
    pages.append(dict(pages[0], id='duplicate'))
    with pytest.raises(RuntimeError, match='重复'): run(display.read_windows('http://localhost:9222', URLS))
    pages.pop(); rows['eight']['windowId'] = rows['console']['windowId']
    with pytest.raises(RuntimeError, match='独立窗口'): run(display.read_windows('http://localhost:9222', URLS))
    rows['eight']['windowId'] = 2
    with pytest.raises(RuntimeError, match='绑定已变化'):
        run(display.read_windows('http://localhost:9222', URLS, {url: 'obsolete' for url in URLS.values()}))
    assert commands == []


def test_capture_failure_preserves_existing_profile(tmp_path, monkeypatch):
    rows = windows(); rows['focus']['bounds']['windowState'] = 'fullscreen'
    metadata(monkeypatch, rows); path = tmp_path/'layout.json'; path.write_text('old profile')
    with pytest.raises(ValueError, match='退出全屏'): run(display.capture_layout('http://localhost:9222', URLS, path))
    assert path.read_text() == 'old profile'


def test_navigation_during_restore_revalidates_ownership_before_any_move(tmp_path, monkeypatch):
    from controller import window_chart
    rows = windows(); rows['focus']['bounds'] = dict(rows['console']['bounds'])
    _, commands, pages = metadata(monkeypatch, rows)
    path = tmp_path/'layout.json'; path.write_text(json.dumps(saved())); calls = []
    def changing_pages(_endpoint):
        calls.append(True)
        if len(calls) == 2: pages[2]['url'] = 'https://example.com/'
        return pages
    monkeypatch.setattr(window_chart, '_pages', changing_pages)
    with pytest.raises(RuntimeError, match='页面缺失'):
        run(display.restore_layout('http://localhost:9222', URLS, path))
    assert commands == []


@pytest.mark.parametrize('failure', [False, True])
def test_startup_restores_only_known_dedicated_pages_and_layout_failure_never_blocks(console_app, monkeypatch, failure):
    from controller import browser_workspace
    calls = []
    async def alive(): return True
    async def ensure(endpoint, urls): return {url: 'target-'+str(i) for i, url in enumerate(urls)}
    async def restore(endpoint, roles, path, **kwargs):
        calls.append((roles, path, kwargs))
        if failure: raise RuntimeError('display missing')
        return {'status': 'single_display', 'moves': [], 'missing': []}
    async def activate(): pass
    monkeypatch.setattr(console_app.desktop, '_cdp_alive', alive)
    monkeypatch.setattr(console_app.desktop, '_activate_console_tab', activate)
    monkeypatch.setattr(browser_workspace, 'ensure_independent_windows', ensure)
    monkeypatch.setattr(display, 'restore_layout', restore)
    assert run(console_app.desktop._workspace_ensure_browser()) is None
    assert len(calls) == 1 and set(calls[0][0]) == set(display.ROLES)
    assert calls[0][1].name == 'browser_workspace_layout.json'
    state = console_app.lifecycle._startup_state
    assert state['split_ready']
    assert bool(state.get('display_layout_error')) == failure

"""Remember and restore dedicated Chrome windows by physical display UUID.

This module reads display geometry and CDP window metadata only. It never reads
page contents, switches symbols, reloads tabs, or imports the trading runtime.
"""
import asyncio
import ctypes as C
import json
import math
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

ROLES = ('console', 'eight', 'focus')


def screen_inventory():
    if sys.platform != 'darwin':
        return []

    class Point(C.Structure):
        _fields_ = [('x', C.c_double), ('y', C.c_double)]

    class Size(C.Structure):
        _fields_ = [('width', C.c_double), ('height', C.c_double)]

    class Rect(C.Structure):
        _fields_ = [('origin', Point), ('size', Size)]

    cg = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    services = C.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
    cg.CGGetActiveDisplayList.argtypes = [C.c_uint32, C.POINTER(C.c_uint32), C.POINTER(C.c_uint32)]
    cg.CGGetActiveDisplayList.restype = C.c_int32
    cg.CGDisplayBounds.argtypes = [C.c_uint32]; cg.CGDisplayBounds.restype = Rect
    services.CGDisplayCreateUUIDFromDisplayID.argtypes = [C.c_uint32]; services.CGDisplayCreateUUIDFromDisplayID.restype = C.c_void_p
    cg.CGDisplayMirrorsDisplay.argtypes = [C.c_uint32]; cg.CGDisplayMirrorsDisplay.restype = C.c_uint32
    cf.CFUUIDCreateString.argtypes = [C.c_void_p, C.c_void_p]; cf.CFUUIDCreateString.restype = C.c_void_p
    cf.CFStringGetCString.argtypes = [C.c_void_p, C.c_char_p, C.c_long, C.c_uint32]; cf.CFStringGetCString.restype = C.c_bool
    cf.CFRelease.argtypes = [C.c_void_p]; cf.CFRelease.restype = None
    count = C.c_uint32()
    if cg.CGGetActiveDisplayList(0, None, C.byref(count)) or count.value > 32:
        raise RuntimeError('无法读取显示器清单')
    ids = (C.c_uint32 * count.value)()
    if cg.CGGetActiveDisplayList(count.value, ids, C.byref(count)):
        raise RuntimeError('显示器清单在读取时发生变化')
    result = []
    for display in ids[:count.value]:
        if cg.CGDisplayMirrorsDisplay(display):
            continue
        uuid = services.CGDisplayCreateUUIDFromDisplayID(display)
        text = cf.CFUUIDCreateString(None, uuid) if uuid else None
        try:
            buffer = C.create_string_buffer(128)
            if not text or not cf.CFStringGetCString(text, buffer, len(buffer), 0x08000100):
                raise RuntimeError('无法读取显示器稳定标识')
            rect = cg.CGDisplayBounds(display)
            result.append({'uuid': buffer.value.decode(), 'bounds': {
                'left': round(rect.origin.x), 'top': round(rect.origin.y),
                'width': round(rect.size.width), 'height': round(rect.size.height)}})
        finally:
            if text: cf.CFRelease(text)
            if uuid: cf.CFRelease(uuid)
    return result


def _address(url):
    value = urlsplit(url)
    if value.scheme not in ('http', 'https') or not value.hostname or value.username or value.password:
        raise ValueError('工作区页面地址无效')
    return f'{value.scheme}://{value.netloc}{value.path or "/"}'


async def read_windows(endpoint, roles, targets=None):
    from controller.window_chart import _pages
    from controller.tv_cdp import TradingViewCDPController
    if urlsplit(endpoint).hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('显示器布局只支持本机专用Chrome')
    if set(roles) != set(ROLES) or len({_address(url) for url in roles.values()}) != 3:
        raise ValueError('需要控制台和两个不同TV布局')
    pages = await asyncio.to_thread(_pages, endpoint)
    result = {}
    for role, url in roles.items():
        matches = []
        for candidate in pages:
            try: address = _address(candidate.get('url', ''))
            except ValueError: continue
            if address == _address(url): matches.append(candidate)
        if len(matches) != 1 or targets and targets.get(url) != matches[0]['id']:
            raise RuntimeError(f'{role}页面缺失、重复或绑定已变化，未移动窗口')
        target = matches[0]['id']
        async with TradingViewCDPController(endpoint, target_id=target) as page:
            info = await page._send_cdp('Browser.getWindowForTarget', {'targetId': target})
        if type(info.get('windowId')) is not int or not isinstance(info.get('bounds'), dict):
            raise RuntimeError('Chrome未返回明确的窗口身份和位置')
        _rect(info['bounds'])
        result[role] = {'target_id': target, 'address': _address(url), **info}
    if len({r['windowId'] for r in result.values()}) != 3:
        raise RuntimeError('请将三个页面分别放在独立窗口；现有标签页已保留')
    return result


def _rect(bounds):
    if (not isinstance(bounds, dict) or any(type(bounds.get(k)) not in (int, float)
            or not math.isfinite(bounds[k]) for k in ('left', 'top', 'width', 'height'))
            or bounds['width'] <= 0 or bounds['height'] <= 0):
        raise ValueError('窗口或显示器尺寸无效')
    return bounds


def _display(bounds, displays):
    _rect(bounds)
    def area(display):
        b = _rect(display['bounds'])
        return max(0, min(bounds['left']+bounds['width'], b['left']+b['width'])-max(bounds['left'], b['left'])) * max(
            0, min(bounds['top']+bounds['height'], b['top']+b['height'])-max(bounds['top'], b['top']))
    ranked = sorted(displays, key=area, reverse=True)
    if not ranked or area(ranked[0]) < bounds['width'] * bounds['height'] * .9:
        raise ValueError('窗口跨屏或不在可用显示器内，请放好后再保存')
    return ranked[0]


def capture_plan(displays, windows):
    if len(displays) < 3:
        raise ValueError('保存三屏分配需要三台独立显示器；单屏不会移动窗口')
    roles = {}
    for role in ROLES:
        window = windows[role]; bounds = window['bounds']; display = _display(bounds, displays)
        state = bounds.get('windowState', 'normal')
        if state not in ('normal', 'maximized'):
            raise ValueError('请退出全屏或最小化后再保存布局')
        d = display['bounds']
        roles[role] = {'address': window['address'], 'display_uuid': display['uuid'], 'window_state': state,
            'relative_bounds': {'left': (bounds['left']-d['left'])/d['width'], 'top': (bounds['top']-d['top'])/d['height'],
                                'width': bounds['width']/d['width'], 'height': bounds['height']/d['height']}}
    if len({r['display_uuid'] for r in roles.values()}) != 3:
        raise ValueError('三个窗口未分别放在三台显示器，未覆盖原布局')
    return {'version': 1, 'platform': 'darwin', 'captured_at': time.time(), 'roles': roles, 'displays': displays}


def layout_plan(saved, displays, windows):
    if len(displays) <= 1:
        return {'status': 'single_display', 'moves': [], 'unchanged': [], 'missing': []}
    if saved.get('version') != 1 or saved.get('platform') != 'darwin' or set(saved.get('roles') or {}) != set(ROLES):
        raise ValueError('保存的显示器布局版本或角色无效')
    if len({r.get('display_uuid') for r in saved['roles'].values()}) != 3:
        raise ValueError('保存的显示器角色存在重复')
    active = {d['uuid']: d for d in displays}; moves = []; unchanged = []; missing = []
    for role in ROLES:
        spec = saved['roles'][role]; window = windows[role]
        if spec.get('address') != window['address'] or spec.get('window_state') not in ('normal', 'maximized'):
            raise ValueError('保存的工作区页面或窗口状态不匹配')
        rel = _rect(spec.get('relative_bounds'))
        if (rel['left'] < -.05 or rel['top'] < -.05 or rel['left']+rel['width'] > 1.05
                or rel['top']+rel['height'] > 1.05):
            raise ValueError('保存的相对窗口尺寸越界')
        display = active.get(spec['display_uuid'])
        if not display:
            missing.append(role); continue
        d = _rect(display['bounds'])
        width = min(d['width'], max(min(400, d['width']), round(rel['width']*d['width'])))
        height = min(d['height'], max(min(300, d['height']), round(rel['height']*d['height'])))
        target = {'left': round(max(d['left'], min(d['left']+d['width']-width, d['left']+rel['left']*d['width']))),
                  'top': round(max(d['top'], min(d['top']+d['height']-height, d['top']+rel['top']*d['height']))),
                  'width': round(width), 'height': round(height)}
        current = window['bounds']; state = spec['window_state']
        exact = all(abs(current[k]-target[k]) <= 2 for k in target)
        try: same_display = _display(current, displays)['uuid'] == display['uuid']
        except ValueError: same_display = False
        if current.get('windowState', 'normal') == state and (exact or state == 'maximized' and same_display):
            unchanged.append(role)
        else:
            moves.append({'role': role, 'display_uuid': display['uuid'], 'bounds': target, 'window_state': state})
    return {'status': 'partial' if missing else 'ready', 'moves': moves, 'unchanged': unchanged, 'missing': missing}


async def capture_layout(endpoint, roles, path):
    if sys.platform != 'darwin': raise RuntimeError('保存显示器布局目前只支持macOS')
    displays = await asyncio.to_thread(screen_inventory)
    windows = await read_windows(endpoint, roles)
    saved = capture_plan(displays, windows)
    from execution.state_store import atomic_write
    atomic_write(Path(path), json.dumps(saved, ensure_ascii=False, allow_nan=False, indent=2))
    return saved


async def restore_layout(endpoint, roles, path, *, targets=None, check_only=False):
    path = Path(path)
    if not path.exists(): return {'status': 'not_configured', 'moves': [], 'missing': []}
    if sys.platform != 'darwin': return {'status': 'unsupported', 'moves': [], 'missing': []}
    displays = await asyncio.to_thread(screen_inventory)
    if len(displays) <= 1: return {'status': 'single_display', 'moves': [], 'missing': []}
    if path.stat().st_size > 32768: raise ValueError('显示器布局文件过大')
    saved = json.loads(path.read_text())
    windows = await read_windows(endpoint, roles, targets)
    plan = layout_plan(saved, displays, windows)
    if check_only: return plan
    from controller.tv_cdp import TradingViewCDPController
    completed = []
    for move in plan['moves']:
        # Revalidate target ownership before touching a window. No stale ID reuse.
        current = (await read_windows(endpoint, roles, targets))[move['role']]
        if current['bounds'].get('windowState') not in ('normal', 'maximized'):
            raise RuntimeError('窗口已全屏或最小化，停止自动移动')
        async with TradingViewCDPController(endpoint, target_id=current['target_id']) as page:
            async def set_bounds(bounds):
                await page._send_cdp('Browser.setWindowBounds', {'windowId': current['windowId'], 'bounds': bounds})
            if current['bounds'].get('windowState') != 'normal':
                await set_bounds({'windowState': 'normal'})
            await set_bounds(move['bounds'])
            if move['window_state'] != 'normal':
                await set_bounds({'windowState': move['window_state']})
            for attempt in range(10):
                info = await page._send_cdp('Browser.getWindowForTarget', {'targetId': current['target_id']})
                actual = info.get('bounds') or {}
                try: correct = _display(actual, displays)['uuid'] == move['display_uuid']
                except ValueError: correct = False
                if (info.get('windowId') == current['windowId'] and correct
                        and actual.get('windowState', 'normal') == move['window_state']
                        and (move['window_state'] == 'maximized' or all(abs(actual[k]-move['bounds'][k]) <= 2 for k in move['bounds']))):
                    break
                if attempt == 9: raise RuntimeError('Chrome未确认窗口已进入指定显示器')
                await asyncio.sleep(.1)
        completed.append(move['role'])
    return {**plan, 'moved': completed}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='保存或核对本机三屏布局；不启动交易服务')
    parser.add_argument('--endpoint', default='http://localhost:9222')
    parser.add_argument('--console-url', default='http://127.0.0.1:8000/')
    parser.add_argument('--eight-url', required=True); parser.add_argument('--focus-url', required=True)
    parser.add_argument('--file', type=Path, default=Path('logs/browser_workspace_layout.json'))
    parser.add_argument('--capture', action='store_true')
    args = parser.parse_args()
    roles = {'console': args.console_url, 'eight': args.eight_url, 'focus': args.focus_url}
    result = asyncio.run(capture_layout(args.endpoint, roles, args.file) if args.capture else restore_layout(
        args.endpoint, roles, args.file, check_only=True))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))

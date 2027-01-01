import os
import posixpath
import time
from urllib.parse import parse_qs

import web_form_blocks


PAGE_ROUTES = ('/', '/index.html', '/command')


def _ctx(ctx, name, default=None):
    return ctx.get(name, default)


def _call(ctx, name, *args, **kwargs):
    func = _ctx(ctx, name)
    if not func:
        return None
    return func(*args, **kwargs)


def _refresh_status_async(ctx, current_keys, active_only=False):
    func = _ctx(ctx, 'refresh_status_caches_async')
    if not func:
        return None
    try:
        return func(current_keys, active_only=bool(active_only))
    except TypeError:
        return func(current_keys)


def _guard_status_payload(ctx, payload):
    guard = _ctx(ctx, 'guard_status_payload')
    if not guard:
        return payload
    try:
        guarded = guard(payload)
    except Exception:
        return payload
    return guarded if isinstance(guarded, dict) else payload


def _pool_probe_running(progress):
    try:
        total = int((progress or {}).get('total') or 0)
    except Exception:
        total = 0
    return bool((progress or {}).get('running')) and total > 0


def _pool_probe_paused(ctx, progress):
    if _pool_probe_running(progress):
        return False
    try:
        total = int((progress or {}).get('total') or 0)
    except Exception:
        total = 0
    has_resume = _ctx(ctx, 'has_pool_probe_resume_payload')
    if has_resume:
        return bool(has_resume())
    return total > 0 and bool((progress or {}).get('note'))


def _requested_protocols(params):
    raw_values = []
    for name in ('protocols', 'protocol', 'proto'):
        raw_values.extend(params.get(name, []))
    protocols = []
    seen = set()
    for item in ','.join(str(value or '') for value in raw_values).split(','):
        item = item.strip()
        if item and item not in seen:
            seen.add(item)
            protocols.append(item)
    return protocols or None


def _status_payload(ctx, query=''):
    params = parse_qs(query or '', keep_blank_values=True)
    compact = str((params.get('compact') or [''])[0]).strip().lower() in ('1', 'true', 'yes', 'on')
    lite = str((params.get('lite') or [''])[0]).strip().lower() in ('1', 'true', 'yes', 'on')
    cache_key = ('lite' if compact else 'lite_full') if lite else ('compact' if compact else 'full')
    local = _ctx(ctx, 'status_request')
    if local is not None:
        local.values = {}
    try:
        return _read_status(ctx, cache_key, compact, lite)
    finally:
        if local is not None:
            del local.values


def _status_inputs(ctx, cache_key, compact):
    now = _ctx(ctx, 'time_provider', time.time)()
    ttl = float(_ctx(ctx, 'status_api_cache_ttl', 0) or 0)
    if compact:
        ttl = min(ttl, float(_ctx(ctx, 'status_api_compact_cache_ttl', 15.0) or 15.0))
    pool = _ctx(ctx, 'pool_enabled', False)
    progress = _ctx(ctx, 'get_pool_probe_progress', lambda: {})() if pool else {}
    running = _pool_probe_running(progress)
    paused = _pool_probe_paused(ctx, progress) if pool else False
    getter = _ctx(ctx, 'get_status_api_cache')
    if ttl > 0 and getter and not running and not paused:
        try:
            cached = getter(cache_key)
        except TypeError:
            cached = getter()
        if (isinstance(cached, dict) and cached.get('payload') is not None
                and 0 <= now - float(cached.get('timestamp') or 0) < ttl):
            return cached['payload'], None
    return None, (now, ttl, pool, progress, running, paused)


def _status_pending(ctx, compact, lite):
    progress = _ctx(ctx, 'get_pool_probe_progress', lambda: {})() if _ctx(ctx, 'pool_enabled') else {}
    result = {
        'web': _ctx(ctx, 'placeholder_web_status_snapshot', dict)(),
        'protocols': {}, 'pool_summary': None if compact else {},
        'pool_probe_running': _pool_probe_running(progress),
        'pool_probe_paused': _pool_probe_paused(ctx, progress) if _ctx(ctx, 'pool_enabled') else False,
        'pool_probe_progress': progress, 'status_pending': True,
    }
    if not lite:
        result['router_health'] = {}
    return result


def _read_status(ctx, cache_key, compact, lite):
    # Serialize misses only. Even a cache hit must refresh polling/owner
    # evidence; never run that work while holding the per-variant lock.
    lock = (_ctx(ctx, 'status_build_locks') or {}).get(cache_key)
    revision = _call(ctx, 'status_cache_revision')
    payload, inputs = _status_inputs(ctx, cache_key, compact)
    if payload is None:
        acquired = lock is not None and lock.acquire(timeout=1.0)
        try:
            if lock is not None:
                revision = _call(ctx, 'status_cache_revision')
                payload, inputs = _status_inputs(ctx, cache_key, compact)
            if payload is None and (lock is None or acquired):
                payload = _build_status(ctx, cache_key, compact, lite, revision, *inputs)
        finally:
            if acquired:
                lock.release()
    if payload is None or revision is not _call(ctx, 'status_cache_revision'):
        return _status_pending(ctx, compact, lite)
    guarded = _guard_status_payload(ctx, payload)
    if revision is not _call(ctx, 'status_cache_revision'):
        return _status_pending(ctx, compact, lite)
    return guarded


def _build_status(ctx, cache_key, compact, lite, revision, now, cache_ttl,
                  pool_enabled, progress, pool_probe_running, pool_probe_paused):
    refresh_requested = False
    command_state_getter = _ctx(ctx, 'get_web_command_state')
    try:
        web_command_running = bool(command_state_getter and command_state_getter().get('running'))
    except Exception:
        web_command_running = False
    current_keys = _ctx(ctx, 'load_current_keys')()
    reader = _ctx(ctx, 'compact_status_snapshot') if compact else None
    snapshot = (reader or _ctx(ctx, 'cached_status_snapshot'))(current_keys)
    pool_probe_locked = _ctx(ctx, 'pool_probe_locked', lambda: False)
    if snapshot is None:
        stale_snapshot = _ctx(ctx, 'stale_status_snapshot')
        if stale_snapshot:
            snapshot = stale_snapshot(current_keys)
            if snapshot is not None and not web_command_running and not pool_probe_locked():
                _refresh_status_async(ctx, current_keys, active_only=compact)
                refresh_requested = True
    if snapshot is None:
        placeholder_snapshot = _ctx(ctx, 'placeholder_status_snapshot')
        if placeholder_snapshot:
            if compact:
                try:
                    snapshot = placeholder_snapshot(current_keys, include_pool_details=False)
                except TypeError:
                    snapshot = placeholder_snapshot(current_keys)
            else:
                snapshot = placeholder_snapshot(current_keys)
            if not web_command_running and not pool_probe_locked():
                _refresh_status_async(ctx, current_keys, active_only=compact)
                refresh_requested = True
        else:
            active_snapshot = _ctx(ctx, 'active_mode_status_snapshot')
            if active_snapshot:
                snapshot = active_snapshot(current_keys)
                if not web_command_running and not pool_probe_locked():
                    _refresh_status_async(ctx, current_keys, active_only=compact)
                    refresh_requested = True
            else:
                snapshot = {
                    'web': _ctx(ctx, 'placeholder_web_status_snapshot')(),
                    'protocols': _ctx(ctx, 'placeholder_protocol_statuses')(current_keys),
                }
    if _ctx(ctx, 'refresh_status_on_api', False) and not web_command_running and not pool_probe_locked() and not refresh_requested:
        _refresh_status_async(ctx, current_keys, active_only=compact)

    payload = {
        'web': snapshot.get('web', {}) if isinstance(snapshot, dict) else {},
        'protocols': snapshot.get('protocols', {}) if isinstance(snapshot, dict) else {},
    }
    if not lite:
        router_health_snapshot = _ctx(ctx, 'router_health_snapshot', lambda *args, **kwargs: {})
        try:
            payload['router_health'] = router_health_snapshot(compact=compact)
        except TypeError:
            payload['router_health'] = router_health_snapshot()
    bot_ready = _ctx(ctx, 'bot_ready')
    if bot_ready is not None:
        payload['bot_ready'] = bool(bot_ready() if callable(bot_ready) else bot_ready)
    if not pool_enabled:
        payload.update({
            'custom_checks': [],
            'pool_summary': {'active_text': '', 'note': ''},
            'pool_probe_running': False,
            'pool_probe_paused': False,
            'pool_probe_progress': {},
        })
        return payload

    payload.update({
        'pool_summary': None if compact else _ctx(ctx, 'pool_status_summary')(current_keys),
        'pool_probe_running': pool_probe_running,
        'pool_probe_paused': pool_probe_paused,
        'pool_probe_progress': progress,
        'timestamp': now,
    })
    cache_store = _ctx(ctx, 'store_status_api_cache')
    if cache_ttl > 0 and cache_store and not pool_probe_running and not pool_probe_paused:
        if revision is not None:
            cache_store(payload, now, cache_key, revision=revision)
        else:
            try:
                cache_store(payload, now, cache_key)
            except TypeError:
                cache_store(payload, now)
    return payload


def _pools_payload(ctx, query='', _build_lock_held=False):
    if not _ctx(ctx, 'pool_enabled', False):
        return {
            'pools': {},
            'pool_summary': {'active_text': '', 'note': ''},
            'custom_checks': [],
            'pool_probe_running': False,
            'pool_probe_paused': False,
            'pool_probe_progress': {},
            'timestamp': _ctx(ctx, 'time_provider', time.time)(),
        }
    params = parse_qs(query or '', keep_blank_values=True)
    protocols = _requested_protocols(params)
    current_keys = _ctx(ctx, 'load_current_keys')()
    progress = _ctx(ctx, 'get_pool_probe_progress', lambda: {})()
    pool_probe_running = _pool_probe_running(progress)
    pool_probe_paused = _pool_probe_paused(ctx, progress)
    now = _ctx(ctx, 'time_provider', time.time)()
    cache_ttl = float(_ctx(ctx, 'pools_api_cache_ttl', 0) or 0)
    cache_getter = _ctx(ctx, 'get_pools_api_cache')
    cache_enabled = bool(cache_ttl > 0 and not pool_probe_running and not pool_probe_paused and cache_getter)
    if cache_enabled:
        cached = cache_getter(current_keys, protocols, now=now)
        if cached is not None:
            return cached
        build_lock = _ctx(ctx, 'pools_api_build_lock')
        if build_lock and not _build_lock_held:
            with build_lock:
                return _pools_payload(ctx, query, _build_lock_held=True)
    include_summary = not protocols
    include_custom_checks = not protocols
    payload_builder = _ctx(ctx, 'web_pools_payload')
    if payload_builder:
        pool_payload = payload_builder(
            current_keys,
            protocols=protocols,
            include_summary=include_summary,
            include_custom_checks=include_custom_checks,
        )
    else:
        pool_payload = {
            'pools': _ctx(ctx, 'web_pool_snapshot')(current_keys, include_keys=False, protocols=protocols),
            'pool_summary': _ctx(ctx, 'pool_status_summary')(current_keys) if include_summary else None,
            'custom_checks': _ctx(ctx, 'web_custom_checks')() if include_custom_checks else None,
        }
    payload = {
        'pools': pool_payload.get('pools', {}) if isinstance(pool_payload, dict) else {},
        'pool_summary': pool_payload.get('pool_summary') if include_summary and isinstance(pool_payload, dict) else None,
        'pool_probe_running': pool_probe_running,
        'pool_probe_paused': pool_probe_paused,
        'pool_probe_progress': progress,
        'custom_checks': pool_payload.get('custom_checks') if include_custom_checks and isinstance(pool_payload, dict) else None,
        'timestamp': now,
    }
    cache_store = _ctx(ctx, 'store_pools_api_cache')
    if cache_enabled and cache_store:
        serialized = cache_store(current_keys, protocols, payload, timestamp=now)
        if isinstance(serialized, str):
            return serialized
    return payload


def _pool_probe_payload(ctx):
    progress = _ctx(ctx, 'get_pool_probe_progress')()
    running = _pool_probe_running(progress)
    paused = _pool_probe_paused(ctx, progress)
    return {
        'status': 'running' if running else ('paused' if paused else 'idle'),
        'running': running,
        'paused': paused,
        'progress': progress,
    }


def _telegram_call_learning_payload(ctx):
    snapshot = _call(ctx, 'telegram_call_learning_snapshot') or {}
    return {'telegram_call_learning': snapshot}


def _static_file(ctx, path):
    static_dir = _ctx(ctx, 'static_dir')
    if not static_dir:
        return None
    if path == '/static/telegram.svg':
        return os.path.join(static_dir, 'telegram.svg')
    if path == '/static/youtube.svg':
        return os.path.join(static_dir, 'youtube.svg')
    if _ctx(ctx, 'service_icons_enabled', False) and path.startswith('/static/service-icons/'):
        icon_name = posixpath.basename(path)
        return os.path.join(static_dir, 'service-icons', icon_name)
    return None


def _protocol_panel_payload(ctx, query):
    params = parse_qs(query or '', keep_blank_values=True)
    protocol = (params.get('proto') or params.get('protocol') or [''])[0]
    build_protocol_panel = _ctx(ctx, 'build_protocol_panel')
    if not protocol or not build_protocol_panel:
        return {'ok': False, 'error': 'Неизвестный протокол'}
    try:
        panel_html = build_protocol_panel(protocol)
    except ValueError as exc:
        return {'ok': False, 'error': str(exc)}
    return {'ok': True, 'protocol': protocol, 'html': panel_html}


def _protocol_check_panel_payload(ctx, query):
    params = parse_qs(query or '', keep_blank_values=True)
    protocol = (params.get('proto') or params.get('protocol') or [''])[0]
    build_protocol_check_panel = _ctx(ctx, 'build_protocol_check_panel')
    if not protocol or not build_protocol_check_panel:
        return {'ok': False, 'error': 'Неизвестный протокол'}
    try:
        check_html = build_protocol_check_panel(protocol)
    except ValueError as exc:
        return {'ok': False, 'error': str(exc)}
    return {'ok': True, 'protocol': protocol, 'html': check_html}


def _router_metrics_payload(ctx, query):
    params = parse_qs(query or '', keep_blank_values=True)
    raw_history = (params.get('history') or params.get('include_history') or [''])[0]
    include_history = str(raw_history or '').strip().lower() in ('1', 'true', 'yes', 'on')
    snapshot = _ctx(ctx, 'router_metrics_snapshot')
    if not snapshot:
        return {}
    try:
        return snapshot(include_history=include_history)
    except TypeError:
        return snapshot()


def _truthy_query(params, *names):
    for name in names:
        value = (params.get(name) or [''])[0]
        if str(value or '').strip().lower() in ('1', 'true', 'yes', 'on'):
            return True
    return False


def _router_health_payload(ctx, query):
    params = parse_qs(query or '', keep_blank_values=True)
    compact = not _truthy_query(params, 'full')
    sample_cpu = not _truthy_query(params, 'skip_cpu', 'no_cpu')
    force_refresh = _truthy_query(params, 'force', 'force_refresh')
    prime_cpu = _truthy_query(params, 'prime', 'prime_cpu')
    snapshot = _ctx(ctx, 'router_health_snapshot')
    if not snapshot:
        return {}
    try:
        return snapshot(compact=compact, sample_cpu=sample_cpu, force_refresh=force_refresh, prime_cpu=prime_cpu)
    except TypeError:
        try:
            return snapshot(compact=compact)
        except TypeError:
            return snapshot()


def dispatch(ctx, path, query=''):
    if path == '/api/route_move_status':
        import route_move_runtime
        return {'kind': 'json', 'payload': route_move_runtime.snapshot(), 'status': 200}
    if path == '/route-diagnostics':
        return {'kind': 'html', 'html': _call(ctx, 'route_diagnostics_page') or ''}
    if path == '/api/route_diagnostics':
        return {'kind': 'json', 'payload': _call(ctx, 'route_diagnostics_payload') or {}, 'status': 200}
    if path in PAGE_ROUTES:
        build_form = _ctx(ctx, 'build_form')
        consume_flash_message = _ctx(ctx, 'consume_flash_message')
        return {'kind': 'html', 'html': build_form(consume_flash_message())}
    if path == '/static/app.css':
        return {
            'kind': 'text',
            'text': _call(ctx, 'build_style_asset') or '',
            'content_type': 'text/css; charset=utf-8',
            'cache_seconds': 300,
        }
    if path == '/static/app.js':
        return {
            'kind': 'text',
            'text': _call(ctx, 'build_script_asset') or '',
            'content_type': 'application/javascript; charset=utf-8',
            'cache_seconds': 300,
        }
    if path == '/api/status':
        return {'kind': 'json', 'payload': _status_payload(ctx, query), 'status': 200}
    if path == '/api/ui_background':
        return {'kind': 'json', 'payload': _call(ctx, 'web_background_payload') or {}, 'status': 200}
    if path == '/ui/background.webp':
        filepath = _call(ctx, 'web_background_file_path')
        if filepath:
            return {
                'kind': 'file',
                'path': filepath,
                'content_type': 'image/webp',
                'cache_control': 'private, max-age=31536000, immutable',
            }
        return None
    if path == '/api/unblock_list':
        params = parse_qs(query or '', keep_blank_values=True)
        list_name = str((params.get('name') or [''])[0] or '').strip()
        if not list_name:
            return {'kind': 'json', 'payload': {'ok': False, 'error': 'List name is required'}, 'status': 400}
        try:
            payload = _ctx(ctx, 'unblock_list_payload')(list_name)
        except Exception as exc:
            return {'kind': 'json', 'payload': {'ok': False, 'error': str(exc)}, 'status': 400}
        return {'kind': 'json', 'payload': payload, 'status': 200}
    if path == '/api/pools' and _ctx(ctx, 'pool_enabled', False):
        payload = _pools_payload(ctx, query)
        if isinstance(payload, str):
            return {'kind': 'json_text', 'text': payload, 'status': 200}
        return {'kind': 'json', 'payload': payload, 'status': 200}
    if path == '/api/command_state':
        return {'kind': 'json', 'payload': _ctx(ctx, 'get_web_command_state')(), 'status': 200}
    if path == '/api/update_status':
        return {'kind': 'json', 'payload': _ctx(ctx, 'update_status_snapshot', lambda: {})(), 'status': 200}
    if path == '/api/router_health':
        return {'kind': 'json', 'payload': _router_health_payload(ctx, query), 'status': 200}
    if path == '/api/event_history':
        event_history_payload = _ctx(ctx, 'event_history_payload')
        if event_history_payload:
            return {'kind': 'json', 'payload': event_history_payload(), 'status': 200}
        events = _ctx(ctx, 'event_history_snapshot', lambda: [])()
        return {
            'kind': 'json',
            'payload': {'events': events, 'html': web_form_blocks.render_event_history_html(events)},
            'status': 200,
        }
    if path == '/api/router_metrics':
        return {'kind': 'json', 'payload': _router_metrics_payload(ctx, query), 'status': 200}
    if path == '/api/route_intersections' and _ctx(ctx, 'pool_enabled', False):
        return {'kind': 'json', 'payload': _ctx(ctx, 'route_intersections_snapshot', lambda: {})(), 'status': 200}
    if path == '/api/service_routes' and _ctx(ctx, 'pool_enabled', False):
        return {'kind': 'json', 'payload': _ctx(ctx, 'service_routes_payload', lambda: {})(), 'status': 200}
    if path == '/api/pool_probe' and _ctx(ctx, 'pool_enabled', False):
        return {'kind': 'json', 'payload': _pool_probe_payload(ctx), 'status': 200}
    if path == '/api/telegram_call_learning':
        return {'kind': 'json', 'payload': _telegram_call_learning_payload(ctx), 'status': 200}
    if path == '/api/protocol_panel' and _ctx(ctx, 'pool_enabled', False):
        payload = _protocol_panel_payload(ctx, query)
        return {'kind': 'json', 'payload': payload, 'status': 200 if payload.get('ok') else 400}
    if path == '/api/protocol_check_panel' and _ctx(ctx, 'pool_enabled', False):
        payload = _protocol_check_panel_payload(ctx, query)
        return {'kind': 'json', 'payload': payload, 'status': 200 if payload.get('ok') else 400}

    filepath = _static_file(ctx, path)
    if filepath:
        return {'kind': 'png', 'path': filepath}
    return None

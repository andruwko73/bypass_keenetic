import time

from protocol_catalog import PROTOCOL_DISPLAY_ORDER


POOL_PROTOCOLS = PROTOCOL_DISPLAY_ORDER


def _clear_forced_recovery(state):
    state['force_recovery'] = False
    state['hard_failure'] = False
    state['failure_key_id'] = ''


def _recent_active_success(
    *,
    state,
    now,
    proxy_mode,
    load_current_keys,
    key_probe_cache=None,
    hash_key=None,
    ttl=0,
):
    ttl = float(ttl or 0)
    if ttl <= 0:
        return False
    try:
        last_ok = float(state.get('last_ok') or 0)
    except (TypeError, ValueError):
        last_ok = 0.0
    if last_ok and last_ok > float(state.get('last_fail') or 0) and 0 <= now - last_ok <= ttl:
        return True
    if not callable(load_current_keys) or not callable(hash_key):
        return False
    try:
        current_keys = load_current_keys()
    except Exception:
        return False
    active_key = (current_keys.get(proxy_mode) or '').strip()
    if not active_key:
        return False
    try:
        probe_cache = key_probe_cache() if callable(key_probe_cache) else key_probe_cache
    except Exception:
        probe_cache = None
    active_probe = probe_cache.get(hash_key(active_key), {}) if probe_cache else {}
    try:
        checked_ts = float(active_probe.get('ts') or 0)
    except (TypeError, ValueError):
        checked_ts = 0.0
    return bool(active_probe.get('tg_ok') is True and checked_ts > float(state.get('last_fail') or 0) and 0 <= now - checked_ts <= ttl)


def _active_key_for_mode(load_current_keys, proxy_mode):
    if not callable(load_current_keys):
        return ''
    try:
        current_keys = load_current_keys()
    except Exception:
        return ''
    return (current_keys.get(proxy_mode) or '').strip()


def _record_active_telegram_success(record_key_probe, proxy_mode, active_key):
    if not callable(record_key_probe) or not active_key:
        return
    try:
        record_key_probe(proxy_mode, active_key, tg_ok=True, yt_ok=None)
    except Exception:
        pass


def attempt_auto_failover(
    *,
    state,
    pool_probe_locked,
    proxy_mode,
    proxy_url,
    check_telegram_api,
    load_current_keys,
    load_key_pools,
    failover_candidates,
    find_pool_failover_candidate,
    install_key_for_protocol,
    update_proxy,
    set_active_key,
    record_key_probe,
    log,
    grace_seconds,
    switch_cooldown_seconds,
    check_timeouts=(4, 6),
    protocols=POOL_PROTOCOLS,
    key_probe_cache=None,
    hash_key=None,
    is_transient_failure=None,
    transient_success_ttl=0,
    recent_success_ttl=0,
    recent_failure_backoff_seconds=0,
    skip_failed_candidates=False,
    startup_hold_seconds=0,
    min_consecutive_failures=1,
    repair_active_proxy=None,
    audit_key_switch=None,
    defer_switch=None,
    confirm_candidate=None,
    confirm_services=None,
    candidate_still_valid=None,
    begin_switch_transaction=None,
    update_switch_transaction=None,
    clear_switch_transaction=None,
    restore_key_for_protocol=None,
    max_runtime_candidates=3,
    time_provider=time.time,
):
    def decision(event, message):
        state['event_code'] = event
        try:
            log(message)
        finally:
            state.pop('event_code', None)

    now = time_provider()
    force_recovery = bool(state.get('force_recovery'))
    failure_key_id = str(state.get('failure_key_id') or '')
    if force_recovery and failure_key_id and callable(hash_key):
        active_key = _active_key_for_mode(load_current_keys, proxy_mode)
        if not active_key or hash_key(active_key) != failure_key_id:
            force_recovery = False
            state['force_recovery'] = False
            state['hard_failure'] = False
            state['failure_key_id'] = ''
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
    if state['in_progress']:
        return False
    if pool_probe_locked and pool_probe_locked():
        return False
    if (
        not force_recovery and
        state['last_attempt'] and
        now - state['last_attempt'] < (min(30, switch_cooldown_seconds) if state.get('empty_attempt') else switch_cooldown_seconds)
    ):
        return False

    if not force_recovery and _recent_active_success(
        state=state,
        now=now,
        proxy_mode=proxy_mode,
        load_current_keys=load_current_keys,
        key_probe_cache=key_probe_cache,
        hash_key=hash_key,
        ttl=recent_success_ttl,
    ):
        state['last_fail'] = 0.0
        state['consecutive_failures'] = 0
        state['last_failure_message'] = ''
        return False

    startup_hold = float(startup_hold_seconds or 0)
    if startup_hold > 0 and not force_recovery:
        try:
            started_at = float(state.get('started_at') or 0)
        except (TypeError, ValueError):
            started_at = 0.0
        if started_at and now - started_at < startup_hold:
            if state.get('last_fail'):
                state['last_fail'] = 0.0
                state['consecutive_failures'] = 0
                state['last_failure_message'] = ''
                log('Auto-failover: startup hold is active; Telegram key switch skipped.')
            return False

    connect_timeout, read_timeout = check_timeouts
    try:
        last_fail = float(state.get('last_fail') or 0.0)
    except (TypeError, ValueError):
        last_fail = 0.0

    if last_fail and not force_recovery and now - last_fail < grace_seconds:
        return False

    if last_fail:
        failure_message = str(state.get('last_failure_message') or 'Previous Telegram API check failed.')
    else:
        ok, failure_message = check_telegram_api(proxy_url, connect_timeout=connect_timeout, read_timeout=read_timeout)
        if ok is None:
            log('Auto-failover: Telegram health worker did not return a result; key switch deferred.')
            return False
        if ok:
            state['last_ok'] = now
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            _clear_forced_recovery(state)
            _record_active_telegram_success(
                record_key_probe,
                proxy_mode,
                _active_key_for_mode(load_current_keys, proxy_mode),
            )
            return False

        try:
            started_at = float(state.get('started_at') or 0)
        except (TypeError, ValueError):
            started_at = 0.0
        if not force_recovery and startup_hold > 0 and started_at and now - started_at < startup_hold:
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            log('Auto-failover: startup hold is active; key switch skipped after failed Telegram check.')
            return False

    current_keys = None
    recent_ttl = float(recent_success_ttl or 0)
    if recent_ttl > 0 and not force_recovery:
        try:
            last_ok = float(state.get('last_ok') or 0)
        except (TypeError, ValueError):
            last_ok = 0.0
        if last_ok and last_ok > float(state.get('last_fail') or 0) and 0 <= now - last_ok <= recent_ttl:
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            log('Auto-failover: active Telegram key had a recent successful check; switch skipped after a temporary failure.')
            return False
        current_keys = load_current_keys()
        active_key = (current_keys.get(proxy_mode) or '').strip()
        probe_cache = key_probe_cache() if callable(key_probe_cache) else key_probe_cache
        active_probe = probe_cache.get(hash_key(active_key), {}) if probe_cache and hash_key and active_key else {}
        try:
            checked_ts = float(active_probe.get('ts') or 0)
        except (TypeError, ValueError):
            checked_ts = 0.0
        if (
            active_probe.get('tg_ok') is True and
            checked_ts and
            checked_ts > float(state.get('last_fail') or 0) and
            0 <= now - checked_ts <= recent_ttl
        ):
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            log('Auto-failover: active Telegram key is recently marked working in the pool cache; switch skipped.')
            return False

    if (
        not force_recovery and
        callable(is_transient_failure) and
        is_transient_failure(failure_message)
    ):
        ttl = float(transient_success_ttl or 0)
        try:
            last_ok = float(state.get('last_ok') or 0)
        except (TypeError, ValueError):
            last_ok = 0.0
        if last_ok and last_ok > float(state.get('last_fail') or 0) and 0 <= now - last_ok <= ttl:
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            log('Auto-failover: временный сбой Telegram API после недавнего успешного ответа; переключение пропущено.')
            return False
        current_keys = current_keys if current_keys is not None else load_current_keys()
        active_key = (current_keys.get(proxy_mode) or '').strip()

        probe_cache = key_probe_cache() if callable(key_probe_cache) else key_probe_cache
        active_probe = probe_cache.get(hash_key(active_key), {}) if probe_cache and hash_key and active_key else {}
        try:
            checked_ts = float(active_probe.get('ts') or 0)
        except (TypeError, ValueError):
            checked_ts = 0.0
        if (
            active_probe.get('tg_ok') is True and
            checked_ts and
            checked_ts > float(state.get('last_fail') or 0) and
            0 <= now - checked_ts <= ttl
        ):
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            log('Auto-failover: временный сбой Telegram API, активный ключ недавно проверялся успешно; переключение пропущено.')
            return False

    if not state['last_fail']:
        state['last_fail'] = now
        state['last_failure_message'] = failure_message
        state['consecutive_failures'] = 0
        return False

    confirm_connect_timeout = max(float(connect_timeout or 0), 5.0)
    confirm_read_timeout = max(float(read_timeout or 0), 8.0)
    confirm_ok, confirm_message = check_telegram_api(
        proxy_url,
        connect_timeout=confirm_connect_timeout,
        read_timeout=confirm_read_timeout,
    )
    if confirm_ok is None:
        log('Auto-failover: repeated Telegram health check did not return a result; key switch deferred.')
        return False
    if confirm_ok:
        state['last_ok'] = now
        state['last_fail'] = 0.0
        state['consecutive_failures'] = 0
        state['last_failure_message'] = ''
        _clear_forced_recovery(state)
        _record_active_telegram_success(
            record_key_probe,
            proxy_mode,
            _active_key_for_mode(load_current_keys, proxy_mode),
        )
        decision('skip', 'Auto-failover: repeated Telegram API check for the active key succeeded; switch skipped.')
        return False
    failure_message = confirm_message or failure_message
    state['last_failure_message'] = failure_message
    state['last_fail'] = now

    min_failures = max(1, int(min_consecutive_failures or 1))
    state['consecutive_failures'] = int(state.get('consecutive_failures') or 0) + 1
    if state['consecutive_failures'] < min_failures:
        decision('confirm_fail',
            f'Auto-failover: Telegram API failed confirmation '
            f'{state["consecutive_failures"]}/{min_failures}; '
            'current key is kept until failures repeat.'
        )
        return False

    if callable(defer_switch):
        try:
            if defer_switch(
                state=state,
                proxy_mode=proxy_mode,
                failure_message=failure_message,
                now=now,
                min_consecutive_failures=min_failures,
            ):
                return False
        except Exception as exc:
            log(f'Auto-failover: traffic guard callback failed: {exc}')

    state['in_progress'] = True
    try:
        if callable(repair_active_proxy):
            try:
                repaired = bool(repair_active_proxy(proxy_mode, failure_message))
            except Exception as exc:
                repaired = False
                log(f'Auto-failover: active proxy repair failed: {exc}')
            if repaired:
                repair_ok, repair_message = check_telegram_api(
                    proxy_url,
                    connect_timeout=max(float(connect_timeout or 0), 5.0),
                    read_timeout=max(float(read_timeout or 0), 8.0),
                )
                if repair_ok is None:
                    log('Auto-failover: Telegram health worker did not return a result after endpoint repair; key switch deferred.')
                    return False
                if repair_ok:
                    state['last_ok'] = time_provider()
                    state['last_fail'] = 0.0
                    state['consecutive_failures'] = 0
                    state['last_failure_message'] = ''
                    _clear_forced_recovery(state)
                    decision('skip', 'Auto-failover: active proxy endpoint repair restored Telegram API; key switch skipped.')
                    return False
                failure_message = repair_message or failure_message

        current_keys = current_keys if current_keys is not None else load_current_keys()
        active_key = (current_keys.get(proxy_mode) or '').strip()

        def restore_original_key():
            try:
                restore = restore_key_for_protocol or install_key_for_protocol
                restore(proxy_mode, active_key, verify=False)
                restore_result = update_proxy(proxy_mode)
                if isinstance(restore_result, tuple) and restore_result and restore_result[0] is False:
                    raise RuntimeError(str(restore_result[1] or 'failed to restore previous proxy'))
                set_active_key(proxy_mode, active_key)
                if callable(clear_switch_transaction):
                    clear_switch_transaction()
                return True
            except Exception as restore_exc:
                log(
                    f'Auto-failover: failed to restore previous {proxy_mode} key after '
                    f'candidate check: {restore_exc}'
                )
                return False

        probe_cache = key_probe_cache() if callable(key_probe_cache) else key_probe_cache
        exclude_keys = {
            str(key_value or '').strip()
            for proto, key_value in (current_keys or {}).items()
            if proto != proxy_mode and str(key_value or '').strip()
        }
        candidates = failover_candidates(
            load_key_pools(),
            proxy_mode,
            active_key,
            protocols=protocols,
            key_probe_cache=probe_cache,
            hash_key=hash_key,
            service='telegram',
            exclude_keys=exclude_keys,
            recent_failure_backoff_seconds=recent_failure_backoff_seconds,
            skip_failed=skip_failed_candidates,
            now=now,
        )

        state['available_candidates'] = len(candidates)
        state['route'] = proxy_mode
        if not candidates:
            state['last_attempt'] = time_provider()
            state['empty_attempt'] = True
            if recent_failure_backoff_seconds:
                decision('skip', 'Auto-failover: нет кандидатов вне окна недавних отказов; повторная проверка отложена.')
            else:
                decision('skip', 'Auto-failover: ключей в пулах нет, переключать не на что.')
            return False

        log(
            f'Auto-failover: Telegram API не отвечает >{grace_seconds}s '
            f'(режим {proxy_mode}). Проверяем кандидатов через временный xray.'
        )
        remaining_candidates = list(candidates)
        attempted_candidates = 0
        try:
            max_attempts = max(1, int(max_runtime_candidates or 1))
        except (TypeError, ValueError):
            max_attempts = 3
        while remaining_candidates and attempted_candidates < max_attempts:
            candidate = find_pool_failover_candidate(remaining_candidates, service='telegram')
            if not candidate:
                break

            proto, key_value, tg_ok, yt_ok = candidate
            if callable(candidate_still_valid) and not candidate_still_valid(proto, key_value):
                decision('skip', 'Auto-failover: маршрут или пул изменился; устаревшее переключение отменено.')
                return False
            attempted_candidates += 1
            remaining_candidates = [
                item for item in remaining_candidates
                if not (item[0] == proto and item[1] == key_value)
            ]
            if callable(begin_switch_transaction) and not begin_switch_transaction(
                proto,
                active_key,
                key_value,
            ):
                log('Auto-failover: transaction checkpoint could not be persisted; switch aborted.')
                return False
            state.pop('empty_attempt', None)
            try:
                result = install_key_for_protocol(proto, key_value, verify=False)
            except Exception as exc:
                from proxy_apply_result import AutomaticApplyBlocked
                if isinstance(exc, AutomaticApplyBlocked):
                    if callable(clear_switch_transaction):
                        clear_switch_transaction()
                    state['last_attempt'] = time_provider()
                    state['deferred_reason'] = str(exc)
                    _clear_forced_recovery(state)
                    log(f'Auto-failover: {exc}')
                    return False
                record_key_probe(
                    proto,
                    key_value,
                    tg_ok=False,
                    yt_ok=None,
                    verification_kind='runtime',
                    allow_recent_success_downgrade=True,
                )
                log(f'Auto-failover: ошибка установки {proto} ключа; пробуем следующий кандидат: {exc}')
                if not restore_original_key():
                    return False
                continue

            if callable(update_switch_transaction) and not update_switch_transaction('candidate_installed'):
                log('Auto-failover: candidate installation checkpoint could not be persisted; restoring previous key.')
                restore_original_key()
                return False

            try:
                update_result = update_proxy(proto)
                if isinstance(update_result, tuple) and update_result and update_result[0] is False:
                    raise RuntimeError(str(update_result[1] or 'failed to activate candidate proxy'))
                if callable(confirm_candidate):
                    confirm_ok, confirm_message = confirm_candidate(proto, key_value)
                else:
                    confirm_ok, confirm_message = check_telegram_api(
                        proxy_url,
                        connect_timeout=max(float(connect_timeout or 0), 5.0),
                        read_timeout=max(float(read_timeout or 0), 8.0),
                    )
            except Exception as exc:
                confirm_ok, confirm_message = False, f'candidate activation failed: {exc}'
            if confirm_ok is not True:
                record_key_probe(
                    proto,
                    key_value,
                    tg_ok=False,
                    yt_ok=None,
                    verification_kind='runtime',
                    allow_recent_success_downgrade=True,
                )
                status = 'unavailable' if confirm_ok is None else 'failed'
                log(
                    f'Auto-failover: candidate {proto} passed temporary Xray screening but {status} '
                    f'on the permanent proxy; trying the next candidate. {confirm_message}'
                )
                if not restore_original_key():
                    return False
                continue

            if callable(confirm_services):
                try:
                    services_ok, services_message = confirm_services(proto, key_value)
                except Exception:
                    services_ok, services_message = None, 'Проверка сервисов недоступна; прежний ключ восстанавливается.'
                if services_ok is not True:
                    log(f'Auto-failover: {services_message}')
                    if not restore_original_key():
                        return False
                    continue
            if callable(candidate_still_valid) and not candidate_still_valid(proto, key_value):
                restore_original_key()
                return False
            if callable(update_switch_transaction) and not update_switch_transaction('candidate_verified'):
                log('Auto-failover: candidate verification checkpoint could not be persisted; restoring previous key.')
                restore_original_key()
                return False
            set_active_key(proto, key_value)
            switched_at = time_provider()
            state['last_ok'] = switched_at
            state['last_fail'] = 0.0
            state['consecutive_failures'] = 0
            state['last_failure_message'] = ''
            state['last_attempt'] = switched_at
            _clear_forced_recovery(state)
            try:
                if callable(clear_switch_transaction):
                    clear_switch_transaction()
                if callable(audit_key_switch):
                    audit_key_switch('telegram_auto_failover', proto, key_value, failure_message)
                record_key_probe(proto, key_value, tg_ok=True, yt_ok=yt_ok, verification_kind='runtime')
            except Exception as exc:
                log(f'Auto-failover: committed; bookkeeping deferred ({type(exc).__name__}).')
            decision('switch',
                f'Auto-failover: переключено на {proto}; Telegram API подтверждён через рабочий Xray. {result}'
            )
            return True

        if not attempted_candidates:
            state['empty_attempt'] = True
            state['last_attempt'] = time_provider()
            decision('skip', 'Auto-failover: нет кандидата с подтверждёнными сервисами маршрута; текущий ключ сохранён.')
            return False
        if not restore_original_key():
            return False
        log(
            f'Auto-failover: {attempted_candidates} candidate(s) did not pass confirmation on the permanent proxy; '
            f'previous {proxy_mode} configuration restored without marking it working.'
        )
        return False
    finally:
        state['in_progress'] = False

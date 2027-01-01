import time

import subscription_runtime


@subscription_runtime.key_pool_store.subscription_label_cache()
def refresh_subscription_once(
    proto,
    record,
    *,
    source='auto',
    auto_refresh_allowed,
    fetch_keys,
    add_keys_to_pool,
    update_record,
    write_log,
    time_provider=time.time,
    track_probes=False,
    current_source=None,
):
    """Refresh one managed subscription without owning application state."""
    record = record if isinstance(record, dict) else {}
    url = str(record.get('url') or '').strip()
    if not url or not bool(record.get('hwid_enabled')):
        return False
    if source == 'auto' and not auto_refresh_allowed(proto):
        return False

    attempt_at = float(time_provider())
    try:
        fetched, error = fetch_keys(url, use_router_hwid=True)
        # The fetch can outlive a source edit or deletion. The caller
        # holds the subscription operation lock through both commits.
        if current_source is not None and current_source() != record:
            return False
        if error:
            raise ValueError(error)
        previous_managed_keys = record.get('managed_keys', [])
        candidate_keys = subscription_runtime.subscription_keys_for_protocol(proto, fetched)
        try:
            subscription_runtime.validate_subscription_snapshot(
                proto,
                fetched,
                record.get('imported_keys', previous_managed_keys),
            )
        except subscription_runtime.SuspiciousSubscriptionShrink as exc:
            update_record(
                proto,
                url=url,
                hwid_enabled=True,
                last_attempt_at=attempt_at,
                last_error=str(exc),
            )
            write_log(
                f'Subscription {source} refresh for {proto} blocked destructive shrink: '
                f'fetched={len(candidate_keys)}, previous={len(previous_managed_keys)}'
            )
            return False

        _pools, added_keys, removed_keys, managed_keys, retained_keys = add_keys_to_pool(
            proto,
            fetched,
            sync_subscription=True,
            previous_managed_keys=previous_managed_keys,
            subscription_url=url,
        )
        pending = {}
        if track_probes:
            # A previous attempt may have committed the pool but failed
            # before committing the source. Recover that delta as well.
            import hashlib
            previous = set(record.get('imported_keys', previous_managed_keys))
            old_ids = set(record.get('pending_probe_ids') or ())
            added = set(added_keys)
            pending['pending_probe_ids'] = []
            for key in candidate_keys:
                key_id = hashlib.sha1(key.encode('utf-8', errors='ignore')).hexdigest()
                if key in added or key not in previous or key_id in old_ids:
                    pending['pending_probe_ids'].append(key_id)
        update_record(
            proto,
            url=url,
            hwid_enabled=True,
            last_attempt_at=attempt_at,
            last_success_at=float(time_provider()),
            last_error='',
            managed_keys=managed_keys,
            imported_keys=candidate_keys,
            **pending,
        )
        write_log(
            f'Subscription {source} refresh for {proto}: added={len(added_keys)}, '
            f'removed={len(removed_keys)}, retained_active={len(retained_keys)}, total={len(managed_keys)}'
        )
        return True
    except Exception as exc:
        if current_source is not None and current_source() != record:
            return False
        error_summary = subscription_runtime.subscription_request_error_summary(exc)
        update_record(
            proto,
            url=url,
            hwid_enabled=True,
            last_attempt_at=attempt_at,
            last_error=error_summary,
        )
        write_log(f'Subscription {source} refresh for {proto} failed: {error_summary}')
        return False

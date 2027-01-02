import ipaddress
import math
import os
import subprocess

from protocol_catalog import PROTOCOL_DISPLAY_ORDER, PROTOCOL_ROUTE_NAMES

from service_catalog import (
    CUSTOM_CHECK_PRESETS,
    SERVICE_LIST_SOURCES,
    global_route_exclude_entries,
    normalize_route_entry,
    service_route_entries,
    shared_service_route_entries,
)
from unblock_lists import (
    run_list_refresh,
    BASE_LABELS,
    UNBLOCK_DIR,
    UNBLOCK_UPDATE_SCRIPT,
    read_unblock_list_entries,
    write_unblock_list_entries,
)


PROTOCOL_ROUTES = dict(PROTOCOL_ROUTE_NAMES)

ROUTE_PROTOCOLS = {route: proto for proto, route in PROTOCOL_ROUTES.items()}
ROUTE_ORDER = list(PROTOCOL_DISPLAY_ORDER)

ROUTE_PROFILES = [
    {
        'id': 'youtube_vless2_rest_vless',
        'label': 'YouTube -> Vless 2, остальное -> Vless 1',
        'description': 'Сценарий для раздельных ключей: видео отдельно, Telegram и сервисы отдельно.',
        'youtube_protocol': 'vless2',
        'default_protocol': 'vless',
    },
    {
        'id': 'all_vless',
        'label': 'Все сервисы -> Vless 1',
        'description': 'Один рабочий ключ Vless 1 обслуживает все готовые маршруты.',
        'default_protocol': 'vless',
    },
    {
        'id': 'all_vless2',
        'label': 'Все сервисы -> Vless 2',
        'description': 'Один рабочий ключ Vless 2 обслуживает все готовые маршруты.',
        'default_protocol': 'vless2',
    },
]


def protocol_label(proto):
    route = PROTOCOL_ROUTES.get(proto, proto)
    return BASE_LABELS.get(route, proto)


def protocol_options():
    return [{'value': proto, 'label': protocol_label(proto)} for proto in ROUTE_ORDER]


def route_service_items(*, include_core=True, presets=None):
    items = []
    seen = set()
    preset_items = list(presets or CUSTOM_CHECK_PRESETS)
    presets_by_id = {
        str(item.get('id') or ''): item
        for item in preset_items
        if isinstance(item, dict) and item.get('id')
    }

    def add(service_key, source=None):
        if service_key in seen:
            return
        source = source or SERVICE_LIST_SOURCES.get(service_key) or {}
        if not source.get('entries'):
            return
        seen.add(service_key)
        preset = presets_by_id.get(service_key, {})
        item = {
            'id': service_key,
            'label': source.get('label') or preset.get('label') or service_key,
            'icon': preset.get('icon') or source.get('icon') or '',
            'badge': preset.get('badge') or '',
            'url': preset.get('url') or source.get('url') or '',
            'routes': service_route_entries(service_key),
            'is_custom_check': bool(preset),
        }
        if service_key == 'telegram':
            item['badge'] = item.get('badge') or 'TG'
        if service_key == 'youtube':
            item['badge'] = item.get('badge') or 'YT'
        items.append(item)

    if include_core:
        add('telegram')
        add('youtube')
    for preset in preset_items:
        add(preset.get('id'))
    return items


def _service_entries(service_key):
    entries = []
    seen = set()
    for value in service_route_entries(service_key):
        item = str(value or '').strip()
        if item and item not in seen:
            seen.add(item)
            entries.append(item)
    if not entries:
        raise ValueError(f'У сервиса {service_key} нет готового списка адресов')
    return entries


def _service_profile_enabled(service_key):
    source = SERVICE_LIST_SOURCES.get(service_key) or {}
    return bool(source.get('route_profile_enabled', True))


def _service_state_entries(service_key):
    return set(_service_entries(service_key))


def _read_route(route, unblock_dir):
    try:
        return set(read_unblock_list_entries(route, unblock_dir=unblock_dir))
    except FileNotFoundError:
        return set()


def _read_all_routes(unblock_dir):
    return {
        route: _read_route(route, unblock_dir)
        for route in PROTOCOL_ROUTES.values()
    }


def _write_routes(route_entries, unblock_dir):
    os.makedirs(unblock_dir, exist_ok=True)
    for route, entries in route_entries.items():
        write_unblock_list_entries(route, entries, unblock_dir=unblock_dir)


def _remove_global_route_excludes(route_entries, preserve_entries=None):
    preserved = {
        normalize_route_entry(value)
        for value in preserve_entries or []
        if str(value or '').strip()
    }
    excluded = {
        normalize_route_entry(value)
        for value in global_route_exclude_entries()
        if str(value or '').strip()
    } - preserved
    removed = 0
    for values in route_entries.values():
        stale = {entry for entry in values if normalize_route_entry(entry) in excluded}
        if stale:
            values.difference_update(stale)
            removed += len(stale)
    return removed


def _shared_service_entry_set():
    return {
        normalize_route_entry(value)
        for value in shared_service_route_entries()
        if str(value or '').strip()
    }


def _removable_service_entries(entries, shared_entries):
    return {
        entry for entry in entries
        if normalize_route_entry(entry) not in shared_entries
    }


def _run_update(update_script):
    if update_script:
        run_list_refresh(update_script)


def service_route_state(
    service_key, *, unblock_dir=UNBLOCK_DIR, route_entries=None,
    service_entries=None, shared_entries=None,
):
    try:
        entries = set(service_entries) if service_entries is not None else set(_service_state_entries(service_key))
    except ValueError:
        entries = set()
    total = len(entries)
    routes = {}
    complete = []
    partial = []
    specific = []
    if shared_entries is None:
        shared_entries = _shared_service_entry_set()
    # Coverage includes shared dependencies. Only the entries that would
    # move with this service are evidence of its actual list assignment.
    own_entries = _removable_service_entries(entries, shared_entries)
    route_entries = route_entries if route_entries is not None else _read_all_routes(unblock_dir)
    for proto in ROUTE_ORDER:
        route = PROTOCOL_ROUTES[proto]
        matches = entries & (route_entries.get(route) or set())
        matched = len(matches)
        if not own_entries.isdisjoint(matches):
            specific.append(proto)
        routes[proto] = {'matched': matched, 'total': total}
        if total and matched == total:
            complete.append(proto)
        elif matched:
            partial.append(proto)
    return {
        'service_key': service_key,
        'total': total,
        'routes': routes,
        'complete_protocols': complete,
        'partial_protocols': partial,
        'specific_protocols': specific,
        'label': route_state_label(complete, partial, specific),
    }


def route_state_label(complete, partial, specific=None):
    if specific is None:
        return ' / '.join(protocol_label(proto) for proto in complete or partial) or 'не добавлен'
    if specific:
        prefix = 'частично: ' if len(specific) > 1 else ''
        return prefix + ' / '.join(protocol_label(proto) for proto in specific)
    if complete or partial:
        return 'только общие адреса'
    return 'не добавлен'


def service_route_summary(service_items, *, unblock_dir=UNBLOCK_DIR, route_entries=None):
    route_entries = route_entries if route_entries is not None else _read_all_routes(unblock_dir)
    summary = {}
    shared_entries = _shared_service_entry_set()
    for item in service_items or []:
        service_key = item.get('id') if isinstance(item, dict) else str(item or '')
        if not service_key:
            continue
        summary[service_key] = service_route_state(
            service_key,
            unblock_dir=unblock_dir,
            route_entries=route_entries,
            shared_entries=shared_entries,
        )
    return summary


def compact_route_summary(route_states, *, max_services=64):
    """Return the bounded, non-sensitive route assignment subset used by light status paths."""
    result = {}
    allowed_protocols = set(ROUTE_ORDER)
    for service_id, state in (route_states or {}).items():
        if len(result) >= max(1, int(max_services or 1)):
            break
        service_id = str(service_id or '').strip()
        if not service_id or not isinstance(state, dict):
            continue
        compact = {}
        for field in ('complete_protocols', 'partial_protocols'):
            values = []
            seen = set()
            for protocol in state.get(field) or []:
                protocol = str(protocol or '').strip()
                if protocol in allowed_protocols and protocol not in seen:
                    values.append(protocol)
                    seen.add(protocol)
            compact[field] = values
        result[service_id] = compact
    return result


def apply_service_route(
    service_key,
    target_protocol,
    *,
    remove_from_others=True,
    unblock_dir=UNBLOCK_DIR,
    update_script=UNBLOCK_UPDATE_SCRIPT,
    before_update=None,
):
    if target_protocol not in PROTOCOL_ROUTES:
        raise ValueError('Неизвестный протокол')
    entries = set(_service_entries(service_key))
    target_route = PROTOCOL_ROUTES[target_protocol]
    route_entries = _read_all_routes(unblock_dir)
    shared_entries = _shared_service_entry_set()
    removable_entries = _removable_service_entries(entries, shared_entries)
    removed = _remove_global_route_excludes(route_entries, preserve_entries=entries)
    before_target = set(route_entries[target_route])
    if remove_from_others:
        for route, values in route_entries.items():
            if route == target_route:
                continue
            size_before = len(values)
            values.difference_update(removable_entries)
            removed += size_before - len(values)
    route_entries[target_route].update(entries)
    added = len(route_entries[target_route] - before_target)
    changed = bool(added or removed)
    if changed:
        _write_routes(route_entries, unblock_dir)
        if callable(before_update):
            before_update()
        _run_update(update_script)
    source = SERVICE_LIST_SOURCES.get(service_key) or {}
    return {
        'service_key': service_key,
        'service_label': source.get('label') or service_key,
        'target_protocol': target_protocol,
        'target_label': protocol_label(target_protocol),
        'entries': len(entries),
        'added': added,
        'removed': removed,
        'changed': changed,
    }


def repair_service_route_catalog_drift(
    *,
    service_items=None,
    min_coverage=0.5,
    remove_from_others=True,
    unblock_dir=UNBLOCK_DIR,
    update_script=UNBLOCK_UPDATE_SCRIPT,
    before_update=None,
):
    service_items = service_items or route_service_items()
    route_entries = _read_all_routes(unblock_dir)
    repaired = []
    global_removed = _remove_global_route_excludes(route_entries)
    shared_entries = _shared_service_entry_set()
    threshold_ratio = max(0.0, min(1.0, float(min_coverage)))

    for item in service_items:
        service_key = item.get('id') if isinstance(item, dict) else str(item or '')
        if not service_key:
            continue
        if not _service_profile_enabled(service_key):
            continue
        try:
            entries = set(_service_entries(service_key))
        except ValueError:
            continue
        if not entries:
            continue

        matches = {
            proto: entries & route_entries[PROTOCOL_ROUTES[proto]]
            for proto in ROUTE_ORDER
        }
        matched_protocols = [proto for proto in ROUTE_ORDER if matches[proto]]
        if not matched_protocols:
            continue

        complete_protocols = [
            proto for proto in ROUTE_ORDER
            if len(matches[proto]) == len(entries)
        ]
        if complete_protocols:
            target_protocol = complete_protocols[0]
            reason = 'duplicate_cleanup'
        else:
            target_protocol = max(
                matched_protocols,
                key=lambda proto: (len(matches[proto]), -ROUTE_ORDER.index(proto)),
            )
            required = max(1, int(math.ceil(len(entries) * threshold_ratio)))
            if len(matches[target_protocol]) < required:
                continue
            reason = 'catalog_drift'

        target_route = PROTOCOL_ROUTES[target_protocol]
        before_target = set(route_entries[target_route])
        removed = 0
        if remove_from_others:
            removable_entries = _removable_service_entries(entries, shared_entries)
            for route, values in route_entries.items():
                if route == target_route:
                    continue
                size_before = len(values)
                values.difference_update(removable_entries)
                removed += size_before - len(values)

        route_entries[target_route].update(entries)
        added = len(route_entries[target_route] - before_target)
        if added or removed:
            source = SERVICE_LIST_SOURCES.get(service_key) or {}
            repaired.append({
                'service_key': service_key,
                'service_label': source.get('label') or service_key,
                'target_protocol': target_protocol,
                'target_label': protocol_label(target_protocol),
                'entries': len(entries),
                'matched': len(matches[target_protocol]),
                'added': added,
                'removed': removed,
                'reason': reason,
            })

    if repaired or global_removed:
        _write_routes(route_entries, unblock_dir)
        if callable(before_update):
            before_update()
        _run_update(update_script)

    return {
        'services': len(repaired),
        'entries_added': sum(item.get('added', 0) for item in repaired),
        'entries_removed': global_removed + sum(item.get('removed', 0) for item in repaired),
        'global_entries_removed': global_removed,
        'repaired': repaired,
    }


def _intersection_target_for_service(service_key, route_entries):
    # A unique complete assignment always has the highest score. Ties
    # (including two complete assignments) and no matches have no owner.
    # Presentation labels and shared-domain hints do not enter this decision.
    try:
        entries = _service_state_entries(service_key)
    except ValueError:
        return ''
    highest, owner = 0, ''
    for proto in ROUTE_ORDER:
        count = len(entries & (route_entries.get(PROTOCOL_ROUTES[proto]) or set()))
        if count > highest:
            highest, owner = count, proto
        elif count == highest:
            owner = ''
    return owner


def _service_item_id_set(service_items):
    if service_items is None:
        return None
    service_item_ids = {
        str(item.get('id') if isinstance(item, dict) else item or '').strip()
        for item in service_items
    }
    service_item_ids.discard('')
    return service_item_ids


def _issue_service_keys(issue, service_item_ids=None):
    service_keys = []
    for service_key in issue.get('service_keys') or []:
        service_key = str(service_key or '').strip()
        if not service_key or service_key in service_keys:
            continue
        if service_item_ids is not None and service_key not in service_item_ids:
            continue
        if not _service_profile_enabled(service_key):
            continue
        service_keys.append(service_key)
    return service_keys


def _service_targets(service_keys, *, unblock_dir=UNBLOCK_DIR, route_entries=None):
    targets = {}
    missing_targets = []
    if route_entries is None:
        route_entries = _read_all_routes(unblock_dir)
    for service_key in service_keys:
        target_protocol = _intersection_target_for_service(service_key, route_entries)
        if not target_protocol:
            missing_targets.append(service_key)
            continue
        targets[service_key] = target_protocol
    unique_targets = set(targets.values())
    return targets, missing_targets, unique_targets


def _service_runtime_networks(service_key):
    networks = []
    for entry in _service_entries(service_key):
        network = _runtime_ip_network(entry)
        if network:
            networks.append(network)
    return tuple(networks)


def _runtime_network_overlaps_any(network, networks):
    if not network:
        return False
    for service_network in networks or ():
        if network.version == service_network.version and network.overlaps(service_network):
            return True
    return False


def _runtime_command(args, *, run_command=subprocess.run, stdout=subprocess.PIPE, timeout=3):
    try:
        return run_command(
            args,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
    except TypeError:
        try:
            return run_command(args)
        except Exception:
            return None
    except Exception:
        return None


def _runtime_command_stdout(args, *, run_command=subprocess.run, timeout=3):
    result = _runtime_command(args, run_command=run_command, stdout=subprocess.PIPE, timeout=timeout)
    if result is None:
        return ''
    if isinstance(result, str):
        return result
    stdout = getattr(result, 'stdout', '') or ''
    if isinstance(stdout, bytes):
        return stdout.decode('utf-8', errors='ignore')
    return str(stdout or '')


def _runtime_command_ok(args, *, run_command=subprocess.run, timeout=3):
    result = _runtime_command(args, run_command=run_command, stdout=subprocess.DEVNULL, timeout=timeout)
    if isinstance(result, bool):
        return result
    if result is None:
        return False
    try:
        return int(getattr(result, 'returncode', 1) or 0) == 0
    except Exception:
        return False


def _runtime_ip_network(value):
    value = str(value or '').strip().split()[0] if str(value or '').strip() else ''
    try:
        return ipaddress.ip_network(value, strict=False)
    except Exception:
        return None


def _runtime_network_items(members):
    items = {4: [], 6: []}
    for value in members or []:
        network = _runtime_ip_network(value)
        if not network:
            continue
        items[network.version].append((
            int(network.network_address),
            int(network.broadcast_address),
            value,
            network,
        ))
    for version in items:
        items[version].sort(key=lambda item: (item[0], item[1], item[2]))
    return items


def _runtime_priority_networks(members):
    networks = {4: [], 6: []}
    for value in members or []:
        network = _runtime_ip_network(value)
        if network:
            networks[network.version].append(network)
    return networks


def _runtime_network_is_host(network):
    return bool(network and network.prefixlen == network.max_prefixlen)


def _runtime_network_in_priority(network, priority_networks):
    if not network:
        return False
    for priority_network in priority_networks.get(network.version, []):
        if network.subnet_of(priority_network):
            return True
    return False


def _runtime_priority_overlap_is_protected(left_network, right_network, left_priority, right_priority):
    left_priority_hit = _runtime_network_in_priority(left_network, left_priority)
    right_priority_hit = _runtime_network_in_priority(right_network, right_priority)
    if left_priority_hit and right_priority_hit:
        return False
    if left_priority_hit and _runtime_network_is_host(left_network):
        return True
    if right_priority_hit and _runtime_network_is_host(right_network):
        return True
    return False


def _ipv4_pair_candidates(left, right):
    """Prune only disjoint ranges from the freshly reread pair, never a report."""
    import socket

    # A few CIDRs in a large host list do not require sorting every host.
    # Keep every network and exact match. Drop a unique host only if it is
    # outside every peer prefix. The caller still applies both priorities.
    if isinstance(left, set) and isinstance(right, set):
        try:
            parse, family = socket.inet_pton, socket.AF_INET

            def prefixes(values):
                out = []
                for value in values:
                    if '/' not in value:
                        continue
                    address, bits = value.split('/')
                    length = int(bits)
                    if not 0 <= length <= 32 or str(length) != bits or len(out) == 8:
                        raise ValueError('use interval scan')
                    size = 1 << (32 - length)
                    start = int.from_bytes(parse(family, address), 'big') & -size
                    out.append((start, start + size - 1))
                return out

            a, b = prefixes(left), prefixes(right)
            shared = left & right

            def select(values, peers):
                import bisect
                ranges = []
                for lo, hi in sorted(peers):
                    if ranges and lo <= ranges[-1][1] + 1:
                        ranges[-1][1] = max(hi, ranges[-1][1])
                    else:
                        ranges.append([lo, hi])
                starts = [lo.to_bytes(4, 'big') for lo, _ in ranges]
                ends = [hi.to_bytes(4, 'big') for _, hi in ranges]
                keep = shared.copy()
                for value in values:
                    if '/' in value:
                        keep.add(value)
                        continue
                    addr = parse(family, value)
                    if starts and starts[0] <= addr <= ends[-1]:
                        if addr <= ends[bisect.bisect_right(starts, addr) - 1]:
                            keep.add(value)
                return keep

            if a or b:
                return select(left, b), select(right, a)
            for values in (left, right):
                for value in values:
                    parse(family, value)
            return shared, shared
        except (AttributeError, ValueError, OverflowError, OSError, TypeError):
            pass

    def spans(values):
        out = []
        for value in values:
            address, sep, bits = value.partition('/')
            if sep and (not bits.isdecimal() or len(bits) > 2 or
                        bits != str(int(bits)) or int(bits) > 32):
                raise ValueError('non-canonical mask')
            size = 1 << (32 - int(bits)) if sep else 1
            low = int.from_bytes(socket.inet_pton(socket.AF_INET, address), 'big') & -size
            out.append((low, low + size - 1, value))
        return sorted(out)

    def possible(items, peers):
        index = 0
        keep = []
        for low, high, value in items:
            while index < len(peers) and peers[index][1] < low:
                index += 1
            if index == len(peers):
                break
            if peers[index][0] <= high:
                keep.append(value)
        return keep

    try:
        a, b = spans(left), spans(right)
    except (AttributeError, ValueError, OverflowError, OSError, TypeError):
        return left, right
    return possible(a, b), possible(b, a)


def _runtime_overlapping_loser_members(
    loser_members,
    winner_members,
    *,
    loser_priority_members=None,
    winner_priority_members=None,
):
    if isinstance(loser_members, (set, list, tuple, frozenset)) and isinstance(
            winner_members, (set, list, tuple, frozenset)):
        if not loser_members or not winner_members:
            return []
        if len(loser_members) + len(winner_members) >= 128:
            loser_members, winner_members = _ipv4_pair_candidates(loser_members, winner_members)
            if not loser_members:
                return []
    loser_items = _runtime_network_items(loser_members)
    winner_items = _runtime_network_items(winner_members)
    loser_priority = _runtime_priority_networks(loser_priority_members)
    winner_priority = _runtime_priority_networks(winner_priority_members)
    delete_members = []
    seen = set()
    for version in (4, 6):
        winners = winner_items[version]
        winner_index = 0
        for loser_start, loser_end, loser_value, loser_network in loser_items[version]:
            while winner_index < len(winners) and winners[winner_index][1] < loser_start:
                winner_index += 1
            scan_index = winner_index
            while scan_index < len(winners) and winners[scan_index][0] <= loser_end:
                winner_start, winner_end, _winner_value, winner_network = winners[scan_index]
                if winner_end >= loser_start and not _runtime_priority_overlap_is_protected(
                    loser_network,
                    winner_network,
                    loser_priority,
                    winner_priority,
                ):
                    if loser_value not in seen:
                        seen.add(loser_value)
                        delete_members.append(loser_value)
                    break
                scan_index += 1
    return delete_members


def _runtime_set_index():
    import route_intersections

    index = {}
    for route, sets in route_intersections.ROUTE_IPSET_SETS.items():
        for set_name, kind in sets:
            index[set_name] = {'route': route, 'kind': kind}
    return index


def _runtime_priority_set(route, kind):
    import route_intersections

    return (route_intersections.ROUTE_PRIORITY_IPSET_SETS.get(route) or {}).get(kind) or ''


def _runtime_cleanup_pairs_for_issue(issue, target_protocol):
    target_route = PROTOCOL_ROUTES.get(target_protocol)
    if not target_route:
        return []
    set_index = _runtime_set_index()
    issue_sets = [
        str(set_name or '').strip()
        for set_name in issue.get('set_names') or []
        if str(set_name or '').strip()
    ]
    pairs = []
    for winner_set in issue_sets:
        winner_meta = set_index.get(winner_set) or {}
        if winner_meta.get('route') != target_route:
            continue
        winner_kind = winner_meta.get('kind')
        for loser_set in issue_sets:
            if loser_set == winner_set:
                continue
            loser_meta = set_index.get(loser_set) or {}
            if not loser_meta or loser_meta.get('route') == target_route:
                continue
            if loser_meta.get('kind') != winner_kind:
                continue
            pairs.append({
                'loser_set': loser_set,
                'winner_set': winner_set,
                'loser_route': loser_meta.get('route') or '',
                'winner_route': target_route,
                'kind': winner_kind or '',
            })
    return pairs


def _runtime_pair_deletions(pair, members):
    loser_members = members.get(pair['loser_set'], set())
    winner_members = members.get(pair['winner_set'], set())
    loser_priority = members.get(_runtime_priority_set(pair['loser_route'], pair['kind']), set())
    winner_priority = members.get(_runtime_priority_set(pair['winner_route'], pair['kind']), set())
    delete_members = _runtime_overlapping_loser_members(
        loser_members,
        winner_members,
        loser_priority_members=loser_priority,
        winner_priority_members=winner_priority,
    )
    service_networks = pair.get('service_networks')
    if service_networks is not None:
        delete_members = [
            member for member in delete_members
            if _runtime_network_overlaps_any(_runtime_ip_network(member), service_networks)
        ]
    return delete_members


def _independent_vless_batch(plans, read_members, delete_batch, check_routes):
    # The two families have disjoint members and read-only priority sets.
    # Don't reorder dependent plans, mixed targets or non-host operations.
    if len(plans) != 2 or {p['kind'] for p in plans} != {'tcp', 'udp'}:
        return None
    first = plans[0]
    routes = (first['winner_route'], first['loser_route'])
    if set(routes) != {PROTOCOL_ROUTES['vless'], PROTOCOL_ROUTES['vless2']} or any(
            p['service_networks'] is not None or (p['winner_route'], p['loser_route']) != routes for p in plans):
        return None
    required = {p[role + '_set'] for p in plans for role in ('winner', 'loser')}
    if len(required) != 4:
        return None
    required.update(_runtime_priority_set(route, kind) for route in routes for kind in ('tcp', 'udp'))
    members = read_members(required, planning=True)
    groups = [(p['loser_set'], _runtime_pair_deletions(p, members)) for p in plans]
    if (not all(values for _, values in groups) or sum(len(values) for _, values in groups) > 32
            or any('/' in v or ':' in v for _, values in groups for v in values)):
        return None
    read_members(required)  # Revalidate the entire input immediately before the one write.
    if not check_routes():
        raise RuntimeError('route assignments changed during cleanup')
    ok = delete_batch(None, groups)
    results = []
    for pair, (_, values) in zip(plans, groups):
        count = len(values)
        item = dict(pair, overlap_members=count, deleted_members=count if ok else 0, failed_members=0 if ok else count)
        item.pop('service_networks', None)
        results.append(item)
    return results


def _delete_runtime_pair_overlaps(pair, *, run_command=subprocess.run, strict=False, check_routes=None,
                                  delete_batch=None, read_members=None):
    import route_intersections

    loser_set = pair.get('loser_set') or ''
    winner_set = pair.get('winner_set') or ''
    kind = pair.get('kind') or ''
    loser_priority_set = _runtime_priority_set(pair.get('loser_route'), kind)
    winner_priority_set = _runtime_priority_set(pair.get('winner_route'), kind)
    required = (loser_set, winner_set, loser_priority_set, winner_priority_set)
    members = read_members(required) if read_members else route_intersections.read_runtime_ipset_members_map(
        required, run_command=run_command, strict=strict,
    )
    delete_members = _runtime_pair_deletions(pair, members)
    deleted = 0
    failed = 0
    # Check the targets again after reading the live pair. An edit must
    # invalidate this plan and leave the scheduler deadline untouched.
    if delete_members and check_routes is not None and not check_routes():
        raise RuntimeError('route assignments changed during cleanup')
    if delete_batch and len(delete_members) > 1:
        # Only the scheduler verifies the exact postimage. Never retry a
        # partially applied restore against a stale pair.
        if delete_batch(loser_set, delete_members):
            deleted = len(delete_members)
        else:
            failed = len(delete_members)
    else:
        for member in delete_members:
            if _runtime_command_ok(['ipset', 'del', loser_set, member], run_command=run_command):
                deleted += 1
            else:
                failed += 1
    result = {
        **pair,
        'overlap_members': len(delete_members),
        'deleted_members': deleted,
        'failed_members': failed,
    }
    result.pop('service_networks', None)
    return result


def verified_route_digest(text, names):
    """Match snapshot-v3 for ordinary IPv4 sets. Otherwise defer to awk."""
    import hashlib
    import socket
    groups = {base + suffix: suffix for suffix in ('', 'udp') for base in (
        'unblocksh', 'unblockvmess', 'unblockvless', 'unblockvless2', 'unblocktroj', 'unblockhy2',
    )}
    wanted = set(names)
    if not set(groups) <= wanted or not text.isascii() or not text.endswith('\n'):
        return None
    if any(ch in text for ch in '\r\v\f\x1c\x1d\x1e'):
        return None
    created = set()
    raw = hashlib.sha256(text.encode('ascii')).hexdigest()
    # Most rows are managed. Hash whole spans between foreign records,
    # rather than converting and hashing every managed line separately.
    filtered = hashlib.sha256()
    start = offset = 0
    rows = {'snapshot-v3 1'}
    owners = {}
    buckets = {}
    count = 0
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[0] not in ('create', 'add'):
            return None
        op, name, member = parts[:3]
        end = offset + len(line) + 1
        if op == 'add' and name not in wanted:
            if start < offset:
                filtered.update(text[start:offset].encode('ascii'))
            start = end
        offset = end
        if name not in wanted:
            continue
        if op == 'create':
            if name in created or (name in groups and (
                    member not in ('hash:net', 'hash:ip') or 'family inet6' in line)):
                return None
            rows.update((line, 'set ' + name))
            created.add(name)
        elif name not in created:
            return None
        elif name not in groups:
            rows.add(name + ' ' + member)
        else:
            count += 1
            if count > 4096 or len(parts) != 3:
                return None
            group = groups[name]
            addr, slash, bits = member.partition('/')
            try:
                packed = socket.inet_pton(socket.AF_INET, addr)
                if socket.inet_ntop(socket.AF_INET, packed) != addr:
                    return None
            except (ValueError, OSError):
                return None
            if slash:
                if not bits.isdecimal() or len(bits) > 2 or not 8 <= int(bits) <= 32 or bits[0] == '0':
                    return None
                # Match the conservative /8, /16, /24 buckets of S99unblock.
                key = (group, packed[:min(3, int(bits) // 8)])
                if buckets.setdefault(key, name) != name:
                    buckets[key] = None
                rows.add(name + ' ' + member)
                continue
            first = owners.setdefault((group, packed), name)
            if first != name:
                rows.update((first + ' ' + member, name + ' ' + member))
    if buckets:
        widths = {group: tuple({len(prefix) for kind, prefix in buckets if kind == group})
                  for group in ('', 'udp')}
        for (group, packed), owner in owners.items():
            for size in widths[group]:
                if buckets.get((group, packed[:size]), owner) != owner:
                    rows.add(owner + ' ' + socket.inet_ntop(socket.AF_INET, packed))
                    break
    if created != wanted:
        return None
    stream = '\n'.join(sorted(rows)) + '\n'
    if start:
        filtered.update(text[start:].encode('ascii'))
    return raw, filtered.hexdigest() if start else raw, hashlib.sha256(stream.encode('ascii')).hexdigest()


def repeated_host_rows(initial, verified, deleted, names=None):
    """Bounded hints for revalidation in the scheduler. Never persist them."""
    import hashlib
    if not 0 < deleted <= 32 or len(initial) > 524288 or not initial.isascii():
        return None
    if not initial.endswith('\n') or not verified.endswith('\n'):
        return None
    extra = ()
    left, right = initial, verified
    if names:
        # Position hints are safe only on exact byte matches. For a changed
        # input retain bounded identities, never positions from a previous set.
        if len(verified) > 524288 or not verified.isascii():
            return None
        import re
        wanted = set(names)
        if not set(_runtime_set_index()) <= wanted:
            return None
        # Ignore only foreign member lines. All headers stay part of the proof.
        headers = re.findall(r'^create ([^ \n]+) ', initial, re.M)
        if not wanted.issubset(headers) or len(set(headers)) != len(headers):
            return None
        if set(headers) - wanted:
            foreign = re.compile(r'^add (?!(' + '|'.join(map(re.escape, wanted)) + r') )[^\n]+\n', re.M)
            left = foreign.sub('', initial)
            right = foreign.sub('', verified)
    after = iter(right.splitlines(keepends=True))
    expected = next(after, None)
    rows = []
    identities = []
    for number, line in enumerate(left.splitlines(keepends=True), 1):
        if line == expected:
            expected = next(after, None)
            continue
        fields = line.split()
        if (len(fields) != 3 or fields[0] != 'add' or
                fields[1] not in ('unblockvless', 'unblockvless2', 'unblockvlessudp', 'unblockvless2udp') or
                '/' in fields[2] or len(rows) >= deleted):
            return None
        rows.append(str(number))
        if names:
            import socket
            try:
                socket.inet_pton(socket.AF_INET, fields[2])
            except (ValueError, OSError):
                return None
            identities.append(fields[1] + ':' + fields[2])
    if expected is not None or len(rows) != deleted:
        return None
    if names:
        headers = ''.join(re.findall(r'^create [^\n]+\n', left, re.M))
        extra = (hashlib.sha256(headers.encode()).hexdigest(), ','.join(identities))
    raw = hashlib.sha256(initial.encode()).hexdigest() if left == initial and right == verified else '-'
    return (raw, hashlib.sha256(verified.encode()).hexdigest(), ','.join(rows)) + extra


def verified_runtime_cleanup(names, *, run_command=subprocess.run, initial=None):
    """Acknowledge only an exact set difference produced by our own deletes."""
    wanted = set(names)
    expected = None
    changed = False

    def records(text):
        # Validate all headers, including foreign sets, but store and compare
        # only managed membership. Counters and timeout countdowns can drift.
        headers, members, seen = {}, {}, set()
        for line in text.splitlines():
            fields = line.split()
            if len(fields) < 3:
                raise ValueError('Incomplete ipset save')
            op, name = fields[0], fields[1]
            if op == 'create':
                if name in seen:
                    raise ValueError('Duplicate ipset header')
                seen.add(name)
                if name in wanted:
                    headers[name] = tuple(fields)
                    members[name] = set()
            elif op == 'add' and name in seen:
                if name in wanted:
                    bucket = members[name]
                    if fields[2] in bucket:
                        raise ValueError('Duplicate ipset record')
                    bucket.add(fields[2])
            else:
                raise ValueError('Invalid ipset record or missing header')
        return headers, members

    previous = None

    def tracked(argv, **kwargs):
        nonlocal expected, changed, initial, previous
        if argv[:2] == ['ipset', 'del'] and (
                changed or not expected or argv[3] not in expected[1].get(argv[2], ())):
            changed = True
            return subprocess.CompletedProcess(argv, 1)
        if initial is not None and argv == ['ipset', 'save']:
            # Only the analysis can consume the scheduler's snapshot.
            # Reread both owners and their priorities before any removal.
            result = subprocess.CompletedProcess(argv, 0, stdout=initial)
            initial = None
        else:
            result = run_command(argv, **kwargs)
        if result.returncode:
            changed = True
        elif argv == ['ipset', 'save']:
            if expected is None:
                expected = records(result.stdout)
            elif previous != result.stdout and records(result.stdout) != expected:
                changed = True
                raise RuntimeError('routing sets changed before cleanup')
            previous = result.stdout
        elif argv[:2] == ['ipset', 'del']:
            expected[1][argv[2]].remove(argv[3])
            previous = None
        return result

    def delete_batch(name, members):
        nonlocal changed, previous
        groups = members if name is None else [(name, members)]
        index = _runtime_set_index()
        if (changed or not expected or any(group not in index for group, _ in groups) or
                any(v not in expected[1].get(group, ()) or _runtime_ip_network(v) is None or
                    v.split() != [v] or '%' in v for group, values in groups for v in values)):
            changed = True
            return False
        commands = ''.join(f'del {group} {v}\n' for group, values in groups for v in values)
        result = run_command(['ipset', 'restore'], input=commands, text=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
        if result.returncode:
            changed = True
            return False
        for group, values in groups:
            expected[1][group].difference_update(values)
        previous = None
        return True

    def read_members(required, *, planning=False):
        # Each call must read the live sets through tracked. Only the first
        # analysis may use the scheduler input. Never cache a delete plan.
        if not planning:
            result = tracked(['ipset', 'save'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, timeout=3, check=False)
            if result.returncode or not result.stdout or not expected:
                raise RuntimeError('ipset snapshot unavailable')
        members = expected[1]
        requested = {name for name in required if name}
        missing = requested - members.keys()
        if not any(name.endswith('6') for name in requested & members.keys()):
            missing = {name for name in missing if not name.endswith('6')}
        if missing:
            raise RuntimeError('incomplete routing sets')
        return {name: members.get(name, set()) for name in requested}

    result = cleanup_runtime_service_route_intersections(
        strict=True, run_command=tracked, delete_batch=delete_batch, read_members=read_members,
    )
    if changed or not expected or not result['deleted_members'] or result['failed_members']:
        return result, None
    final = run_command(['ipset', 'save'], capture_output=True, text=True, timeout=6)
    if final.returncode or records(final.stdout) != expected:
        return result, None
    return result, final.stdout


def cleanup_runtime_service_route_intersections(
    *,
    report=None,
    service_items=None,
    unblock_dir=UNBLOCK_DIR,
    include_runtime=True,
    strict=False,
    run_command=subprocess.run,
    delete_batch=None,
    read_members=None,
):
    if report is None:
        import route_intersections
        report = (route_intersections.analyze_runtime_route_intersections(
            run_command=run_command, strict=strict, read_members=read_members,
        ) if include_runtime else {'issues': []})
    service_item_ids = route_entries = None
    pair_keys = set()
    pair_plans = []
    planned_services = set()
    skipped = []
    for issue in report.get('issues') or []:
        if issue.get('kind') != 'runtime_ipset_overlap':
            continue
        if service_item_ids is None:
            service_item_ids = _service_item_id_set(service_items)
        service_keys = _issue_service_keys(issue, service_item_ids)
        if not service_keys:
            skipped.append({'reason': 'unknown_service', 'issue': issue.get('message') or issue.get('entry') or ''})
            continue
        if route_entries is None:
            route_entries = _read_all_routes(unblock_dir)
        targets, missing_targets, unique_targets = _service_targets(
            service_keys,
            unblock_dir=unblock_dir,
            route_entries=route_entries,
        )
        if missing_targets:
            skipped.append({
                'reason': 'no_unique_target',
                'services': missing_targets,
                'issue': issue.get('message') or issue.get('entry') or '',
            })
        mixed_targets = len(unique_targets) > 1
        for service_key, target_protocol in targets.items():
            service_networks = None
            if mixed_targets:
                service_networks = _service_runtime_networks(service_key)
                if not service_networks:
                    skipped.append({
                        'reason': 'no_service_network_filter',
                        'services': [service_key],
                        'target_protocol': target_protocol,
                        'issue': issue.get('message') or issue.get('entry') or '',
                    })
                    continue
            pairs = _runtime_cleanup_pairs_for_issue(issue, target_protocol)
            if not pairs:
                skipped.append({
                    'reason': 'no_runtime_pair',
                    'services': [service_key],
                    'target_protocol': target_protocol,
                    'issue': issue.get('message') or issue.get('entry') or '',
                })
                continue
            for pair in pairs:
                key = (service_key, pair.get('loser_set'), pair.get('winner_set'), pair.get('kind'))
                if key in pair_keys:
                    continue
                pair_keys.add(key)
                pair['services'] = [service_key]
                pair['target_protocol'] = target_protocol
                pair['service_networks'] = service_networks
                pair_plans.append(pair)
                planned_services.add(service_key)

    def routes_unchanged():
        return route_entries == _read_all_routes(unblock_dir)

    applied = None
    if strict and read_members and delete_batch and report.get('issues'):
        applied = _independent_vless_batch(pair_plans, read_members, delete_batch, routes_unchanged)
    applied = applied or [
        _delete_runtime_pair_overlaps(
            pair, run_command=run_command, strict=strict,
            check_routes=routes_unchanged if strict else None, delete_batch=delete_batch, read_members=read_members,
        )
        for pair in pair_plans
    ]
    return {
        'services': len(planned_services),
        'service_keys': sorted(planned_services),
        'pairs': len(applied),
        'deleted_members': sum(item.get('deleted_members', 0) for item in applied),
        'failed_members': sum(item.get('failed_members', 0) for item in applied),
        'overlap_members': sum(item.get('overlap_members', 0) for item in applied),
        'applied': applied,
        'skipped': skipped,
    }


def auto_resolve_service_route_intersections(
    *,
    report=None,
    service_items=None,
    unblock_dir=UNBLOCK_DIR,
    update_script=UNBLOCK_UPDATE_SCRIPT,
    before_update=None,
    include_runtime=True,
    run_command=subprocess.run,
):
    if report is None:
        import route_intersections
        report = route_intersections.analyze_route_intersections(
            unblock_dir=unblock_dir,
            include_runtime=include_runtime,
            run_command=run_command,
        )
    service_item_ids = _service_item_id_set(service_items)
    route_entries = _read_all_routes(unblock_dir)

    plans = {}
    resolved = []
    skipped = []
    for issue in report.get('issues') or []:
        service_keys = _issue_service_keys(issue, service_item_ids)
        if not service_keys:
            skipped.append({'reason': 'unknown_service', 'issue': issue.get('message') or issue.get('entry') or ''})
            continue

        targets, missing_targets, unique_targets = _service_targets(
            service_keys,
            unblock_dir=unblock_dir,
            route_entries=route_entries,
        )
        if missing_targets:
            skipped.append({
                'reason': 'no_unique_target',
                'services': missing_targets,
                'issue': issue.get('message') or issue.get('entry') or '',
            })
            continue
        if len(unique_targets) != 1:
            skipped.append({
                'reason': 'conflicting_targets',
                'services': service_keys,
                'targets': dict(targets),
                'issue': issue.get('message') or issue.get('entry') or '',
            })
            continue

        if issue.get('kind') != 'runtime_ipset_overlap':
            for service_key, target_protocol in targets.items():
                plans[service_key] = target_protocol
        resolved.append({
            'issue': issue.get('message') or issue.get('entry') or '',
            'services': list(service_keys),
            'target_protocol': next(iter(unique_targets)),
            'target_label': protocol_label(next(iter(unique_targets))),
            'routes': list(issue.get('routes') or []),
            'kind': issue.get('kind') or '',
        })

    applied = []
    for service_key, target_protocol in sorted(plans.items(), key=lambda item: ROUTE_ORDER.index(item[1])):
        applied.append(
            apply_service_route(
                service_key,
                target_protocol,
                remove_from_others=True,
                unblock_dir=unblock_dir,
                update_script='',
            )
        )
    runtime_cleanup = cleanup_runtime_service_route_intersections(
        report=report,
        service_items=service_items,
        unblock_dir=unblock_dir,
        run_command=run_command,
    )
    if applied:
        if callable(before_update):
            before_update()
        _run_update(update_script)

    resolved_service_keys = {
        str(item.get('service_key') or '').strip()
        for item in applied
        if str(item.get('service_key') or '').strip()
    }
    resolved_service_keys.update(
        str(service_key or '').strip()
        for service_key in runtime_cleanup.get('service_keys') or []
        if str(service_key or '').strip()
    )
    return {
        'issues': int(report.get('count') or 0),
        'services': len(resolved_service_keys),
        'entries_added': sum(item.get('added', 0) for item in applied),
        'entries_removed': (
            sum(item.get('removed', 0) for item in applied) +
            int(runtime_cleanup.get('deleted_members') or 0)
        ),
        'applied': applied,
        'runtime_cleanup': runtime_cleanup,
        'resolved': resolved,
        'skipped': skipped,
    }


def _profile_target(profile, service_key):
    if profile.get('id') == 'youtube_vless2_rest_vless' and service_key == 'youtube':
        return profile.get('youtube_protocol') or 'vless2'
    return profile.get('default_protocol') or 'vless'


def apply_service_profile(
    profile_id,
    *,
    service_items=None,
    unblock_dir=UNBLOCK_DIR,
    update_script=UNBLOCK_UPDATE_SCRIPT,
    before_update=None,
):
    profile = next((item for item in ROUTE_PROFILES if item.get('id') == profile_id), None)
    if not profile:
        raise ValueError('Неизвестный профиль маршрутизации')
    service_items = service_items or route_service_items()
    results = []
    for item in service_items:
        if not _service_profile_enabled(item['id']):
            continue
        target_protocol = _profile_target(profile, item['id'])
        results.append(
            apply_service_route(
                item['id'],
                target_protocol,
                remove_from_others=True,
                unblock_dir=unblock_dir,
                update_script='',
            )
        )
    repair = repair_service_route_catalog_drift(
        service_items=service_items,
        unblock_dir=unblock_dir,
        update_script='',
    )
    if callable(before_update):
        before_update()
    _run_update(update_script)
    return {
        'profile_id': profile_id,
        'profile_label': profile['label'],
        'services': len(results),
        'entries': sum(item.get('entries', 0) for item in results),
        'results': results,
        'repair': repair,
    }

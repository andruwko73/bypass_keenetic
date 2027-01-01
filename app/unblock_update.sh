#!/bin/sh

SET_NAMES="unblocksh unblockvmess unblockvless unblockvless2 unblocktroj unblockhy2"
EXTRA_SET_NAMES="unblockshudp unblockvmessudp unblockvlessudp unblockvless2udp unblocktrojudp unblockhy2udp"
IPV6_SET_NAMES="unblocksh6 unblockvmess6 unblockvless6 unblockvless2v6 unblocktroj6 unblockhy26"

ensure_set() {
	ipset create "$1" hash:net -exist >/dev/null 2>&1
}

ensure_set6() {
	ipset create "$1" hash:net family inet6 -exist >/dev/null 2>&1
}

generate_udp_quic_policy_file() {
	python_bin="/opt/bin/python3"
	[ -x "$python_bin" ] || python_bin="$(command -v python3 2>/dev/null || true)"
	[ -n "$python_bin" ] || return 0
	policy_tmp="/opt/etc/bot/udp_quic_routes.txt.$$"
	if PYTHONPATH="/opt/etc/bot" "$python_bin" - <<'PY' > "$policy_tmp" 2>/dev/null; then
from service_catalog import UDP_QUIC_ROUTE_ENTRIES
for entry in UDP_QUIC_ROUTE_ENTRIES:
    print(entry)
PY
		mv "$policy_tmp" /opt/etc/bot/udp_quic_routes.txt
		chmod 644 /opt/etc/bot/udp_quic_routes.txt 2>/dev/null || true
	else
		rm -f "$policy_tmp"
	fi
	exclude_tmp="/opt/etc/bot/udp_quic_exclude.txt.$$"
	if PYTHONPATH="/opt/etc/bot" "$python_bin" - <<'PY' > "$exclude_tmp" 2>/dev/null; then
from service_catalog import UDP_QUIC_EXCLUDE_ENTRIES
for entry in UDP_QUIC_EXCLUDE_ENTRIES:
    print(entry)
PY
		mv "$exclude_tmp" /opt/etc/bot/udp_quic_exclude.txt
		chmod 644 /opt/etc/bot/udp_quic_exclude.txt 2>/dev/null || true
	else
		rm -f "$exclude_tmp"
	fi
}

detect_dns_backend() {
	dns_lines="$(netstat -lnptu 2>/dev/null | grep -E ':53[[:space:]]' || true)"
	if printf '%s\n' "$dns_lines" | grep -q 'dnsmasq'; then
		printf '%s\n' dnsmasq
		return 0
	fi
	if printf '%s\n' "$dns_lines" | grep -q 'ndnproxy'; then
		printf '%s\n' ndnproxy
		return 0
	fi
	if [ -n "$dns_lines" ]; then
		printf '%s\n' unknown
		return 0
	fi
	if pidof dnsmasq >/dev/null 2>&1; then
		printf '%s\n' dnsmasq
		return 0
	fi
	if pidof ndnproxy >/dev/null 2>&1; then
		printf '%s\n' ndnproxy
		return 0
	fi
	printf '%s\n' none
}

dns_override_enabled() {
	ndmc -c 'show running-config' 2>/dev/null | grep -q 'opkg dns-override'
}

refresh_dns_backend() {
	backend="$1"
	case "$backend" in
		dnsmasq|none) /opt/bin/unblock_dnsmasq.sh --refresh || return 1 ;;
		*) /opt/bin/unblock_dnsmasq.sh || return 1 ;;
	esac

	case "$backend" in
		dnsmasq)
			echo "DNS-служба: dnsmasq; правила проверены и применены."
			;;
		ndnproxy)
			if dns_override_enabled; then
				echo "DNS-служба: ndnproxy, но DNS Override уже настроен. Перезагрузите роутер, чтобы активировать dnsmasq на порту 53."
			else
				echo "DNS-служба: ndnproxy. Включите DNS Override, чтобы назначить dnsmasq основной DNS-службой."
			fi
			echo "Используем резервный ndnproxy Keenetic и предварительно заполняем ipset."
			;;
		none)
			echo "DNS-служба запущена; правила применены."
			;;
		*)
			echo "DNS-служба не распознана; текущий обработчик оставлен без изменений."
			;;
	esac
}

# Check before init hooks can recreate a missing set as empty. A missing
# unrelated set invalidates the caller's incremental update request.
if [ -n "${BYPASS_ROUTE_SETS:-}" ]; then
	for required_set in $SET_NAMES $EXTRA_SET_NAMES $IPV6_SET_NAMES; do
		if ! ipset list "$required_set" >/dev/null 2>&1; then
			unset BYPASS_ROUTE_SETS
			break
		fi
	done
fi

[ -x /opt/etc/ndm/fs.d/100-ipset.sh ] && /opt/etc/ndm/fs.d/100-ipset.sh start

for set_name in $SET_NAMES $EXTRA_SET_NAMES; do
	ensure_set "$set_name"
done
for set_name in $IPV6_SET_NAMES; do
	ensure_set6 "$set_name"
done

[ -x /opt/etc/ndm/netfilter.d/100-redirect.sh ] && table=nat /opt/etc/ndm/netfilter.d/100-redirect.sh
[ -x /opt/etc/ndm/netfilter.d/100-redirect.sh ] && table=mangle /opt/etc/ndm/netfilter.d/100-redirect.sh

backend="$(detect_dns_backend)"
generate_udp_quic_policy_file
if ! refresh_dns_backend "$backend"; then
	echo "Не удалось применить DNS-правила; обновление ipset остановлено."
	exit 1
fi

if UNBLOCK_IPSET_REQUIRE_APPLY=1 /opt/bin/unblock_ipset.sh; then
    # Older workers can return zero even when only some swaps succeeded.
    status_file="${IPSET_STATUS_FILE:-/opt/tmp/bypass_ipset_status.json}"
    if [ -f "$status_file" ] && grep -Eq '"status"[[:space:]]*:[[:space:]]*"partial"' "$status_file"; then
        echo "Наборы адресов обновлены частично. Планировщик повторит проверку."
        exit 3
    fi
	echo "Обновление ipset завершено."
	exit 0
else
    status=$?
    if [ "$status" = 4 ]; then
        echo "Обновление наборов уже выполняется."
        exit 4
    fi
    if [ "$status" = 3 ]; then
        echo "Наборы адресов обновлены частично. Планировщик повторит проверку."
        exit 3
    fi
fi

echo "Не удалось обновить ipset; предыдущее рабочее содержимое сохранено."
exit 1

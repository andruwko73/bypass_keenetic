#!/bin/sh

ip4t() {
	if ! iptables -C "$@" &>/dev/null; then
		 iptables -A "$@" || exit 0
	fi
}

# Both manual transitions use the same lock as normal nat/mangle events.
pause_dir=/opt/etc/bypass-proxy.paused
proxy_action=
case "${1:-}" in
    --telegram-only) proxy_action=telegram ;;
    --pause-proxy) proxy_action=pause ;;
    --resume-proxy) proxy_action=resume ;;
esac
if [ -n "$proxy_action" ]; then
    type=iptables table=nat BYPASS_REDIRECT_VERIFY_CACHE=0
elif [ -f "$pause_dir/telegram" ]; then
    type=iptables table=nat
elif [ -d "$pause_dir" ] && [ "${type:-iptables}" = ip6tables ]; then
    exit 0
fi

# Both IPv4 events rebuild the same chains. Serialize them together.
redirect_table="${table:-unknown}"
case "${type:-iptables}:$redirect_table" in
    iptables:nat|iptables:mangle) redirect_table=ipv4 ;;
esac
REDIRECT_LOCK_DIR="${REDIRECT_LOCK_DIR:-/tmp/bypass-redirect-${type:-iptables}-$redirect_table.lock}"
redirect_state="$REDIRECT_LOCK_DIR.state"
redirect_pending="$REDIRECT_LOCK_DIR.pending"
redirect_failed=0
redirect_deletes=0
check_reset=0
requested=""
delete_redirect_rule() {
    redirect_deletes=$((redirect_deletes + 1))
    if [ "$redirect_deletes" -le 512 ] && iptables "$@"; then return 0; fi
    redirect_failed=1
    return 1
}
record_full=0
redirect_lock_acquired=0
if mkdir "$REDIRECT_LOCK_DIR" 2>/dev/null; then
	redirect_lock_acquired=1
	printf '%s\n' "$$" > "$REDIRECT_LOCK_DIR/pid" 2>/dev/null || true
	date +%s > "$REDIRECT_LOCK_DIR/started_at" 2>/dev/null || true
else
	lock_pid="$(cat "$REDIRECT_LOCK_DIR/pid" 2>/dev/null || true)"
	if [ -n "$lock_pid" ] && [ -d "/proc/$lock_pid" ]; then
        [ -z "$proxy_action" ] || exit 75
		mkdir "$redirect_pending" 2>/dev/null || true
		[ -d "$REDIRECT_LOCK_DIR" ] || exec /bin/sh "$0"
		exit 0
	fi
	# A killed update can leave a fresh lock whose PID is already gone. Waiting
	# for the age threshold would make every immediate rollback invocation exit
	# successfully without restoring NAT/mangle rules. Recheck a PID-less lock
	# once to avoid racing the tiny mkdir-to-pid window, then reclaim it.
	if [ -z "$lock_pid" ]; then
		sleep 1
		lock_pid="$(cat "$REDIRECT_LOCK_DIR/pid" 2>/dev/null || true)"
		if [ -n "$lock_pid" ] && [ -d "/proc/$lock_pid" ]; then
        [ -z "$proxy_action" ] || exit 75
			mkdir "$redirect_pending" 2>/dev/null || true
			[ -d "$REDIRECT_LOCK_DIR" ] || exec /bin/sh "$0"
			exit 0
		fi
	fi
	rm -rf "$REDIRECT_LOCK_DIR" 2>/dev/null || true
	if mkdir "$REDIRECT_LOCK_DIR" 2>/dev/null; then
		redirect_lock_acquired=1
		printf '%s\n' "$$" > "$REDIRECT_LOCK_DIR/pid" 2>/dev/null || true
		date +%s > "$REDIRECT_LOCK_DIR/started_at" 2>/dev/null || true
	fi
	[ "$redirect_lock_acquired" = "1" ] || { [ -z "$proxy_action" ] || exit 75; exit 0; }
fi
finish_redirect() {
    [ "$redirect_lock_acquired" = 1 ] || return 0
    # Only the last unverified rebuild. No addresses or command text.
    if [ "$record_full" = 1 ] && [ ! -f "$redirect_state" ]; then
        reason=changed
        if [ "$redirect_failed" = 1 ]; then reason=write
        elif [ -z "$redirect_before" ]; then reason=input
        elif [ -z "$redirect_after" ]; then reason=postcheck
        elif [ -d "$redirect_pending" ]; then reason=pending
        elif [ "$redirect_before" = "$redirect_after" ]; then reason=incomplete
        fi
        if [ "$reason" = changed ]; then
            # A single bounded record in tmpfs, no rules, addresses or hashes.
            (umask 077; awk -v t="$redirect_now" -v a="$redirect_before" -v b="$redirect_after" '
                BEGIN {
                    if (split(a,x,/[.:]/)!=9 || split(b,y,/[.:]/)!=9) exit 1
                    split("schema files routing sets ipv4 ipv6 members mangle shape",labels," ")
                    printf "%s",t
                    for (i=1;i<=9;i++) if (x[i]!=y[i]) printf " %s",labels[i]
                    print ""
                }' > "$REDIRECT_LOCK_DIR/change") &&
                mv -f "$REDIRECT_LOCK_DIR/change" "$REDIRECT_LOCK_DIR.change" || rm -f "$REDIRECT_LOCK_DIR/change"
        fi
        (umask 077; printf '%s %s\n' "$redirect_now" "$reason" > "$REDIRECT_LOCK_DIR/miss") &&
            mv -f "$REDIRECT_LOCK_DIR/miss" "$REDIRECT_LOCK_DIR.unverified" || rm -f "$REDIRECT_LOCK_DIR/miss"
    fi
    rm -f "$REDIRECT_LOCK_DIR/pid" "$REDIRECT_LOCK_DIR/started_at" "$REDIRECT_LOCK_DIR/selection" "$REDIRECT_LOCK_DIR/addresses"
    rmdir "$REDIRECT_LOCK_DIR" 2>/dev/null || return 0
    if [ "${BK_REDIRECT_RECHECK:-0}" != 1 ]; then
        rmdir "$redirect_pending" 2>/dev/null || return 0
        export BK_REDIRECT_RECHECK=1
        # A signal arrived while applying the old state. Re-read after unlock.
        trap - EXIT
        exec /bin/sh "$0"
    fi

    # A new event arrived *during* the catch-up. Let its final state settle.
    # Readers compete for one pending marker. A dead reader cannot block
    # future passes. Never spin in the ndm event handler.
    if [ -d "$redirect_pending" ]; then
        (
            trap - EXIT INT TERM
            sleep 1
            rmdir "$redirect_pending" 2>/dev/null || exit 0
            exec /bin/sh "$0"
        ) </dev/null >/dev/null 2>&1 &
    fi
}
trap finish_redirect EXIT
if [ -z "$proxy_action" ] && [ -d "$pause_dir" ]; then
    if [ "${type:-iptables}" = ip6tables ]; then exit 0; fi
    proxy_action=paused
    if [ -f "$pause_dir/telegram" ]; then proxy_action=selective; fi
    BYPASS_REDIRECT_VERIFY_CACHE=0
fi
trap 'exit 1' INT TERM

UDP_POLICY_CONFIG="${UDP_POLICY_CONFIG:-/opt/etc/bot/udp_policy.conf}"
[ -r "$UDP_POLICY_CONFIG" ] && . "$UDP_POLICY_CONFIG"
UNBLOCK_DIR="${UNBLOCK_DIR:-/opt/etc/unblock}"
BYPASS_UDP_QUIC_BLOCK_SHADOWSOCKS="${BYPASS_UDP_QUIC_BLOCK_SHADOWSOCKS:-1}"
BYPASS_UDP_QUIC_BLOCK_VMESS="${BYPASS_UDP_QUIC_BLOCK_VMESS:-1}"
BYPASS_UDP_QUIC_BLOCK_VLESS="${BYPASS_UDP_QUIC_BLOCK_VLESS:-1}"
BYPASS_UDP_QUIC_BLOCK_VLESS2="${BYPASS_UDP_QUIC_BLOCK_VLESS2:-1}"
BYPASS_UDP_QUIC_BLOCK_TROJAN="${BYPASS_UDP_QUIC_BLOCK_TROJAN:-1}"
BYPASS_UDP_QUIC_BLOCK_HYSTERIA2="${BYPASS_UDP_QUIC_BLOCK_HYSTERIA2:-1}"
UDP_QUIC_REJECT_PORT="${UDP_QUIC_REJECT_PORT:-10944}"
BYPASS_IPV6_FALLBACK_ENABLED="${BYPASS_IPV6_FALLBACK_ENABLED:-1}"
BYPASS_TELEGRAM_CALL_LEARNING_ENABLED="${BYPASS_TELEGRAM_CALL_LEARNING_ENABLED:-0}"
BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT="${BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT:-14400}"
BYPASS_TELEGRAM_CALL_ADDRESS_TIMEOUT="${BYPASS_TELEGRAM_CALL_ADDRESS_TIMEOUT:-14400}"
BYPASS_TELEGRAM_CALL_TPROXY_ENABLED="${BYPASS_TELEGRAM_CALL_TPROXY_ENABLED:-0}"
BYPASS_TELEGRAM_CALL_TPROXY_MARK="${BYPASS_TELEGRAM_CALL_TPROXY_MARK:-0x71}"
BYPASS_TELEGRAM_CALL_TPROXY_TABLE="${BYPASS_TELEGRAM_CALL_TPROXY_TABLE:-100}"
BYPASS_TELEGRAM_CALL_TPROXY_PRIORITY="${BYPASS_TELEGRAM_CALL_TPROXY_PRIORITY:-100}"
BYPASS_CHROME_REMOTE_DESKTOP_TPROXY_ENABLED="${BYPASS_CHROME_REMOTE_DESKTOP_TPROXY_ENABLED:-1}"
CHROME_REMOTE_DESKTOP_STUN_IP="${CHROME_REMOTE_DESKTOP_STUN_IP:-74.125.247.128}"
CHROME_REMOTE_DESKTOP_STUN_PORT="${CHROME_REMOTE_DESKTOP_STUN_PORT:-3478}"
BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED="${BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED:-0}"
BYPASS_TELEGRAM_CALL_CLIENT_UDP_ROUTE_ENABLED="${BYPASS_TELEGRAM_CALL_CLIENT_UDP_ROUTE_ENABLED:-0}"
BYPASS_MOBILE_PUSH_CONNTRACK_MIN_TIMEOUT="${BYPASS_MOBILE_PUSH_CONNTRACK_MIN_TIMEOUT:-3600}"
BYPASS_TELEGRAM_CALL_SIGNAL_ROUTE_ENABLED="${BYPASS_TELEGRAM_CALL_SIGNAL_ROUTE_ENABLED:-1}"
BYPASS_TELEGRAM_CALL_ROUTE_SHADOWSOCKS="${BYPASS_TELEGRAM_CALL_ROUTE_SHADOWSOCKS:-0}"
BYPASS_TELEGRAM_CALL_ROUTE_VMESS="${BYPASS_TELEGRAM_CALL_ROUTE_VMESS:-0}"
BYPASS_TELEGRAM_CALL_ROUTE_VLESS="${BYPASS_TELEGRAM_CALL_ROUTE_VLESS:-0}"
BYPASS_TELEGRAM_CALL_ROUTE_VLESS2="${BYPASS_TELEGRAM_CALL_ROUTE_VLESS2:-0}"
BYPASS_TELEGRAM_CALL_ROUTE_TROJAN="${BYPASS_TELEGRAM_CALL_ROUTE_TROJAN:-0}"
BYPASS_TELEGRAM_CALL_ROUTE_HYSTERIA2="${BYPASS_TELEGRAM_CALL_ROUTE_HYSTERIA2:-0}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_SHADOWSOCKS="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_SHADOWSOCKS:-$BYPASS_TELEGRAM_CALL_ROUTE_SHADOWSOCKS}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VMESS="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VMESS:-$BYPASS_TELEGRAM_CALL_ROUTE_VMESS}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS:-$BYPASS_TELEGRAM_CALL_ROUTE_VLESS}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS2="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS2:-$BYPASS_TELEGRAM_CALL_ROUTE_VLESS2}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_TROJAN="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_TROJAN:-$BYPASS_TELEGRAM_CALL_ROUTE_TROJAN}"
BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_HYSTERIA2="${BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_HYSTERIA2:-$BYPASS_TELEGRAM_CALL_ROUTE_HYSTERIA2}"
TELEGRAM_CALL_CLIENT_SET="${TELEGRAM_CALL_CLIENT_SET:-bypass_tg_call_clients}"
TELEGRAM_CALL_SIGNAL_SET="${TELEGRAM_CALL_SIGNAL_SET:-bypass_tg_call_signal}"
CALL_CLIENT_SET_SHADOWSOCKS="${CALL_CLIENT_SET_SHADOWSOCKS:-bypass_call_clients_sh}"
CALL_CLIENT_SET_VMESS="${CALL_CLIENT_SET_VMESS:-bypass_call_clients_vmess}"
CALL_CLIENT_SET_VLESS="${CALL_CLIENT_SET_VLESS:-bypass_call_clients_vless}"
CALL_CLIENT_SET_VLESS2="${CALL_CLIENT_SET_VLESS2:-bypass_call_clients_vless2}"
CALL_CLIENT_SET_TROJAN="${CALL_CLIENT_SET_TROJAN:-bypass_call_clients_troj}"
CALL_CLIENT_SET_HYSTERIA2="${CALL_CLIENT_SET_HYSTERIA2:-bypass_call_clients_hy2}"
CALL_SIGNAL_SET_SHADOWSOCKS="${CALL_SIGNAL_SET_SHADOWSOCKS:-bypass_call_signal_sh}"
CALL_SIGNAL_SET_VMESS="${CALL_SIGNAL_SET_VMESS:-bypass_call_signal_vmess}"
CALL_SIGNAL_SET_VLESS="${CALL_SIGNAL_SET_VLESS:-bypass_call_signal_vless}"
CALL_SIGNAL_SET_VLESS2="${CALL_SIGNAL_SET_VLESS2:-bypass_call_signal_vless2}"
CALL_SIGNAL_SET_TROJAN="${CALL_SIGNAL_SET_TROJAN:-bypass_call_signal_troj}"
CALL_SIGNAL_SET_HYSTERIA2="${CALL_SIGNAL_SET_HYSTERIA2:-bypass_call_signal_hy2}"
TELEGRAM_CALL_LEARN_CHAIN="${TELEGRAM_CALL_LEARN_CHAIN:-BYPASS_TG_CALL_LEARN}"
TELEGRAM_CALL_ROUTE_CHAIN="${TELEGRAM_CALL_ROUTE_CHAIN:-BYPASS_TG_CALL_ROUTE}"
TELEGRAM_CALL_TPROXY_CHAIN="${TELEGRAM_CALL_TPROXY_CHAIN:-BYPASS_TG_CALL_TPROXY}"
TELEGRAM_CALL_TPROXY_PORT_SHADOWSOCKS="${TELEGRAM_CALL_TPROXY_PORT_SHADOWSOCKS:-11802}"
TELEGRAM_CALL_TPROXY_PORT_VMESS="${TELEGRAM_CALL_TPROXY_PORT_VMESS:-11815}"
TELEGRAM_CALL_TPROXY_PORT_VLESS="${TELEGRAM_CALL_TPROXY_PORT_VLESS:-11812}"
TELEGRAM_CALL_TPROXY_PORT_VLESS2="${TELEGRAM_CALL_TPROXY_PORT_VLESS2:-11814}"
TELEGRAM_CALL_TPROXY_PORT_TROJAN="${TELEGRAM_CALL_TPROXY_PORT_TROJAN:-11829}"
TELEGRAM_CALL_TPROXY_PORT_HYSTERIA2="${TELEGRAM_CALL_TPROXY_PORT_HYSTERIA2:-11840}"

install_ipv6_fallback_rules() {
	command -v ip6tables >/dev/null 2>&1 || return 0
    # A complete prefix must match, including order, multiplicity and any
    # stale owned rule below it. An unreadable table always uses the old path.
    if [ "$BYPASS_IPV6_FALLBACK_ENABLED" != 0 ] && (
        set -o pipefail 2>/dev/null || exit 1
        present=$(ipset list -n) || exit 1
        ip6tables-save -t filter | awk -v names="$present" '
            BEGIN {
                count=split(names,a); for(i=1;i<=count;i++) have[a[i]]=1
                n=split("unblockhy26 unblocktroj6 unblockvless2v6 unblockvless6 unblockvmess6 unblocksh6",s)
                for(i=1;i<=n;i++) if(s[i] in have) {
                    expected[++j]=s[i] " udp"; expected[++j]=s[i] " tcp"
                }
            }
            /^#/ {next}
            /^\*filter$/ {if(open++) exit 1}
            /^:FORWARD / {f=1}
            /^COMMIT$/ {end=1;next}
            !open || end {exit 1}
            /^-A FORWARD / {
                if (++k>j) {
                    if (/ --match-set unblock(sh6|vmess6|vless6|vless2v6|troj6|hy26) dst .* --dport 443 -j (REJECT|DROP)/) exit 1
                    next
                }
                if (($8 " " $4)!=expected[k]) exit 1
                prefix="-A FORWARD -p " $4 " -m set --match-set " $8 " dst -m " $4 " --dport 443 -j "
                if ($0!=prefix "REJECT" && $0!=prefix "REJECT --reject-with icmp6-port-unreachable" && $0!=prefix "DROP") exit 1
            }
            END {if(!open || !f || !end || !j || k<j) exit 1}'
    ) 2>/dev/null; then return 0; fi

	for set_name in unblocksh6 unblockvmess6 unblockvless6 unblockvless2v6 unblocktroj6 unblockhy26; do
		ipset list "$set_name" >/dev/null 2>&1 || continue
		for protocol in tcp udp; do
			while ip6tables -C FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j REJECT 2>/dev/null; do
				redirect_deletes=$((redirect_deletes + 1))
				[ "$redirect_deletes" -le 512 ] && ip6tables -D FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j REJECT || {
					redirect_failed=1
					break
				}
			done
			while ip6tables -C FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j DROP 2>/dev/null; do
				redirect_deletes=$((redirect_deletes + 1))
				[ "$redirect_deletes" -le 512 ] && ip6tables -D FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j DROP || {
					redirect_failed=1
					break
				}
			done
			if [ "$BYPASS_IPV6_FALLBACK_ENABLED" != "0" ]; then
				ip6tables -I FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j REJECT 2>/dev/null \
					|| ip6tables -I FORWARD -w -p "$protocol" -m set --match-set "$set_name" dst --dport 443 -j DROP 2>/dev/null \
					|| redirect_failed=1
			fi
		done
	done
}

# shellcheck disable=SC2154
if [ "$type" = "ip6tables" ]; then
	[ "$table" = "filter" ] || [ -z "$table" ] || exit 0
	install_ipv6_fallback_rules
	exit "$redirect_failed"
fi
[ "$table" != "mangle" ] && [ "$table" != "nat" ] && exit 0

# Only locally generated insertions and appends, never a table dump.
restore_additions() {
    local restore
    restore=iptables-restore
    # Some distributions select different defaults for insert and restore.
    case "$(iptables -V 2>/dev/null)" in
        *legacy*) if command -v iptables-legacy-restore >/dev/null; then restore=iptables-legacy-restore; fi ;;
        *nf_tables*) if command -v iptables-nft-restore >/dev/null; then restore=iptables-nft-restore; fi ;;
    esac
    printf '*%s\n%sCOMMIT\n' "$1" "$2" | "$restore" -n 2>/dev/null
}

# Queue only locally generated appends to the three private chains.
batch_rules="" nat_rules=""
call_route_append() {
    [ "$mangle_only" != 1 ] || return 0
    local token
    set -- -A "$TELEGRAM_CALL_ROUTE_CHAIN" "$@"
    for token in "$@"; do
        case "$token" in ""|*[!a-zA-Z0-9_.,:/!+-]*) redirect_failed=1; return 1 ;; esac
    done
    nat_rules="$nat_rules$*
"
}

flush_call_batch() {
    local family="$1" rules="$2" owned_chain line
    shift 2
    [ -n "$rules" ] || return 0
    if ! restore_additions "$family" "$rules"; then
        # A nonstandard restore may write a prefix. Reset only the same
        # private chains that were reset before generating this batch.
        for owned_chain in "$@"; do
            iptables -w -t "$family" -F "$owned_chain" || return 1
        done
        while IFS= read -r line; do
            [ -n "$line" ] || continue
            iptables -t "$family" $line || return 1
        done <<EOF
$rules
EOF
    fi
}

# Record only the writes of this invocation, never replay kernel text.
# A reset is eligible only if removing these exact, ordered additions from
# the new snapshot reproduces every byte of the original mangle table.
mangle_write() {
    [ "${keep_mangle:-0}" != 1 ] || return 0
    if [ "${batch_appends:-0}" = 1 ] && [ "$1" = -A ]; then
        case "$2" in "$TELEGRAM_CALL_LEARN_CHAIN"|"$TELEGRAM_CALL_TPROXY_CHAIN") ;; *) redirect_failed=1; return 1 ;; esac
        for arg in "$@"; do
            case "$arg" in ""|*[!a-zA-Z0-9_.,:/!+-]*) redirect_failed=1; return 1 ;; esac
        done
        batch_rules="$batch_rules$*
"
    else
        iptables -t mangle "$@" || { redirect_failed=1; return 1; }
    fi
    [ "$check_reset" = 1 ] || return 0
    case "$*" in *'
'*) check_reset=0; return 0 ;; esac
    requested="$requested$*
"
    [ "${#requested}" -le 65536 ] || check_reset=0
}

check_mangle_reset() (
    set -o pipefail 2>/dev/null || exit 1
    tail=${redirect_before#*:*:}
    target=${tail%:*}
    [ "${#target}" = 64 ] && [ -n "$requested" ] || exit 1
    original=$(printf '%s%s\n' "$requested" "$mangle" | awk \
        -v learn="$TELEGRAM_CALL_LEARN_CHAIN" -v proxy="$TELEGRAM_CALL_TPROXY_CHAIN" '
        function fail() { bad=1; exit 1 }
        function normalize(r, fields) {
            # iptables-save omits -w, expands a single host to /32 and
            # prints the implicit UDP match after the destination.
            if (r ~ /^-A PREROUTING -w -p udp -d [0-9.]+ --dport [0-9]+ -j TPROXY /) {
                split(r,fields," ")
                sub(/ -w -p udp -d [0-9.]+ /," -d " fields[7] "/32 -p udp -m udp ",r)
            }
            sub(/ --tproxy-mark /," --on-ip 0.0.0.0 --tproxy-mark ",r)
            if (r ~ / -m tcp -m set .* dst --dport [0-9]+ /) {
                split(r,port," dst --dport "); split(port[2],n," ")
                sub(/ dst --dport [0-9]+ /," dst ",r)
                sub(/ -m tcp /," -m tcp --dport " n[1] " ",r)
            }
            return r
        }
        $0=="*mangle" { if (live++) fail(); print; next }
        !live {
            if ($1=="-A" && ($2==learn || $2==proxy)) {
                want[$2,++len[$2]]=normalize($0)
            } else if ($1=="-I" && $2=="PREROUTING") {
                pos=1
                if ($3 ~ /^[0-9]+$/) { pos=$3; sub(/ PREROUTING [0-9]+ /," PREROUTING ") }
                if (pos<1 || pos>np+1) fail()
                for (i=np;i>=pos;i--) pre[i+1]=pre[i]
                sub(/^-I /,"-A "); pre[pos]=normalize($0); np++
            } else fail()
            next
        }
        $1==":" learn || $1==":" proxy { if ($2!="-" || seen[$1]++) fail(); next }
        $1=="-A" && $2=="PREROUTING" && used<np {
            if ($0!=pre[++used]) fail()
            next
        }
        $1=="-A" && ($2==learn || $2==proxy) {
            if ($0!=want[$2,++actual[$2]]) fail()
            next
        }
        {print}
        END {
            if (bad || !live || !np || np!=used || !len[learn] || !len[proxy] ||
                len[learn]!=actual[learn] || len[proxy]!=actual[proxy] ||
                !seen[":" learn] || !seen[":" proxy]) exit 1
        }
    ' | sha256sum) || exit 1
    [ "${original%% *}" = "$target" ]
)

# Only skip a short burst when the previous pass left all inputs unchanged
# and the kernel still has the same ordered rules. A partial read is a miss.
# Each caller already captures stdout in an isolated command substitution.
redirect_signature() {
    set -o pipefail 2>/dev/null || exit 1
    # One ordered read. Keep the mangle digest separate so a Keenetic reset
    # does not invalidate a previously verified NAT and policy configuration.
    # Stream IPv4 straight to a fixed command. Finish one checksum before
    # starting the next so output order cannot depend on process scheduling.
    # Only mangle and (on full passes) the layout need to be retained.
    scan=$(iptables-save 2>/dev/null | LC_ALL=C awk \
        -v full="${1:-}" -v verify="${check_reset:-0}" \
        -v learn="$TELEGRAM_CALL_LEARN_CHAIN" -v proxy="$TELEGRAM_CALL_TPROXY_CHAIN" '
        # Keenetic may add a per-host forwarding return for a UPnP
        # lease. Require both terminal rules for the same internal host,
        # port, protocol, set and direction. Table order is not fixed.
        function upnp_host(   n,k,ip) {
            if ($1!="-A" || $2 !~ /^_NDM_UPNP_[A-Za-z0-9_]+$/ || NF!=17 ||
                $0 ~ / (unblock|bypass_|BYPASS)/) return
            if (section=="*nat" && $3=="-p" && $5=="-m" && $6=="set" &&
                $7=="--match-set" && $10=="-m" && $11==$4 && $12=="--dport" &&
                $14=="-j" && $15=="DNAT" && $16=="--to-destination" &&
                $17 ~ /^[0-9.]+:[0-9]+$/ && $4 ~ /^(udp|tcp)$/) {
                split($17,n,":")
                nat_dst[n[1],$4,$8,$9,n[2]]=n[1] "/32"
            }
            if (section=="*filter" && $3=="-d" && $4 ~ /^[0-9.]+\/32$/ &&
                $5=="-p" && $7=="-m" && $8=="set" && $9=="--match-set" &&
                $12=="-m" && $13==$6 && $14=="--dport" && $16=="-j" && $17=="ACCEPT") {
                split($4,ip,"/")
                accepted[ip[1],$6,$10,$11,$15]=1
            }
        }
        function keep_layout() {
            if ($1=="-A" && $2 ~ /^_NDM_UPNP_[A-Za-z0-9_]+$/ &&
                $0 ~ / --match-set / && $0 ~ / --dport / &&
                $0 !~ / (unblock|bypass_|BYPASS)/) {
                if (section=="*nat" && / -j DNAT --to-destination /) return 0
                if (section=="*filter" && / -j ACCEPT$/) return 0
            }
            if (section=="*filter" && $1=="-A" && $2 ~ /^_NDM_[A-Za-z0-9_]+_FWD$/ &&
                NF==4 && $3=="-j" && $4=="RETURN") return 0
            return 1
        }
        BEGIN { hash="sha256sum"; printf "%s","" | hash }
        /^#/ || !NF { next }
        /^\*/ { if (section || seen[$0]++) exit 1; section=$0; n++ }
        !section { exit 1 }
        /^:/ { sub(/\[[0-9]+:[0-9]+\]$/, "") }
        full=="layout" {
            if (keep_layout()) {
                layout[++nl]=$0
                if (section=="*filter" && $1=="-A" && $2 ~ /^_NDM_[A-Za-z0-9_]+_FWD$/ &&
                    NF==8 && $3=="-d" && $4 ~ /^[0-9.]+\/32$/ && $5=="-o" &&
                    $6 ~ /^[A-Za-z0-9_.-]+$/ && $7=="-j" && $8=="RETURN") {
                    dest[nl]=$4
                    occurrences[$4]++
                }
            } else if (NF==17) upnp_host()
        }
        $1==":PREROUTING" {
            if (section=="*nat") nat=1
            if (section=="*mangle") mangle=1
        }
        full=="initial" && section=="*nat" && $1=="-A" && / --dport 53 -j DNAT/ { dns=1 }
        section=="*filter" && $1==":FORWARD" { forward=1 }
        section=="*mangle" && $1=="-A" {
            for (i=3;i<NF;i++) {
                if ($i!="-j" && $i!="-g") continue
                dst=$(i+1)
                if (dst=="TPROXY") { any=1; if ($2==proxy) target=1 }
                if (dst==learn || dst==proxy) {
                    any=1
                    if ($2=="PREROUTING" && $i=="-j") jump[dst]=1
                }
            }
        }
        section=="*mangle" {
            rows[++nm]=$0
            if ($0=="COMMIT") section=""
            next
        }
        # A trailing ACCEPT in an ACCEPT-policy FORWARD chain cannot
        # change forwarding. Keep the exact order of every other rule.
        # Never discard a rule ahead of another verdict, jump or log.
        /^\*filter$/ { filter=1; accept=0 }
        filter && $1==":FORWARD" { accept=($2=="ACCEPT") }
        filter && accept && $1=="-A" && $2=="FORWARD" {
            if ($0 ~ /^-A FORWARD -p (tcp|udp) -m (tcp|udp) --dport [0-9]+ -j ACCEPT$/ &&
                $4==$6 && $8>0 && $8<=65535) {
                tail[++nt]=$0
                next
            }
            for (j=1;j<=nt;j++) print tail[j] | hash
            nt=0
        }
        { print | hash }
        /^COMMIT$/ { section=""; filter=0; nt=0 }
        END {
            if (!n || section || close(hash)!=0) exit 1
            if (!nm) print "" | hash
            for (i=1;i<=nm;i++) print rows[i] | hash
            if (close(hash)!=0) exit 1
            if (full=="layout") {
                for (k in nat_dst) if (k in accepted) lease[nat_dst[k]]=1
                for (i=1;i<=nl;i++) {
                    if (i in dest && dest[i] in lease && occurrences[dest[i]]==1) continue
                    print layout[i] | hash
                }
                if (!nl || close(hash)!=0) exit 1
            }
            if (!nat || !forward || !mangle || learn=="" || proxy=="" || learn==proxy) print "other"
            else if (!any) print "reset"
            else if (target && jump[learn] && jump[proxy]) print "ready"
            else print "other"
            if (full=="initial") print dns ? "present" : "absent"
            if (verify==1) for (i=1;i<=nm;i++) print rows[i]
        }
    ') || exit 1
    # BusyBox uses "-" for stdin, GNU in binary mode uses "*-".
    read_scan_hash() {
        read -r "$1" stream && { [ "$stream" = - ] || [ "$stream" = '*-' ]; }
    }
    {
        read_scan_hash ipv4 && read_scan_hash digest || exit 1
        if [ "${1:-}" = layout ]; then
            read_scan_hash layout || exit 1
        fi
        read -r shape || exit 1
        case "$shape" in ready|reset|other) ;; *) exit 1 ;; esac
        if [ "${1:-}" = initial ]; then read -r dns_status || exit 1; fi
        if [ "$check_reset" = 1 ]; then mangle=$(cat) || exit 1; fi
    } <<EOF_SCAN
$scan
EOF_SCAN
    if [ "$check_reset" = 1 ]; then
        [ "$shape" = ready ] && check_mangle_reset || exit 1
    fi
    # DNS, priority and learned sets are referenced by name. Keep both
    # their live contents and their shape. A reset may reuse a known chain
    # layout, never historical membership. Reserved prefixes stay exact.
    # Decide which managed names dnsmasq actually populates. No lookup of
    # host addresses, and no source inference for undeclared/aliased sets.
    dns_file="${DNSMASQ_OUTPUT_FILE:-/opt/etc/unblock.dnsmasq}"
    dns_sets=""
    if [ -r "$dns_file" ]; then
        dns_sets=$(awk -F/ '
            /^ipset=\// {
                n=split($NF,a,",")
                for (i=1;i<=n;i++) if (a[i] ~ /^bypass_call_signal_(sh|vmess|vless|vless2|troj|hy2)$/) seen[a[i]]=1
            }
            END {for (k in seen) print k}' "$dns_file") || exit 1
    fi
    sets=$(ipset save 2>/dev/null | awk -v dns="$dns_sets" -v dynamic="${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" \
        -v signals="$TELEGRAM_CALL_SIGNAL_SET $CALL_SIGNAL_SET_SHADOWSOCKS $CALL_SIGNAL_SET_VMESS $CALL_SIGNAL_SET_VLESS $CALL_SIGNAL_SET_VLESS2 $CALL_SIGNAL_SET_TROJAN $CALL_SIGNAL_SET_HYSTERIA2" \
        -v clients="$TELEGRAM_CALL_CLIENT_SET $CALL_CLIENT_SET_SHADOWSOCKS $CALL_CLIENT_SET_VMESS $CALL_CLIENT_SET_VLESS $CALL_CLIENT_SET_VLESS2 $CALL_CLIENT_SET_TROJAN $CALL_CLIENT_SET_HYSTERIA2" '
        BEGIN {
            # Stream dynamic members directly to a single checksum.
            # Only policy rows must be kept for sorting.
            hash="sha256sum"; printf "%s","" | hash
            n=split(dns, names, " ")
            for (i=1;i<=n;i++) managed[names[i]]=1
            n=split(signals, names, " ")
            for (i=1;i<=n;i++) exact[names[i]]=1
            n=split(clients, names, " ")
            for (i=1;i<=n;i++) client[names[i]]=1
        }
        $1=="create" && NF>=3 {
            if (created[$2]++ || (size+=length($0)+1)>524288) exit 1
            if ($3=="hash:net" || $3=="hash:ip") unordered[$2]=1
            if ($3=="hash:mac" || $3=="hash:net,iface") foreign[$2]=1
            if (dynamic==1 && ($2 in exact) && ($2 in managed) &&
                $3=="hash:net" && $0 !~ /family inet6/) signal[$2]=1
            if (dynamic==1 && !($2 in exact)) {
                if ($3=="hash:ip" && ($2 in client ||
                    $2 ~ /^bypass_tg_call_(sh|vmess|vless|vless2|troj|hy2)$/)) live[$2]=1
                if ($3=="hash:net" && !($2 in client)) {
                    if ($2 ~ /^unblock(sh6|vmess6|vless6|vless2v6|troj6|hy26|vless2?priority6?)$/)
                        live[$2]=1
                    if ($2 ~ /^unblock(sh|vmess|vless|vless2|troj|hy2)(udp)?$/ &&
                        $0 !~ /family inet6/) route[$2]=1
                }
            }
            print
            next
        }
        $1=="add" && NF>=3 && created[$2] {
            if (dynamic==1 && (unordered[$2] || foreign[$2]) && $2 !~ /^(bypass_|unblock)/ &&
                !($2 in exact) && !($2 in client)) {
                if ((size+=length($0)+2)>524288) exit 1
                print "foreign",$2,$3 | hash
            } else if (route[$2]) {
                if (!used[$2]++) print "nonempty", $2
            } else {
                if ((size+=length($0)+2)>524288) exit 1
                # Prefixes belong to the installer. DNS host records in
                # declared targets never change the installed rule layout.
                if (live[$2] || (signal[$2] && $3 ~ /^[0-9.]+$/ && $0 !~ / nomatch/))
                    print "live",$2,$3 | hash
                else if (unordered[$2]) print "add",$2,$3,($0 ~ / nomatch/)
                else print "ordered",$2,++seq[$2],$3
            }
            next
        }
        NF {exit 1}
        END {
            if (!NR) exit 1
            for (name in created)
                if (name ~ /^unblock(sh6|vmess6|vless6|vless2v6|troj6|hy26)$/)
                    required=required " " name
            print "ipv6:" required
            fflush()
            if (close(hash)!=0) exit 1
        }
    ') || exit 1
    members=${sets##*"
"}
    case "$members" in *"  -"|*" *-") ;; *) exit 1 ;; esac
    sets=${sets%"
$members"}
    required6=${sets##*ipv6:}
    sets=${sets%"
ipv6:$required6"}
    [ -n "$sets" ] || exit 1
    # Split the seal so the cause of a miss can be counted locally. These
    # digests never contain credentials, addresses or executable commands.
    # Avoid one extra awk process per SHA. Verify all seven digests below
    # (including membership and mangle) before using any cached state.
    inputs=$(
    {
        set -- "$0"
        for input in "$UDP_POLICY_CONFIG" "$UNBLOCK_DIR"/shadowsocks.txt "$UNBLOCK_DIR"/vmess.txt \
            "$UNBLOCK_DIR"/vless.txt "$UNBLOCK_DIR"/vless-2.txt "$UNBLOCK_DIR"/trojan.txt "$UNBLOCK_DIR"/hysteria2.txt; do
            printf '\n%s\n' "$input"
            if [ -e "$input" ]; then set -- "$@" "$input"; else echo missing; fi
        done
        if [ -r "$dns_file" ]; then set -- "$@" "$dns_file"; fi
        sha256sum "$@" || exit 1
        for key in /opt/etc/xray/vless2.key /opt/etc/v2ray/vless2.key /opt/etc/xray/hysteria2.key /opt/etc/v2ray/hysteria2.key; do
            if [ -s "$key" ]; then echo "$key"; fi
        done
        # Only policy variables. Never hash the whole environment or key contents.
        env | LC_ALL=C sort | sed -n '/^BYPASS_/p;/^TELEGRAM_CALL_/p;/^CALL_SIGNAL_/p;/^CALL_CLIENT_/p;/^UDP_QUIC_/p;/^CHROME_REMOTE_DESKTOP_/p' || exit 1
    } 2>/dev/null | sha256sum) || exit 1
    network=$({
        ip -4 addr show br0 || exit 1
        ip rule show || exit 1
        ip route show table "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" || exit 1
        cat /proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established || exit 1
    } 2>/dev/null | sha256sum) || exit 1
    ipv6=$({
        if [ -n "$TELEGRAM_CALL_LEARN_CHAIN" ] && command -v ip6tables >/dev/null 2>&1; then
            ip6tables-save -t filter | awk -v sets="$required6" -v enabled="$BYPASS_IPV6_FALLBACK_ENABLED" '
                BEGIN {
                    n=split(sets,a," ")
                    for (i=1;i<=n;i++) wanted[a[i]]=1
                }
                /^#/ {next}
                /^\*filter$/ {if (start++) exit 1}
                !start || done {exit 1}
                /^:/ {sub(/\[[0-9]+:[0-9]+\]$/, "")}
                $1==":FORWARD" {forward=1}
                $1=="-A" && $2=="FORWARD" && ($8 in wanted) && ($4=="tcp" || $4=="udp") {
                    rule="-A FORWARD -p " $4 " -m set --match-set " $8 " dst -m " $4 " --dport 443 -j "
                    if ($0==rule "DROP" || $0==rule "REJECT" || $0==rule "REJECT --reject-with icmp6-port-unreachable")
                        hits[$8,$4]++
                }
                /^COMMIT$/ {done=1}
                {print}
                END {
                    if (!done || !forward) exit 1
                    count=(enabled!=0)
                    for (name in wanted)
                        if (hits[name,"tcp"]+0!=count || hits[name,"udp"]+0!=count) exit 1
                }
            ' || exit 1
        elif [ -n "$required6" ] && [ "$BYPASS_IPV6_FALLBACK_ENABLED" != 0 ]; then
            exit 1
        fi
    } 2>/dev/null | sha256sum) || exit 1
    # Kernel-owned sets can change when DHCP renews. Preserve every header,
    # ordered set, custom call target and managed entry. Changes in the
    # membership of unrelated hash sets cannot alter our rule generator.
    policy_sets=$(printf '%s\n' "$sets" |
        LC_ALL=C sort | sha256sum) || exit 1
    for field in "$inputs" "$network" "$policy_sets" "$ipv4" "$ipv6" "$members" "$digest"; do
        hash=${field%% *}
        [ "${#hash}" = 64 ] || exit 1
        case "$hash" in *[!0-9a-f]*) exit 1 ;; esac
    done
    # On a full pass only, also describe the ordered layout outside
    # Keenetic's dynamic forwarding leaves. Never replace the exact seal.
    if [ "${1:-}" = layout ]; then
        [ "${#layout}" = 64 ] || exit 1
        case "$layout" in *[!0-9a-f]*) exit 1 ;; esac
        printf '%s ' "$layout"
    fi
    if [ "${1:-}" = initial ] && [ "$dns_status" = absent ]; then printf 'no-dns '; fi
    common="r3.${inputs%% *}.${network%% *}.${policy_sets%% *}.${ipv4%% *}.${ipv6%% *}"
    printf '%s:%s:%s:%s\n' "$common" "${members%% *}" "${digest%% *}" "$shape"
}

# Only aggregate counts in tmpfs. The event lock serializes writers.
redirect_note() {
    [ -n "${redirect_now:-}" ] && [ "${REDIRECT_LOCK_DIR:-}" != "." ] || return 0
    full=0 repaired=0 unchanged=0 retries=0
    cold=0 expired=0 policy=0 order=0 incomplete=0 unreadable=0
    if [ -f "$REDIRECT_LOCK_DIR.stats" ]; then
        read -r full repaired unchanged retries _ cold expired policy order incomplete unreadable _ < "$REDIRECT_LOCK_DIR.stats" || return 0
        case "$full$repaired$unchanged$retries" in *[!0-9]*|????????????????????????????????????*) return 0 ;; esac
    fi
    case "$cold$expired$policy$order$incomplete$unreadable" in
        *[!0-9]*|????????????????????????????????????????????????????????????*) return 0 ;;
    esac
    case "$1" in
        full)
            record_full=1
            full=$((full+1))
            if [ -z "$redirect_before" ]; then
                unreadable=$((unreadable+1))
            elif [ -z "${age:-}" ]; then
                cold=$((cold+1))
            else
                [ "$age" -lt 900 ] || expired=$((expired+1))
                if [ "${redirect_before%%:*}" != "${last_digest%%:*}" ]; then
                    policy=$((policy+1))
                    causes_source="$REDIRECT_LOCK_DIR.causes"
                    [ -f "$causes_source" ] || causes_source=/dev/null
                    (umask 077; redirect_miss_causes) || true
                fi
                [ "${redirect_before#*:*:}" = "${last_digest#*:*:}" ] || order=$((order+1))
                [ "${redirect_before##*:}" != other ] || incomplete=$((incomplete+1))
            fi ;;
        repair) repaired=$((repaired+1)) ;;
        skip) unchanged=$((unchanged+1)) ;;
        retry)
            retries=$((retries+1))
            case "$mangle_only:$nat_target:$redirect_failed" in
                *:1) reason=write ;;
                1:*) reason=calls ;;
                0::*) reason=expired ;;
                *) reason=nat ;;
            esac
            (umask 077; printf '%s %s\n' "$redirect_now" "$reason" > "$REDIRECT_LOCK_DIR/retry") &&
                mv -f "$REDIRECT_LOCK_DIR/retry" "$REDIRECT_LOCK_DIR.retry" || rm -f "$REDIRECT_LOCK_DIR/retry" ;;
    esac
    (umask 077; printf '%s %s %s %s %s %s %s %s %s %s %s\n' "$full" "$repaired" "$unchanged" "$retries" "$redirect_now" \
        "${cold:-0}" "${expired:-0}" "${policy:-0}" "${order:-0}" "${incomplete:-0}" "${unreadable:-0}" > "$REDIRECT_LOCK_DIR/counts") &&
        mv -f "$REDIRECT_LOCK_DIR/counts" "$REDIRECT_LOCK_DIR.stats" || rm -f "$REDIRECT_LOCK_DIR/counts"
}

redirect_miss_causes() {
    [ "$REDIRECT_LOCK_DIR" != . ] || return 0
    case "$last_digest" in r3.*) ;; *) return 0 ;; esac
    # Only fixed counter names and counts. No set names, rules or digests.
    awk -v a="${last_digest%%:*}" -v b="${redirect_before%%:*}" '
        BEGIN {
            if (split(a, x, "[.]")!=6 || split(b, y, "[.]")!=6) exit 1
            split("files routing sets ipv4 ipv6",label," ")
        }
        NF==2 && $2 ~ /^[0-9]+$/ { count[$1]=$2 }
        END {
            for (i=1;i<=5;i++) print label[i], count[label[i]]+(x[i+1]!=y[i+1])
        }' "$causes_source" > "$REDIRECT_LOCK_DIR/reasons" &&
        mv -f "$REDIRECT_LOCK_DIR/reasons" "$REDIRECT_LOCK_DIR.causes" ||
        rm -f "$REDIRECT_LOCK_DIR/reasons"
}

redirect_commit() {
    (umask 077; {
        printf '%s %s\n' "$1" "$redirect_now" || exit 1
        if [ "${#new_layout}" = 64 ]; then
            printf '%s\n' "$new_layout"
        elif [ "${#old_layout}" = 64 ] && [ "${1%%:*}" = "${last_digest%%:*}" ]; then
            printf '%s\n' "$old_layout"
        fi
    } > "$REDIRECT_LOCK_DIR/verified") &&
        mv -f "$REDIRECT_LOCK_DIR/verified" "$redirect_state" || rm -f "$REDIRECT_LOCK_DIR/verified"
}

new_layout= old_layout=
redirect_before=""
age=""
repair_target=""
keep_mangle=0
nat_target=""
mangle_only=0
if [ "${BYPASS_REDIRECT_VERIFY_CACHE:-1}" = 1 ] && [ -f "$0" ]; then
    read -r redirect_now _ < /proc/uptime
    redirect_now=${redirect_now%%.*}
    if redirect_before=$(redirect_signature initial) && [ -n "$redirect_before" ]; then
        # A partial protocol repair cannot restore DNS after a NAT reset.
        # A missing redirect can only force more verification, never a skip.
        try_nat=1
        case "$redirect_before" in
            no-dns\ *) try_nat=0; redirect_before=${redirect_before#* } ;;
        esac
        if [ -f "$redirect_state" ] && {
            read -r last_digest last_second && { read -r old_layout || old_layout=; }
        } < "$redirect_state" &&
           [ "$redirect_now" -ge "$last_second" ] 2>/dev/null; then
            age=$((redirect_now - last_second))
            if [ "$last_digest" = "$redirect_before" ] && [ "$age" -lt 30 ]; then
                redirect_note skip
                exit 0
            fi
            # Only IPv4 and (when enabled) dynamic membership may differ.
            # The prior graph, set definitions and all policy must be intact.
            old_tail=${last_digest##*.}
            new_tail=${redirect_before##*.}
            if [ "$try_nat" = 1 ] && [ "$age" -lt 900 ] && [ "${last_digest##*:}" = ready ] &&
               [ "${last_digest%.*.*:*}" = "${redirect_before%.*.*:*}" ] &&
               [ "${last_digest%%:*}" != "${redirect_before%%:*}" ] &&
               [ "${old_tail%%:*}" = "${new_tail%%:*}" ] &&
               [ "${old_tail#*:*:}" = "${new_tail#*:*:}" ] &&
               { [ "$old_tail" = "$new_tail" ] ||
                 { [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
                   [ -z "$proxy_action" ] && [ ! -d "$redirect_pending" ]; }; }; then
                nat_target="${last_digest%%:*}:${redirect_before#*:}"
            fi
            # A previous fixed point is a target, never permission to
            # skip a reset. Only a completely detached call graph qualifies.
            if [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] && [ "$age" -lt 900 ] && [ "${last_digest##*:}" = ready ] &&
               [ "${redirect_before%%:*}" = "${last_digest%%:*}" ] &&
               [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = 1 ] &&
               [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" = 1 ]; then
                if [ "${redirect_before#*:*:}" = "${last_digest#*:*:}" ]; then
                    redirect_note skip
                    exit 0
                fi
                if [ "${redirect_before##*:}" = reset ]; then
                    # The new postimage must retain the current membership
                    # digest and restore just the old ordered mangle table.
                    repair_target="${redirect_before%:*:*}:${last_digest#*:*:}"
                fi
            fi
        fi
    else
        redirect_before=""
    fi
fi
rm -f "$redirect_state"

cleanup_legacy_redirect_set() {
	set_name="$1"
	port="$2"
	for protocol in tcp udp; do
		while iptables -t nat -C PREROUTING -w -p "$protocol" -m set --match-set "$set_name" dst -j REDIRECT --to-ports "$port" 2>/dev/null; do
			delete_redirect_rule -t nat -D PREROUTING -w -p "$protocol" -m set --match-set "$set_name" dst -j REDIRECT --to-ports "$port" || break
		done
	done
	ipset destroy "$set_name" 2>/dev/null || true
}

refresh_legacy_and_dns() {
cleanup_legacy_redirect_set unblocktor 9141
ipset destroy unblockvpn 2>/dev/null || true

local_ip=$(ip -4 addr show br0 | grep -Eo '([0-9]{1,3}\.){3}[0-9]{1,3}' | head -n1)

if [ -z "$local_ip" ]; then
    echo "[100-redirect.sh] br0 has no IPv4 address, skip DNS redirect" >&2
    [ -z "$proxy_action" ] || exit 1
    exit 0
fi

dns_rules=$(iptables-save -t nat 2>/dev/null) || dns_rules=
for protocol in udp tcp; do
    case "$dns_rules" in
        *"$protocol --dport 53 -j DNAT"*) continue ;;
    esac
    if [ -z "$dns_rules" ] && iptables -t nat -C PREROUTING -w -p "$protocol" --dport 53 -j DNAT --to "$local_ip" 2>/dev/null; then
        continue
    fi
    iptables -I PREROUTING -w -t nat -p "$protocol" --dport 53 -j DNAT --to "$local_ip" || redirect_failed=1
done
unset dns_rules
}

refresh_transparent_udp_quic_reject() {
	reject_port="$1"
	reject_enabled="$2"
	while iptables -C INPUT -w -p udp --dport "$reject_port" -j REJECT --reject-with icmp-port-unreachable 2>/dev/null; do
		delete_redirect_rule -D INPUT -w -p udp --dport "$reject_port" -j REJECT --reject-with icmp-port-unreachable || break
	done
	while iptables -C INPUT -w -p udp --dport "$reject_port" -j DROP 2>/dev/null; do
		delete_redirect_rule -D INPUT -w -p udp --dport "$reject_port" -j DROP || break
	done
	if [ "$reject_enabled" != "0" ]; then
		iptables -I INPUT -w -p udp --dport "$reject_port" -j REJECT --reject-with icmp-port-unreachable 2>/dev/null \
			|| iptables -I INPUT -w -p udp --dport "$reject_port" -j DROP 2>/dev/null \
			|| true
	fi
}

refresh_udp_quic_reject_port() {
	reject_enabled="$1"
	for reject_port in 10812 10814 "$UDP_QUIC_REJECT_PORT"; do
		while iptables -C INPUT -w -p udp --dport "$reject_port" -j REJECT --reject-with icmp-port-unreachable 2>/dev/null; do
			delete_redirect_rule -D INPUT -w -p udp --dport "$reject_port" -j REJECT --reject-with icmp-port-unreachable || break
		done
		while iptables -C INPUT -w -p udp --dport "$reject_port" -j DROP 2>/dev/null; do
			delete_redirect_rule -D INPUT -w -p udp --dport "$reject_port" -j DROP || break
		done
	done
	if [ "$reject_enabled" != "0" ]; then
		iptables -I INPUT -w -p udp --dport "$UDP_QUIC_REJECT_PORT" -j REJECT --reject-with icmp-port-unreachable 2>/dev/null \
			|| iptables -I INPUT -w -p udp --dport "$UDP_QUIC_REJECT_PORT" -j DROP 2>/dev/null \
			|| true
	fi
}

# Only eliminate negative probes when a complete NAT table is readable.
# A live -C is still mandatory for each candidate, including duplicates.
quic_redirect_ports() (
    set -o pipefail 2>/dev/null || exit 1
    iptables-save -t nat 2>/dev/null | awk '
        /^\*nat$/ { if (opened++) exit 1; next }
        /^:PREROUTING / { chain=1 }
        /^COMMIT$/ { if (!opened || done++) exit 1; next }
        /^#/ || !NF || /^:/ { next }
        {
            if (!opened || done || $1!="-A") exit 1
            if ($2!="PREROUTING" || $0 !~ /REDIRECT/) next
            if ($3=="-p" && $4=="tcp") next
            name=port=""
            for (i=3;i<NF;i++) {
                if ($i=="--match-set") name=$(i+1)
                if ($i=="--to-ports") port=$(i+1)
            }
            if (name=="") {
                if ($0 ~ /--set |--match-set/) exit 1
                next
            }
            if (port !~ /^[0-9]+$/ || name !~ /^[A-Za-z0-9_]+$/) exit 1
            printf "%s:%s ",name,port
        }
        END {if (!done || !chain) exit 1}
    '
)

remove_udp_quic_block_rule() {
	set_name="$1"
	for reject_port in 1082 10812 10814 10815 10829 10841 "$UDP_QUIC_REJECT_PORT"; do
        if [ "$quic_index_ok" = 1 ]; then
            case " $quic_index " in
                *" $set_name:$reject_port "*) ;;
                *) continue ;;
            esac
        fi
		while iptables -t nat -C PREROUTING -w -p udp -m set --match-set "$set_name" dst -m udp --dport 443 -j REDIRECT --to-ports "$reject_port" 2>/dev/null; do
			delete_redirect_rule -t nat -D PREROUTING -w -p udp -m set --match-set "$set_name" dst -m udp --dport 443 -j REDIRECT --to-ports "$reject_port" || break
		done
	done
}

install_udp_quic_block_rule() {
	set_name="$1"
	block_enabled="$2"
	ipset create "$set_name" hash:net -exist 2>/dev/null
	remove_udp_quic_block_rule "$set_name"
	if [ "$block_enabled" != "0" ]; then
		iptables -I PREROUTING -w -t nat -p udp -m set --match-set "$set_name" dst -m udp --dport 443 -j REDIRECT --to-ports "$UDP_QUIC_REJECT_PORT"
	fi
}

refresh_udp_quic_block_rules() {
	reject_enabled=0
	for flag in \
		"$BYPASS_UDP_QUIC_BLOCK_SHADOWSOCKS" \
		"$BYPASS_UDP_QUIC_BLOCK_VMESS" \
		"$BYPASS_UDP_QUIC_BLOCK_VLESS" \
		"$BYPASS_UDP_QUIC_BLOCK_VLESS2" \
		"$BYPASS_UDP_QUIC_BLOCK_TROJAN" \
		"$BYPASS_UDP_QUIC_BLOCK_HYSTERIA2"
	do
		[ "$flag" != "0" ] && reject_enabled=1
	done
    quic_index_ok=0
    if quic_index=$(quic_redirect_ports); then quic_index_ok=1; fi
	refresh_udp_quic_reject_port "$reject_enabled"
	install_udp_quic_block_rule unblockshudp "$BYPASS_UDP_QUIC_BLOCK_SHADOWSOCKS"
	install_udp_quic_block_rule unblockvmessudp "$BYPASS_UDP_QUIC_BLOCK_VMESS"
	install_udp_quic_block_rule unblockvlessudp "$BYPASS_UDP_QUIC_BLOCK_VLESS"
	install_udp_quic_block_rule unblockvless2udp "$BYPASS_UDP_QUIC_BLOCK_VLESS2"
	install_udp_quic_block_rule unblocktrojudp "$BYPASS_UDP_QUIC_BLOCK_TROJAN"
	install_udp_quic_block_rule unblockhy2udp "$BYPASS_UDP_QUIC_BLOCK_HYSTERIA2"
}

telegram_call_route_enabled() {
	case "$1" in
		shadowsocks) [ "$BYPASS_TELEGRAM_CALL_ROUTE_SHADOWSOCKS" = "1" ] ;;
		vmess) [ "$BYPASS_TELEGRAM_CALL_ROUTE_VMESS" = "1" ] ;;
		vless) [ "$BYPASS_TELEGRAM_CALL_ROUTE_VLESS" = "1" ] ;;
		vless2) [ "$BYPASS_TELEGRAM_CALL_ROUTE_VLESS2" = "1" ] ;;
		trojan) [ "$BYPASS_TELEGRAM_CALL_ROUTE_TROJAN" = "1" ] ;;
		hysteria2) [ "$BYPASS_TELEGRAM_CALL_ROUTE_HYSTERIA2" = "1" ] ;;
		*) return 1 ;;
	esac
}

telegram_call_telegram_route_enabled() {
	case "$1" in
		shadowsocks) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_SHADOWSOCKS" = "1" ] ;;
		vmess) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VMESS" = "1" ] ;;
		vless) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS" = "1" ] ;;
		vless2) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_VLESS2" = "1" ] ;;
		trojan) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_TROJAN" = "1" ] ;;
		hysteria2) [ "$BYPASS_TELEGRAM_CALL_TELEGRAM_ROUTE_HYSTERIA2" = "1" ] ;;
		*) return 1 ;;
	esac
}

telegram_call_base_set() {
	case "$1" in
		shadowsocks) printf '%s\n' unblocksh ;;
		vmess) printf '%s\n' unblockvmess ;;
		vless) printf '%s\n' unblockvless ;;
		vless2) printf '%s\n' unblockvless2 ;;
		trojan) printf '%s\n' unblocktroj ;;
		hysteria2) printf '%s\n' unblockhy2 ;;
	esac
}

telegram_call_client_set() {
	case "$1" in
		shadowsocks) printf '%s\n' "$CALL_CLIENT_SET_SHADOWSOCKS" ;;
		vmess) printf '%s\n' "$CALL_CLIENT_SET_VMESS" ;;
		vless) printf '%s\n' "$CALL_CLIENT_SET_VLESS" ;;
		vless2) printf '%s\n' "$CALL_CLIENT_SET_VLESS2" ;;
		trojan) printf '%s\n' "$CALL_CLIENT_SET_TROJAN" ;;
		hysteria2) printf '%s\n' "$CALL_CLIENT_SET_HYSTERIA2" ;;
	esac
}

telegram_call_signal_set() {
	case "$1" in
		shadowsocks) printf '%s\n' "$CALL_SIGNAL_SET_SHADOWSOCKS" ;;
		vmess) printf '%s\n' "$CALL_SIGNAL_SET_VMESS" ;;
		vless) printf '%s\n' "$CALL_SIGNAL_SET_VLESS" ;;
		vless2) printf '%s\n' "$CALL_SIGNAL_SET_VLESS2" ;;
		trojan) printf '%s\n' "$CALL_SIGNAL_SET_TROJAN" ;;
		hysteria2) printf '%s\n' "$CALL_SIGNAL_SET_HYSTERIA2" ;;
	esac
}

telegram_call_all_client_sets() {
	printf '%s\n' "$TELEGRAM_CALL_CLIENT_SET" "$CALL_CLIENT_SET_SHADOWSOCKS" "$CALL_CLIENT_SET_VMESS" "$CALL_CLIENT_SET_VLESS" "$CALL_CLIENT_SET_VLESS2" "$CALL_CLIENT_SET_TROJAN" "$CALL_CLIENT_SET_HYSTERIA2"
}

telegram_call_all_signal_sets() {
	printf '%s\n' "$TELEGRAM_CALL_SIGNAL_SET" "$CALL_SIGNAL_SET_SHADOWSOCKS" "$CALL_SIGNAL_SET_VMESS" "$CALL_SIGNAL_SET_VLESS" "$CALL_SIGNAL_SET_VLESS2" "$CALL_SIGNAL_SET_TROJAN" "$CALL_SIGNAL_SET_HYSTERIA2"
}

telegram_call_learned_set() {
	case "$1" in
		shadowsocks) printf '%s\n' bypass_tg_call_sh ;;
		vmess) printf '%s\n' bypass_tg_call_vmess ;;
		vless) printf '%s\n' bypass_tg_call_vless ;;
		vless2) printf '%s\n' bypass_tg_call_vless2 ;;
		trojan) printf '%s\n' bypass_tg_call_troj ;;
		hysteria2) printf '%s\n' bypass_tg_call_hy2 ;;
	esac
}

telegram_call_target_port() {
	case "$1" in
		shadowsocks) printf '%s\n' 1082 ;;
		vmess) printf '%s\n' 10815 ;;
		vless) printf '%s\n' 10812 ;;
		vless2) [ -n "$vless2_key_path" ] && printf '%s\n' 10814 ;;
		trojan) printf '%s\n' 10829 ;;
		hysteria2) [ -n "$hysteria2_key_path" ] && printf '%s\n' 10841 ;;
	esac
}

telegram_call_tproxy_port() {
	case "$1" in
		shadowsocks) printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_SHADOWSOCKS" ;;
		vmess) printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_VMESS" ;;
		vless) printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_VLESS" ;;
		vless2) [ -n "$vless2_key_path" ] && printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_VLESS2" ;;
		trojan) printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_TROJAN" ;;
		hysteria2) [ -n "$hysteria2_key_path" ] && printf '%s\n' "$TELEGRAM_CALL_TPROXY_PORT_HYSTERIA2" ;;
	esac
}

telegram_call_excluded_destinations() {
	cat <<'EOF'
0.0.0.0/8
10.0.0.0/8
100.64.0.0/10
127.0.0.0/8
169.254.0.0/16
172.16.0.0/12
192.168.0.0/16
224.0.0.0/4
240.0.0.0/4
EOF
}

telegram_call_signal_tcp_ports() {
	printf '%s\n' 80 88 443 5222 5223 5228 5229 5230
}

mobile_push_direct_ports() {
	# APNs and FCM rely on persistent connections and should bypass the
	# transparent Vless redirect. Telegram MTProto 5222 remains proxied.
	printf '%s\n' 5223 5228 5229 5230
}

mobile_push_legacy_priority_ports() {
	printf '%s\n' 5222 5223 5228 5229 5230
}

mobile_push_route_sets() {
	printf '%s\n' unblocksh unblockvmess unblockvless unblockvless2 unblocktroj unblockhy2
}

mobile_push_proxy_target_ports() {
	printf '%s\n' 1082 10815 10812 10814 10829 10841
}

mobile_push_port_is_direct() {
	case "$1" in
		5223|5228|5229|5230) return 0 ;;
	esac
	return 1
}

ensure_mobile_push_conntrack_timeout() {
	timeout_path=/proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established
	desired_timeout="$BYPASS_MOBILE_PUSH_CONNTRACK_MIN_TIMEOUT"
	case "$desired_timeout" in
		''|*[!0-9]*) desired_timeout=3600 ;;
	esac
	[ "$desired_timeout" -ge 1800 ] 2>/dev/null || desired_timeout=1800
	[ -r "$timeout_path" ] && [ -w "$timeout_path" ] || return 0
	current_timeout="$(cat "$timeout_path" 2>/dev/null || echo 0)"
	case "$current_timeout" in
		''|*[!0-9]*) current_timeout=0 ;;
	esac
	[ "$current_timeout" -ge "$desired_timeout" ] 2>/dev/null \
		|| printf '%s\n' "$desired_timeout" > "$timeout_path" 2>/dev/null \
		|| true
}

telegram_call_client_udp_ports() {
	# Client-wide UDP routing is intentionally disabled: learned clients are too broad
	# and can hijack unrelated Vless traffic for the whole timeout window.
	return 0
}

telegram_call_client_udp_cleanup_ports() {
	printf '%s\n' 443 1024:65535
}

telegram_call_known_route_sets() {
	cat <<'EOF'
unblocksh
unblockvmess
unblockvless
unblockvless2
unblocktroj
unblockhy2
unblockshudp
unblockvmessudp
unblockvlessudp
unblockvless2udp
unblocktrojudp
unblockhy2udp
EOF
}

telegram_call_ipset_has_entries() {
	set_name="$1"
	ipset list "$set_name" 2>/dev/null | awk -F': ' '
		/^Number of entries:/ {
			if (($2 + 0) > 0) found = 1
		}
		/^Members:/ {
			members = 1
			next
		}
		members && NF {
			found = 1
		}
		END { exit(found ? 0 : 1) }
	'
}

telegram_call_chains_installed() {
	iptables -t mangle -L "$TELEGRAM_CALL_LEARN_CHAIN" >/dev/null 2>&1 || return 1
	iptables -t mangle -L "$TELEGRAM_CALL_TPROXY_CHAIN" >/dev/null 2>&1 || return 1
	iptables -t nat -L "$TELEGRAM_CALL_ROUTE_CHAIN" >/dev/null 2>&1 || return 1
}

load_tproxy_module() {
	module_name="$1"
	module_path="/lib/modules/$(uname -r)/${module_name}.ko"
	[ -f "$module_path" ] || return 1
	for insmod_bin in /sbin/insmod /opt/sbin/insmod insmod; do
		command -v "$insmod_bin" >/dev/null 2>&1 || continue
		"$insmod_bin" "$module_path" >/dev/null 2>&1 || true
		return 0
	done
	return 1
}

ensure_udp_tproxy_support() {
	grep -qx socket /proc/net/ip_tables_matches 2>/dev/null || load_tproxy_module xt_socket || return 1
	grep -qx TPROXY /proc/net/ip_tables_targets 2>/dev/null || load_tproxy_module xt_TPROXY || return 1
	grep -qx socket /proc/net/ip_tables_matches 2>/dev/null || return 1
	grep -qx TPROXY /proc/net/ip_tables_targets 2>/dev/null || return 1
	command -v ip >/dev/null 2>&1 || return 1
	ip rule show 2>/dev/null | grep -q "fwmark $BYPASS_TELEGRAM_CALL_TPROXY_MARK .*lookup $BYPASS_TELEGRAM_CALL_TPROXY_TABLE" \
		|| ip rule add fwmark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK" lookup "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" priority "$BYPASS_TELEGRAM_CALL_TPROXY_PRIORITY" >/dev/null 2>&1 \
		|| true
	ip route show table "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" 2>/dev/null | grep -q '^local default dev lo' \
		|| ip route add local 0.0.0.0/0 dev lo table "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" >/dev/null 2>&1 \
		|| true
	ip rule show 2>/dev/null | grep -q "fwmark $BYPASS_TELEGRAM_CALL_TPROXY_MARK .*lookup $BYPASS_TELEGRAM_CALL_TPROXY_TABLE" || return 1
	ip route show table "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" 2>/dev/null | grep -q '^local default dev lo' || return 1
	return 0
}

ensure_telegram_call_tproxy_support() {
	[ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" != "0" ] || return 1
	ensure_udp_tproxy_support
}

ensure_timeout_ipset() {
	set_name="$1"
	timeout_value="$2"
	maxelem="${3:-256}"
	current_timeout="$(
		ipset list "$set_name" 2>/dev/null \
			| awk '/^Header:/ { for (i = 1; i <= NF; i++) if ($i == "timeout") { print $(i + 1); exit } }'
	)"
	if [ -n "$current_timeout" ] && [ "$current_timeout" != "$timeout_value" ]; then
		# Only a configured timeout change permits replacing a client set.
		ipset destroy "$set_name" >/dev/null 2>&1 || return 1
	fi
	ipset create "$set_name" hash:ip timeout "$timeout_value" maxelem "$maxelem" -exist >/dev/null 2>&1
}

refresh_telegram_call_signal_set() {
	# The six per-protocol sets also receive dnsmasq answers. Only these
	# three exact prefixes belong to the rule installer. Never flush a
	# mixed set, even on the slow path or while disabling learning.
	local fixed names enabled proto signal_set current changes op network timed
	fixed="91.108.0.0/16 149.154.160.0/20 95.161.64.0/20"
	case "$TELEGRAM_CALL_SIGNAL_SET" in ""|*[!A-Za-z0-9_.-]*|unblock*|bypass_call_clients_*) return 1 ;; esac
	names="$TELEGRAM_CALL_SIGNAL_SET"
	enabled=""
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		signal_set="$(telegram_call_signal_set "$proto")" || return 1
		case "$signal_set" in ""|*[!A-Za-z0-9_.-]*|unblock*|bypass_call_clients_*|bypass_tg_call_*) return 1 ;; esac
		case " $names " in *" $signal_set "*) return 1 ;; esac
		names="$names $signal_set"
		if telegram_call_telegram_route_enabled "$proto"; then
			enabled="$enabled $signal_set"
		fi
	done
	[ -z "$enabled" ] || enabled="$TELEGRAM_CALL_SIGNAL_SET$enabled"
	signal_delta() (
		set -o pipefail 2>/dev/null || exit 1
		ipset save 2>/dev/null | awk -v names="$names" -v enabled="$enabled" -v fixed="$fixed" '
			BEGIN {
				n=split(names,list," "); for(i=1;i<=n;i++) wanted[list[i]]=1
				n=split(enabled,list," "); for(i=1;i<=n;i++) active[list[i]]=1
				n=split(fixed,list," "); for(i=1;i<=n;i++) prefix[list[i]]=1
			}
			!($2 in wanted) {next}
			$1=="create" && $3=="hash:net" && !/family inet6/ && !seen[$2]++ {
				if (/ timeout [0-9]+/) timed[$2]=1
				next
			}
			$1=="add" && seen[$2] && NF>=3 {
				if ($3 in prefix) {
					if (/ nomatch/) bad=1
					if ($0 !~ / timeout [1-9]/) present[$2 SUBSEP $3]=1
					else expiring[$2 SUBSEP $3]=1
				}
				next
			}
			{bad=1}
			END {
				if (bad || !NR) exit 1
				for (name in wanted) {
					if (!seen[name]) print "create",name,"-",0
					for (net in prefix) {
						have=((name SUBSEP net) in present || (!(name in active) && (name SUBSEP net) in expiring))
						if (have!=(name in active)) print (have?"del":"add"),name,net,(timed[name] || !seen[name])
					}
				}
			}'
	)
	changes=$(signal_delta) || return 1
	[ -n "$changes" ] || return 0
	while read -r op signal_set network timed; do
		case "$op" in
			create)
				if [ "$signal_set" = "$TELEGRAM_CALL_SIGNAL_SET" ]; then
					ipset create "$TELEGRAM_CALL_SIGNAL_SET" hash:net -exist || return 1
				else
					ipset create "$signal_set" hash:net timeout 14400 -exist || return 1
				fi ;;
			add|del)
				set -- "$op" "$signal_set" "$network"
				if [ "$op" = add ] && [ "$timed" = 1 ] && [ "$signal_set" != "$TELEGRAM_CALL_SIGNAL_SET" ]; then
					set -- "$@" timeout 0
				fi
				ipset "$@" -exist >/dev/null 2>&1 || return 1 ;;
			*) return 1 ;;
		esac
	done <<EOF
$changes
EOF
	current=$(signal_delta) && [ -z "$current" ]
}


reset_iptables_chain() {
	table_name="$1"
	chain_name="$2"
	# A newly created chain is already empty.
	iptables -t "$table_name" -N "$chain_name" 2>/dev/null ||
		iptables -t "$table_name" -F "$chain_name" 2>/dev/null || redirect_failed=1
}

# On a detached mangle repair or a verified NAT-only repair, reuse names.
# Cache only positive names for this pass. Older ipset versions, absent
# names and failed reads fall back to a live lookup. Verify the final graph.
call_set_exists() {
    if [ "$mangle_only" = 1 ] || [ "${keep_mangle:-0}" = 1 ]; then
        case "$repair_sets" in
            *"
$1
"*) return 0 ;;
        esac
    fi
    ipset list "$1" >/dev/null 2>&1
}

# Index possible set references only. Never use kernel text as command
# arguments, or as proof that a jump exists. Every deletion is checked live.
call_jump_candidates() (
    set -o pipefail 2>/dev/null || exit 1
    iptables-save -t "$1" 2>/dev/null | awk -v table="$1" -v target="$2" '
        /^#/ || !NF { next }
        $0=="*" table { if (opened || done) exit 1; opened=1; next }
        !opened { exit 1 }
        /^COMMIT$/ { done=1; opened=0; next }
        /^:PREROUTING / { if (pre++) exit 1; next }
        /^:/ { next }
        $1!="-A" || NF<3 { exit 1 }
        $2!="PREROUTING" { next }
        / --jump | --set | -g | --goto / { exit 1 }
        {
            dst=name=""
            for (i=3;i<=NF;i++) {
                if ($i=="-j") {
                    if (dst!="" || ++i>NF) exit 1
                    dst=$i
                } else if ($i=="--match-set") {
                    if (name!="" || ++i>NF || $i!~/^[A-Za-z0-9_.-]+$/) exit 1
                    name=$i
                }
            }
            if (name!="" && (dst==target || (table=="nat" && dst=="RETURN"))) {
                if (++count>256) exit 1
                printf "%s ",name
            }
        }
        END { if (!pre || !done || opened) exit 1 }
    '
)

call_jump_possible() {
    case " $jump_names " in
        *" $1 "*) return 0 ;;
        *) [ "$jump_read" != 1 ] ;;
    esac
}

remove_telegram_call_prerouting_jumps() {
    local jump_names jump_read=0
    if jump_names=$(call_jump_candidates "$table_name" "$chain_name"); then jump_read=1; fi
	while iptables -t "$table_name" -C PREROUTING -j "$chain_name" 2>/dev/null; do
		delete_redirect_rule -t "$table_name" -D PREROUTING -j "$chain_name" || break
	done
	if [ "$table_name" = "mangle" ] && [ "$chain_name" = "$TELEGRAM_CALL_LEARN_CHAIN" ]; then
		for signal_set in $(telegram_call_all_signal_sets); do
			call_jump_possible "$signal_set" && call_set_exists "$signal_set" || continue
			for signal_port in $(telegram_call_signal_tcp_ports); do
				while iptables -t mangle -C PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" 2>/dev/null; do
					delete_redirect_rule -t mangle -D PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" || break
				done
			done
			while iptables -t mangle -C PREROUTING -p udp -m udp --dport 3478:3497 -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t mangle -D PREROUTING -p udp -m udp --dport 3478:3497 -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" || break
			done
			while iptables -t mangle -C PREROUTING -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t mangle -D PREROUTING -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" || break
			done
		done
		for client_set in $(telegram_call_all_client_sets); do
			call_jump_possible "$client_set" && call_set_exists "$client_set" || continue
			for client_udp_port in $(telegram_call_client_udp_cleanup_ports); do
				while iptables -t mangle -C PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_LEARN_CHAIN" 2>/dev/null; do
					delete_redirect_rule -t mangle -D PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_LEARN_CHAIN" || break
				done
			done
		done
		for learned_set in bypass_tg_call_sh bypass_tg_call_vmess bypass_tg_call_vless bypass_tg_call_vless2 bypass_tg_call_troj bypass_tg_call_hy2; do
			call_jump_possible "$learned_set" || continue
			while iptables -t mangle -C PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t mangle -D PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN" || break
			done
		done
	fi
	if [ "$table_name" = "mangle" ] && [ "$chain_name" = "$TELEGRAM_CALL_TPROXY_CHAIN" ]; then
		for client_set in $(telegram_call_all_client_sets); do
			call_jump_possible "$client_set" && call_set_exists "$client_set" || continue
			for client_udp_port in $(telegram_call_client_udp_cleanup_ports); do
				while iptables -t mangle -C PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_TPROXY_CHAIN" 2>/dev/null; do
					delete_redirect_rule -t mangle -D PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_TPROXY_CHAIN" || break
				done
			done
		done
		for signal_set in $(telegram_call_all_signal_sets); do
			call_jump_possible "$signal_set" && call_set_exists "$signal_set" || continue
			while iptables -t mangle -C PREROUTING -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t mangle -D PREROUTING -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN" || break
			done
		done
		for learned_set in bypass_tg_call_sh bypass_tg_call_vmess bypass_tg_call_vless bypass_tg_call_vless2 bypass_tg_call_troj bypass_tg_call_hy2; do
			call_jump_possible "$learned_set" || continue
			while iptables -t mangle -C PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t mangle -D PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN" || break
			done
		done
	fi
	if [ "$table_name" = "nat" ] && [ "$chain_name" = "$TELEGRAM_CALL_ROUTE_CHAIN" ]; then
		while iptables -t nat -C PREROUTING -p udp -j "$TELEGRAM_CALL_ROUTE_CHAIN" 2>/dev/null; do
			delete_redirect_rule -t nat -D PREROUTING -p udp -j "$TELEGRAM_CALL_ROUTE_CHAIN" || break
		done
		for client_set in $(telegram_call_all_client_sets); do
			call_jump_possible "$client_set" && call_set_exists "$client_set" || continue
			for client_udp_port in $(telegram_call_client_udp_cleanup_ports); do
				while iptables -t nat -C PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_ROUTE_CHAIN" 2>/dev/null; do
					delete_redirect_rule -t nat -D PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j "$TELEGRAM_CALL_ROUTE_CHAIN" || break
				done
				while iptables -t nat -C PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j RETURN 2>/dev/null; do
					delete_redirect_rule -t nat -D PREROUTING -p udp -m udp --dport "$client_udp_port" -m set --match-set "$client_set" src -j RETURN || break
				done
			done
		done
		for signal_set in $(telegram_call_all_signal_sets); do
			call_jump_possible "$signal_set" && call_set_exists "$signal_set" || continue
			for signal_port in $(telegram_call_signal_tcp_ports); do
				while iptables -t nat -C PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" 2>/dev/null; do
					delete_redirect_rule -t nat -D PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" || break
				done
			done
			while iptables -t nat -C PREROUTING -p udp -m udp --dport 1024:65535 -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t nat -D PREROUTING -p udp -m udp --dport 1024:65535 -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" || break
			done
			while iptables -t nat -C PREROUTING -p udp -m set --match-set "$signal_set" dst -j RETURN 2>/dev/null; do
				delete_redirect_rule -t nat -D PREROUTING -p udp -m set --match-set "$signal_set" dst -j RETURN || break
			done
		done
		for learned_set in bypass_tg_call_sh bypass_tg_call_vmess bypass_tg_call_vless bypass_tg_call_vless2 bypass_tg_call_troj bypass_tg_call_hy2; do
			call_jump_possible "$learned_set" || continue
			while iptables -t nat -C PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" 2>/dev/null; do
				delete_redirect_rule -t nat -D PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN" || break
			done
			while iptables -t nat -C PREROUTING -p udp -m set --match-set "$learned_set" dst -j RETURN 2>/dev/null; do
				delete_redirect_rule -t nat -D PREROUTING -p udp -m set --match-set "$learned_set" dst -j RETURN || break
			done
		done
	fi
}

remove_iptables_chain() {
	table_name="$1"
	chain_name="$2"
	remove_telegram_call_prerouting_jumps
	iptables -t "$table_name" -F "$chain_name" 2>/dev/null || true
	iptables -t "$table_name" -X "$chain_name" 2>/dev/null || true
}

install_telegram_call_prerouting_jumps() {
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		telegram_call_route_enabled "$proto" || continue
		signal_set="$(telegram_call_signal_set "$proto")"
		[ -n "$signal_set" ] || continue
		call_set_exists "$signal_set" || continue
		for signal_port in $(telegram_call_signal_tcp_ports); do
			mangle_write -I PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN"
		done
		mangle_write -I PREROUTING -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN"
	done
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		telegram_call_route_enabled "$proto" || continue
		learned_set="$(telegram_call_learned_set "$proto")"
		[ -n "$learned_set" ] || continue
		call_set_exists "$learned_set" || continue
		mangle_write -I PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_LEARN_CHAIN"
	done
	[ "$mangle_only" = 1 ] && return 0
	if [ "$BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED" != "0" ]; then
		for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
			telegram_call_route_enabled "$proto" || continue
			learned_set="$(telegram_call_learned_set "$proto")"
			[ -n "$learned_set" ] || continue
			call_set_exists "$learned_set" || continue
			iptables -t nat -I PREROUTING -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN"
		done
	else
		for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
			telegram_call_route_enabled "$proto" || continue
			learned_set="$(telegram_call_learned_set "$proto")"
			[ -n "$learned_set" ] || continue
			call_set_exists "$learned_set" || continue
			iptables -t nat -I PREROUTING -p udp -m set --match-set "$learned_set" dst -j RETURN
		done
		for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
			telegram_call_route_enabled "$proto" || continue
			signal_set="$(telegram_call_signal_set "$proto")"
			[ -n "$signal_set" ] && call_set_exists "$signal_set" \
				&& iptables -t nat -I PREROUTING -p udp -m set --match-set "$signal_set" dst -j RETURN
		done
	fi
	if [ "$BYPASS_TELEGRAM_CALL_SIGNAL_ROUTE_ENABLED" != "0" ]; then
		for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
			telegram_call_route_enabled "$proto" || continue
			signal_set="$(telegram_call_signal_set "$proto")"
			[ -n "$signal_set" ] || continue
			call_set_exists "$signal_set" || continue
			for signal_port in $(telegram_call_signal_tcp_ports); do
				iptables -t nat -I PREROUTING -p tcp -m tcp --dport "$signal_port" -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN"
			done
			if [ "$BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED" != "0" ]; then
				iptables -t nat -I PREROUTING -p udp -m udp --dport 1024:65535 -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_ROUTE_CHAIN"
			fi
		done
	fi
}

telegram_call_mangle_tproxy_insert_index() {
	learn_jump_count="$(
		iptables-save -t mangle 2>/dev/null \
			| grep -c -- "^-A PREROUTING .* -j $TELEGRAM_CALL_LEARN_CHAIN"
	)"
	printf '%s\n' "$((learn_jump_count + 1))"
}

install_telegram_call_tproxy_prerouting_rule() {
	# All TPROXY jumps follow the same, now fixed, block of learning jumps.
	[ -n "$insert_index" ] || insert_index="$(telegram_call_mangle_tproxy_insert_index)"
	mangle_write -I PREROUTING "$insert_index" "$@"
}

install_telegram_call_tproxy_prerouting_jumps() {
	[ "$telegram_call_tproxy_ready" = "1" ] || return 0
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		telegram_call_route_enabled "$proto" || continue
		signal_set="$(telegram_call_signal_set "$proto")"
		[ -n "$signal_set" ] && call_set_exists "$signal_set" \
			&& install_telegram_call_tproxy_prerouting_rule -p udp -m set --match-set "$signal_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN"
	done
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		telegram_call_route_enabled "$proto" || continue
		learned_set="$(telegram_call_learned_set "$proto")"
		[ -n "$learned_set" ] || continue
		call_set_exists "$learned_set" || continue
		install_telegram_call_tproxy_prerouting_rule -p udp -m set --match-set "$learned_set" dst -j "$TELEGRAM_CALL_TPROXY_CHAIN"
	done
}

refresh_telegram_call_prerouting_jumps() {
	if [ "$mangle_only" != 1 ]; then
		if [ "${keep_mangle:-0}" != 1 ]; then
			table_name=mangle chain_name="$TELEGRAM_CALL_LEARN_CHAIN" remove_telegram_call_prerouting_jumps
			table_name=mangle chain_name="$TELEGRAM_CALL_TPROXY_CHAIN" remove_telegram_call_prerouting_jumps
		fi
		table_name=nat chain_name="$TELEGRAM_CALL_ROUTE_CHAIN" remove_telegram_call_prerouting_jumps
	fi
	install_telegram_call_prerouting_jumps
	insert_index=""
	[ "${keep_mangle:-0}" = 1 ] || install_telegram_call_tproxy_prerouting_jumps
}

cleanup_telegram_call_learning_rules() {
	remove_iptables_chain mangle "$TELEGRAM_CALL_LEARN_CHAIN"
	remove_iptables_chain mangle "$TELEGRAM_CALL_TPROXY_CHAIN"
	remove_iptables_chain nat "$TELEGRAM_CALL_ROUTE_CHAIN"
	for learned_set in bypass_tg_call_sh bypass_tg_call_vmess bypass_tg_call_vless bypass_tg_call_vless2 bypass_tg_call_troj bypass_tg_call_hy2; do
		ipset destroy "$learned_set" >/dev/null 2>&1 || true
	done
	for client_set in $(telegram_call_all_client_sets); do
		ipset destroy "$client_set" >/dev/null 2>&1 || true
	done
	# Per-protocol signal sets are still referenced by dnsmasq.
	ipset destroy "$TELEGRAM_CALL_SIGNAL_SET" >/dev/null 2>&1 || true
	ipset destroy "$TELEGRAM_CALL_CLIENT_SET" >/dev/null 2>&1 || true
}

telegram_call_active_protocols() {
	for proto in shadowsocks vmess vless vless2 trojan hysteria2; do
		telegram_call_route_enabled "$proto" && printf '%s\n' "$proto"
	done
}

refresh_telegram_call_learning_rules() {
	if [ "$mangle_only" = 1 ]; then
		[ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = 1 ] && [ -n "$(telegram_call_active_protocols)" ] || return 1
	fi
	if [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = "0" ]; then
		cleanup_telegram_call_learning_rules
		return
	fi

	active_protocols="$(telegram_call_active_protocols)"
	if [ -z "$active_protocols" ]; then
		cleanup_telegram_call_learning_rules
		return
	fi

	if [ "$mangle_only" != 1 ] && ! refresh_telegram_call_signal_set; then
		redirect_failed=1
		return 1
	fi
	if [ "${keep_mangle:-0}" != 1 ]; then
		reset_iptables_chain mangle "$TELEGRAM_CALL_LEARN_CHAIN"
		reset_iptables_chain mangle "$TELEGRAM_CALL_TPROXY_CHAIN"
	fi
	if [ "$mangle_only" != 1 ]; then
		reset_iptables_chain nat "$TELEGRAM_CALL_ROUTE_CHAIN"
		ensure_timeout_ipset "$TELEGRAM_CALL_CLIENT_SET" "$BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT" 64 || { redirect_failed=1; return 1; }
		for proto in $active_protocols; do
			client_set="$(telegram_call_client_set "$proto")"
			[ -n "$client_set" ] || continue
			ensure_timeout_ipset "$client_set" "$BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT" 64 || { redirect_failed=1; return 1; }
		done
	fi
	batch_rules="" nat_rules="" batch_appends=1
	telegram_call_tproxy_ready=0
	if [ "${keep_mangle:-0}" = 1 ] || ensure_telegram_call_tproxy_support; then
		telegram_call_tproxy_ready=1
	fi

	for excluded_destination in $(telegram_call_excluded_destinations); do
		mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -d "$excluded_destination" -j RETURN
		mangle_write -A "$TELEGRAM_CALL_TPROXY_CHAIN" -d "$excluded_destination" -j RETURN
		call_route_append -d "$excluded_destination" -j RETURN
	done

	for proto in $active_protocols; do
		client_set="$(telegram_call_client_set "$proto")"
		signal_set="$(telegram_call_signal_set "$proto")"
		[ -n "$client_set" ] && [ -n "$signal_set" ] || continue
		call_set_exists "$client_set" || continue
		call_set_exists "$signal_set" || continue
		for signal_port in $(telegram_call_signal_tcp_ports); do
			mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -p tcp -m tcp -m set --match-set "$signal_set" dst --dport "$signal_port" \
				-j SET --add-set "$client_set" src --exist --timeout "$BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT"
		done
		mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -p udp -m set --match-set "$signal_set" dst \
			-j SET --add-set "$client_set" src --exist --timeout "$BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT"
	done
	for known_set in $(telegram_call_known_route_sets); do
		call_set_exists "$known_set" || continue
		mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -p udp -m set --match-set "$known_set" dst -j RETURN
	done

	for proto in $active_protocols; do
		[ -n "$proto" ] || continue
		base_set="$(telegram_call_base_set "$proto")"
		client_set="$(telegram_call_client_set "$proto")"
		signal_set="$(telegram_call_signal_set "$proto")"
		learned_set="$(telegram_call_learned_set "$proto")"
		target_port="$(telegram_call_target_port "$proto")"
		tproxy_port="$(telegram_call_tproxy_port "$proto")"
		[ -n "$base_set" ] && [ -n "$client_set" ] && [ -n "$signal_set" ] && [ -n "$learned_set" ] && [ -n "$target_port" ] || continue
		call_set_exists "$base_set" || continue
		call_set_exists "$client_set" || continue
		call_set_exists "$signal_set" || continue
		[ "$mangle_only" = 1 ] || ensure_timeout_ipset "$learned_set" "$BYPASS_TELEGRAM_CALL_ADDRESS_TIMEOUT" 256 || continue
		mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -p udp -m set --match-set "$learned_set" dst \
			-j SET --add-set "$client_set" src --exist --timeout "$BYPASS_TELEGRAM_CALL_CLIENT_TIMEOUT"
		mangle_write -A "$TELEGRAM_CALL_LEARN_CHAIN" -p udp -m set --match-set "$learned_set" dst \
			-j SET --add-set "$learned_set" dst --exist --timeout "$BYPASS_TELEGRAM_CALL_ADDRESS_TIMEOUT"
		if [ "$telegram_call_tproxy_ready" = "1" ] && [ -n "$tproxy_port" ]; then
			mangle_write -A "$TELEGRAM_CALL_TPROXY_CHAIN" -p udp -m set --match-set "$signal_set" dst \
				-j TPROXY --on-port "$tproxy_port" --tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK"
		fi
		if [ "$BYPASS_TELEGRAM_CALL_SIGNAL_ROUTE_ENABLED" != "0" ]; then
			for signal_port in $(telegram_call_signal_tcp_ports); do
				if mobile_push_port_is_direct "$signal_port"; then
					call_route_append -p tcp -m tcp -m set --match-set "$signal_set" dst --dport "$signal_port" -j RETURN
				else
					call_route_append -p tcp -m tcp -m set --match-set "$signal_set" dst --dport "$signal_port" \
						-j REDIRECT --to-ports "$target_port"
				fi
			done
			if [ "$BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED" != "0" ]; then
				call_route_append -p udp -m udp -m set --match-set "$signal_set" dst --dport 1024:65535 \
					-j REDIRECT --to-ports "$target_port"
			fi
		fi
	done
	for known_set in $(telegram_call_known_route_sets); do
		call_set_exists "$known_set" || continue
		mangle_write -A "$TELEGRAM_CALL_TPROXY_CHAIN" -p udp -m set --match-set "$known_set" dst -j RETURN
		call_route_append -p udp -m set --match-set "$known_set" dst -j RETURN
	done
	for proto in $active_protocols; do
		learned_set="$(telegram_call_learned_set "$proto")"
		target_port="$(telegram_call_target_port "$proto")"
		tproxy_port="$(telegram_call_tproxy_port "$proto")"
		[ -n "$learned_set" ] || continue
		call_set_exists "$learned_set" || continue
		if [ "$telegram_call_tproxy_ready" = "1" ] && [ -n "$tproxy_port" ]; then
			mangle_write -A "$TELEGRAM_CALL_TPROXY_CHAIN" -p udp -m set --match-set "$learned_set" dst \
				-j TPROXY --on-port "$tproxy_port" --tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK"
		fi
		if [ "$BYPASS_TELEGRAM_CALL_UDP_REDIRECT_ENABLED" != "0" ] && [ -n "$target_port" ]; then
			call_route_append -p udp -m set --match-set "$learned_set" dst -j REDIRECT --to-ports "$target_port"
		fi
	done
	batch_appends=0
	flush_call_batch mangle "$batch_rules" "$TELEGRAM_CALL_LEARN_CHAIN" "$TELEGRAM_CALL_TPROXY_CHAIN" &&
		flush_call_batch nat "$nat_rules" "$TELEGRAM_CALL_ROUTE_CHAIN" || { redirect_failed=1; return 1; }
	batch_rules="" nat_rules=""
	refresh_telegram_call_prerouting_jumps
}


# Only own the exact, unrestricted redirects on our sets. A rule with an
# interface, source, destination port (including push) or extra match is
# someone else's rule. Never execute text from a kernel dump.
protocol_redirect_plan() (
    # Make even a late read failure invalidate the plan on ash without pipefail.
    { iptables-save -t nat 2>/dev/null || printf '\n!failed\n'; } |
    awk -v youtube="$1" -v partial="$2" \
        -v second="$vless2_key_path" -v hy="$hysteria2_key_path" '
        function rule(proto,name,port,enabled, key) {
            managed[name]=1
            if (!enabled || partial=="pause") return
            key=proto " " name " " port
            wanted[++n]=key
            rank[key]=n
        }
        function pair(name,port,enabled) {
            rule("udp",name,port,enabled)
            rule("tcp",name,port,enabled)
        }
        BEGIN {
            pair("unblockvlesspriority",10812,1)
            pair("unblockvless2priority",10814,second!="")
            # Shared Google IPs must follow the YouTube route for video streams.
            if (youtube=="vless2") rule("tcp","unblockvless2",10814,second!="")
            rule("tcp","unblockvless",10812,1)
            if (youtube!="vless2") rule("tcp","unblockvless2",10814,second!="")
            pair("unblockhy2",10841,hy!="")
            rule("udp","unblockvless2",10814,second!="")
            rule("udp","unblockvless",10812,1)
            pair("unblocktroj",10829,1)
            pair("unblockvmess",10815,1)
            pair("unblocksh",1082,1)
        }
        !NF || /^#/ { next }
        /^\*nat$/ { if (opened || done) exit 1; opened=1; next }
        !opened { exit 1 }
        /^COMMIT$/ { done=1; opened=0; next }
        /^:PREROUTING / { if (pre++) exit 1; next }
        /^:/ { next }
        $1!="-A" || NF<3 { exit 1 }
        $2!="PREROUTING" { next }
        {
            pos++
            if ($3!="-p" || $4!~/^(tcp|udp)$/ || $5!="-m" || $6!="set" ||
                $7!="--match-set" || !($8 in managed) || $9!="dst" ||
                $10!="-j" || $11!="REDIRECT") next
            if (NF!=13 || $12!="--to-ports" || $13!~/^[1-9][0-9]*$/ ||
                $13>65535 || ++m>256) exit 1
            have[m]=$4 " " $8 " " $13
            last[have[m]]=m
            at[m]=pos
        }
        END {
            # After complete loss DNS rules must be installed first, so
            # that they keep the same relative order as at cold start.
            if (!done || opened || !pre || (!m && partial=="partial")) exit 1
            # Keep the longest correctly ordered subsequence. -D by value
            # deletes the first copy, so only the last duplicate can stay.
            for (i=1;i<=m;i++) {
                k=have[i]
                if (!(k in rank) || last[k]!=i) continue
                len[i]=1
                for (j=1;j<i;j++)
                    if (len[j] && rank[have[j]]<rank[k] && len[j]>=len[i]) {
                        prev[i]=j
                        len[i]=len[j]+1
                    }
                if (len[i]>len[best]) best=i
            }
            for (i=best;i;i=prev[i]) keep[i]=1
            for (i=1;i<=m;i++) {
                if (keep[i]) anchor[have[i]]=at[i]-removed
                else { print "D",0,have[i]; removed++ }
            }
            # Anchor insertions to surviving rules, accounting for unrelated
            # PREROUTING entries. Never delete a rule by position.
            pos=0
            for (i=n;i>=1;i--) {
                if (wanted[i] in anchor) pos=anchor[wanted[i]]
                before[i]=pos
            }
            for (i=1;i<=n;i++) {
                if (wanted[i] in anchor) pos=anchor[wanted[i]]+added
                else {
                    if (before[i]) pos=before[i]+added
                    else pos++
                    print "I",pos,wanted[i]
                    added++
                }
            }
        }
    '
)

reconcile_protocol_redirects() {
    route_owner=$1
    plan=$(protocol_redirect_plan "$route_owner" "$2") || return 1
    [ -n "$plan" ] || return 0
    # A fresh NAT reset has no surviving redirects. Apply just our
    # generated inserts in one transaction. Replan even on restore errors
    # to handle a missing tool, a partial write or a concurrent change.
    if [ "${keep_mangle:-0}" = 1 ]; then
        local additions=""
        while read -r action pos proto name port; do
            [ "$action" = I ] || { additions=""; break; }
            case "$pos$port" in *[!0-9]*|"") return 1 ;; esac
            case "$proto" in tcp|udp) ;; *) return 1 ;; esac
            case "$name" in *[!a-zA-Z0-9_]*|"") return 1 ;; esac
            additions="$additions-I PREROUTING $pos -p $proto -m set --match-set $name dst -j REDIRECT --to-ports $port
"
        done <<EOF
$plan
EOF
        if [ -n "$additions" ]; then
            restore_additions nat "$additions" || :
            plan=$(protocol_redirect_plan "$route_owner" "$2") || return 1
            [ -n "$plan" ] || return 0
        fi
    fi
    while read -r action pos proto name port; do
        set -- -w -p "$proto" -m set --match-set "$name" dst -j REDIRECT --to-ports "$port"
        case "$action" in
            D) iptables -t nat -C PREROUTING "$@" 2>/dev/null &&
               delete_redirect_rule -t nat -D PREROUTING "$@" || return 1 ;;
            I) iptables -t nat -I PREROUTING "$pos" "$@" || return 1 ;;
            *) return 1 ;;
        esac
    done <<EOF
$plan
EOF
    remaining=$(protocol_redirect_plan "$route_owner" "$proxy_action") && [ -z "$remaining" ]
}

refresh_protocol_redirects() {
    local sets="unblocksh unblockvmess unblockvless unblockvlessudp unblockvless2 unblockvless2udp unblockhy2 unblockhy2udp unblocktroj unblockvlesspriority unblockvless2priority"
    if [ "${keep_mangle:-0}" != 1 ] ||
       ! printf 'create %s hash:net -exist\n' $sets | ipset restore 2>/dev/null; then
        for name in $sets; do
            ipset create "$name" hash:net -exist 2>/dev/null || return 1
        done
    fi
    reconcile_protocol_redirects "$youtube_route" || return 1
    for slot in unblockvless unblockvless2; do
        port=10812
        [ "$slot" != unblockvless2 ] || port=10814
        while iptables -t nat -C PREROUTING -w -p udp -m set --match-set "$slot"udp dst --dport 443 -j REDIRECT --to-ports "$port" 2>/dev/null; do
            delete_redirect_rule -t nat -D PREROUTING -w -p udp -m set --match-set "$slot"udp dst --dport 443 -j REDIRECT --to-ports "$port" || return 1
        done
        for name in "$slot" "$slot"udp; do
            while iptables -C FORWARD -w -p udp -m set --match-set "$name" dst --dport 443 -j REJECT --reject-with icmp-port-unreachable 2>/dev/null; do
                delete_redirect_rule -D FORWARD -w -p udp -m set --match-set "$name" dst --dport 443 -j REJECT --reject-with icmp-port-unreachable || return 1
            done
        done
    done
    # refresh_udp_quic_reject_port removes stale INPUT rejects for both
    # VLESS ports. Do not insert them just to delete them a moment later.
    if [ -n "$hysteria2_key_path" ]; then
        refresh_transparent_udp_quic_reject 10841 "$BYPASS_UDP_QUIC_BLOCK_HYSTERIA2"
    fi
    return 0
}

route_file_marker_count() {
	route_file="$1"
	shift
	[ -s "$route_file" ] || {
		printf '%s\n' 0
		return
	}
	awk '
		BEGIN {
			file_arg = ARGC - 1
			for (idx = 1; idx < file_arg; idx++) {
				markers[ARGV[idx]] = 1
				ARGV[idx] = ""
			}
		}
		{
			value = $0
			sub(/#.*/, "", value)
			gsub(/\r/, "", value)
			gsub(/^[ \t]+|[ \t]+$/, "", value)
			if (value == "") next
			sub(/^full:/, "", value)
			sub(/^domain:/, "", value)
			sub(/^\+\./, "", value)
			sub(/^\*\./, "", value)
			sub(/^\./, "", value)
			for (marker in markers) {
				suffix = "." marker
				if (value == marker || (length(value) > length(suffix) && substr(value, length(value) - length(suffix) + 1) == suffix)) {
					count++
					break
				}
			}
		}
		END { print count + 0 }
	' "$@" "$route_file"
}

telegram_route_protocol() {
	# Use Telegram-only markers here: mtalk/APNs belong to the mobile OS push
	# transport and must not change which configured proxy owns Telegram.
	telegram_markers="telegram.org api.telegram.org 91.108.0.0/16 149.154.160.0/20"
	best_protocol=""
	best_count=0
	for route_spec in \
		"shadowsocks:$UNBLOCK_DIR/shadowsocks.txt" \
		"vmess:$UNBLOCK_DIR/vmess.txt" \
		"vless:$UNBLOCK_DIR/vless.txt" \
		"vless2:$UNBLOCK_DIR/vless-2.txt" \
		"trojan:$UNBLOCK_DIR/trojan.txt" \
		"hysteria2:$UNBLOCK_DIR/hysteria2.txt"; do
		protocol="${route_spec%%:*}"
		route_file="${route_spec#*:}"
		count="$(route_file_marker_count "$route_file" $telegram_markers)"
		case "$count" in ''|*[!0-9]*) count=0 ;; esac
		if [ "$count" -gt "$best_count" ] 2>/dev/null; then
			best_count="$count"
			best_protocol="$protocol"
		fi
	done
	printf '%s\n' "${best_protocol:-vless}"
}

youtube_route_protocol() {
	youtube_markers="youtube.com www.youtube.com googlevideo.com ytimg.com youtubei.googleapis.com yt3.ggpht.com"
	best_protocol=""
	best_count=0
	for route_spec in \
		"shadowsocks:$UNBLOCK_DIR/shadowsocks.txt" \
		"vmess:$UNBLOCK_DIR/vmess.txt" \
		"vless:$UNBLOCK_DIR/vless.txt" \
		"vless2:$UNBLOCK_DIR/vless-2.txt" \
		"trojan:$UNBLOCK_DIR/trojan.txt" \
		"hysteria2:$UNBLOCK_DIR/hysteria2.txt"; do
		protocol="${route_spec%%:*}"
		route_file="${route_spec#*:}"
		count="$(route_file_marker_count "$route_file" $youtube_markers)"
		case "$count" in ''|*[!0-9]*) count=0 ;; esac
		if [ "$count" -gt "$best_count" ] 2>/dev/null; then
			best_count="$count"
			best_protocol="$protocol"
		fi
	done
	printf '%s\n' "${best_protocol:-vless}"
}

chrome_remote_desktop_route_protocol() {
	chrome_remote_desktop_markers="remotedesktop.google.com remotedesktop-pa.googleapis.com instantmessaging-pa.googleapis.com $CHROME_REMOTE_DESKTOP_STUN_IP"
	best_protocol=""
	best_count=0
	for route_spec in \
		"shadowsocks:$UNBLOCK_DIR/shadowsocks.txt" \
		"vmess:$UNBLOCK_DIR/vmess.txt" \
		"vless:$UNBLOCK_DIR/vless.txt" \
		"vless2:$UNBLOCK_DIR/vless-2.txt" \
		"trojan:$UNBLOCK_DIR/trojan.txt" \
		"hysteria2:$UNBLOCK_DIR/hysteria2.txt"; do
		protocol="${route_spec%%:*}"
		route_file="${route_spec#*:}"
		count="$(route_file_marker_count "$route_file" $chrome_remote_desktop_markers)"
		case "$count" in ''|*[!0-9]*) count=0 ;; esac
		if [ "$count" -gt "$best_count" ] 2>/dev/null; then
			best_count="$count"
			best_protocol="$protocol"
		fi
	done
	[ "$best_count" -gt 0 ] 2>/dev/null && printf '%s\n' "$best_protocol"
}

remove_chrome_remote_desktop_tproxy_rules() {
	for tproxy_port in \
		"$TELEGRAM_CALL_TPROXY_PORT_SHADOWSOCKS" \
		"$TELEGRAM_CALL_TPROXY_PORT_VMESS" \
		"$TELEGRAM_CALL_TPROXY_PORT_VLESS" \
		"$TELEGRAM_CALL_TPROXY_PORT_VLESS2" \
		"$TELEGRAM_CALL_TPROXY_PORT_TROJAN" \
		"$TELEGRAM_CALL_TPROXY_PORT_HYSTERIA2"; do
		[ "${keep_mangle:-0}" != 1 ] || break
		while iptables -t mangle -C PREROUTING -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
			--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j TPROXY --on-port "$tproxy_port" \
			--tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK" 2>/dev/null; do
			delete_redirect_rule -t mangle -D PREROUTING -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
				--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j TPROXY --on-port "$tproxy_port" \
				--tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK" || break
		done
	done
	while iptables -t nat -C PREROUTING -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
		--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j RETURN 2>/dev/null; do
		delete_redirect_rule -t nat -D PREROUTING -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
			--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j RETURN || break
	done
}

refresh_chrome_remote_desktop_tproxy() {
	[ "$mangle_only" = 1 ] || remove_chrome_remote_desktop_tproxy_rules
	[ "$BYPASS_CHROME_REMOTE_DESKTOP_TPROXY_ENABLED" != "0" ] || return 0

	chrome_remote_desktop_route="$(chrome_remote_desktop_route_protocol)"
	[ -n "$chrome_remote_desktop_route" ] || return 0
	tproxy_port="$(telegram_call_tproxy_port "$chrome_remote_desktop_route")"
	[ -n "$tproxy_port" ] || return 0
	ensure_udp_tproxy_support || return 0

	mangle_write -I PREROUTING 1 -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
		--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j TPROXY --on-port "$tproxy_port" \
		--tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK" || return 0
	[ "$mangle_only" = 1 ] && return 0
	if ! iptables -t nat -I PREROUTING 1 -w -p udp -d "$CHROME_REMOTE_DESKTOP_STUN_IP" \
		--dport "$CHROME_REMOTE_DESKTOP_STUN_PORT" -j RETURN; then
		remove_chrome_remote_desktop_tproxy_rules
	fi
}

vless2_key_path=""
for candidate in /opt/etc/xray/vless2.key /opt/etc/v2ray/vless2.key; do
	if [ -s "$candidate" ]; then
		vless2_key_path="$candidate"
		break
	fi
done

hysteria2_key_path=""
for candidate in /opt/etc/xray/hysteria2.key /opt/etc/v2ray/hysteria2.key; do
	if [ -s "$candidate" ]; then
		hysteria2_key_path="$candidate"
		break
	fi
done

# Rebuild only the lost service chains from policy, never from saved commands.
# Even a successful shell return must match the entire previous fixed point.
if [ -n "$repair_target" ]; then
    mangle_only=1
    repair_sets=$(ipset list -n 2>/dev/null) || repair_sets=""
    repair_sets="
$repair_sets
"
    if refresh_telegram_call_learning_rules && refresh_chrome_remote_desktop_tproxy &&
       [ "$redirect_failed" = 0 ] && repaired_signature=$(redirect_signature) &&
       [ "$repaired_signature" = "$repair_target" ]; then
        # A repair must not postpone the forced full check indefinitely.
        redirect_now="$last_second" redirect_commit "$repaired_signature"
        redirect_note repair
        exit 0
    fi
    redirect_note retry
    mangle_only=0
    unset repair_sets
fi

youtube_route="$(youtube_route_protocol)"
# A DNS update between hooks changes membership even when the NAT
# repair exactly restored every rule. Require the current membership on
# both live reads and the prior ordered graph. Do not extend its lifetime.
nat_repair_confirmed() {
    [ "$repaired_signature" = "$nat_target" ] || return 1
    [ "$nat_target" = "$last_digest" ] && return 0
    local again
    [ -z "$proxy_action" ] && [ ! -d "$redirect_pending" ] &&
        again=$(redirect_signature) && [ "$again" = "$nat_target" ] &&
        [ ! -d "$redirect_pending" ]
}
if [ -n "$nat_target" ] && reconcile_protocol_redirects "$youtube_route" partial &&
   [ "$redirect_failed" = 0 ] && repaired_signature=$(redirect_signature) && nat_repair_confirmed; then
    redirect_now="$last_second" redirect_commit "$repaired_signature"
    redirect_note repair
    exit 0
fi

[ -z "$nat_target" ] || redirect_note retry

# A reset plus a changed set policy requires a full pass. Record the
# writes so we can prove the resulting layout without a second rebuild.
sets_reset=0
if [ -n "$age" ] && [ "$age" -lt 900 ] &&
   [ "${last_digest##*:}" = ready ] && [ "${redirect_before##*:}" = reset ] &&
   [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
   [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = 1 ] &&
   [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" = 1 ]; then
    old_policy=${last_digest%%:*}
    new_policy=${redirect_before%%:*}
    if [ "$old_policy" != "$new_policy" ] &&
       [ "${old_policy%.*.*.*}" = "${new_policy%.*.*.*}" ] &&
       [ "${old_policy#*.*.*.*.}" = "${new_policy#*.*.*.*.}" ]; then
        sets_reset=1
        check_reset=1
    fi
fi
# Keep the existing exact prior-layout comparison for a recent seal.
if [ "${redirect_before##*:}" = reset ] &&
   { [ -z "$age" ] || [ "$age" -ge 900 ]; } &&
   [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = 1 ] &&
   [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" = 1 ]; then
    check_reset=1
fi
mobile_push_redirect_candidates() (
	# Only use a complete NAT snapshot as a negative filter. Never execute
	# arguments from iptables-save. The caller still checks every live match.
	set -o pipefail 2>/dev/null || exit 1
	iptables-save -t nat 2>/dev/null | awk -v target="${1:-}" '
        BEGIN {
            split("unblockhy2 unblocktroj unblockvless2 unblockvless unblockvmess unblocksh", sets, " ")
            split("5230 5229 5228 5223", ports, " ")
            for (i=1;i<=6;i++)
                expected[i]="-A PREROUTING -p tcp -m set --match-set " sets[i] " dst -m tcp --dport 5222 -j REDIRECT --to-ports " target
            for (i=1;i<=4;i++)
                expected[i+6]="-A PREROUTING -p tcp -m tcp --dport " ports[i] " -j RETURN"
        }
		!NF || /^#/ { next }
		/^\*nat$/ { if (opened || done) exit 1; opened=1; next }
		/^COMMIT$/ { if (!opened) exit 1; done=1; opened=0; next }
		!opened { exit 1 }
		/^:PREROUTING / { pre=1; next }
		/^:/ { next }
		$1 != "-A" || NF < 3 { exit 1 }
		$2 != "PREROUTING" { next }
		/ --jump | --destination-port | --set / { exit 1 }
        # A strictly UDP-only rule cannot shadow a TCP destination.
        /^-A PREROUTING (-d [0-9.]+(\/[0-9]+)? )?-p udp / { next }
        {
            if (/ --dport (522[2389]|5230) / && / -j (RETURN|REDIRECT)( |$)/) busy=1
            position++
            if (position <= 10 && $0 != expected[position]) dirty=1
            if (position > 10 && / --dport (522[2389]|5230) / &&
                / -j (RETURN|REDIRECT)( |$)/) dirty=1
        }
		!/ -j REDIRECT( |$)/ { next }
		{
			name=""; dest=""; port=""
			for (i=3; i<NF; i++) {
				if ($i == "--match-set") name=$(i+1)
				if ($i == "--dport") dest=$(i+1)
				if ($i == "--to-ports") port=$(i+1)
			}
			if (name == "" || dest == "") next
			if (name !~ /^[A-Za-z0-9_.-]+$/ || dest !~ /^[1-9][0-9]*$/ ||
			    port !~ /^[1-9][0-9]*$/ || ++count > 256) exit 1
			printf "%s:%s:%s ", name, dest, port
		}
		END {
            if (!done || opened || !pre) exit 1
            if (target ~ /^[1-9][0-9]*$/ && position >= 10 && !dirty) printf "ready"
            else if (!busy) printf "empty"
        }
	'
)

refresh_mobile_push_priority() {
	# Keep Telegram MTProto 5222 on the Telegram route. Android FCM 5228-5230
	# and iOS APNs 5223 use persistent push connections; let them leave directly
	# so an overlapping Google/Apple ipset or a proxy tunnel cannot stall push.
	[ "$proxy_action" = pause ] || ensure_mobile_push_conntrack_timeout
	telegram_route="$(telegram_route_protocol)"
	target_port="$(telegram_call_target_port "$telegram_route")"
	[ -n "$target_port" ] || target_port=10812
	[ "$proxy_action" != pause ] || target_port=""
	push_indexed=0
	if push_index="$(mobile_push_redirect_candidates "$target_port")"; then
		case "$push_index" in
            *" ready") return 0 ;;
            *" empty")
                if [ "${keep_mangle:-0}" = 1 ] && [ -n "$target_port" ]; then
                    # Ports and set names come from fixed lists only.
                    local additions=""
                    for direct_port in $(mobile_push_direct_ports); do
                        additions="$additions-I PREROUTING -p tcp -m tcp --dport $direct_port -j RETURN
"
                    done
                    for push_set in $(mobile_push_route_sets); do
                        additions="$additions-I PREROUTING -p tcp -m set --match-set $push_set dst --dport 5222 -j REDIRECT --to-ports $target_port
"
                    done
                    restore_additions nat "$additions" || :
                    if push_index="$(mobile_push_redirect_candidates "$target_port")"; then
                        case "$push_index" in *" ready") return 0 ;; esac
                    else
                        push_index=""
                    fi
                fi ;;
        esac
		[ -z "$push_index" ] || push_indexed=1
	fi
	for push_port in $(mobile_push_legacy_priority_ports); do
		for push_set in $(mobile_push_route_sets); do
			if [ "$push_indexed" = 1 ]; then
				case " $push_index" in *" $push_set:$push_port:"*) ;; *) continue ;; esac
			fi
			for stale_port in $(mobile_push_proxy_target_ports); do
				if [ "$push_indexed" = 1 ]; then
					case " $push_index" in *" $push_set:$push_port:$stale_port "*) ;; *) continue ;; esac
				fi
				while iptables -t nat -C PREROUTING -w -p tcp -m set --match-set "$push_set" dst --dport "$push_port" -j REDIRECT --to-ports "$stale_port" 2>/dev/null; do
					delete_redirect_rule -t nat -D PREROUTING -w -p tcp -m set --match-set "$push_set" dst --dport "$push_port" -j REDIRECT --to-ports "$stale_port" || break
				done
			done
		done
	done
	[ "$proxy_action" != pause ] || return 0
	for direct_port in $(mobile_push_direct_ports); do
		while iptables -t nat -C PREROUTING -w -p tcp -m tcp --dport "$direct_port" -j RETURN 2>/dev/null; do
			delete_redirect_rule -t nat -D PREROUTING -w -p tcp -m tcp --dport "$direct_port" -j RETURN || break
		done
		iptables -I PREROUTING -w -t nat -p tcp -m tcp --dport "$direct_port" -j RETURN
	done
	for push_set in $(mobile_push_route_sets); do
		iptables -I PREROUTING -w -t nat -p tcp -m set --match-set "$push_set" dst --dport 5222 -j REDIRECT --to-ports "$target_port"
	done
}

remove_vless_tcp_forward_guard() {
	for guard_set in unblockvless unblockvless2; do
		while iptables -C FORWARD -w -p tcp -m set --match-set "$guard_set" dst -j REJECT --reject-with tcp-reset 2>/dev/null; do
			delete_redirect_rule -D FORWARD -w -p tcp -m set --match-set "$guard_set" dst -j REJECT --reject-with tcp-reset || break
		done
	done
}

# Only detach our redirects. Keep dnsmasq, the bot, keys, ipsets and other
# clients' firewall rules intact. Never flush conntrack or a built-in chain.
pause_proxy_routes() {
    reconcile_protocol_redirects "" pause || return 1
    refresh_mobile_push_priority
    quic_index_ok=0
    if quic_index=$(quic_redirect_ports); then quic_index_ok=1; fi
    for base in $(mobile_push_route_sets); do
        remove_udp_quic_block_rule "${base}udp"
    done
    table_name=mangle chain_name="$TELEGRAM_CALL_LEARN_CHAIN" remove_telegram_call_prerouting_jumps
    table_name=mangle chain_name="$TELEGRAM_CALL_TPROXY_CHAIN" remove_telegram_call_prerouting_jumps
    table_name=nat chain_name="$TELEGRAM_CALL_ROUTE_CHAIN" remove_telegram_call_prerouting_jumps
    remove_chrome_remote_desktop_tproxy_rules
    BYPASS_IPV6_FALLBACK_ENABLED=0
    install_ipv6_fallback_rules
    [ "$redirect_failed" = 0 ] || return 1
    # Do not commit a partial pause after a busy table or failed write.
    nat_check=$(iptables-save -t nat) && mangle_check=$(iptables-save -t mangle) || return 1
    case "$nat_check" in *COMMIT*) ;; *) return 1 ;; esac
    case "$mangle_check" in *COMMIT*) ;; *) return 1 ;; esac
    printf '%s\n' "$nat_check" "$mangle_check" | awk \
        -v learn="$TELEGRAM_CALL_LEARN_CHAIN" -v route="$TELEGRAM_CALL_ROUTE_CHAIN" \
        -v calls="$TELEGRAM_CALL_TPROXY_CHAIN" -v stun="$CHROME_REMOTE_DESKTOP_STUN_IP" \
        -v port="$CHROME_REMOTE_DESKTOP_STUN_PORT" '
        $1=="-A" && $2=="PREROUTING" {
            for (i=3;i<NF;i++) if ($i=="-j") {
                target=$(i+1)
                if (target==learn || target==route || target==calls) exit 1
                if (target=="REDIRECT" && / --match-set unblock(sh|vmess|vless2?|troj|hy2)(udp|priority)? dst /) exit 1
                if (target=="TPROXY" && index($0,"-d " stun "/32 ") && index($0,"--dport " port " ")) exit 1
            }
        }' || return 1
    if command -v ip6tables >/dev/null 2>&1; then
        six=$(ip6tables-save -t filter) || return 1
        if printf '%s\n' "$six" | grep -Eq '^-A FORWARD .*--match-set unblock(sh6|vmess6|vless6|vless2v6|troj6|hy26) dst .*--dport 443 -j (DROP|REJECT)'; then return 1; fi
    fi
    [ "${1:-}" = stage ] || [ -d "$pause_dir" ] || mkdir -m 700 "$pause_dir"
}

# Dedicated chains use only generated destinations. Never use a mixed
# protocol set, the shared call learning set or a global QUIC rule here.
tg_chain() {
    case "$1" in
        nat) tg_bin=iptables tg_root=PREROUTING tg_name=BK_TG_TCP ;;
        mangle) tg_bin=iptables tg_root=PREROUTING tg_name=BK_TG_UDP ;;
        filter) tg_bin=ip6tables tg_root=FORWARD tg_name=BK_TG_V6 ;;
    esac
}

tg_clear() {
    for tbl in nat mangle filter; do
        tg_chain "$tbl"
        command -v "$tg_bin" >/dev/null 2>&1 || continue
        dump=$("$tg_bin-save" -t "$tbl") || return 1
        case "$dump" in *":$tg_name "*) ;; *) continue ;; esac
        while "$tg_bin" -w -t "$tbl" -C "$tg_root" -j "$tg_name" 2>/dev/null; do
            "$tg_bin" -w -t "$tbl" -D "$tg_root" -j "$tg_name" || return 1
        done
        "$tg_bin" -w -t "$tbl" -F "$tg_name" &&
            "$tg_bin" -w -t "$tbl" -X "$tg_name" || return 1
    done
}

tg_inputs() (
    set -o pipefail || exit 1
    {
        sha256sum "$0" "$UNBLOCK_DIR"/shadowsocks.txt "$UNBLOCK_DIR"/vmess.txt \
            "$UNBLOCK_DIR"/vless.txt "$UNBLOCK_DIR"/vless-2.txt "$UNBLOCK_DIR"/trojan.txt \
            "$UNBLOCK_DIR"/hysteria2.txt "${DNSMASQ_OUTPUT_FILE:-/opt/etc/unblock.dnsmasq}" \
            "${BOT_DIR:-/opt/etc/bot}/dns_route_generator.py" \
            "${BOT_DIR:-/opt/etc/bot}/service_catalog.py" || exit 1
        if [ -f "$UDP_POLICY_CONFIG" ]; then sha256sum "$UDP_POLICY_CONFIG" || exit 1; fi
        printf '%s\n' "$vless2_key_path" "$hysteria2_key_path"
    } | sha256sum
)

tg_fingerprint() (
    set -o pipefail || exit 1
    {
        for f in 4 6; do
            ipset list -n "bk_tgd$f" || exit 1
            ipset save "bk_tgn$f" | LC_ALL=C sort || exit 1
        done
        iptables-save | awk '
            /^\*/ { part=$0 }
            /^-A PREROUTING / && (part=="*nat" || part=="*mangle") {
                if (!seen[part]++) print
                if (/ -j BK_TG_/) print
                if (/ -j BYPASS_TG_CALL_| --match-set unblock.* -j REDIRECT/) exit 1
            }
            /^-A BK_TG_/ { print }
            /^COMMIT$/ { done[part]=1 }
            END { if (!done["*nat"] || !done["*mangle"]) exit 1 }
        ' || exit 1
        ip rule show || exit 1
        ip route show table "$BYPASS_TELEGRAM_CALL_TPROXY_TABLE" || exit 1
        if command -v ip6tables >/dev/null 2>&1; then
            ip6tables-save -t filter | awk '/^-A FORWARD / && !seen++ || /BK_TG_V6/ { print }' || exit 1
        fi
    } | sha256sum
)

tg_prepare() {
    dir=$REDIRECT_LOCK_DIR
    export UNBLOCK_DIR
    python3 -B "${BOT_DIR:-/opt/etc/bot}/dns_route_generator.py" --telegram-plan >"$dir/selection" || return 1
    read -r tg_owner <"$dir/selection" || return 1
    tg_port=$(telegram_call_target_port "$tg_owner")
    tg_udp=$(telegram_call_tproxy_port "$tg_owner")
    [ -n "$tg_port" ] && [ -n "$tg_udp" ] || return 1
    if [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" = 1 ]; then
        ensure_telegram_call_tproxy_support || return 1
    fi
    for f in 4 6; do
        family=inet
        [ "$f" = 4 ] || family=inet6
        ipset create "bk_tgd$f" hash:net family "$family" timeout 600 maxelem 2048 -exist || return 1
        for suffix in '' _next; do
            ipset create "bk_tgn$f$suffix" hash:net family "$family" -exist || return 1
        done
        ipset flush "bk_tgn${f}_next" || return 1
    done
    sed '1d' "$dir/selection" >"$dir/addresses" && ipset restore <"$dir/addresses" || return 1
    for f in 4 6; do
        ipset swap "bk_tgn${f}_next" "bk_tgn$f" || return 1
        ipset destroy "bk_tgn${f}_next" || return 1
    done
}

tg_install() {
    for tbl in nat mangle filter; do
        tg_chain "$tbl"
        if [ "$tbl" = filter ]; then
            [ "$tg_ipv6" != 0 ] && command -v ip6tables >/dev/null 2>&1 || continue
        fi
        "$tg_bin" -w -t "$tbl" -N "$tg_name" || return 1
        for set in bk_tgn bk_tgd; do
            case "$tbl" in
                nat)
                    set -- -p tcp -m set --match-set "${set}4" dst -j REDIRECT --to-ports "$tg_port" ;;
                mangle)
                    if [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" != 1 ]; then
                        iptables -w -t nat -A BK_TG_TCP -p udp -m set --match-set "${set}4" dst \
                            -j REDIRECT --to-ports "$tg_port" || return 1
                        continue
                    fi
                    set -- -p udp -m set --match-set "${set}4" dst -j TPROXY --on-port "$tg_udp" \
                        --tproxy-mark "$BYPASS_TELEGRAM_CALL_TPROXY_MARK/$BYPASS_TELEGRAM_CALL_TPROXY_MARK" ;;
                filter)
                    set -- -m set --match-set "${set}6" dst -j REJECT ;;
            esac
            "$tg_bin" -w -t "$tbl" -A "$tg_name" "$@" &&
                "$tg_bin" -w -t "$tbl" -C "$tg_name" "$@" || return 1
        done
        "$tg_bin" -w -t "$tbl" -I "$tg_root" 1 -j "$tg_name" &&
            "$tg_bin" -w -t "$tbl" -C "$tg_root" -j "$tg_name" || return 1
    done
}

tg_activate() {
    tg_ipv6=$BYPASS_IPV6_FALLBACK_ENABLED
    tg_before=$(tg_inputs) || return 1
    tg_cache=$redirect_state.telegram
    if [ "$proxy_action" = selective ] && [ -r "$tg_cache" ] &&
       [ "$(cat "$tg_cache")" = "$tg_before $(tg_fingerprint || echo invalid)" ]; then
        return 0
    fi
    tg_prepare || return 1
    tg_clear || return 1
    proxy_action=pause
    pause_proxy_routes stage && tg_install || return 1
    tg_after=$(tg_fingerprint) && [ "$tg_before" = "$(tg_inputs)" ] || return 1
    (umask 077; printf '%s %s\n' "$tg_before" "$tg_after" >"$tg_cache") || return 1
    # Publish the selected mode atomically. Until this rename a reboot
    # must restore the previously confirmed mode, never an accidental pause.
    if [ ! -d "$pause_dir" ]; then
        staged="$pause_dir.next"
        [ ! -L "$staged" ] || return 1
        [ -d "$staged" ] || mkdir -m 700 "$staged" || return 1
        (umask 077; printf '%s\n' "$tg_owner" >"$staged/telegram") &&
            mv "$staged" "$pause_dir" || return 1
    elif [ "$(cat "$pause_dir/telegram" 2>/dev/null)" != "$tg_owner" ]; then
        (umask 077; printf '%s\n' "$tg_owner" >"$pause_dir/.next") &&
            mv -f "$pause_dir/.next" "$pause_dir/telegram" || return 1
    fi
}

if [ "$proxy_action" = telegram ] || [ "$proxy_action" = selective ]; then
    refresh_legacy_and_dns
    tg_activate
    exit $?
fi
if [ "$proxy_action" = pause ] || [ "$proxy_action" = resume ]; then
    tg_clear || exit 1
    rm -f "$redirect_state.telegram"
fi

if [ "$proxy_action" = paused ]; then
    # A WAN change may flush DNS while traffic remains direct.
    refresh_legacy_and_dns
    exit "$redirect_failed"
fi
if [ "$proxy_action" = pause ]; then
    pause_proxy_routes || exit 1
    rm -f "$pause_dir/.next" "$pause_dir/telegram" || exit 1
    exit 0
fi

# At expiry recheck the generators, rather than renewing an old stamp.
# Only a fully detached mangle table is eligible. Recreate its chains from
# policy and verify the entire postimage, including NAT, IPv6 and set headers.
recheck_detached_calls() {
    [ "$check_reset" = 1 ] && [ -n "$age" ] && [ "$age" -ge 900 ] &&
        [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
        [ "${last_digest##*:}" = ready ] &&
        [ "${last_digest%%:*}" = "${redirect_before%%:*}" ] &&
        [ ! -d "$redirect_pending" ] || return 1
    local planned owner port push expected restored
    planned=$(protocol_redirect_plan "$youtube_route" partial) && [ -z "$planned" ] || return 1
    owner=$(telegram_route_protocol)
    port=$(telegram_call_target_port "$owner") || return 1
    push=$(mobile_push_redirect_candidates "$port") || return 1
    case "$push" in *" ready") ;; *) return 1 ;; esac
    refresh_telegram_call_signal_set || return 1
    ensure_mobile_push_conntrack_timeout
    expected="${redirect_before%:*:*}:${last_digest#*:*:}"
    mangle_only=1
    repair_sets=$(ipset list -n 2>/dev/null) || repair_sets=""
    repair_sets="
$repair_sets
"
    if refresh_telegram_call_learning_rules && refresh_chrome_remote_desktop_tproxy &&
       [ "$redirect_failed" = 0 ] && restored=$(redirect_signature) &&
       [ "$restored" = "$expected" ] && [ ! -d "$redirect_pending" ]; then
        redirect_commit "$restored"
        return 0
    fi
    mangle_only=0
    requested=""
    unset repair_sets
    redirect_note retry
    return 1
}

refresh_legacy_and_dns
if [ "$check_reset" = 1 ] && recheck_detached_calls; then
    redirect_note repair
    exit 0
fi
redirect_note full
# A NAT-only rebuild need not tear down working call chains. Preserve them
# only for a recent exact mangle image and unchanged generator inputs.
if [ "${try_nat:-1}" = 0 ] && [ -n "$age" ] && [ "$age" -lt 900 ] &&
   [ "$check_reset" = 0 ] && [ -z "$proxy_action" ] && [ ! -d "$redirect_pending" ] &&
   [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
   [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" = 1 ] &&
   [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" = 1 ] &&
   [ "${last_digest##*:}" = ready ] &&
   [ "${redirect_before#*:*:}" = "${last_digest#*:*:}" ] &&
   [ "${last_digest%.*.*:*}" = "${redirect_before%.*.*:*}" ]; then
    prev_policy=${last_digest%%:*}
    curr_policy=${redirect_before%%:*}
    if [ "${prev_policy##*.}" = "${curr_policy##*.}" ]; then
        keep_mangle=1
        repair_sets=$(ipset list -n 2>/dev/null) || repair_sets=""
        repair_sets="
$repair_sets
"
    fi
fi
refresh_protocol_redirects || redirect_failed=1
remove_vless_tcp_forward_guard

install_ipv6_fallback_rules

refresh_udp_quic_block_rules

refresh_telegram_call_learning_rules

# Install these last: direct APNs/FCM returns and Telegram 5222 ownership
# rules must stay above every generic protocol redirect and call-chain jump.
refresh_mobile_push_priority

# REDIRECT loses returning STUN packets on the transparent Xray UDP path used
# by router clients. Keep this exact CRD endpoint on the proven TPROXY path;
# the narrowly scoped rules do not alter QUIC or other service traffic.
refresh_chrome_remote_desktop_tproxy

if [ "$redirect_failed" = 0 ] && [ -n "$redirect_before" ] &&
   redirect_after=$(redirect_signature layout); then
    new_layout=${redirect_after%% *}
    redirect_after=${redirect_after#* }
    if [ "${keep_mangle:-0}" = 1 ] && {
        [ "${redirect_after#*:*:}" != "${last_digest#*:*:}" ] ||
        [ "${redirect_after%.*.*:*}" != "${last_digest%.*.*:*}" ]
    }; then
        # A second reset raced the NAT pass. Rebuild immediately from policy.
        # Never certify the interrupted pass or replay saved commands.
        keep_mangle=0
        redirect_note retry
        refresh_telegram_call_learning_rules || redirect_failed=1
        refresh_mobile_push_priority
        refresh_chrome_remote_desktop_tproxy
        exit "$redirect_failed"
    fi
    # A router UPnP event may also detach our NAT rules. Allow a new
    # foreign layout only after the complete repair, never before it.
    # Verify all inputs, IPv6 and the full mangle graph and re-read the
    # exact (including UPnP and membership) result before committing it.
    # An expired seal still forces the full rebuild. If the preimage
    # already had the exact healthy graph, allow confirmation after that
    # rebuild only with the same layout and a second identical live read.
    if [ -z "$proxy_action" ] && [ -n "$age" ] && [ ! -d "$redirect_pending" ] &&
       { [ "$age" -lt 900 ] || { [ "${redirect_before##*:}" = ready ] &&
            [ "${redirect_before#*:*:}" = "${last_digest#*:*:}" ]; }; } &&
       [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
       [ "${redirect_after##*:}" = ready ] && [ "${#old_layout}" = 64 ] &&
       [ "$new_layout" = "$old_layout" ] &&
       [ "${redirect_after%%:*}" != "${last_digest%%:*}" ] &&
       [ "${redirect_after%.*.*:*}" = "${last_digest%.*.*:*}" ] &&
       [ "${redirect_after%.*.*:*}" = "${redirect_before%.*.*:*}" ] &&
       [ "${redirect_after#*:*:}" = "${last_digest#*:*:}" ]; then
        current_policy=${redirect_after%%:*}
        prior_policy=${last_digest%%:*}
        input_policy=${redirect_before%%:*}
        if [ "${current_policy##*.}" = "${prior_policy##*.}" ] &&
           [ "${current_policy##*.}" = "${input_policy##*.}" ] &&
           checked_again=$(redirect_signature) && [ "$checked_again" = "$redirect_after" ] &&
           [ ! -d "$redirect_pending" ]; then
            redirect_commit "$redirect_after"
            exit 0
        fi
    fi
    if [ "$redirect_after" != "$redirect_before" ]; then
        # check_mangle_reset proves exact ordered additions and unchanged
        # foreign rules. For a recent set change also require the last known
        # mangle layout. A queued event will re-read every input after unlock.
        if [ "$check_reset" = 1 ] &&
           [ "${redirect_before%:*:*}" = "${redirect_after%:*:*}" ] &&
           { { [ "$sets_reset" = 0 ] && [ ! -d "$redirect_pending" ]; } ||
             { [ "$sets_reset" = 1 ] && [ "${redirect_after#*:*:}" = "${last_digest#*:*:}" ]; }; }; then
            redirect_commit "$redirect_after"
            exit 0
        fi
        # A member change alone cannot change the generated rules. If
        # tables changed too, still require the last verified ordered layout.
        if [ "${redirect_after%%:*}" != "${redirect_before%%:*}" ] ||
           [ "${redirect_after#*:*:}" != "${redirect_before#*:*:}" ]; then
            [ -n "$age" ] && [ "$age" -lt 900 ] &&
                [ "${last_digest##*:}" = ready ] &&
                [ "${redirect_after%%:*}" = "${last_digest%%:*}" ] &&
                [ "${redirect_after#*:*:}" = "${last_digest#*:*:}" ] &&
                [ "${redirect_after%.*.*:*}" = "${redirect_before%.*.*:*}" ] || exit 0
        fi
        before_tail=${redirect_before#*:}
        after_tail=${redirect_after#*:}
        if [ "${before_tail%%:*}" != "${after_tail%%:*}" ]; then
            # Never bless a moving target or a detached call graph. Re-read
            # all inputs, both families and members under the existing lock.
            [ "${BYPASS_REDIRECT_DYNAMIC_SETS:-1}" = 1 ] &&
                [ "${redirect_after##*:}" = ready ] &&
                checked_again=$(redirect_signature) &&
                [ "$checked_again" = "$redirect_after" ] || exit 0
        fi
    fi
    # A failed restore can leave the same detached graph on both reads.
    # Never certify a missing call graph just because the snapshot was stable.
    if [ "$BYPASS_TELEGRAM_CALL_LEARNING_ENABLED" != 1 ] ||
       [ "$BYPASS_TELEGRAM_CALL_TPROXY_ENABLED" != 1 ] ||
       [ "${redirect_after##*:}" = ready ]; then
        redirect_commit "$redirect_after"
    fi
fi
if [ "$proxy_action" = resume ] && [ "$redirect_failed" = 0 ]; then
    remaining=$(protocol_redirect_plan "$youtube_route") && [ -z "$remaining" ] || exit 1
    if [ "${telegram_call_tproxy_ready:-0}" = 1 ] && [ -n "$active_protocols" ]; then
        live_mangle=$(iptables-save -t mangle) || exit 1
        case "$live_mangle" in *"-j $TELEGRAM_CALL_TPROXY_CHAIN"*) ;; *) exit 1 ;; esac
    fi
    rm -f "$pause_dir/.next" "$pause_dir/telegram" || exit 1
    [ ! -d "$pause_dir" ] || rmdir "$pause_dir" || exit 1
fi
exit "$redirect_failed"

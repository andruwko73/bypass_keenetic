"""Exercise the production URI converters against synthetic local peers only."""
import base64
import json
import os
import secrets
import subprocess
import time
import uuid

import pytest
from test_xray_live_apply import lab
from test_xray_hot_hysteria import hy_servers
from proxy_protocols import proxy_outbound_from_key

pytestmark = pytest.mark.skipif(not os.environ.get("XRAY_TEST_BINARY"), reason="XRAY_TEST_BINARY required")
LOCAL = "127.0.0.1"


@pytest.mark.parametrize("proto,network", [
    ("vless", "tcp"), ("vless2", "tcp"), ("vmess", "tcp"), ("vmess", "ws"),
    ("vmess", "grpc"), ("trojan", "tcp"), ("shadowsocks", "tcp"), ("hysteria2", "udp"),
])
def test_local_transport(lab, request, proto, network):
    port, echo, start, _, connect = lab
    peer, entry = port(), port()
    target = echo(b"verified:")
    # The client is handed a decoy destination. Only the test peer redirects
    # packets to the marked echo service. Direct fallback cannot pass.
    decoy = echo(b"wrong:")
    fixture_id, secret = str(uuid.uuid4()), secrets.token_hex(16)
    fixture_host = f"{LOCAL}:{peer}"
    inbound = {"protocol": proto, "port": peer, "listen": LOCAL}
    if proto.startswith("vless"):
        inbound.update(protocol="vless", settings={"clients": [{"id": fixture_id}], "decryption": "none"})
        uri = f"vless://{fixture_id}@{fixture_host}?encryption=none&security=none&type=tcp"
    elif proto == "vmess":
        inbound["settings"] = {"clients": [{"id": fixture_id}]}
        raw = dict(id=fixture_id, add=LOCAL, port=peer, net=network, tls="none", aid=0)
        if network == "ws":
            raw.update(host="localhost", path="/fixture")
            inbound["streamSettings"] = {"network": "ws", "wsSettings": {"path": raw["path"]}}
        if network == "grpc":
            raw.update(serviceName="fixture")
            inbound["streamSettings"] = {"network": "grpc", "grpcSettings": {"serviceName": "fixture"}}
        uri = "vmess://" + base64.b64encode(json.dumps(raw).encode()).decode()
    elif proto == "trojan":
        cert = json.loads(subprocess.run([os.environ["XRAY_TEST_BINARY"], "tls", "cert",
                         "-domain=localhost", "-json"], capture_output=True, check=True, timeout=10).stdout)
        inbound["settings"] = {"clients": [{"password": secret}]}
        inbound["streamSettings"] = {"security": "tls", "tlsSettings": {"certificates": [cert]}}
        uri = f"trojan://{secret}@{fixture_host}?security=tls&sni=localhost"
    elif proto == "shadowsocks":
        inbound["settings"] = dict(method="aes-128-gcm", password=secret, network="tcp,udp")
        encoded = base64.urlsafe_b64encode(("aes-128-gcm:" + secret).encode()).decode().rstrip("=")
        uri = f"ss://{encoded}@{fixture_host}"
        legacy = base64.b64encode(f"aes-128-gcm:{secret}@{fixture_host}".encode()).decode()
        assert proxy_outbound_from_key(proto, "ss://" + legacy, "candidate") == proxy_outbound_from_key(proto, uri, "candidate")
    else:
        if not os.environ.get("HYSTERIA_TEST_BINARY"):
            pytest.skip("HYSTERIA_TEST_BINARY required")
        server = request.getfixturevalue("hy_servers")(target, auth=secret, server_port=peer)
        uri = f"hysteria2://{secret}@{fixture_host}?sni=localhost"
    if proto != "hysteria2":
        start({"inbounds": [inbound], "outbounds": [
            {"protocol": "freedom", "settings": {"redirect": f"{LOCAL}:{target}"}}]})
    outbound = proxy_outbound_from_key(proto, uri, "candidate")
    if proto in ("trojan", "hysteria2"):
        tls = outbound["streamSettings"]["tlsSettings"]
        tls["disableSystemRoot"] = True
        tls["certificates"] = ([{"certificate": cert["certificate"], "usage": "verify"}]
                               if proto == "trojan" else server["streamSettings"]["tlsSettings"]["certificates"])
    start({"inbounds": [{"protocol": "dokodemo-door", "listen": LOCAL, "port": entry,
                         "settings": {"address": LOCAL, "port": decoy, "network": "tcp,udp"}}],
           "outbounds": [outbound]})
    time.sleep(.35)
    for udp in (False, True):
        with connect(entry, udp=udp) as client:
            payload = secrets.token_bytes(16)
            client.sendall(payload)
            assert client.recv(256) == b"verified:" + payload, (proto, udp)

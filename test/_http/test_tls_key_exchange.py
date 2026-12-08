import pickle
import shutil
import socket
import ssl
import subprocess
import threading

import pytest
import requests

from conjure_python_client import (
    RequestsClient,
    Service,
    ServiceConfiguration,
    TlsKeyExchangeMode,
    TlsKeyExchangeModeUnsupportedError,
)
from conjure_python_client._http import tls_key_exchange
from conjure_python_client._http.requests_client import TransportAdapter
from conjure_python_client._http.tls_key_exchange import (
    apply_tls_key_exchange_mode,
    openssl_supports_post_quantum,
    resolve_tls_key_exchange_mode,
)

PREFER_PQ = TlsKeyExchangeMode.PREFER_PQ
STRICT_PQ = TlsKeyExchangeMode.STRICT_PQ
CLASSICAL = TlsKeyExchangeMode.CLASSICAL

CAN_SET_GROUPS = (
    hasattr(ssl.SSLContext, "set_groups") and openssl_supports_post_quantum()
)


class FakeContext:
    """Records what apply_tls_key_exchange_mode does to an SSLContext."""

    def __init__(self, has_set_groups=True, set_groups_error=None):
        self.minimum_version = ssl.TLSVersion.TLSv1_2
        self.groups = None
        self.ecdh_curve = None
        self._set_groups_error = set_groups_error
        if has_set_groups:
            self.set_groups = self._set_groups

    def _set_groups(self, groups):
        if self._set_groups_error is not None:
            raise self._set_groups_error
        self.groups = groups

    def set_ecdh_curve(self, curve):
        self.ecdh_curve = curve


@pytest.fixture(autouse=True)
def reset_logged_once(monkeypatch):
    monkeypatch.setattr(
        tls_key_exchange, "_logged_prefer_pq_unavailable", False
    )


def openssl_post_quantum(monkeypatch, supported):
    monkeypatch.setattr(
        tls_key_exchange, "openssl_supports_post_quantum", lambda: supported
    )


def test_resolve_defaults_to_prefer_pq():
    assert resolve_tls_key_exchange_mode(None) is PREFER_PQ


@pytest.mark.parametrize("mode", list(TlsKeyExchangeMode))
def test_resolve_accepts_enum_and_string(mode):
    assert resolve_tls_key_exchange_mode(mode) is mode
    assert resolve_tls_key_exchange_mode(mode.value) is mode


@pytest.mark.parametrize("value", ["CLASICAL", "prefer_pq", ""])
def test_resolve_rejects_unknown_mode(value):
    with pytest.raises(ValueError, match="valid modes are PREFER_PQ"):
        resolve_tls_key_exchange_mode(value)


def test_service_configuration_defaults_to_no_mode():
    assert ServiceConfiguration().tls_key_exchange_mode is None


@pytest.mark.parametrize(
    "mode, expected",
    [
        (
            PREFER_PQ,
            "*X25519MLKEM768:?SecP384r1MLKEM1024:?SecP256r1MLKEM768"
            ":?MLKEM1024:?MLKEM768:*X25519:?secp384r1:?secp256r1",
        ),
        (
            STRICT_PQ,
            "X25519MLKEM768:?SecP384r1MLKEM1024:?SecP256r1MLKEM768"
            ":?MLKEM1024:?MLKEM768",
        ),
        (CLASSICAL, "X25519:?secp384r1:?secp256r1"),
    ],
)
def test_set_groups_per_mode(monkeypatch, mode, expected):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext()
    apply_tls_key_exchange_mode(context, mode)
    assert context.groups == expected
    assert context.ecdh_curve is None


def test_strict_pq_requires_tls_1_3(monkeypatch):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext()
    apply_tls_key_exchange_mode(context, STRICT_PQ)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_3


@pytest.mark.parametrize("mode", [PREFER_PQ, CLASSICAL])
def test_other_modes_keep_tls_versions(monkeypatch, mode):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext()
    apply_tls_key_exchange_mode(context, mode)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2


def test_without_set_groups_strict_pq_fails(monkeypatch):
    openssl_post_quantum(monkeypatch, True)
    with pytest.raises(
        TlsKeyExchangeModeUnsupportedError, match="Python 3.15"
    ):
        apply_tls_key_exchange_mode(
            FakeContext(has_set_groups=False), STRICT_PQ
        )


def test_without_set_groups_classical_restricts_to_x25519(monkeypatch):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext(has_set_groups=False)
    apply_tls_key_exchange_mode(context, CLASSICAL)
    assert context.ecdh_curve == "X25519"


def test_without_set_groups_prefer_pq_keeps_openssl_default(
    monkeypatch, caplog
):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext(has_set_groups=False)
    apply_tls_key_exchange_mode(context, PREFER_PQ)
    assert context.groups is None
    assert context.ecdh_curve is None
    assert not caplog.records


def test_old_openssl_strict_pq_fails(monkeypatch):
    openssl_post_quantum(monkeypatch, False)
    with pytest.raises(
        TlsKeyExchangeModeUnsupportedError, match="OpenSSL 3.5"
    ):
        apply_tls_key_exchange_mode(FakeContext(), STRICT_PQ)


def test_old_openssl_prefer_pq_warns_once(monkeypatch, caplog):
    openssl_post_quantum(monkeypatch, False)
    for _ in range(3):
        context = FakeContext()
        apply_tls_key_exchange_mode(context, PREFER_PQ)
        assert context.groups is None
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "PREFER_PQ use classical key exchange" in warnings[0].getMessage()


def test_old_openssl_classical_keeps_default(monkeypatch, caplog):
    openssl_post_quantum(monkeypatch, False)
    context = FakeContext()
    apply_tls_key_exchange_mode(context, CLASSICAL)
    assert context.groups is None
    assert context.ecdh_curve is None
    assert not caplog.records


@pytest.mark.parametrize("mode", [STRICT_PQ, CLASSICAL])
def test_rejected_groups_fail(monkeypatch, mode):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext(set_groups_error=ssl.SSLError("no such group"))
    with pytest.raises(TlsKeyExchangeModeUnsupportedError):
        apply_tls_key_exchange_mode(context, mode)


def test_rejected_groups_prefer_pq_warns(monkeypatch, caplog):
    openssl_post_quantum(monkeypatch, True)
    context = FakeContext(set_groups_error=ssl.SSLError("no such group"))
    apply_tls_key_exchange_mode(context, PREFER_PQ)
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_transport_adapter_defaults_to_prefer_pq():
    assert TransportAdapter()._tls_key_exchange_mode is PREFER_PQ


def test_transport_adapter_fails_when_mode_unsupported(monkeypatch):
    openssl_post_quantum(monkeypatch, False)
    with pytest.raises(TlsKeyExchangeModeUnsupportedError):
        TransportAdapter(tls_key_exchange_mode=STRICT_PQ)


def test_requests_client_create_passes_mode(monkeypatch):
    openssl_post_quantum(monkeypatch, True)
    applied = []
    real_apply = tls_key_exchange.apply_tls_key_exchange_mode
    monkeypatch.setattr(
        "conjure_python_client._http.requests_client."
        "apply_tls_key_exchange_mode",
        lambda context, mode: applied.append(mode)
        or real_apply(FakeContext(), mode),
    )
    service = RequestsClient.create(
        Service,
        "test/0.0.0",
        ServiceConfiguration(
            uris=["https://localhost:8443/api"],
            tls_key_exchange_mode=STRICT_PQ,
        ),
    )
    adapter = service._requests_session.get_adapter(
        "https://localhost:8443/api/x"
    )
    assert adapter._tls_key_exchange_mode is STRICT_PQ
    assert applied == [STRICT_PQ]


def test_requests_client_create_fails_when_mode_unsupported(monkeypatch):
    openssl_post_quantum(monkeypatch, False)
    with pytest.raises(TlsKeyExchangeModeUnsupportedError):
        RequestsClient.create(
            Service,
            "test/0.0.0",
            ServiceConfiguration(
                uris=["https://localhost:8443/api"],
                tls_key_exchange_mode=STRICT_PQ,
            ),
        )


def test_proxy_manager_uses_adapter_ssl_context():
    adapter = TransportAdapter(tls_key_exchange_mode=CLASSICAL)
    manager = adapter.proxy_manager_for("http://proxy.example.com:3128")
    assert manager.connection_pool_kw["ssl_context"] is adapter._ssl_context


def test_transport_adapter_pickles_mode():
    adapter = TransportAdapter(tls_key_exchange_mode=CLASSICAL)
    unpickled = pickle.loads(pickle.dumps(adapter))
    assert unpickled._tls_key_exchange_mode is CLASSICAL


def test_transport_adapter_unpickles_old_state_with_default_mode():
    state = TransportAdapter().__getstate__()
    del state[TransportAdapter.TLS_KEY_EXCHANGE_MODE_ATTR]
    adapter = TransportAdapter.__new__(TransportAdapter)
    adapter.__setstate__(state)
    assert adapter._tls_key_exchange_mode is PREFER_PQ


def test_real_context_strict_pq_matches_runtime_support():
    context = ssl.create_default_context()
    if CAN_SET_GROUPS:
        apply_tls_key_exchange_mode(context, STRICT_PQ)
        assert context.minimum_version == ssl.TLSVersion.TLSv1_3
    else:
        with pytest.raises(TlsKeyExchangeModeUnsupportedError):
            apply_tls_key_exchange_mode(context, STRICT_PQ)


# Handshakes against local servers. Reading the negotiated group needs
# SSLSocket.group(), which was added in Python 3.15 alongside set_groups.

SERVER_GROUPS = {
    "pq-and-classical": "X25519MLKEM768:X25519",
    "pq-only": "X25519MLKEM768",
    "classical-only": "X25519:secp256r1",
}


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """A self-signed certificate for localhost, as (cert path, key path)."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("needs the openssl command to create a certificate")
    directory = tmp_path_factory.mktemp("tls")
    cert = str(directory / "localhost.crt")
    key = str(directory / "localhost.key")
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


def serve_once(certificate, server_groups=None, max_tls_version=None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*certificate)
    if server_groups is not None:
        context.set_groups(SERVER_GROUPS[server_groups])
    if max_tls_version is not None:
        context.maximum_version = max_tls_version
    listener = socket.create_server(("127.0.0.1", 0))
    result = {}

    def run():
        with listener:
            conn, _ = listener.accept()
            try:
                with context.wrap_socket(conn, server_side=True) as tls:
                    result["group"] = tls.group()
                    tls.recv(65536)
                    tls.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                        b"Connection: close\r\n\r\nok"
                    )
            except (ssl.SSLError, OSError) as e:
                result["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return listener.getsockname()[1], result, thread


def get(certificate, port, mode):
    session = requests.Session()
    session.mount("https://", TransportAdapter(tls_key_exchange_mode=mode))
    return session.get(
        "https://localhost:{}/".format(port),
        verify=certificate[0],
        timeout=5,
    )


handshake = pytest.mark.skipif(
    not CAN_SET_GROUPS,
    reason="needs Python 3.15+ linked against OpenSSL 3.5+",
)


@handshake
@pytest.mark.parametrize(
    "mode, server_groups, expected_group",
    [
        (PREFER_PQ, "pq-and-classical", "X25519MLKEM768"),
        (PREFER_PQ, "pq-only", "X25519MLKEM768"),
        (PREFER_PQ, "classical-only", "x25519"),
        (STRICT_PQ, "pq-and-classical", "X25519MLKEM768"),
        (STRICT_PQ, "pq-only", "X25519MLKEM768"),
        (CLASSICAL, "pq-and-classical", "x25519"),
        (CLASSICAL, "classical-only", "x25519"),
    ],
)
def test_handshake_negotiates(
    certificate, mode, server_groups, expected_group
):
    port, result, thread = serve_once(certificate, server_groups)
    assert get(certificate, port, mode).text == "ok"
    thread.join(5)
    assert result["group"] == expected_group


@handshake
@pytest.mark.parametrize(
    "mode, server_groups, max_tls_version",
    [
        (STRICT_PQ, "classical-only", None),
        (STRICT_PQ, None, ssl.TLSVersion.TLSv1_2),
        (CLASSICAL, "pq-only", None),
    ],
)
def test_handshake_fails(certificate, mode, server_groups, max_tls_version):
    port, result, thread = serve_once(
        certificate, server_groups, max_tls_version
    )
    with pytest.raises(requests.exceptions.SSLError):
        get(certificate, port, mode)
    thread.join(5)
    assert "error" in result

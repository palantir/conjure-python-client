# (c) Copyright 2026 Palantir Technologies Inc. All rights reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import logging
import ssl
import sys
from typing import Callable, Dict, Optional, Union

from .configuration import TlsKeyExchangeMode

DEFAULT_TLS_KEY_EXCHANGE_MODE = TlsKeyExchangeMode.PREFER_PQ

# OpenSSL group list syntax: "*" also sends a key share for the group in the
# first ClientHello, so a server without post-quantum support can choose
# x25519 without a HelloRetryRequest. "?" skips a group this OpenSSL build
# doesn't implement; only STRICT_PQ requires one (X25519MLKEM768).
_NAMED_GROUPS: Dict[TlsKeyExchangeMode, str] = {
    TlsKeyExchangeMode.PREFER_PQ: ":".join(
        [
            "?*X25519MLKEM768",
            "?SecP384r1MLKEM1024",
            "?SecP256r1MLKEM768",
            "?MLKEM1024",
            "?MLKEM768",
            "?*X25519",
            "?secp384r1",
            "?secp256r1",
        ]
    ),
    TlsKeyExchangeMode.STRICT_PQ: ":".join(
        [
            "X25519MLKEM768",
            "?SecP384r1MLKEM1024",
            "?SecP256r1MLKEM768",
            "?MLKEM1024",
            "?MLKEM768",
        ]
    ),
    TlsKeyExchangeMode.CLASSICAL: "?X25519:?secp384r1:?secp256r1",
}

_log = logging.getLogger(__name__)
_logged_prefer_pq_unavailable = False


class TlsKeyExchangeModeUnsupportedError(RuntimeError):
    """The runtime cannot enforce the requested TLS key exchange mode."""


def resolve_tls_key_exchange_mode(
    mode: Optional[Union[TlsKeyExchangeMode, str]],
) -> TlsKeyExchangeMode:
    if mode is None:
        return DEFAULT_TLS_KEY_EXCHANGE_MODE
    try:
        return TlsKeyExchangeMode(mode)
    except ValueError:
        raise ValueError(
            "Unknown TLS key exchange mode {!r}: valid modes are PREFER_PQ, "
            "STRICT_PQ, and CLASSICAL".format(mode)
        ) from None


def openssl_supports_post_quantum() -> bool:
    # OpenSSL added X25519MLKEM768 in 3.5. LibreSSL doesn't implement it.
    return ssl.OPENSSL_VERSION.startswith(
        "OpenSSL "
    ) and ssl.OPENSSL_VERSION_INFO >= (3, 5)


def apply_tls_key_exchange_mode(
    context: ssl.SSLContext,
    mode: Optional[Union[TlsKeyExchangeMode, str]],
) -> None:
    mode = resolve_tls_key_exchange_mode(mode)

    # OpenSSL < 3.5 or LibreSSL: no post-quantum key exchange, and the
    # default groups are already classical. PREFER_PQ is the default mode, so
    # it falls back to classical here rather than breaking every client.
    if not openssl_supports_post_quantum():
        if mode is TlsKeyExchangeMode.STRICT_PQ:
            raise _strict_pq_unsupported()
        if mode is TlsKeyExchangeMode.PREFER_PQ:
            _log_prefer_pq_unavailable()
        return

    # Python 3.15+ (SSLContext.set_groups) with OpenSSL 3.5+: exact groups.
    set_groups: Optional[Callable[[str], None]] = getattr(
        context, "set_groups", None
    )
    if set_groups is not None:
        if mode is TlsKeyExchangeMode.STRICT_PQ:
            # TLS 1.2 has no post-quantum key exchange.
            context.minimum_version = ssl.TLSVersion.TLSv1_3
        set_groups(_NAMED_GROUPS[mode])
        return

    # Python 3.9-3.14 with OpenSSL 3.5+: only a single curve can be chosen.
    # PREFER_PQ keeps OpenSSL's defaults, which already offer X25519MLKEM768
    # first and x25519 second, with key shares for both.
    if mode is TlsKeyExchangeMode.STRICT_PQ:
        raise _strict_pq_unsupported()
    if mode is TlsKeyExchangeMode.CLASSICAL:
        context.set_ecdh_curve("X25519")


def _strict_pq_unsupported() -> TlsKeyExchangeModeUnsupportedError:
    return TlsKeyExchangeModeUnsupportedError(
        "TLS key exchange mode STRICT_PQ requires Python 3.15 or later linked "
        "against OpenSSL 3.5 or later; running Python {} with {}".format(
            sys.version.split()[0], ssl.OPENSSL_VERSION
        )
    )


def _log_prefer_pq_unavailable() -> None:
    global _logged_prefer_pq_unavailable
    if _logged_prefer_pq_unavailable:
        return
    _logged_prefer_pq_unavailable = True
    _log.warning(
        "%s does not implement the post-quantum hybrid named group "
        "X25519MLKEM768, so clients using TLS key exchange mode PREFER_PQ use "
        "classical key exchange. This is only logged once.",
        ssl.OPENSSL_VERSION,
    )

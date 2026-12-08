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
"""Applies a :class:`TlsKeyExchangeMode` to an :class:`ssl.SSLContext`.

What Python can enforce depends on the runtime:

* Python 3.15+ linked against OpenSSL 3.5+ sets the exact named groups of
  every mode with ``SSLContext.set_groups``.
* Python 3.9-3.14 linked against OpenSSL 3.5+ has no API to choose groups
  beyond a single classical curve. ``PREFER_PQ`` keeps OpenSSL's default,
  which already offers X25519MLKEM768 first and x25519 second with key
  shares for both. ``CLASSICAL`` restricts the context to x25519.
  ``STRICT_PQ`` cannot be enforced, so building a client fails.
* OpenSSL older than 3.5, or LibreSSL, cannot offer post-quantum key
  exchange. ``STRICT_PQ`` fails, ``PREFER_PQ`` logs a warning once and uses
  classical key exchange (as Dialogue does on JDKs without JEP 527), and
  ``CLASSICAL`` keeps the default, which is already classical.
"""

import logging
import ssl
import sys
from typing import Callable, Dict, Optional, Union

from .configuration import TlsKeyExchangeMode

DEFAULT_TLS_KEY_EXCHANGE_MODE = TlsKeyExchangeMode.PREFER_PQ

# OpenSSL group list syntax (OpenSSL 3.5+): "*" sends a key share for the
# group in the first ClientHello, and "?" skips a group this build does not
# implement instead of failing. Required groups have no "?".
_NAMED_GROUPS: Dict[TlsKeyExchangeMode, str] = {
    TlsKeyExchangeMode.PREFER_PQ: ":".join(
        [
            "*X25519MLKEM768",
            "?SecP384r1MLKEM1024",
            "?SecP256r1MLKEM768",
            "?MLKEM1024",
            "?MLKEM768",
            "*X25519",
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
    TlsKeyExchangeMode.CLASSICAL: "X25519:?secp384r1:?secp256r1",
}

_log = logging.getLogger(__name__)
_logged_prefer_pq_unavailable = False


class TlsKeyExchangeModeUnsupportedError(RuntimeError):
    """The runtime cannot enforce the requested TLS key exchange mode."""


def resolve_tls_key_exchange_mode(
    mode: Optional[Union[TlsKeyExchangeMode, str]],
) -> TlsKeyExchangeMode:
    """Returns ``mode`` as a :class:`TlsKeyExchangeMode`, or the default
    (``PREFER_PQ``) if it is ``None``."""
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
    """Whether the OpenSSL that Python's ssl module uses implements
    X25519MLKEM768, which OpenSSL added in 3.5."""
    return ssl.OPENSSL_VERSION.startswith(
        "OpenSSL "
    ) and ssl.OPENSSL_VERSION_INFO >= (3, 5)


def apply_tls_key_exchange_mode(
    context: ssl.SSLContext,
    mode: Optional[Union[TlsKeyExchangeMode, str]],
) -> None:
    """Configures ``context`` to offer the named groups of ``mode``.

    Raises :class:`TlsKeyExchangeModeUnsupportedError` if the runtime cannot
    enforce ``mode``. ``PREFER_PQ`` never raises; if the runtime cannot offer
    post-quantum key exchange it logs a warning once and uses classical key
    exchange.
    """
    mode = resolve_tls_key_exchange_mode(mode)
    if mode is TlsKeyExchangeMode.STRICT_PQ:
        # TLS 1.2 has no post-quantum key exchange.
        context.minimum_version = ssl.TLSVersion.TLSv1_3

    if not openssl_supports_post_quantum():
        if mode is TlsKeyExchangeMode.STRICT_PQ:
            raise TlsKeyExchangeModeUnsupportedError(
                "TLS key exchange mode STRICT_PQ requires the post-quantum "
                "hybrid named group X25519MLKEM768, which {} does not "
                "implement. Use a Python linked against OpenSSL 3.5 or "
                "later.".format(ssl.OPENSSL_VERSION)
            )
        if mode is TlsKeyExchangeMode.PREFER_PQ:
            _log_prefer_pq_unavailable(
                "{} does not implement the post-quantum hybrid named group "
                "X25519MLKEM768".format(ssl.OPENSSL_VERSION)
            )
        return

    # SSLContext.set_groups was added in Python 3.15.
    set_groups: Optional[Callable[[str], None]] = getattr(
        context, "set_groups", None
    )
    if set_groups is not None:
        try:
            set_groups(_NAMED_GROUPS[mode])
        except ssl.SSLError as e:
            if mode is not TlsKeyExchangeMode.PREFER_PQ:
                raise TlsKeyExchangeModeUnsupportedError(
                    "TLS key exchange mode {} requires named groups that "
                    "{} does not enable: {}".format(
                        mode.value, ssl.OPENSSL_VERSION, e
                    )
                ) from e
            _log_prefer_pq_unavailable(
                "{} rejected the post-quantum named groups: {}".format(
                    ssl.OPENSSL_VERSION, e
                )
            )
        return

    if mode is TlsKeyExchangeMode.STRICT_PQ:
        raise TlsKeyExchangeModeUnsupportedError(
            "TLS key exchange mode STRICT_PQ requires Python 3.15 or later "
            "(for ssl.SSLContext.set_groups); running Python {}".format(
                sys.version.split()[0]
            )
        )
    if mode is TlsKeyExchangeMode.CLASSICAL:
        try:
            context.set_ecdh_curve("X25519")
        except (ssl.SSLError, ValueError) as e:
            raise TlsKeyExchangeModeUnsupportedError(
                "TLS key exchange mode CLASSICAL requires the named group "
                "x25519, which {} does not enable: {}".format(
                    ssl.OPENSSL_VERSION, e
                )
            ) from e
    # PREFER_PQ: OpenSSL 3.5+ defaults already offer X25519MLKEM768 first
    # and x25519 second, with key shares for both.


def _log_prefer_pq_unavailable(reason: str) -> None:
    global _logged_prefer_pq_unavailable
    if _logged_prefer_pq_unavailable:
        return
    _logged_prefer_pq_unavailable = True
    _log.warning(
        "%s, so clients using TLS key exchange mode PREFER_PQ use classical "
        "key exchange. This is only logged once.",
        reason,
    )

# (c) Copyright 2018 Palantir Technologies Inc. All rights reserved.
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
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class TlsKeyExchangeMode(str, Enum):
    """Which TLS 1.3 key exchange groups a client offers.

    Mirrors ``TlsKeyExchangeMode`` in conjure-java-runtime-api, Dialogue,
    conjure-go-runtime and conjure-rust-runtime.
    """

    PREFER_PQ = "PREFER_PQ"
    """Prefer post-quantum key exchange, falling back to classical. Offers
    the post-quantum groups (X25519MLKEM768 most preferred) followed by the
    classical groups (x25519 most preferred), with key shares for
    X25519MLKEM768 and x25519, so servers without post-quantum support
    negotiate classical key exchange without an extra round trip. Default."""

    STRICT_PQ = "STRICT_PQ"
    """Require post-quantum key exchange. Enables only TLS 1.3 and offers
    only post-quantum groups (X25519MLKEM768 most preferred), so handshakes
    with servers that do not support post-quantum key exchange fail."""

    CLASSICAL = "CLASSICAL"
    """Offer only classical groups (x25519 most preferred). Handshakes with
    servers that require post-quantum key exchange fail. Use only as a last
    resort, for example for middleboxes that cannot handle the larger
    post-quantum ClientHello."""


@dataclass
class SslConfiguration:
    trust_store_path: str


@dataclass
class ServiceConfiguration:
    api_token: Optional[str] = None
    security: Optional[SslConfiguration] = None
    uris: List[str] = field(default_factory=list)
    connect_timeout: float = 10
    read_timeout: float = 300
    max_num_retries: int = 4
    backoff_slot_size: int = 250
    tls_key_exchange_mode: Optional[TlsKeyExchangeMode] = None
    """TLS key exchange mode for clients built from this configuration.
    ``None`` uses the default, ``TlsKeyExchangeMode.PREFER_PQ``."""

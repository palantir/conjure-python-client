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
    """Offer the post-quantum hybrid group X25519MLKEM768 first and classical
    x25519 second, so servers that support post-quantum key exchange use it
    and servers that do not fall back to classical key exchange. Default."""

    STRICT_PQ = "STRICT_PQ"
    """Offer only post-quantum groups and require TLS 1.3. Handshakes with
    servers that do not support post-quantum key exchange fail."""

    CLASSICAL = "CLASSICAL"
    """Offer only classical groups. Use as an escape hatch, for example for
    middleboxes that cannot handle the larger post-quantum ClientHello."""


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

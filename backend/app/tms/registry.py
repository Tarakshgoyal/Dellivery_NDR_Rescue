"""One TMSClient per API key (each key has its own 30/min budget and cache)."""
from __future__ import annotations

from collections.abc import Callable

import httpx

from ..config import get_settings
from .client import TMSClient

_clients: dict[str, TMSClient] = {}
_transport_factory: Callable[[str], httpx.AsyncBaseTransport] | None = None
_client_kwargs: dict = {}


def configure(transport_factory: Callable[[str], httpx.AsyncBaseTransport] | None = None, **client_kwargs) -> None:
    """Tests / eval harness: route all TMS traffic to a fake transport."""
    global _transport_factory, _client_kwargs
    _transport_factory = transport_factory
    _client_kwargs = client_kwargs
    _clients.clear()


def get_tms(api_key: str | None = None) -> TMSClient:
    s = get_settings()
    key = api_key or s.tms_api_key
    if not key:
        raise RuntimeError("no TMS API key configured")
    c = _clients.get(key)
    if c is None:
        kwargs = dict(rate_per_min=s.tms_rate_per_min, timeout_s=s.tms_timeout_s, max_attempts=s.tms_max_attempts)
        kwargs.update(_client_kwargs)
        c = TMSClient(s.tms_base_url, key, transport=_transport_factory(key) if _transport_factory else None, **kwargs)
        _clients[key] = c
    return c


def all_clients() -> dict[str, TMSClient]:
    return dict(_clients)

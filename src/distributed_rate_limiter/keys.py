import hashlib
import ipaddress
from collections.abc import Callable, Iterable, MutableMapping
from typing import Any

from distributed_rate_limiter.core import ConfigError

Scope = MutableMapping[str, Any]
KeyFunc = Callable[[Scope], str | None]
IP = ipaddress.IPv4Address | ipaddress.IPv6Address


def header_value(scope: Scope, name: str) -> str | None:
    target = name.lower().encode("latin-1")
    values = [v for k, v in scope.get("headers", ()) if k == target]
    return b", ".join(values).decode("latin-1") if values else None


def _ip(value: str) -> IP | None:
    try:
        a = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    return a.ipv4_mapped if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped else a


def _bucket(a: IP) -> str:
    return f"{ipaddress.ip_network(f'{a}/64', strict=False).network_address}/64" if a.version == 6 else str(a)


def _hash(value: str) -> str:
    return hashlib.blake2b(value.encode("utf-8", "replace"), digest_size=16).hexdigest()


class ClientIP:
    def __init__(self, trusted_proxies: Iterable[str] = (), header: str = "x-forwarded-for") -> None:
        try:
            self._trusted = tuple(ipaddress.ip_network(p, strict=False) for p in trusted_proxies)
        except ValueError as exc:
            raise ConfigError(f"invalid trusted proxy: {exc}") from exc
        self._header = header

    def _is_trusted(self, a: IP) -> bool:
        return any(a in n for n in self._trusted)

    def __call__(self, scope: Scope) -> str:
        client = scope.get("client")
        if not client:
            return "unknown"
        peer = _ip(str(client[0]))
        if peer is None:
            return str(client[0])
        if self._trusted and self._is_trusted(peer):
            for part in reversed((header_value(scope, self._header) or "").split(",")):
                hop = _ip(part)
                if hop is None:
                    break
                if not self._is_trusted(hop):
                    return _bucket(hop)
        return _bucket(peer)


def ip_key(resolver: ClientIP | None = None) -> KeyFunc:
    resolve = resolver or ClientIP()
    return lambda scope: f"ip:{resolve(scope)}"


def header_key(name: str) -> KeyFunc:
    def key(scope: Scope) -> str | None:
        value = header_value(scope, name)
        return f"h:{name.lower()}:{_hash(value)}" if value else None
    return key


def path_key() -> KeyFunc:
    return lambda scope: f"path:{_hash(str(scope.get('path', '')))}"


def global_key() -> KeyFunc:
    return lambda scope: "global"


def parse_key_spec(spec: str, resolver: ClientIP) -> KeyFunc:
    if spec == "ip":
        return ip_key(resolver)
    if spec == "global":
        return global_key()
    if spec == "path":
        return path_key()
    if spec.startswith("header:") and len(spec) > 7:
        return header_key(spec[7:])
    raise ConfigError(f"unknown key spec {spec!r}; use ip, global, path or header:<Name>")

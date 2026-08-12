from __future__ import annotations

from pathlib import Path
from typing import IO, Iterable
from urllib.parse import urlsplit

try:
    import fcntl
except ImportError:  # pragma: no cover - Linux production path has fcntl
    fcntl = None


class ReplicaLockError(RuntimeError):
    pass


def acquire_sqlite_replica_lock(data_root: Path, *, enabled: bool) -> IO[str] | None:
    """Hold a non-blocking filesystem lock for the lifetime of a SQLite process.

    Railway/production must not run multiple workers against the same SQLite file.
    Keeping the handle open preserves the lock; callers close it during shutdown.
    """
    if not enabled or fcntl is None:
        return None
    data_root.mkdir(parents=True, exist_ok=True)
    lock_path = data_root / '.barsan-sqlite-single-replica.lock'
    handle = lock_path.open('a+', encoding='utf-8')
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise ReplicaLockError('SQLite single-replica lock is already held by another Barsan process.') from exc
    handle.seek(0)
    handle.truncate(0)
    handle.write('barsan-single-replica\n')
    handle.flush()
    return handle


def release_sqlite_replica_lock(handle: IO[str] | None) -> None:
    if handle is None:
        return
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def canonical_origin(value: str | None) -> str:
    """Return a strict canonical HTTP(S) origin or an empty string.

    The browser Origin header never contains a path, but configured URLs and Referer
    values often do. Canonicalising both sides avoids false negatives caused by a
    trailing slash, case differences, or default ports while still comparing exact
    scheme + host + effective port.
    """
    raw = str(value or '').strip()
    if not raw or raw.lower() == 'null':
        return ''
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ''
    scheme = parsed.scheme.lower()
    if scheme not in {'http', 'https'} or not parsed.hostname:
        return ''
    if parsed.username or parsed.password:
        return ''
    host = parsed.hostname.lower().rstrip('.')
    try:
        port = parsed.port
    except ValueError:
        return ''
    default_port = 443 if scheme == 'https' else 80
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    return f"{scheme}://{host}{f':{port}' if port and port != default_port else ''}"


def _safe_host_header(value: str | None) -> str:
    """Validate a Host/X-Forwarded-Host token before turning it into an origin."""
    raw = str(value or '').split(',', 1)[0].strip()
    if not raw or any(ch in raw for ch in ('/', '\\', '@', ' ', '\t', '\r', '\n')):
        return ''
    # urlsplit needs a scheme in order to parse hostname/port safely.
    try:
        parsed = urlsplit(f'http://{raw}')
        _ = parsed.port
    except ValueError:
        return ''
    if not parsed.hostname:
        return ''
    return raw


def request_origin_candidates(
    *,
    host: str | None,
    scheme: str | None,
    forwarded_host: str | None = None,
    forwarded_proto: str | None = None,
    trust_forwarded: bool = False,
    secure_cookie: bool = True,
) -> set[str]:
    """Build same-origin candidates for the *actual* browser-facing request.

    Static PUBLIC_BASE_URL cannot cover Railway custom domains or a domain changed
    after deployment. The request Host is therefore authoritative for same-origin
    browser traffic. Forwarded host/proto are considered only in a known proxy
    runtime (Railway), preventing arbitrary clients from expanding the allow-list.
    """
    hosts: set[str] = set()
    direct_host = _safe_host_header(host)
    if direct_host:
        hosts.add(direct_host)
    if trust_forwarded:
        proxy_host = _safe_host_header(forwarded_host)
        if proxy_host:
            hosts.add(proxy_host)

    schemes: set[str] = set()
    direct_scheme = str(scheme or '').strip().lower()
    if direct_scheme in {'http', 'https'}:
        schemes.add(direct_scheme)
    if trust_forwarded:
        proxy_scheme = str(forwarded_proto or '').split(',', 1)[0].strip().lower()
        if proxy_scheme in {'http', 'https'}:
            schemes.add(proxy_scheme)
    # Production cookies are Secure, so a browser that sent barsan_token is HTTPS
    # even if the app server sees the reverse-proxy hop as HTTP.
    if secure_cookie:
        schemes.add('https')

    result: set[str] = set()
    for host_value in hosts:
        for scheme_value in schemes:
            origin = canonical_origin(f'{scheme_value}://{host_value}')
            if origin:
                result.add(origin)
    return result


def same_origin_allowed(
    origin: str | None,
    referer: str | None,
    allowed_origins: Iterable[str],
    *,
    request_origins: Iterable[str] = (),
) -> bool:
    """Validate cookie-authenticated browser mutations against exact origins.

    `allowed_origins` covers configured/public URLs. `request_origins` covers the
    browser-facing Host of this request, which is required for Railway custom domains
    and domain rotations. Both collections are canonicalised; wildcard matching is
    deliberately unsupported.
    """
    allowed = {
        canonical
        for value in (*tuple(allowed_origins), *tuple(request_origins))
        if (canonical := canonical_origin(value))
    }
    candidate = canonical_origin(origin)
    if candidate:
        return candidate in allowed
    ref = canonical_origin(referer)
    if ref:
        return ref in allowed
    return False

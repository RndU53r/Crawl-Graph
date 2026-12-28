"""The only module that opens network connections."""
import base64
import http.client
import os
import re
import socket
import ssl
import threading
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urljoin, urlsplit

from .. import __version__
from ..errors import LinkGraphError
from ..model import Limits
from .guard import Guard, is_public

USER_AGENT = f"link-graph/{__version__} (user-directed reader)"
_LOGIN_SEGMENTS = {"login", "signin", "sign-in", "sso", "auth"}
_REDIRECTS = {301, 302, 303, 307, 308}
_RETRY_WAITS = (2, 8)
_HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9_-]{1,63}\.)+[a-z0-9-]{2,63}")
_INTERNAL_SUFFIXES = (".internal", ".local", ".localhost", ".localdomain", ".corp", ".lan",
                      ".intranet", ".home.arpa")


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str
    redirects: tuple[str, ...] = ()
    truncated: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self):
        self.sock = socket.create_connection((self._address, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connect to the checked address while TLS verifies the original host name."""

    def __init__(self, host, port, address, timeout, context):
        super().__init__(host, port, timeout=timeout, context=context)
        self._address = address
        self._tls = context

    def connect(self):
        raw = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)


def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def proxy_for(scheme: str, host: str) -> str | None:
    """The proxy the environment asks for, unless NO_PROXY matches."""
    value = os.environ.get(f"{scheme.upper()}_PROXY") or os.environ.get(f"{scheme}_proxy")
    if not value:
        return None
    for entry in (os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "").split(","):
        entry = entry.strip().lstrip(".").split(":")[0].lower()
        if entry == "*" or (entry and (host == entry or host.endswith("." + entry))):
            return None
    return value if "://" in value else "http://" + value


class Client:
    def __init__(self, limits: Limits | None = None, guard: Guard | None = None,
                 sleep: Callable[[float], None] = time.sleep, context: ssl.SSLContext | None = None):
        self.limits = limits or Limits()
        self.guard = guard or Guard()
        self.sleep = sleep
        self.context = context or tls_context()

    def get(self, url: str, *, max_bytes: int | Callable[[str], int],
            headers: dict[str, str] | None = None,
            before_hop: Callable[[str], None] | None = None) -> Response:
        """GET ``url``, following checked redirects. Retries timeouts, 429 and 5xx."""
        for attempt in range(self.limits.tries):
            last = attempt + 1 >= self.limits.tries
            wait = _RETRY_WAITS[min(attempt, len(_RETRY_WAITS) - 1)]
            try:
                response = self._follow(url, max_bytes, headers or {}, before_hop)
            except LinkGraphError as exc:
                if exc.code != "timeout" or last:
                    raise
            else:
                if response.status != 429 and response.status < 500:
                    return response
                retry_after = response.headers.get("retry-after", "")
                if re.fullmatch(r"\d{1,6}", retry_after):
                    wait = int(retry_after)
                if response.status == 429 and (last or wait > self.limits.max_retry_after):
                    raise LinkGraphError("rate_limited", "The site asks us to slow down", True)
                if last or wait > self.limits.max_retry_after:
                    return response
            self.sleep(wait)
        raise LinkGraphError("connection_error", "No attempt was allowed")

    def _follow(self, url, max_bytes, headers, before_hop) -> Response:
        redirects: list[str] = []
        warnings: set[str] = set()
        current = url
        deadline = time.monotonic() + self.limits.total_timeout
        while True:
            if before_hop:
                before_hop(current)
            limit = max_bytes(current) if callable(max_bytes) else max_bytes
            response = self._once(current, limit, headers, deadline, warnings)
            if response.status not in _REDIRECTS or "location" not in response.headers:
                response.final_url = current
                response.redirects = tuple(redirects)
                response.warnings = tuple(sorted(warnings))
                return response
            if len(redirects) >= self.limits.max_redirects:
                raise LinkGraphError("too_many_redirects", "Too many redirects")
            try:
                following = urljoin(current, response.headers["location"].strip())
                split = urlsplit(following)
            except ValueError as exc:
                raise LinkGraphError("connection_error", "The redirect is not a URL") from exc
            if urlsplit(current).scheme.lower() == "https" and split.scheme.lower() == "http":
                raise LinkGraphError("insecure_redirect", "Refused a redirect from https to http")
            self.guard.check_url(following)
            segments = {s.lower() for s in split.path.split("/")}
            if segments & _LOGIN_SEGMENTS and not _is_login(url):
                raise LinkGraphError("login_redirect", "The page redirects to a sign-in page")
            redirects.append(following)
            current = following

    def _connect(self, scheme, host, port, warnings) -> tuple[http.client.HTTPConnection, str, dict]:
        """A connection, the request target prefix and extra headers."""
        proxy = proxy_for(scheme, host)
        timeout = self.limits.connect_timeout
        if proxy is None:
            address = self.guard.checked_addresses(host, port)[0]
            if scheme == "https":
                return _PinnedHTTPS(host, port, address, timeout, self.context), "", {}
            return _PinnedHTTP(host, port, address, timeout), "", {}
        self._check_behind_proxy(host, port)
        warnings.add("proxy_used")
        split = urlsplit(proxy)
        if split.scheme.lower() != "http":
            raise LinkGraphError("network_blocked", "Only http:// proxies are supported")
        extra = {}
        if split.username:
            raw = f"{unquote(split.username)}:{unquote(split.password or '')}".encode()
            extra["Proxy-Authorization"] = "Basic " + base64.b64encode(raw).decode()
        netloc = f"[{host}]" if ":" in host else host
        if scheme == "https":
            connection = http.client.HTTPSConnection(
                split.hostname, split.port or 3128, timeout=timeout, context=self.context)
            connection.set_tunnel(host, port, extra)
            return connection, "", {}
        connection = http.client.HTTPConnection(split.hostname, split.port or 3128, timeout=timeout)
        return connection, f"http://{netloc}:{port}", extra

    def _check_behind_proxy(self, host: str, port: int) -> None:
        """The proxy resolves names, so refuse what is visibly private from here.

        A name that only the proxy can resolve is allowed (cloud sandboxes work that way),
        unless it looks internal. See the threat model, residual risk 3.
        """
        refused = LinkGraphError("private_address", f"{host} is not a public address")
        if host == "localhost" or host.endswith(_INTERNAL_SUFFIXES):
            raise refused
        try:
            addresses = self.guard.resolve(host, port)
        except LinkGraphError:
            addresses = []
        if addresses:
            if any(not self.guard.allows(host, a) for a in addresses):
                raise refused
            return
        try:
            public = is_public(host)
        except ValueError:                     # a name, not an address
            public = bool(_HOSTNAME.fullmatch(host)) and not host.rsplit(".", 1)[-1].isdigit()
        if not public:
            raise refused

    def _once(self, url, limit, headers, deadline, warnings) -> Response:
        scheme, host, port = self.guard.check_url(url)
        split = urlsplit(url)
        target = quote(split.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if split.query:
            target += "?" + quote(split.query, safe="/%:@!$&'()*+,;=-._~?[]")
        connection, prefix, extra = self._connect(scheme, host, port, warnings)
        sent = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", "Connection": "close",
                **headers, **extra}
        expired = threading.Event()
        timer = None
        try:
            connection.connect()
            sock = connection.sock
            sock.settimeout(self.limits.read_timeout)

            def abort():
                expired.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            # Bounds the whole request, including headers that trickle in.
            timer = threading.Timer(max(0.01, deadline - time.monotonic()), abort)
            timer.daemon = True
            timer.start()
            connection.request("GET", prefix + target, headers=sent)
            reply = connection.getresponse()
            reply_headers = {k.lower(): v for k, v in reply.getheaders()}
            body, truncated = self._read(reply, reply_headers, limit, deadline)
            if expired.is_set():
                raise LinkGraphError("timeout", "The request took too long", True)
            return Response(reply.status, reply_headers, body, url, truncated=truncated)
        except LinkGraphError:
            raise
        except TimeoutError as exc:
            raise LinkGraphError("timeout", "The request took too long", True) from exc
        except (ssl.SSLError, ssl.CertificateError) as exc:
            code = "timeout" if expired.is_set() else "tls_error"
            raise LinkGraphError(code, "The secure connection failed") from exc
        except (OSError, http.client.HTTPException, ValueError, zlib.error) as exc:
            if expired.is_set():
                raise LinkGraphError("timeout", "The request took too long", True) from exc
            if "Tunnel connection failed: 403" in str(exc):
                raise LinkGraphError("network_blocked", "The proxy refuses this site") from exc
            raise LinkGraphError("connection_error", "The connection failed", True) from exc
        finally:
            if timer:
                timer.cancel()
            connection.close()

    def _read(self, reply, headers, limit, deadline) -> tuple[bytes, bool]:
        """Read and decompress in chunks, never holding more than ``limit`` bytes."""
        encoding = headers.get("content-encoding", "").strip().lower()
        if encoding in ("", "identity"):
            unzip = None
        elif encoding in ("gzip", "x-gzip"):
            unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
        else:
            raise LinkGraphError("parse_error", "Unsupported content encoding")
        out = bytearray()
        while True:
            if time.monotonic() > deadline:
                raise LinkGraphError("timeout", "The request took too long", True)
            chunk = reply.read1(65536)
            if not chunk:
                break
            while chunk:
                if unzip is None:
                    out += chunk
                    chunk = b""
                else:
                    out += unzip.decompress(chunk, limit + 1 - len(out))
                    chunk = unzip.unconsumed_tail
                    if unzip.eof:
                        chunk = b""
                if len(out) > limit:
                    return bytes(out[:limit]), True
            if unzip is not None and unzip.eof:
                break
        if unzip is None:
            declared = headers.get("content-length", "")
            short = declared.isdigit() and len(out) < int(declared)
        else:
            short = not unzip.eof
        return bytes(out), short


def _is_login(url: str) -> bool:
    return bool({s.lower() for s in urlsplit(url).path.split("/")} & _LOGIN_SEGMENTS)

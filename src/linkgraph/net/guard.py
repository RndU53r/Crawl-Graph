"""Which addresses may be contacted. Checked before every connection and every redirect."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from ..errors import LinkGraphError
from ..urls import ascii_host

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V4_COMPAT = ipaddress.ip_network("::/96")
_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")
_NAME = re.compile(r"(?=.{1,253}$)([a-z0-9_-]{1,63}\.)+[a-z0-9-]{2,63}")
_HOST_CHARS = re.compile(r"[a-z0-9_.-]+|[0-9a-f:.]+")
_INTERNAL_SUFFIXES = (".internal", ".local", ".localhost", ".localdomain", ".corp", ".lan",
                      ".intranet", ".home.arpa")


def _refused(message: str) -> LinkGraphError:
    return LinkGraphError("private_address", message)


def is_public(address: str) -> bool:
    """True only for a global unicast address, after unwrapping any IPv4 hidden inside IPv6."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if ip.version == 6:
        if ip in _NAT64:
            inner = [ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)]
        elif ip.ipv4_mapped:
            inner = [ip.ipv4_mapped]
        elif ip.sixtofour:
            inner = [ip.sixtofour]
        elif ip.teredo:
            inner = list(ip.teredo)
        elif ip in _V4_COMPAT:
            return False
        else:
            inner = []
        if inner:
            return all(is_public(str(v4)) for v4 in inner)
        if ip not in _GLOBAL_UNICAST:      # an allow-list: older Pythons miss fec0:: and others
            return False
    return ip.is_global and not ip.is_multicast


class Guard:
    """Address policy. Tests pass their own instance; nothing at run time can switch it off."""

    def resolve(self, host: str, port: int) -> list[str]:
        try:
            found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as exc:
            raise LinkGraphError("dns_error", f"Cannot resolve {host}", retryable=True) from exc
        return [item[4][0] for item in found]

    def allows(self, host: str, address: str) -> bool:
        return is_public(address)

    def allows_port(self, port: int) -> bool:
        return port in (80, 443) or 1024 <= port <= 65535

    def checked_addresses(self, host: str, port: int) -> list[str]:
        """Resolve and refuse if **any** answer is not public."""
        addresses = self.resolve(host, port)
        if not addresses:
            raise LinkGraphError("dns_error", f"Cannot resolve {host}", retryable=True)
        for address in addresses:
            if not self.allows(host, address):
                raise _refused(f"{host} resolves to an address that is not public")
        return addresses

    def check_url(self, url: str) -> tuple[str, str, int]:
        """Return (scheme, host, port) for a URL that is allowed to be requested."""
        try:
            split = urlsplit(url)
            port = split.port
            scheme = split.scheme.lower()
            host = ascii_host((split.hostname or "").rstrip("."))
        except ValueError as exc:
            raise _refused("This address is not a valid web URL") from exc
        if host and not _HOST_CHARS.fullmatch(host):      # no "%", spaces or look-alikes
            raise _refused("This host name is not accepted")
        if scheme not in ("http", "https") or not host:
            raise _refused("Only http and https addresses are read")
        if split.username is not None or split.password is not None:
            raise _refused("Addresses with credentials are refused")
        port = port or (443 if scheme == "https" else 80)
        if not self.allows_port(port):
            raise _refused(f"Port {port} is not allowed")
        return scheme, host, port

    def check_behind_proxy(self, host: str, port: int) -> None:
        """The proxy resolves names, so refuse what is visibly private from here.

        A name that only the proxy can resolve is allowed (cloud sandboxes work that way),
        unless it looks internal. See the threat model, residual risk 3.
        """
        refused = _refused(f"{host} is not a public address")
        if host == "localhost" or host.endswith(_INTERNAL_SUFFIXES):
            raise refused
        try:
            addresses = self.resolve(host, port)
        except LinkGraphError:
            addresses = []
        if addresses:
            if any(not self.allows(host, a) for a in addresses):
                raise refused
            return
        try:
            public = is_public(host)
        except ValueError:                     # a name, not an address
            public = bool(_NAME.fullmatch(host)) and not host.rsplit(".", 1)[-1].isdigit()
        if not public:
            raise refused

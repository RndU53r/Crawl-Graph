"""URL identity: when two addresses mean the same page, and what is safe to show."""
import hashlib
import re
import unicodedata
from urllib.parse import quote, unquote_plus, urlsplit, urlunsplit

TRACKING = frozenset({"gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "igshid"})  # plus utm_*
_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_HOST = re.compile(r"[a-z0-9_.-]+|[0-9a-f:.]+(%[a-z0-9_.-]+)?")
_SECRET_NAMES = frozenset({"token", "key", "sig", "signature", "secret", "code", "session",
                           "access_token", "api_key", "apikey", "auth", "password", "passwd",
                           "pwd", "jwt", "sessionid", "awsaccesskeyid", "googleaccessid"})


def _percent(text: str, safe: str) -> str:
    """Unify percent-encoding. Applying this twice gives the same result as once."""
    def fix(match):
        char = chr(int(match[1], 16))
        return char if char in _UNRESERVED else "%" + match[1].upper()

    text = re.sub(r"%(?![0-9a-fA-F]{2})", "%25", text)
    return quote(re.sub(r"%([0-9a-fA-F]{2})", fix, text), safe=safe + "%")


def _remove_dots(path: str) -> str:
    out, parts = [], path.split("/")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == ".":
            if last:
                out.append("")
        elif part == "..":
            if len(out) > 1:
                out.pop()
            if last:
                out.append("")
        else:
            out.append(part)
    return "/".join(out) or "/"


def ascii_host(host: str) -> str:
    """Return the ASCII form of a host name, refusing names that change on the way."""
    if ":" in host:
        return host
    try:
        encoded = host.encode("idna").decode("ascii")
        # "faß.de" would silently become "fass.de", a different site.
        if not host.isascii() and encoded.encode("ascii").decode("idna") != host:
            raise ValueError("bad_host")
    except UnicodeError:
        raise ValueError("bad_host") from None
    return encoded


def _param_name(param: str) -> str:
    return param.split("=", 1)[0]


def normalize_url(url: str) -> str:
    """Return the identity key of a web URL. Raises ValueError(reason_code)."""
    split = urlsplit(url.strip())
    scheme = split.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("unsupported_scheme")
    if split.username is not None or split.password is not None:
        raise ValueError("credentials_in_url")
    host = (split.hostname or "").rstrip(".")
    if not host:
        raise ValueError("no_host")
    host = ascii_host(host)
    if not _HOST.fullmatch(host):
        raise ValueError("bad_host")
    try:
        port = split.port
    except ValueError:
        raise ValueError("bad_port") from None
    netloc = f"[{host}]" if ":" in host else host
    if port not in (None, {"http": 80, "https": 443}[scheme]):
        netloc += f":{port}"
    path = _remove_dots(_percent(split.path or "/", "/:@!$&'()*+,;="))
    # Encode first, so an escaped tracking name such as %75tm_source is still recognised.
    params = [_percent(p, "=/?:@!$'()*+,;") for p in split.query.split("&") if p]
    params = [p for p in params
              if _param_name(p).lower() not in TRACKING and not p.lower().startswith("utm_")]
    query = "&".join(sorted(params, key=_param_name))
    fragment = split.fragment if split.fragment.startswith(("/", "!/")) else ""
    return urlunsplit((scheme, netloc, path, query, fragment))


def node_id(key: str) -> str:
    return "n_" + hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def source_id(kind: str, root_ref: str) -> str:
    data = f"{kind}|{root_ref}".encode("utf-8", "surrogatepass")
    return "s_" + hashlib.sha256(data).hexdigest()[:16]


def file_key(source: str, relpath: str) -> str:
    return f"file:{source}/{unicodedata.normalize('NFC', relpath)}"


def origin_of(url: str) -> str:
    """scheme://host[:port] of a normalized URL."""
    split = urlsplit(url)
    return f"{split.scheme}://{split.netloc}"


def host_of(url: str) -> str:
    return urlsplit(url).hostname or ""


def same_site(a: str, b: str) -> bool:
    """Compare whole host labels, so notexample.com is not part of example.com."""
    a, b = a.lower().rstrip("."), b.lower().rstrip(".")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def _is_secret(name: str) -> bool:
    # Decode first: "%74oken" names the same parameter as "token".
    name = unquote_plus(name).strip().lower()
    return (name in _SECRET_NAMES or name.startswith(("x-amz-", "x-goog-"))
            or name.endswith(("_token", "_key", "_secret", "_password", "-signature")))


def _clean(query: str) -> str:
    return "&".join(p for p in query.split("&") if not _is_secret(_param_name(p)))


def redact_url(url: str) -> str:
    """Remove secret-looking parameters and any credentials before showing a URL.

    Applies to any scheme and to relative references; a plain path comes back unchanged.
    """
    try:
        split = urlsplit(url)
    except ValueError:
        return ""
    netloc = split.netloc.rsplit("@", 1)[-1]
    query = _clean(split.query)
    # "#access_token=..." and single-page-app routes such as "#/reset?token=..."
    route, mark, after = split.fragment.partition("?")
    if mark:
        fragment = _clean(route) + ("?" + _clean(after) if _clean(after) else "")
    else:
        fragment = _clean(route)
    if (netloc, query, fragment) == (split.netloc, split.query, split.fragment):
        return url
    return urlunsplit((split.scheme, netloc, split.path, query, fragment))

"""Expected failures and their reason codes."""

FAILED = frozenset({
    "timeout", "dns_error", "tls_error", "connection_error", "http_4xx", "http_5xx",
    "rate_limited", "too_many_redirects", "parse_error", "git_error", "not_found",
})
BLOCKED = frozenset({
    "robots_blocked", "robots_unreachable", "private_address", "forbidden", "network_blocked",
    "insecure_redirect",
})
NEEDS_LOGIN = frozenset({"http_401", "login_redirect", "login_form"})
SKIPPED = frozenset({
    "too_large", "unsupported_type", "secret_file", "secret_content", "ignored_by_rule",
    "outside_root", "action_link", "trap_pattern",
})


def status_for(code: str) -> str:
    """Return the node status that goes with a reason code."""
    if code in BLOCKED:
        return "blocked"
    if code in NEEDS_LOGIN:
        return "needs_login"
    if code in SKIPPED:
        return "skipped"
    return "failed"


class LinkGraphError(Exception):
    """A failure the program expects and reports. Anything else is a bug."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

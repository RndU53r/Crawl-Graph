import ast

import pytest
from conftest import ROOT

from linkgraph.errors import LinkGraphError
from linkgraph.net.guard import Guard, is_public


@pytest.mark.parametrize("host", [
    "localhost", "169.254.169.254", "10.0.0.1", "0x7f.1", "2130706433", "::ffff:127.0.0.1",
    "64:ff9b::7f00:1", "64:ff9b:1::7f00:1", "::7f00:1", "::1", "::", "0.0.0.0", "100.64.0.1",
    "192.168.1.1", "172.16.0.1", "224.0.0.1", "ff02::1", "fe80::1", "fc00::1",
    "2002:7f00:1::", "2001:0:4136:e378:8000:63bf:80ff:fffe", "fec0::1", "::ffff:0:7f00:1"])
def test_private_forms_are_refused(host):
    with pytest.raises(LinkGraphError) as caught:
        Guard().checked_addresses(host, 80)
    assert caught.value.code in ("private_address", "dns_error")


@pytest.mark.parametrize("address", ["fec0::1", "::ffff:0:7f00:1", "64:ff9b:1::1", "64:ff9b::7f00:1",
                                     "::7f00:1", "100.64.0.1", "224.0.0.1"])
def test_is_public_refuses(address):
    assert not is_public(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "2606:4700::1", "64:ff9b::5db8:d822"])
def test_public_addresses_pass(address):
    assert is_public(address)


def test_one_private_answer_refuses_the_name():
    class Mixed(Guard):
        def resolve(self, host, port):
            return ["93.184.216.34", "10.0.0.1"]

    with pytest.raises(LinkGraphError):
        Mixed().checked_addresses("example.com", 80)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://e.com/", "http://user:pw@e.com/", "http://e.com:22/",
    "http://e.com:99999/", "http:///x"])
def test_urls_that_may_not_be_requested(url):
    with pytest.raises(LinkGraphError):
        Guard().check_url(url)


def test_only_the_net_package_opens_connections():
    banned = {"socket", "ssl", "http", "urllib.request"}
    allowed = {"net/client.py", "net/guard.py"}
    package = ROOT / "src" / "linkgraph"
    for path in package.rglob("*.py"):
        relative = path.relative_to(package).as_posix()
        if relative in allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                assert name not in banned and top not in {"socket", "ssl", "http"}, \
                    f"{relative} imports {name}"

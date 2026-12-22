from urllib.request import ProxyHandler

import pytest

from aptivi.runtime.network import build_proxy_opener, parse_proxy


def test_proxy_credentials_and_direct_transport_are_isolated(monkeypatch):
    monkeypatch.setenv("https_proxy", "http://ambient.invalid:8080")
    proxy = parse_proxy("proxy.invalid:8080:user@host:pass#word")
    assert proxy["url"] == "http://user%40host:pass%23word@proxy.invalid:8080"
    assert proxy["playwright"]["username"] == "user@host"
    assert proxy["playwright"]["password"] == "pass#word"
    proxied = build_proxy_opener(proxy)
    direct = build_proxy_opener(None)

    assert any(
        isinstance(handler, ProxyHandler) and handler.proxies.get("https") == proxy["url"]
        for handler in proxied.handlers
    )
    assert not any(
        isinstance(handler, ProxyHandler) and handler.proxies
        for handler in direct.handlers
    )


@pytest.mark.parametrize("value", ["proxy:0", "proxy:abc:user:secret", "proxy:65536", ""])
def test_invalid_proxy_message_contains_no_credentials(value):
    with pytest.raises(ValueError, match="Expected proxy host:port") as exc:
        parse_proxy(value)

    assert "secret" not in str(exc.value)

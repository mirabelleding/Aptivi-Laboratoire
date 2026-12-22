from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener


def parse_proxy(proxy_str: str | None) -> dict | None:
    if proxy_str is None:
        return None

    parts = proxy_str.split(":")

    if (
        len(parts) not in (2, 4)
        or not all(parts)
        or not parts[1].isdigit()
        or not 1 <= int(parts[1]) <= 65535
        or any(character.isspace() for character in parts[0])
        or any(character in parts[0] for character in "/@?#")
    ):
        raise ValueError("Expected proxy host:port or host:port:user:pass")

    host, port = parts[:2]
    address = f"{host}:{port}"
    credentials = {}

    if len(parts) == 4:
        user, password = parts[2:]
        credentials = {"username": user, "password": password}
        address = f"{quote(user, safe='')}:{quote(password, safe='')}@{address}"

    return {
        "jobspy": address,
        "url": f"http://{address}",
        "playwright": {
            "server": f"http://{host}:{port}",
            **credentials,
        },
    }


def build_proxy_opener(proxy: dict | None):
    proxies = (
        {"http": proxy["url"], "https": proxy["url"]}
        if proxy is not None
        else {}
    )

    return build_opener(ProxyHandler(proxies))

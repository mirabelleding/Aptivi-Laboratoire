from html import unescape

from bs4 import BeautifulSoup


def parse_html(content: str, *, escaped: bool = False) -> str:
    return BeautifulSoup(
        unescape(content) if escaped else content,
        "html.parser",
    ).get_text("\n", strip=True)

import re

from bs4 import BeautifulSoup

_ALLOWED_ATTRS = {
    "id",
    "href",
    "data-testid",
    "data-id",
    "data-type",
    "data-slug",
    "role",
    "aria-label",
    "aria-labelledby",
    "type",
    "name",
    "for",
}


_ALLOWED_PREFIXES = ("data-", "aria-")


_UTILITY_CLASS_RE = re.compile(
    r"^("
    r"[a-z]{1,2}-\d+|"
    r"[a-z]{1,3}-[a-z]{1,3}-\d+|"
    r"col-\d+|"
    r"d-\w+|"
    r"align-\w+|justify-\w+|"
    r"flex-\w+|order-\d+|"
    r"text-\w+|font-\w+|"
    r"bg-\w+|border-\w+|"
    r"rounded-?\w*|shadow-?\w*|"
    r"w-\d+|h-\d+|"
    r"position-\w+|overflow-\w+|"
    r"float-\w+|clearfix|"
    r"visible-\w+|invisible|"
    r"sr-only|"
    r"css-[a-z0-9]+|"
    r"sc-[a-zA-Z]+|"
    r"sc-[a-f0-9]+-\d+"
    r")$"
)


def clean_card_html(html: str) -> str:
    """Strip layout noise from card HTML, keep only what the LLM needs for selectors."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(True):
        new_attrs: dict = {}

        for attr, val in list(tag.attrs.items()):
            if (
                attr in _ALLOWED_ATTRS
                or any(
                    attr.startswith(p)
                    for p in _ALLOWED_PREFIXES
                )
            ):
                new_attrs[attr] = val

            elif attr == "class":
                classes = (
                    val
                    if isinstance(val, list)
                    else val.split()
                )

                kept = [
                    c
                    for c in classes
                    if not _UTILITY_CLASS_RE.match(c)
                ]

                if kept:
                    new_attrs["class"] = kept
        tag.attrs = new_attrs

    return str(soup)


def clean_page_html(html: str, max_chars: int = 150_000) -> str:
    """Strip full page HTML to essential structure for LLM card detection."""
    soup = BeautifulSoup(html, "html.parser")

    main = soup.find("main") or soup.find(attrs={"role": "main"})

    if main and len(str(main)) > 1000:
        soup = BeautifulSoup(
            str(main),
            "html.parser",
        )

    for tag in soup.find_all([
        "script",
        "style",
        "svg",
        "noscript",
        "iframe",
        "link",
        "meta",
        "head",
        "footer",
        "nav",
    ]):
        tag.decompose()

    for tag in soup.find_all(True):
        new_attrs: dict = {}

        for attr, val in list(tag.attrs.items()):
            if (
                attr in _ALLOWED_ATTRS
                or any(
                    attr.startswith(p)
                    for p in _ALLOWED_PREFIXES
                )
            ):
                new_attrs[attr] = val

            elif attr == "class":
                classes = (
                    val
                    if isinstance(val, list)
                    else val.split()
                )

                kept = [
                    c
                    for c in classes
                    if not _UTILITY_CLASS_RE.match(c)
                ]

                if kept:
                    new_attrs["class"] = kept
        tag.attrs = new_attrs

    for tag in soup.find_all(True):
        if (
            not tag.get_text(strip=True)
            and not tag.find("img")
            and not tag.find("a")
        ):
            tag.decompose()

    result = str(soup)

    if len(result) > max_chars:
        result = result[:max_chars] + "\n<!-- TRUNCATED -->"

    return result

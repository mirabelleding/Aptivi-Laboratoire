from rich.console import Console
from rich.text import Text
from rich.theme import Theme

CLI_PALETTE = {
    "header.file": "bold #af87ff",
    "header.section": "dim",
    "prompt.choices": "bold #F493C2",
    "prompt.default": "bold #5bd5f3",
}

console = Console(theme=Theme(CLI_PALETTE))


def console_file_header(title: str) -> None:
    console.rule(
        Text(title, style="header.file"),
        style="header.file",
        characters="═",
    )


def console_section_header(title: str) -> None:
    console.rule(
        Text(
            f"──── {title}",
            style="header.section",
        ),
        style="header.section",
        characters="─",
        align="left",
    )
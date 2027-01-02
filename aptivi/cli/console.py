import click
from rich.console import Console
from rich.errors import StyleSyntaxError
from rich.live import Live
from rich.panel import Panel
from rich.style import Style
from rich.text import Text
from rich.theme import Theme

CLI_PALETTE = {
    # Command
    'header.command': 'bold #C3A5FF',
    'header.border': '#80649E',

    # Configuration
    'config.file': 'bold #A584E7',
    'config.section': '#A7A8BA',

    # Navigation
    'menu.selected': 'bold #FF87AF',
    'menu.key': 'bold #94DBFF',
    'menu.hint': '#A7A8BA',

    # Syntax
    'syntax.keyword': 'bold #F0A6CA',
    'syntax.variable': '#C3A5FF',
    'syntax.operator': '#E6E6E6',
    'syntax.path': '#94DBFF',

    # Prompts
    'prompt.choices': 'bold #FF87AF',
    'prompt.default': '#94DBFF',
    'prompt.current': '#86DFCF',
    'prompt.required': '#FFB98E',

    # General
    'path': "#B6D5E4",
    'warning': '#FF9785',
    'success': 'bold #6FE28C',
    'text': '#E6E6E6',
}

GRADIENT = (
    '#E4C5F6',
    '#E6C3F3',
    '#E8C1EF',
    '#EABFEC',
    '#ECBDE9',
    '#EEBBE5',
    '#F0B9E2',
    '#F3B6DF',
    '#F5B4DC',
    '#F7B2D8',
    '#F9B0D5',
    '#FBAED2',
    '#FDACCE',
    '#FFAACB',
)

for name, style in CLI_PALETTE.items():
    try:
        Style.parse(style)
    except StyleSyntaxError:
        print(name, repr(style))

console = Console(theme=Theme(CLI_PALETTE), style='text')


def gradient_text(text: str) -> Text:
    return Text.assemble(
        *(
            (
                character,
                f'bold {
                    GRADIENT[
                        round(i * (len(GRADIENT) - 1) / max(len(text) - 1, 1))
                    ]
                }',
            )
            for i, character in enumerate(text)
        )
    )


def console_menu(options: tuple[str, ...]) -> int | None:
    if not options:
        return None

    selected = 0

    hints = Text.assemble(
        '\n  ',
        ('↑ ↓', 'menu.key'),
        (' Navigate    ', 'menu.hint'),
        ('Enter', 'menu.key'),
        (' Select    ', 'menu.hint'),
        ('Esc', 'menu.key'),
        (' Exit', 'menu.hint'),
    )

    with Live(
        console=console,
        auto_refresh=False,
        transient=True,
    ) as live:
        while True:
            menu = Text()

            for index, option in enumerate(options):
                if index == selected:
                    menu.append(
                        f'  ❯ {option}\n',
                        style='menu.selected',
                    )
                else:
                    menu.append(f'    {option}\n')

            menu.append_text(hints)
            live.update(menu, refresh=True)

            match click.getchar():
                case '\x1b[A' | '\xe0H':
                    selected = (selected - 1) % len(options)

                case '\x1b[B' | '\xe0P':
                    selected = (selected + 1) % len(options)

                case '\r' | '\n':
                    return selected

                case '\x1b':
                    return None


def console_config_file_header(title: str) -> None:
    console.rule(
        Text(title, style='config.file'),
        style='config.file',
        characters='═',
    )


def console_config_section_header(title: str) -> None:
    console.rule(
        Text(
            f'──── {title}',
            style='config.section',
        ),
        style='config.section',
        characters='─',
        align='left',
    )


def console_command_header(
    title: str,
    description: str,
) -> None:
    content = Text.assemble(
        gradient_text(f'APTIVI  /  {title}'),
        '\n\n',
        description,
    )

    console.print(
        Panel(
            content,
            border_style='header.border',
            padding=(0, 2),
        )
    )
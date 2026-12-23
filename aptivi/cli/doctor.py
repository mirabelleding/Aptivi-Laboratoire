from __future__ import annotations

import typer
from rich import get_console

console = get_console()


def doctor(
    check_boards: bool = typer.Option(
        False,
        "--check-boards",
        help="Probe public ATS boards without modifying jobs.",
    ),
) -> None:
    """Check your setup and diagnose missing requirements."""
    from aptivi.config.environ import load_env
    from aptivi.config.paths import (
        PROFILE_PATH,
        RESUME_PATH,
        RESUME_PDF_PATH,
        SEARCH_CONFIG_PATH,
    )
    load_env()

    ok_mark = "[green]OK[/green]"
    fail_mark = "[red]MISSING[/red]"
    invalid_mark = "[red]INVALID[/red]"
    warn_mark = "[yellow]WARN[/yellow]"

    results: list[tuple[str, str, str]] = []  # (check, status, note)

    # --- Tier 1 checks ---
    # Profile
    if PROFILE_PATH.exists():
        from aptivi.config.loaders import load_profile
        from aptivi.config.schemas import ConfigError

        try:
            load_profile()
            results.append(
                ("profile.json", ok_mark, str(PROFILE_PATH)),
            )

        except ConfigError as exc:
            results.append(
                ("profile.json", invalid_mark, str(exc)),
            )

    else:
        results.append(
            (
                "profile.json",
                fail_mark,
                "Run 'aptivi init' to create",
            ),
        )

    # Resume
    if RESUME_PATH.is_file():
        results.append(("resume.txt", ok_mark, str(RESUME_PATH)))

    elif RESUME_PDF_PATH.exists():
        results.append(
            (
                "resume.txt",
                warn_mark,
                "Only PDF found — supply résumé text for scoring and application",
            ),
        )

    else:
        results.append(
            (
                "resume.txt",
                fail_mark,
                "Run 'aptivi init' to add your resume",
            ),
        )

    if RESUME_PDF_PATH.is_file():
        results.append(
            ("resume.pdf", ok_mark, str(RESUME_PDF_PATH)),
        )

    else:
        results.append(
            (
                "resume.pdf",
                warn_mark,
                "Supply a prepared PDF for application execution",
            ),
        )

    # Search config
    if SEARCH_CONFIG_PATH.exists():
        from aptivi.config.loaders import load_search_config
        from aptivi.config.schemas import ConfigError

        try:
            load_search_config()
            results.append(
                ("searches.yaml", ok_mark, str(SEARCH_CONFIG_PATH)),
            )

        except ConfigError as exc:
            results.append(
                ("searches.yaml", invalid_mark, str(exc)),
            )

    else:
        results.append(
            (
                "searches.yaml",
                warn_mark,
                "Will use example config — run 'aptivi init'",
            ),
        )

    from aptivi.acquisition.discovery.ats.crawler import load_employers
    from aptivi.config.schemas import (
        ConfigError,
        ExecutionSettings,
        validate_config,
    )
    from aptivi.config.settings import DEFAULTS

    try:
        validate_config(
            DEFAULTS,
            ExecutionSettings,
            "execution defaults",
        )
        results.append(("Execution defaults", ok_mark, "Validated"))

    except ConfigError as exc:
        results.append(
            (
                "Execution defaults",
                fail_mark,
                str(exc),
            )
        )

    for provider in ("greenhouse", "lever", "ashby"):
        try:
            count = len(load_employers(provider))
            results.append(
                (
                    f"{provider} registry",
                    ok_mark,
                    f"{count} enabled boards",
                ),
            )

        except ConfigError as exc:
            results.append(
                (f"{provider} registry", fail_mark, str(exc)),
            )

    import os

    from aptivi.runtime.capabilities import TIER_LABELS, assess_capabilities

    report = assess_capabilities()

    for check in (report.preparation, *report.application):
        results.append(
            (check.name, ok_mark if check.available else fail_mark, check.detail),
        )

    if (
        os.getenv("APTIVI_GMAIL_ENABLED", "false").lower()
        == "true"
    ):
        try:
            from aptivi.integrations.gmail_mcp import mailbox_status
            info = mailbox_status()
            status = info.get("status", "gmail_unavailable")
            results.append(
                (
                    "Gmail mailbox",
                    ok_mark if status == "ok" else warn_mark,
                    status,
                )
            )

        except ImportError:
            results.append(
                (
                    "Gmail dependencies",
                    fail_mark,
                    "Install with pip install -e '.[gmail]'",
                )
            )

        except Exception:
            results.append(
                (
                    "Gmail mailbox",
                    warn_mark,
                    "gmail_unavailable",
                ),
            )

    else:
        results.append(
            ("Gmail integration", warn_mark, "Disabled")
        )

    # CapSolver (optional)
    capsolver = os.environ.get("CAPSOLVER_API_KEY")

    if capsolver:
        results.append(
            (
                "CapSolver API key",
                ok_mark,
                "CAPTCHA solving enabled",
            )
        )

    else:
        results.append(
            (
                "CapSolver API key",
                "[dim]optional[/dim]",
                "Set CAPSOLVER_API_KEY in .env for CAPTCHA solving",
            )
        )

    if check_boards:
        from importlib import import_module

        from aptivi.acquisition.discovery.ats.crawler import (
            check_boards as probe_boards,
        )

        for provider in ("greenhouse", "lever", "ashby"):
            try:
                fetch = import_module(
                    f"aptivi.acquisition.discovery.ats.{provider}",
                ).fetch_board

                for board in probe_boards(provider, fetch):
                    results.append(
                        (
                            f"{provider}/{board['board']}",
                            warn_mark if board["error"] else ok_mark,
                            (
                                board["error"]
                                or f"{board['postings']} postings"
                            ),
                        )
                    )

            except Exception as exc:
                results.append(
                    (f"{provider} boards", warn_mark, str(exc)),
                )

    # --- Render results ---
    console.print()
    console.print("[bold]Aptivi Doctor[/bold]\n")

    col_w = max(len(r[0]) for r in results) + 2

    for check, status, note in results:
        pad = " " * (col_w - len(check))
        console.print(f"  {check}{pad}{status}  [dim]{note}[/dim]")

    console.print()

    # Tier summary
    tier = report.tier
    console.print(
        f"[bold]Current tier: Tier {tier} — {TIER_LABELS[tier]}[/bold]",
    )

    if tier == 1:
        console.print(
            "[dim]  → Tier 2 unlocks: scoring (needs an LLM provider)[/dim]",
        )
        console.print(
            '[dim]  → Tier 3 unlocks: auto-apply (needs Claude Code CLI or Codex + '
            'Chrome + Node.js)[/dim]',
        )

    elif tier == 2:
        console.print(
            '[dim]  → Tier 3 unlocks: auto-apply (needs Claude Code CLI or Codex + '
            'Chrome + Node.js)[/dim]',
        )

    console.print()

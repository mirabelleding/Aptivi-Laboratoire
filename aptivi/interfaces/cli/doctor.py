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
    import shutil

    from aptivi.runtime.config.environ import load_env
    from aptivi.runtime.config.paths import (
        PROFILE_PATH,
        RESUME_PATH,
        RESUME_PDF_PATH,
        RESUME_TEX_PATH,
        SEARCH_CONFIG_PATH,
    )
    from aptivi.runtime.config.selection import (
        get_agent_backend_name as get_agent_backend,
    )
    from aptivi.runtime.config.selection import (
        get_llm_provider,
    )
    from aptivi.runtime.infrastructure.browser import get_chrome_path
    from aptivi.runtime.infrastructure.capabilities import (
        codex_login_status,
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
        from aptivi.runtime.config.loaders import load_profile
        from aptivi.runtime.config.schemas import ConfigError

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
    if RESUME_PATH.exists():
        results.append(
            ("resume.txt", ok_mark, str(RESUME_PATH)),
        )

    elif RESUME_TEX_PATH.exists():
        results.append(
            (
                "resume.txt",
                warn_mark,
                "Only LaTeX source found — text is derived automatically",
            ),
        )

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

    if RESUME_TEX_PATH.exists():
        results.append(
            ("resume.tex", ok_mark, str(RESUME_TEX_PATH)),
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
        from aptivi.runtime.config.loaders import load_search_config
        from aptivi.runtime.config.schemas import ConfigError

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

    from aptivi.runtime.config.schemas import (
        ConfigError,
        ExecutionSettings,
        validate_config,
    )
    from aptivi.runtime.config.settings import DEFAULTS
    from aptivi.vacancies.discovery.ats.crawler import load_employers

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

    # jobspy (discovery dep installed separately)
    try:
        import jobspy  # noqa: F401
        results.append(
            (
                "python-jobspy",
                ok_mark,
                "Job board scraping available",
            ),
        )

    except ImportError:
        results.append(
            (
                "python-jobspy",
                warn_mark,
                ('pip install --no-deps python-jobspy && pip install pydantic tls-client '
                'requests markdownify regex'),
            )
        )

    # --- Tier 2 checks ---
    import os
    provider = get_llm_provider()
    model = os.environ.get("LLM_MODEL", "")

    if provider == "gemini":
        results.append(
            (
                "LLM provider",
                ok_mark,
                f"Gemini ({model or 'gemini-2.0-flash'})",
            )
        )

    elif provider == "openai":
        results.append(
            (
                "LLM provider",
                ok_mark,
                f"OpenAI ({model or 'gpt-4o-mini'})",
            )
        )

    elif provider == "local":
        results.append(
            (
                "LLM provider",
                ok_mark,
                f"Local: {os.environ.get('LLM_URL')}",
            )
        )

    elif provider == "codex":
        ok, detail = codex_login_status()

        if ok:
            results.append(
                (
                    "LLM provider",
                    ok_mark,
                    f"Codex ({model or 'gpt-5.4-mini'})",
                )
            )

            results.append(
                ("Codex login", ok_mark, detail)
            )

        else:
            results.append(
                (
                    "LLM provider",
                    fail_mark,
                    "Codex selected but not logged in",
                )
            )

            results.append(
                ("Codex login", fail_mark, detail)
            )

    else:
        results.append(
            (
                "LLM provider",
                fail_mark,
                "Set LLM_PROVIDER in ~/.aptivi/settings/.env (run 'aptivi init')",
            )
        )

    # --- Tier 3 checks ---
    import os

    if (
        os.getenv("APTIVI_GMAIL_ENABLED", "false").lower()
        == "true"
    ):
        try:
            from aptivi.automation.integrations.gmail_mcp import mailbox_status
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

    backend = get_agent_backend()
    results.append(
        ("Agent backend", ok_mark, backend)
    )

    if backend == "codex":
        from aptivi.runtime.infrastructure.capabilities import (
            codex_login_status,
        )
        codex_bin = shutil.which("codex")

        if codex_bin:
            ok, detail = codex_login_status()

            if ok:
                results.append(
                    ("Codex CLI", ok_mark, codex_bin)
                )
                results.append(
                    ("Codex login", ok_mark, detail)
                )

            else:
                results.append(
                    ("Codex CLI", ok_mark, codex_bin)
                )
                results.append(
                    ("Codex login", fail_mark, detail)
                )

        else:
            results.append(
                (
                    "Codex CLI",
                    fail_mark,
                    "Install Codex from https://github.com/openai/codex",
                )
            )

    else:
        claude_bin = shutil.which("claude")

        if claude_bin:
            results.append(
                ("Claude Code CLI", ok_mark, claude_bin)
            )

        else:
            results.append(
                (
                    "Claude Code CLI",
                    fail_mark,
                    "Install from https://claude.ai/code (needed for auto-apply)",
                )
            )

    # Chrome
    try:
        chrome_path = get_chrome_path()
        results.append(
            ("Chrome/Chromium", ok_mark, chrome_path),
        )

    except FileNotFoundError:
        results.append(
            (
                "Chrome/Chromium",
                fail_mark,
                "Install Chrome or set CHROME_PATH env var (needed for auto-apply)",
            )
        )

    # Node.js / npx (for Playwright MCP)
    npx_bin = shutil.which("npx")

    if npx_bin:
        results.append(
            ("Node.js (npx)", ok_mark, npx_bin)
        )

    else:
        results.append(
            (
                "Node.js (npx)",
                fail_mark,
                "Install Node.js 18+ from nodejs.org (needed for auto-apply)",
            )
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

        from aptivi.vacancies.discovery.ats.crawler import (
            check_boards as probe_boards,
        )

        for provider in ("greenhouse", "lever", "ashby"):
            try:
                fetch = import_module(
                    f"aptivi.vacancies.discovery.ats.{provider}",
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
    from aptivi.runtime.infrastructure.capabilities import (
        TIER_LABELS,
        get_tier,
    )
    tier = get_tier()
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

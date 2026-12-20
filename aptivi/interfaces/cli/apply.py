from __future__ import annotations

import logging
from typing import Optional

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi.automation.ai.agents.backends import (
    codex_login_ok,
    get_agent_backend,
)
from aptivi.runtime.config.environ import (
    initialize_environment,
)

console = get_console()


def apply(
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        "-l",
        min=1,
        help="Maximum application attempts. Defaults to unlimited.",
    ),
    workers: int = typer.Option(
        1,
        "--workers",
        "-w",
        help="Number of parallel browser workers.",
    ),
    min_score: int = typer.Option(
        7,
        "--min-score",
        help="Minimum fit score for job selection.",
    ),
    model: Optional[str] = typer.Option(
        None,
        "--model",
        "-m",
        help="Agent model name. Defaults depend on backend.",
    ),
    agent: str = typer.Option(
        "auto",
        "--agent",
        help="Auto-apply backend: auto, claude, or codex.",
    ),
    continuous: bool = typer.Option(
        False,
        "--continuous",
        "-c",
        help="Run forever, polling for new jobs.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview actions without submitting.",
    ),
    headless: bool = typer.Option(
        False,
        "--headless",
        help="Run browsers in headless mode.",
    ),
    show_log: bool = typer.Option(
        False,
        "--show-log",
        help="Display terminal logging output.",
    ),
    url: Optional[str] = typer.Option(
        None,
        "--url",
        help="Apply to a specific job URL.",
    ),
    gen: bool = typer.Option(
        False,
        "--gen",
        help="Generate a private diagnostic prompt with reusable credentials omitted.",
    ),
    mark_applied: Optional[str] = typer.Option(
        None,
        "--mark-applied",
        help="Manually mark a job URL as applied.",
    ),
    mark_failed: Optional[str] = typer.Option(
        None,
        "--mark-failed",
        help="Manually mark a job URL as failed (provide URL).",
    ),
    fail_reason: Optional[str] = typer.Option(
        None,
        "--fail-reason",
        help="Reason for --mark-failed.",
    ),
    reset_failed: bool = typer.Option(
        False,
        "--reset-failed",
        help="Reset all failed jobs for retry.",
    ),
    save_page: bool = typer.Option(
        False,
        "--save-page",
        help="Save the final application review page for diagnostics.",
    ),
) -> None:
    """Launch auto-apply to submit job applications."""
    initialize_environment()

    from aptivi.runtime.config.paths import (
        PROFILE_PATH as _profile_path,
    )
    from aptivi.runtime.config.paths import (
        RESUME_PATH,
        RESUME_PDF_PATH,
        RESUME_TEX_PATH,
    )
    from aptivi.runtime.infrastructure.capabilities import check_tier

    # --- Utility modes (no Chrome/Claude needed) ---

    if mark_applied:
        from aptivi.automation.apply.management import mark_job
        mark_job(mark_applied, "applied")
        console.print(
            f"[green]Marked as applied:[/green] {mark_applied}",
        )

        return

    if mark_failed:
        from aptivi.automation.apply.management import mark_job
        mark_job(mark_failed, "failed", reason=fail_reason)
        console.print(
            f"[yellow]Marked as failed:[/yellow] {mark_failed} ({fail_reason or 'manual'})",
        )

        return

    if reset_failed:
        from aptivi.automation.apply.management import reset_failed as do_reset
        count = do_reset()
        console.print(
            f"[green]Reset {count} failed job(s) for retry.[/green]",
        )

        return

    # --- Full apply mode ---

    import os

    backend = get_agent_backend(
        preferred=agent if agent != "auto" else None,
        model=model,
    )

    os.environ["APTIVI_AGENT"] = backend.name

    # Check 1: Tier 3 required (agent CLI + Chrome)
    check_tier(3, "auto-apply")

    # Check 2: Profile exists
    if not _profile_path.exists():
        console.print(
            "[red]Profile not found.[/red]\n"
            "Run [bold]aptivi init[/bold] to create your profile first."
        )
        raise typer.Exit(code=1)

    from aptivi.runtime.config.loaders import (
        load_profile,
        load_search_config,
    )
    from aptivi.runtime.config.schemas import ConfigError

    try:
        profile = load_profile()

        if any(
            profile.get(key) is None
            for key in (
                "personal",
                "work_authorization",
                "compensation",
            )
        ):
            raise ConfigError(
                'profile.json: auto-apply requires personal, work_authorization and '
                'compensation',
            )
        load_search_config()

    except ConfigError as exc:
        console.print(
            str(exc),
            style="red",
            markup=False,
        )
        raise typer.Exit(code=1) from None

    if not RESUME_PDF_PATH.is_file():
        console.print(
            "[red]Master résumé PDF not found.[/red] "
            "Supply settings/resume.pdf using aptivi init.",
        )
        raise typer.Exit(code=1)

    if not (
        RESUME_PATH.is_file()
        or RESUME_TEX_PATH.is_file()
    ):
        console.print(
            "[red]Master résumé text not found.[/red] "
            "Supply settings/resume.txt or resume.tex using aptivi init.",
        )
        raise typer.Exit(code=1)

    if gen:
        from aptivi.automation.ai.agents.commands import build_manual_command
        from aptivi.automation.apply.management import gen_prompt
        target = url or ""

        if not target:
            console.print(
                "[red]--gen requires --url to specify which job.[/red]",
            )
            raise typer.Exit(code=1)
        prompt_file = gen_prompt(
            target,
            min_score=min_score,
            model=backend.model,
            agent=backend.name,
            dry_run=dry_run,
        )

        if not prompt_file:
            console.print(
                "[red]No matching job found for that URL.[/red]",
            )
            raise typer.Exit(code=1)
        console.print(
            f"[green]Wrote prompt to:[/green] {prompt_file}",
        )
        console.print(
            '[yellow]Portal password omitted; this file still contains personal '
            'data.[/yellow]',
        )
        console.print("\n[bold]Run manually:[/bold]")
        command = build_manual_command(
            agent=backend.name,
            model=backend.model,
            worker_id=0,
            prompt_file=prompt_file,
        )
        console.print(f"  {command}")

        return

    from aptivi.automation.apply.execution.runner import main as apply_main

    if backend.name == "codex":
        ok, detail = codex_login_ok()

        if not ok:
            console.print(
                f"[yellow]Codex login status:[/yellow] {detail}",
            )

    console.print("\n[bold blue]Launching Auto-Apply[/bold blue]")
    console.print(
        f"  Limit:    {'unlimited' if limit is None else limit}",
    )

    console.print(f"  Workers:  {workers}")
    console.print(f"  Backend:  {backend.name}")
    console.print(
        f"  Mode:     {'continuous' if continuous else 'batch'}",
    )

    console.print(f"  Headless: {headless}")
    console.print(f"  Dry run:  {dry_run}")
    console.print(f"  Save page: {save_page}")

    if url:
        console.print(f"  Target:   {url}")
    console.print()

    for handler in logging.getLogger().handlers:
        if isinstance(handler, RichHandler):
            handler.setLevel(
                logging.INFO if show_log else logging.CRITICAL + 1,
            )

    apply_main(
        limit=limit,
        target_url=url,
        min_score=min_score,
        headless=headless,
        model=backend.model,
        dry_run=dry_run,
        continuous=continuous,
        workers=workers,
        agent=backend.name,
        save_page=save_page,
    )

from __future__ import annotations

import logging
from typing import Annotated

import typer
from rich import get_console
from rich.logging import RichHandler

from aptivi.agents.backends import (
    get_agent_backend,
)
from aptivi._cli.options import (
    AgentBackend,
    AgentModel,
    ApplicationDryRun,
    ApplicationLimit,
    Continuous,
    Headless,
    MinimumFitScore,
    SavePage,
    ShowLog,
    TargetURL,
)
from aptivi.config.environ import (
    initialize_environment,
)
from aptivi.config.schemas import ConfigError

console = get_console()


def run_apply(
    limit: ApplicationLimit = None,
    workers: Annotated[int, typer.Option(
        "--workers", "-w",
        min=1,
        help="Number of parallel browser workers.",
    )] = 1,
    min_score: MinimumFitScore = 7,
    model: AgentModel = None,
    agent: AgentBackend = "auto",
    continuous: Continuous = False,
    dry_run: ApplicationDryRun = False,
    headless: Headless = False,
    show_log: ShowLog = False,
    url: TargetURL = None,
    export_prompt: Annotated[bool, typer.Option(
        "--export-prompt",
        help="Export the assembled prompt with known credentials redacted.",
    )] = False,
    mark_applied: Annotated[str | None, typer.Option(
        "--mark-applied",
        help="Manually mark a job URL as applied.",
    )] = None,
    mark_failed: Annotated[str | None, typer.Option(
        "--mark-failed",
        help="Manually mark a job URL as failed.",
    )] = None,
    fail_reason: Annotated[str | None, typer.Option(
        "--fail-reason",
        help="Reason for --mark-failed.",
    )] = None,
    reset_failed: Annotated[bool, typer.Option(
        "--reset-failed",
        help="Reset all failed jobs for retry.",
    )] = False,
    save_page: SavePage = False,
) -> None:
    """Launch auto-apply to submit job applications."""
    if any(
        target is not None and not target.strip()
        for target in (url, mark_applied, mark_failed)
    ):
        raise typer.BadParameter("Job URLs must not be empty.")

    if fail_reason is not None and not mark_failed:
        raise typer.BadParameter("--fail-reason requires --mark-failed.")

    if sum((
        export_prompt, bool(mark_applied), bool(mark_failed), reset_failed,
    )) > 1:
        raise typer.BadParameter("Select only one application utility.")

    if export_prompt and not url:
        raise typer.BadParameter("--export-prompt requires --url.")

    if dry_run and (mark_applied or mark_failed or reset_failed):
        raise typer.BadParameter(
            "--dry-run is not applicable to application management."
        )

    initialize_environment()

    from aptivi.config.paths import (
        PROFILE_PATH as _profile_path,
    )
    from aptivi.config.paths import (
        RESUME_PATH,
        RESUME_PDF_PATH,
    )
    from aptivi.runtime.capabilities import check_tier

    # --- Utility modes (no Chrome/Claude needed) ---

    if mark_applied:
        from aptivi.execution.manual import mark_job
        mark_job(mark_applied, "applied")
        console.print(
            f"[green]Marked as applied:[/green] {mark_applied}",
        )

        return

    if mark_failed:
        from aptivi.execution.manual import mark_job
        mark_job(mark_failed, "failed", reason=fail_reason)
        console.print(
            f"[yellow]Marked as failed:[/yellow] {mark_failed} ({fail_reason or 'manual'})",
        )

        return

    if reset_failed:
        from aptivi.execution.manual import reset_failed as do_reset
        count = do_reset()
        console.print(
            f"[green]Reset {count} failed job(s) for retry.[/green]",
        )

        return

    # --- Full apply mode ---

    import os

    try:
        backend = get_agent_backend(
            preferred=agent if agent != "auto" else None,
            model=model,
        )

    except ConfigError as exc:
        console.print(str(exc), style="red", markup=False)
        raise typer.Exit(code=1) from None

    os.environ["APTIVI_AGENT"] = backend.name

    # Check 1: Tier 3 required (agent CLI + Chrome)
    check_tier(3, "auto-apply", backend=backend.name)

    # Check 2: Profile exists
    if not _profile_path.exists():
        console.print(
            "[red]Profile not found.[/red]\n"
            "Run [bold]aptivi init[/bold] to create your profile first."
        )
        raise typer.Exit(code=1)

    from aptivi.config.loaders import (
        load_profile,
        load_search_config,
    )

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

    if not RESUME_PATH.is_file():
        console.print(
            "[red]Master résumé text not found.[/red] "
            "Supply settings/resume.txt using aptivi init.",
        )
        raise typer.Exit(code=1)

    if export_prompt:
        from aptivi.agents.commands import build_manual_command
        from aptivi.execution.manual import export_application_prompt
        prompt_file = export_application_prompt(
            url,
            min_score=min_score,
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

    from aptivi.execution.runner import main as apply_main

    console.print(
        "\n[bold blue]Launching Auto-Apply[/bold blue]",
        f"  Limit:     {'unlimited' if limit is None else limit}",
        f"  Workers:   {workers}",
        f"  Backend:   {backend.name}",
        f"  Mode:      {'continuous' if continuous else 'batch'}",
        f"  Headless:  {headless}",
        f"  Dry run:   {dry_run}",
        f"  Save page: {save_page}",
        sep="\n",
    )

    if url:
        console.print(f"  Target:   {url}")
    console.print()

    for handler in logging.getLogger().handlers:
        if isinstance(handler, RichHandler):
            handler.setLevel(
                logging.INFO
                if show_log
                else logging.CRITICAL + 1,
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

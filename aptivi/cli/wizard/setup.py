from __future__ import annotations

from rich.console import Console
from rich.panel import Panel

from aptivi.cli.wizard.applicant import _setup_profile, _setup_resume
from aptivi.cli.wizard.environment import (
    _setup_ai_features,
    _setup_auto_apply,
)
from aptivi.cli.wizard.searches import _setup_searches
from aptivi.config.paths import APP_DIR, ensure_dirs

console = Console()


def run_wizard() -> None:
    """Run the full interactive setup wizard."""
    console.print()
    console.print(
        Panel.fit(
            "[bold green]Aptivi Setup Wizard[/bold green]\n\n"
            "This will create your configuration at:\n"
            f"  [cyan]{APP_DIR}[/cyan]\n\n"
            "You can re-run this anytime with [bold]aptivi init[/bold].",
            border_style="green",
        )
    )

    ensure_dirs()
    console.print(f"[dim]Created {APP_DIR}[/dim]\n")

    # Step 1: Resume
    _setup_resume()
    console.print()

    # Step 2: Profile
    profile = _setup_profile()
    console.print()

    # Step 3: Search config
    _setup_searches(profile)
    console.print()

    # Step 4: AI features (optional LLM)
    _setup_ai_features()
    console.print()

    # Step 5: Auto-apply (Claude Code or Codex detection)
    _setup_auto_apply()
    console.print()

    # Done — show tier status
    from aptivi.runtime.capabilities import (
        TIER_COMMANDS,
        TIER_LABELS,
        get_tier,
    )

    tier = get_tier()

    tier_lines: list[str] = []

    for t in range(1, 4):
        label = TIER_LABELS[t]
        cmds = ", ".join(
            f"[bold]{c}[/bold]"
            for c in TIER_COMMANDS[t]
        )

        if t <= tier:
            tier_lines.append(
                f"  [green]✓ Tier {t} — {label}[/green]  ({cmds})",
            )

        elif t == tier + 1:
            tier_lines.append(
                f"  [yellow]→ Tier {t} — {label}[/yellow]  ({cmds})",
            )

        else:
            tier_lines.append(
                f"  [dim]✗ Tier {t} — {label}  ({cmds})[/dim]",
            )

    unlock_hint = ""

    if tier == 1:
        unlock_hint = "\n[dim]To unlock Tier 2: configure an LLM provider (re-run [bold]aptivi init[/bold]).[/dim]"

    elif tier == 2:
        unlock_hint = "\n[dim]To unlock Tier 3: install Claude Code CLI or Codex, plus Chrome.[/dim]"

    console.print(
        Panel.fit(
            "[bold green]Setup complete![/bold green]\n\n"
            f"[bold]Your tier: Tier {tier} — {TIER_LABELS[tier]}[/bold]\n\n"
            + "\n".join(tier_lines)
            + unlock_hint,
            border_style="green",
        )
    )

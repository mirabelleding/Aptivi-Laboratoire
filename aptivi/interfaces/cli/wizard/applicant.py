from __future__ import annotations

import json
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt

from aptivi.documents.resume import ingest_resume_source
from aptivi.runtime.config.paths import PROFILE_PATH
from aptivi.runtime.config.schemas import ProfileConfig, validate_config
from aptivi.runtime.infrastructure.security import private_write_text

console = Console()


def _setup_resume() -> None:
    console.print(
        Panel(
            "[bold]Step 1: Résumé[/bold]\n"
            "Supply your existing résumé PDF and matching text or LaTeX source.\n"
            "Aptivi does not generate application documents."
        ),
    )

    for label, suffixes in (
        ("Master résumé PDF", (".pdf",)),
        ("Matching résumé text or LaTeX", (".txt", ".tex")),
    ):
        while True:
            path_str = Prompt.ask(
                f"{label} (leave blank to skip)",
                default="",
            ).strip()

            if not path_str:
                break

            src = Path(
                path_str.strip('"').strip("'"),
            ).expanduser()

            if not src.is_file() or src.suffix.lower() not in suffixes:
                console.print(
                    f"[red]Supply an existing {' or '.join(suffixes)} file.[/red]",
                )
                continue

            for name, path in ingest_resume_source(src).items():
                console.print(f"[green]Stored {name}:[/green] {path}")
            break


def _ask_nonempty(message: str, **kwargs) -> str:
    while True:
        value = Prompt.ask(message, **kwargs).strip()

        if value:
            return value
        console.print("[red]A nonempty value is required.[/red]")


def _ask_csv(
    message: str,
    default: str,
    choices: tuple[str, ...] = (),
) -> list[str]:
    """Prompt for a nonempty list, or allow 'none' for source selections."""

    while True:
        raw = Prompt.ask(message, default=default).strip()

        if choices and raw.casefold() == "none":
            return []
        values = [
            value.strip()
            for value in raw.split(",")
            if value.strip()
        ]

        if choices:
            values = [value.lower() for value in values]

            if (
                not values
                or any(value not in choices for value in values)
            ):
                console.print(
                    "Choose from " + ", ".join(choices) + ", or none.",
                    style="red",
                )
                continue

        elif not values:
            console.print("[red]Enter at least one value.[/red]")
            continue

        return list(dict.fromkeys(values))


def _setup_profile() -> dict:
    """Walk through profile questions and return a nested profile dict."""
    console.print(
        Panel(
            "[bold]Step 2: Profile[/bold]\nTell Aptivi about yourself. "
            "This supports scoring and auto-fill.",
        ),
    )

    profile: dict = {}

    # -- Personal --
    console.print("\n[bold cyan]Personal Information[/bold cyan]")
    full_name = _ask_nonempty("Full name")
    profile["personal"] = {
        "full_name": full_name,
        "preferred_name": Prompt.ask(
            "Preferred/nickname (leave blank to use first name)",
            default="",
        ),
        "email": _ask_nonempty("Professional contact email"),
        "phone": Prompt.ask("Phone number", default=""),
        "city": _ask_nonempty("City"),
        "province_state": Prompt.ask(
            "Province/State (e.g. Ontario, California)",
            default="",
        ),
        "country": _ask_nonempty("Country"),
        "postal_code": Prompt.ask("Postal/ZIP code", default=""),
        "address": Prompt.ask(
            "Street address (optional, used for form auto-fill)",
            default="",
        ),
        "linkedin_url": Prompt.ask("LinkedIn URL", default=""),
        "github_url": Prompt.ask("GitHub URL (optional)", default=""),
        "portfolio_url": Prompt.ask(
            "Portfolio URL (optional)",
            default="",
        ),
        "website_url": Prompt.ask(
            "Personal website URL (optional)",
            default="",
        ),
    }

    # -- Employer Portal Account --
    console.print(
        "\n[bold cyan]Recruitment Portal Credentials[/bold cyan]",
    )

    profile["portal_credentials"] = {
        "email": Prompt.ask(
            "Recruitment portal email",
            default=profile["personal"]["email"],
        ),
        "password": Prompt.ask(
            "Recruitment portal password (not your email password)",
            password=True,
            default="",
        ),
    }

    # -- Work Authorization --
    console.print("\n[bold cyan]Work Authorization[/bold cyan]")
    profile["work_authorization"] = {
        "legally_authorized_to_work": Confirm.ask(
            "Are you legally authorized to work in your target country?",
        ),
        "require_sponsorship": Confirm.ask(
            "Will you now or in the future need sponsorship?",
        ),
        "work_permit_type": Prompt.ask(
            "Work permit type (e.g. Citizen, PR, Open Work Permit — leave blank if N/A)",
            default="",
        ),
    }

    # -- Employment preferences --
    employment_types = Prompt.ask(
        "Accepted employment types (comma-separated)",
        default="permanent",
    )

    work_schedules = Prompt.ask(
        "Accepted work schedules (comma-separated)",
        default="full_time",
    )

    profile["employment_preferences"] = {
        "employment_types": [
            s.strip().lower()
            for s in employment_types.split(",")
            if s.strip()
        ],
        "work_schedules": [
            s.strip().lower()
            for s in work_schedules.split(",")
            if s.strip()
        ],
    }

    # -- Compensation --
    console.print("\n[bold cyan]Compensation[/bold cyan]")

    while True:
        salary = IntPrompt.ask("Expected annual salary")
        minimum = IntPrompt.ask(
            "Minimum annual salary",
            default=salary,
        )

        maximum = IntPrompt.ask(
            "Maximum annual salary",
            default=salary,
        )

        if 0 <= minimum <= salary <= maximum:
            break

        console.print(
            "[red]Expected salary must fall within the salary range.[/red]",
        )

    profile["compensation"] = {
        "salary_expectation": salary,
        "salary_currency": Prompt.ask("Currency", default="USD").upper(),
        "salary_range_min": minimum,
        "salary_range_max": maximum,
        "currency_conversion_note": "",
    }

    # -- Experience --
    console.print("\n[bold cyan]Experience[/bold cyan]")
    current_title = Prompt.ask(
        "Current/most recent job title",
        default="",
    )

    target_role = Prompt.ask(
        "Target role (what you're applying for, e.g. 'Senior Backend Engineer')",
        default=current_title,
    )

    profile["experience"] = {
        "years_of_experience_total": Prompt.ask(
            "Years of professional experience",
            default="",
        ),
        "education_level": Prompt.ask(
            "Highest education (e.g. Bachelor's, Master's, PhD, Self-taught)",
            default="",
        ),
        "current_title": current_title,
        "target_role": target_role,
    }

    # -- Skills Boundary --
    console.print("\n[bold cyan]Skills[/bold cyan] (comma-separated)")
    langs = Prompt.ask("Programming languages", default="")
    frameworks = Prompt.ask("Frameworks & libraries", default="")
    databases = Prompt.ask("Databases", default="")
    devops = Prompt.ask("DevOps & infrastructure", default="")

    tools = Prompt.ask(
        "Tools & platforms (e.g. Docker, AWS, Git)",
        default="",
    )

    profile["skills_boundary"] = {
        "programming_languages": [
            s.strip()
            for s in langs.split(",")
            if s.strip()
        ],
        "frameworks": [
            s.strip()
            for s in frameworks.split(",")
            if s.strip()
        ],
        "databases": [
            s.strip()
            for s in databases.split(",")
            if s.strip()
        ],
        "devops": [
            s.strip()
            for s in devops.split(",")
            if s.strip()
        ],
        "tools": [
            s.strip()
            for s in tools.split(",")
            if s.strip()
        ],
    }

    # -- Applicant résumé facts --
    console.print("\n[bold cyan]Resume Facts[/bold cyan]")
    console.print(
        "[dim]Record only human-confirmed résumé facts.[/dim]",
    )
    companies = Prompt.ask(
        "Companies (comma-separated)",
        default="",
    )

    projects = Prompt.ask(
        "Projects (comma-separated)",
        default="",
    )
    school = Prompt.ask("School name(s)", default="")
    metrics = Prompt.ask(
        "Verified metrics (e.g. '99.9% uptime, 50k users')",
        default="",
    )

    profile["resume_facts"] = {
        "preserved_companies": [
            s.strip()
            for s in companies.split(",")
            if s.strip()
        ],
        "preserved_projects": [
            s.strip()
            for s in projects.split(",")
            if s.strip()
        ],
        "preserved_school": school.strip(),
        "real_metrics": [
            s.strip()
            for s in metrics.split(",")
            if s.strip()
        ],
    }

    # -- EEO Voluntary (defaults) --
    profile["eeo_voluntary"] = {
        "gender": "Decline to self-identify",
        "race_ethnicity": "Decline to self-identify",
        "veteran_status": "Decline to self-identify",
        "disability_status": "Decline to self-identify",
    }

    # -- Availability --
    profile["availability"] = {
        "earliest_start_date": Prompt.ask(
            "Earliest start date",
            default="Immediately",
        ),
    }

    profile["education_field_aliases"] = {}

    profile["screening_answers"] = dict.fromkeys(
        (
            "requires_reasonable_accommodation",
            "willing_to_relocate",
            "willing_to_travel",
        ),
    )

    profile["consent"] = dict.fromkeys(
        (
            "recruitment_portal_terms",
            "recruitment_data_processing",
            "future_opportunities",
            "marketing_communications",
            "background_check",
            "interview_recording",
            "interview_transcription",
            "ai_assisted_evaluation",
            "biometric_analysis",
            "secondary_data_usage",
            "legal_waivers",
        ),
    )

    profile["eeo_voluntary"].update({
        "sex": None,
        "pronouns": None,
    })

    # -- Application instruction --
    profile["application_instructions"] = []
    # Save only a validated profile.
    validate_config(
        profile,
        ProfileConfig,
        str(PROFILE_PATH),
    )

    private_write_text(
        PROFILE_PATH,
        json.dumps(profile, indent=2, ensure_ascii=False),
    )
    console.print(f"\n[green]Profile saved to {PROFILE_PATH}[/green]")

    return profile

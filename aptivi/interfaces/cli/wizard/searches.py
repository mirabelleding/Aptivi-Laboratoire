from __future__ import annotations

import yaml
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

from aptivi.interfaces.cli.wizard.applicant import _ask_csv, _ask_nonempty
from aptivi.runtime.config.paths import CONFIG_DIR, SEARCH_CONFIG_PATH
from aptivi.runtime.config.schemas import (
    ATS_SOURCES,
    JOBSPY_SOURCES,
    SearchConfig,
    validate_config,
)

console = Console()


def _setup_searches(profile: dict) -> None:
    console.print(
        Panel(
            "[bold]Step 3: Job Search Config[/bold]\n"
            "Define what you're looking for."
        ),
    )

    search_config = yaml.safe_load(
        (CONFIG_DIR / "searches.default.yaml")
        .read_text(encoding="utf-8")
    )

    personal = profile["personal"]
    city = personal["city"]
    country = personal["country"]

    location = _ask_nonempty(
        "Onsite or hybrid search location",
        default=city,
    )

    remote = Confirm.ask(
        "Include fully remote positions?",
        default=True,
    )

    roles = _ask_csv(
        "Target job titles (comma-separated)",
        default=(
            profile["experience"]["target_role"]
            or "Software Engineer"
        ),
    )

    sites = _ask_csv(
        "JobSpy discovery sites (comma-separated, or none)",
        default="indeed, linkedin",
        choices=JOBSPY_SOURCES,
    )

    ats_sources = _ask_csv(
        "Public ATS sources (comma-separated, or none)",
        default=", ".join(ATS_SOURCES),
        choices=ATS_SOURCES,
    )

    preferences = Prompt.ask(
        "Career preferences and hard constraints",
        default=f"Prefer positions aligned with {', '.join(roles)}.",
    )

    search_config.update({
        "queries": [
            {
                "query": role,
                "tier": min(i + 1, 3),
            }
            for i, role in enumerate(roles)
        ],
        "locations": [
            {
                "location": location,
                "remote": False,
            }
        ],
        "location_accept": [
            location.split(",")[0].strip() or location,
        ],
        "location_reject_non_remote": [],
        "sites": sites,
        "ats_sources": ats_sources,
        "include_remote": remote,
        "ats_remote_countries": [country] if remote else [],
        "location": {
            "accept_patterns": [
                location.split(",")[0].strip() or location,
            ],
        },
    })

    if remote:
        search_config["locations"].append({
            "location": country,
            "remote": True,
        })

        search_config["location_accept"].extend([
            "Remote",
            "Anywhere",
        ])

    search_config["defaults"].update({
        "country_indeed": country,
        "results_per_site": 50,
        "hours_old": 168,
    })

    location_preference = (
        f"Accept onsite or hybrid positions in {location}."
    )

    if remote:
        location_preference += (
            f" Accept fully remote positions that can be performed from {country}."
        )

    else:
        location_preference += " Do not consider fully remote positions."

    search_config["scoring"]["candidate_preferences"] = (
        f"{preferences}\n"
        f"{location_preference}\n"
        "Assign zero desirability to explicitly incompatible positions."
    )

    validate_config(
        search_config,
        SearchConfig,
        str(SEARCH_CONFIG_PATH),
    )

    SEARCH_CONFIG_PATH.write_text(
        yaml.safe_dump(
            search_config,
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    console.print(
        f"[green]Search config saved to {SEARCH_CONFIG_PATH}[/green]",
    )

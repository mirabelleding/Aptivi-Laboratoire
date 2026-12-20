import pytest
from aptivi.runtime.config.schemas import (
    ConfigError,
    EmployerRegistry,
    ExecutionSettings,
    ProfileConfig,
    SearchConfig,
    validate_config,
    validate_sources,
)
from aptivi.vacancies.discovery.results import DiscoveryResult, summarize


def test_config_preserves_dynamic_mappings_without_mutating():
    cfg = {
        "sites": ["linkedin"],
        "ats_sources": ["ashby"],
        "glassdoor_location_map": {"Toronto": "Toronto, ON"},
    }

    assert validate_config(cfg, SearchConfig, "searches.yaml") is cfg
    profile = {
        "skills_boundary": {"custom_category": ["Python"]},
        "screening_answers": {"custom_question": False},
        "education_field_aliases": {
            "Mathematics": ["Applied Mathematics"],
        },
        "eeo_voluntary": {
            "gender": "Woman",
            "veteran_status": False,
        },
    }

    assert (
        validate_config(profile, ProfileConfig, "profile.json")
        is profile
    )
    assert profile["eeo_voluntary"]["veteran_status"] is False
    assert "disability_status" not in profile["eeo_voluntary"]
    assert (
        validate_sources(["ashby", "greenhouse", "ashby"])
        == ("greenhouse", "ashby")
    )


@pytest.mark.parametrize(
    "data,model,field",
    [
        ({"eeo": {}}, ProfileConfig, "eeo"),
        (
            {"eeo_voluntary": {"gendre": "Woman"}},
            ProfileConfig,
            "eeo_voluntary.gendre",
        ),
        (
            {"consent": {"interview_recordng": False}},
            ProfileConfig,
            "consent.interview_recordng",
        ),
        (
            {
                "personal": {
                    "full_name": "Example",
                    "email": "a@example.com",
                    "typo": "x",
                },
            },
            ProfileConfig,
            "personal.typo",
        ),
        (
            {"availability": {"unexpected": True}},
            ProfileConfig,
            "availability.unexpected",
        ),
        (
            {"experience": {"unexpected": True}},
            ProfileConfig,
            "experience.unexpected",
        ),
        (
            {"resume_facts": {"unexpected": True}},
            ProfileConfig,
            "resume_facts.unexpected",
        ),
        (
            {"portal_credentials": {"unexpected": "secret"}},
            ProfileConfig,
            "portal_credentials.unexpected",
        ),
        (
            {"employment_preferences": {"unexpected": True}},
            ProfileConfig,
            "employment_preferences.unexpected",
        ),
        ({"custom": {}}, SearchConfig, "custom"),
        (
            {"location": {"unexpected": []}},
            SearchConfig,
            "location.unexpected",
        ),
        (
            {"defaults": {"unexpected": 1}},
            SearchConfig,
            "defaults.unexpected",
        ),
        (
            {"employers": {"example": {"unexpected": True}}},
            EmployerRegistry,
            "employers.example.unexpected",
        ),
        (
            {"window_size": "1200x1060"},
            ExecutionSettings,
            "window_size",
        ),
        ({"viewport": "0x900"}, ExecutionSettings, "viewport"),
    ],
)
def test_config_rejects_unknown_or_invalid_fields(data, model, field):
    with pytest.raises(ConfigError) as err:
        validate_config(data, model, "config")
    assert field + ":" in str(err.value)


def test_packaged_configs_validate():
    import json
    from pathlib import Path

    import yaml
    from aptivi.runtime.config import paths as config_paths
    from aptivi.runtime.config import settings as config_settings

    root = Path(__file__).resolve().parents[2]
    profile = json.loads(
        (root / "examples/profile.example.json").read_text(encoding="utf-8"),
    )
    searches = yaml.safe_load(
        (config_paths.CONFIG_DIR / "searches.default.yaml").read_text(encoding="utf-8"),
    )

    assert (
        validate_config(profile, ProfileConfig, "profile.json")
        is profile
    )

    assert (
        validate_config(searches, SearchConfig, "searches.yaml")
        is searches
    )

    assert validate_config(
        config_settings.DEFAULTS,
        ExecutionSettings,
        "execution defaults",
    ) is config_settings.DEFAULTS


@pytest.mark.parametrize(
    "data,model",
    [
        (
            {"sites": ["greenhouse"]},
            SearchConfig,
        ),
        (
            {"defaults": {"hours_old": -1}},
            SearchConfig,
        ),
        ({"queries": [{"query": " "}]}, SearchConfig),
        (
            {"employers": {"../bad": {}}},
            EmployerRegistry,
        ),
        ({"apply_timeout": 0}, ExecutionSettings),
        (
            {
                "compensation": {
                    "salary_expectation": 100,
                    "salary_range_min": 200,
                },
            },
            ProfileConfig,
        ),
    ],
)
def test_invalid_configs(data, model):
    with pytest.raises(ConfigError):
        validate_config(data, model, "config")


def test_no_secret_in_validation_error():
    with pytest.raises(ConfigError) as err:
        validate_config(
            {"portal_credentials": "secret-password"},
            ProfileConfig,
            "profile.json",
        )

    assert "secret-password" not in str(err.value)


def test_discovery_statuses():
    failed = DiscoveryResult.from_provider(
        "jobspy",
        {
            "queries": 18,
            "errors": 18,
            "failed": 18,
        },
    )

    ok = DiscoveryResult.from_provider(
        "ashby",
        {
            "attempted": 1,
            "new": 0,
        },
    )

    partial = DiscoveryResult.from_provider(
        "smartextract",
        {
            "total": 2,
            "passed": 1,
            "failed": 0,
            "errors": 1,
        },
    )

    assert (
        (failed.status, ok.status, partial.status)
        == ("failed", "ok", "partial")
    )
    assert summarize([failed])["status"] == "failed"
    assert summarize([ok, failed])["status"] == "partial"

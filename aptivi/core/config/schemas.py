from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Self, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jobspy.model import Site
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..exceptions import ConfigError

JOBSPY_SITES = frozenset(site.value for site in Site)


def _validate_jobspy_site(value: str) -> str:
    if value not in JOBSPY_SITES:
        raise ConfigError(
            f"Expected one of: {', '.join(sorted(JOBSPY_SITES))}"
        )

    return value


def _get_ats_sources() -> list[str]:
    from aptivi.domain.acquire.boards import BOARDS

    return list(BOARDS)


def _validate_ats_provider(value: str) -> str:
    if value not in _get_ats_sources():
        raise ConfigError(f"Unsupported ATS provider: {value}")

    return value


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)

    except (ZoneInfoNotFoundError, ValueError) as exc:

        raise ConfigError("Invalid IANA timezone name") from exc

    return value


type Preference = bool | str | None

type JobSpySite = Annotated[
    str,
    AfterValidator(_validate_jobspy_site),
]

type ATSProvider = Annotated[
    str,
    AfterValidator(_validate_ats_provider),
]

NonEmpty = Annotated[str, Field(min_length=1)]

NonBlank = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]

Positive = Annotated[int, Field(gt=0)]

Nonnegative = Annotated[int, Field(ge=0)]

Timezone = Annotated[str, AfterValidator(_validate_timezone)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# ---- Searches & Scoring----
class ScoreWeights(_Model):
    suitability: Annotated[
        float, Field(ge=0, le=1, allow_inf_nan=False)
    ] = Field(
        description="Weight assigned to candidate suitability",
    )
    desirability: Annotated[
        float, Field(ge=0, le=1, allow_inf_nan=False)
    ] = Field(
        description="Weight assigned to position desirability",
    )

    @model_validator(mode="after")
    def validate_weight_sum(self) -> Self:
        if not math.isclose(self.suitability + self.desirability, 1.0):
            raise ValueError("Scoring weights must sum to 1.0.")

        return self


class Scoring(_Model):
    weights: ScoreWeights = Field(
        default_factory=lambda: ScoreWeights(
            suitability=1.,
            desirability=0.0,
        ),
    )
    candidate_preferences: str = Field(
        default=None,
        description=(
            "Desired position characteristics, responsibilities "
            "and career preferences for desirability assessment"
        ),
    )

    @model_validator(mode="after")
    def validate_preferences(self) -> Self:
        if (
            self.weights.desirability > 0
            and not self.candidate_preferences.strip()
        ):
            raise ValueError(
                "Candidate preferences are required "
                "for weighted desirability scoring."
            )

        return self


class RetrievalSettings(_Model):
    requests_per_second: Annotated[
        float, Field(gt=0, le=10)
    ] = Field(
        default=1.0,
        description="Maximum requests per second",
    )
    max_retries: Annotated[int, Field(ge=0, le=5)] = Field(
        default=2,
        description="Maximum retries for transient request failures",
    )
    cooldown_seconds: Positive = Field(
        default=60,
        description="Fallback cooldown after HTTP 429 without Retry-After",
    )
    max_retry_wait_seconds: Positive = Field(
        default=120,
        description="Maximum permitted retry delay in seconds",
    )
    workday_detail_cache_hours: Nonnegative = Field(
        default=24,
        description=(
            "Workday detail cache validity in hours; "
            "0 disables cache reads"
        ),
    )


class JobSpySettings(_Model):
    sites: list[JobSpySite] = Field(
        default_factory=lambda: ["indeed", "linkedin"],
        description="Job boards accessed through JobSpy",
    )
    country: NonBlank = Field(
        default="USA",
        description="Country site for Indeed, Glassdoor and SEEK",
    )
    results_per_site: Positive = Field(
        default=50,
        description="Requested results per site and query",
    )
    interval_seconds: Annotated[float, Field(ge=1)] = Field(
        default=5.0,
        description="Minimum interval between searches on a site",
    )
    glassdoor_location_map: dict[str, str] = Field(
        default_factory=dict,
        description="Location name overrides for Glassdoor searches",
    )


class LLMSettings(_Model):
    provider: str | None = Field(
        default=None,
    )
    model: str | None = Field(
        default=None,
    )
    url: str | None = Field(
        default=None,
        description="Base URL for a custom LLM endpoint",
    )


class ProxyConfig(_Model):
    host: NonEmpty
    port: Annotated[int, Field(ge=1, le=65535)]
    username: str | None = None
    password: str | None = Field(default=None, repr=False)


class VacancyConfig(_Model):
    llm: LLMSettings = Field(
        default_factory=LLMSettings,
        description="LLM configuration for acquisition and scoring",
    )

    # Eligibility
    max_post_age_hours: Positive | None = Field(
        default=None,
        description=(
            "Maximum posting age in hours; null disables the limit. "
            "Vacancies with unknown posting dates are retained."
        ),
    )
    location_accept: list[NonBlank] = Field(
        min_length=1,
        description="Accepted geographic locations; at least one required",
    )
    location_remote_accept: list[NonBlank] = Field(
        default_factory=list,
        description="Additional accepted locations for remote vacancies",
    )
    employment_types: list[NonBlank] = Field(
        default_factory=list,
        description=(
            "Accepted employment arrangements: full-time, part-time, etc."
        ),
    )
    workplace_types: list[NonBlank] = Field(
        default_factory=list,
        description="Accepted workplace arrangements: onsite, hybrid, remote",
    )

    # Exclusions
    employment_types_exclude: list[NonBlank] = Field(
        default_factory=list,
    )
    employers_exclude: list[NonBlank] = Field(
        default_factory=list,
    )
    titles_exclude: list[NonBlank] = Field(
        default_factory=list,
        description="Excluded job title keywords or phrases",
    )

    # Acquisition
    search_queries: list[NonBlank] = Field(
        default_factory=list,
        description="Search terms for query-based vacancy acquisition",
    )
    retrieval: RetrievalSettings = Field(
        default_factory=RetrievalSettings,
        description="Retrieval rate limits, retry policies and caching",
    )
    jobspy: JobSpySettings = Field(
        default_factory=JobSpySettings,
        description="JobSpy acquisition configuration",
    )
    ats_sources: list[ATSProvider] = Field(
        default_factory=_get_ats_sources,
        description="Enabled public ATS providers",
    )

    # Network
    proxy: ProxyConfig | None = Field(
        default=None,
        description="Optional proxy for acquisition",
    )

    # Scoring
    scoring: Scoring = Field(
        default_factory=Scoring,
        description="Bidirectional job-fit assessment",
    )


# ---- profile ----
class Personal(_Model):
    full_name: NonEmpty
    email: NonEmpty
    preferred_name: str | None = None
    phone: str | None = None
    address: str | None = None

    city: str | None = None
    province_state: str | None = None
    country: str | None = None
    postal_code: str | None = None
    linkedin_url: str | None = None

    github_url: str | None = None
    portfolio_url: str | None = None
    website_url: str | None = None


class Compensation(_Model):
    salary_expectation: str | None = None
    salary_currency: str | None = None


class WorkAuthorization(_Model):
    legally_authorized_to_work: bool | None = None
    require_sponsorship: bool | None = None
    work_permit_type: str | None = None


class PortalCredentials(_Model):
    email: NonBlank
    password: str = Field(repr=False, min_length=1)


class Consent(_Model):
    # Recruitment portal
    recruitment_portal_terms: Preference = None
    application_data_processing: Preference = None
    applicant_profile_storage: Preference = None
    application_data_retention: Preference = None

    # Communications
    current_application_contact: Preference = None
    future_opportunities_contact: Preference = None
    recruitment_events_contact: Preference = None
    marketing_communications: Preference = None

    # Assessment
    background_check: Preference = None
    interview_recording: Preference = None
    interview_transcription: Preference = None
    ai_assisted_evaluation: Preference = None
    biometric_analysis: Preference = None

    # Other data usage
    secondary_data_usage: Preference = None


class EEOVoluntary(_Model):
    gender: str | None = None
    pronouns: str | None = None
    race_ethnicity: str | None = None
    veteran_status: Preference = None
    lgbtq: Preference = None
    disability_status: Preference = None


class ProfileConfig(_Model):
    personal: Personal = Field(
        description="Personal identification and contact information",
    )
    work_authorization: WorkAuthorization = Field(
        description="Work authorization and sponsorship requirements",
    )
    compensation: Compensation = Field(
        description="Compensation expectations for application responses",
    )

    skills: list[NonBlank] = Field(
        default_factory=list,
        description="Skills for filling application forms",
    )
    earliest_start_date: str | None = Field(
        description="Earliest available employment start date or notice period",
        default=None,
    )

    screening_answers: dict[str, Any] = Field(
        default_factory=dict,
        description="Application screening questions and their predefined answers",
    )
    application_instructions: str = Field(
        default_factory=None,
        description="Custom instructions appended to the application agent's prompt",
    )

    portal_credentials: PortalCredentials | None = Field(
        description=(
            "Credentials used by the application agent for "
            "recruitment portal registration and sign-in"
        ),
    )
    consent: Consent = Field(default_factory=Consent)
    eeo_voluntary: EEOVoluntary = Field(default_factory=EEOVoluntary)


# ---- sources ---
class ATSBoard(_Model):
    name: NonEmpty | None = None
    enabled: bool = True
    region: Literal["global", "eu"] = "global"


class WorkdayBoard(_Model):
    name: NonEmpty
    tenant: NonEmpty
    site_id: NonEmpty
    base_url: NonEmpty
    enabled: bool = True


class ScrapeSite(_Model):
    name: NonEmpty
    url: NonEmpty
    type: Literal["search", "static"]


class BlockedSources(_Model):
    sites: list[str]
    url_patterns: list[str]


class SourcesConfig(_Model):
    workday: dict[NonEmpty, WorkdayBoard]
    greenhouse: dict[NonEmpty, ATSBoard | None]
    lever: dict[NonEmpty, ATSBoard | None]
    ashby: dict[NonEmpty, ATSBoard | None]

    smartextract: list[ScrapeSite]
    blocked: BlockedSources
    blocked_sso: list[str]
    base_urls: dict[str, str | None]

    @field_validator("workday", "greenhouse", "lever", "ashby")
    @classmethod
    def validate_board_slugs(cls, value):
        import re

        if any(
            (
                not re.fullmatch(r"[A-Za-z0-9_.-]+", slug)
                or slug in {".", ".."}
            )
            for slug in value
        ):
            raise ValueError(
                'board slugs must contain only letters, digits, dots, underscores and '
                'hyphens',
            )

        return value


# ---- .env ----
class EnvironmentSettings(_Model):
    model_config = ConfigDict(
        alias_generator=str.upper,
        populate_by_name=True,
    )

    llm_api_key: str | None = Field(
        default=None,
        repr=False,
        description="API key for the configured preparation LLM provider",
    )
    capsolver_api_key: str | None = Field(
        default=None,
        repr=False,
        description="CapSolver API key for CAPTCHA resolution",
    )
    ssl_cert_file: str | None = Field(
        default=None,
        description="Path to a custom TLS CA certificate bundle",
    )
    timezone: Timezone = Field(
        default="UTC",
        description="Used for record timestamps (IANA timezone name format)",
    )


# ---- Application ----
class ApplicationAgentSettings(_Model):
    backend: NonBlank
    model: NonBlank


class ExecutionSettings(_Model):
    min_score: int = Field(
        default=7,
        ge=0,
        le=10,
        description="Minimum fit score eligible for application",
    )
    max_apply_attempts: Positive = Field(
        default=3,
        description="Maximum application attempts per vacancy",
    )
    poll_interval: Positive = Field(
        default=60,
        description="Polling interval for an empty application queue (seconds)",
    )
    apply_timeout: Positive = Field(
        default=600,
        description="Maximum agent execution duration (seconds)",
    )
    inactivity_timeout: Positive = Field(
        default=120,
        description="Maximum duration without agent progress (seconds)",
    )
    tool_timeout: Positive = Field(
        default=90,
        description="Maximum duration of an individual MCP invocation (seconds)",
    )
    max_tool_calls: Positive = Field(
        default=120,
        description="Maximum observed MCP tool calls per application attempt",
    )


class BrowserSettings(_Model):
    window_size: str = Field(
        default="1024,768",
        pattern=r"^[1-9][0-9]*,[1-9][0-9]*$",
        description="Chrome window dimensions (width,height)",
    )
    viewport: str = Field(
        default="1280x900",
        pattern=r"^[1-9][0-9]*x[1-9][0-9]*$",
        description="Playwright viewport dimensions (width x height)",
    )


class IntegrationSettings(_Model):
    simplify_enabled: bool = Field(
        default=False,
    )
    gmail_enabled: bool = Field(
        default=False,
    )


class ExperientialLearningSettings(_Model):
    selection_algorithm: Literal[
        "frequency",
        "posterior_mean",
        "thompson_sampling",
    ] = Field(
        default="thompson_sampling",
        description=(
            "Algorithm for selecting knowledge from previous application experiences: "
            "frequency favours frequently encountered records, "
            "posterior_mean favours records with higher estimated success rates, "
            "and thompson_sampling balances proven usefulness with exploration"
        ),
    )
    efficiency_ranking: bool = Field(
        default=False,
        description=(
            "Enable secondary knowledge ranking based on execution efficiency, "
            "considering application duration, token consumption and tool calls "
            "relative to comparable application contexts"
        ),
    )


class ApplicationConfig(_Model):
    agent: ApplicationAgentSettings = Field(
        default_factory=ApplicationAgentSettings,
        description="Application agent configuration",
    )
    execution: ExecutionSettings = Field(
        default_factory=ExecutionSettings,
        description="Application execution criteria and operational limits",
    )
    browser: BrowserSettings = Field(
        default_factory=BrowserSettings,
        description="Browser configuration",
    )
    integrations: IntegrationSettings = Field(
        default_factory=IntegrationSettings,
        description="External service integrations",
    )
    experiential_learning: ExperientialLearningSettings = Field(
        default_factory=ExperientialLearningSettings,
        description="Experiential learning configuration",
    )
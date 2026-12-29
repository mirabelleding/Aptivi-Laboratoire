from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Self

from aptivi.core.exceptions import ConfigError
from aptivi.runtime.network import parse_proxy
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

DISCOVERY_SOURCES = (
    "jobspy",
    "workday",
    "greenhouse",
    "lever",
    "ashby",
    "smartextract",
)
ATS_SOURCES = ("greenhouse", "lever", "ashby")
JOBSPY_SOURCES = (
    "linkedin",
    "indeed",
    "zip_recruiter",
    "glassdoor",
    "google",
    "bayt",
    "naukri",
    "bdjobs",
    "hellowork",
    "seek",
)
NonEmpty = Annotated[str, Field(min_length=1)]
Positive = Annotated[int, Field(gt=0)]
Nonnegative = Annotated[int, Field(ge=0)]
Tier = Annotated[int, Field(ge=1, le=3)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# ---- Searches & Scoring----
class Query(_Model):
    query: NonEmpty
    tier: Tier = 1

    @field_validator("query")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("query must not be blank")

        return value


class Location(_Model):
    location: NonEmpty
    remote: bool = False


class SearchDefaults(_Model):
    country_indeed: str = "USA"
    results_per_site: Positive = 50
    hours_old: Positive = 168


class ScoreWeights(_Model):
    suitability: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    desirability: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]

    @model_validator(mode="after")
    def validate_weight_sum(self) -> Self:
        if not math.isclose(self.suitability + self.desirability, 1.0):
            raise ValueError("Scoring weights must sum to 1.0.")

        return self


class Scoring(_Model):
    weights: ScoreWeights = Field(
        default_factory=lambda: ScoreWeights(
            suitability=1.0,
            desirability=0.0,
        ),
    )
    candidate_preferences: str = ""

    @model_validator(mode="after")
    def validate_preferences(self) -> Self:
        if (
            self.weights.desirability > 0
            and not self.candidate_preferences.strip()
        ):
            raise ValueError(
                "Candidate preferences are required for weighted desirability scoring.",
            )

        return self


class ApplicationLocation(_Model):
    primary: str | None = None
    accept_patterns: list[str] = Field(default_factory=list)


class DiscoverySettings(_Model):
    workers: Positive = 1
    requests_per_second: Annotated[float, Field(gt=0, le=10)] = 1.0
    jobspy_interval_seconds: Annotated[float, Field(ge=1)] = 5.0
    jobspy_max_results_per_site: Positive = 50
    max_retries: Annotated[int, Field(ge=0, le=5)] = 2

    cooldown_seconds: Positive = 60
    max_retry_wait_seconds: Positive = 120
    workday_detail_cache_hours: Nonnegative = 24


class LLMSettings(_Model):
    provider: str | None = Field(
        default=None,
        description="LLM provider for vacancy preparation",
    )
    model: str | None = Field(
        default=None,
        description="Model for scoring and LLM-assisted extraction",
    )
    url: str | None = Field(
        default=None,
        description="Base URL for a custom LLM endpoint",
    )


class VacancyConfig(_Model):
    llm: LLMSettings = Field(
        default_factory=LLMSettings,
        description="Preparation LLM configuration",
    )
    discovery: DiscoverySettings = Field(
        default_factory=DiscoverySettings,
    )
    queries: list[Query] = Field(default_factory=list)
    locations: list[Location] = Field(default_factory=list)
    sites: list[str] = Field(
        default_factory=lambda: ["indeed", "linkedin"],
    )
    defaults: SearchDefaults = Field(default_factory=SearchDefaults)
    tiers: list[Tier] | None = None
    location_labels: list[str] | None = None
    location_accept: list[str] = Field(default_factory=list)
    location_reject_non_remote: list[str] = Field(default_factory=list)
    exclude_titles: list[str] = Field(default_factory=list)

    exclude_employers: list[str] = Field(default_factory=list)
    workday_max_tier: Tier = 2
    workday_location_filter: bool = True
    include_remote: bool = True

    ats_sources: list[str] = Field(
        default_factory=lambda: list(ATS_SOURCES),
    )
    ats_max_tier: Tier = 3
    ats_require_location: bool = True
    ats_remote_countries: list[str] = Field(default_factory=list)
    ats_allow_unscoped_remote: bool = False

    ats_max_post_age_hours: Positive | None = None
    ats_missing_threshold: Positive = 2
    scoring: Scoring = Field(default_factory=Scoring)
    location: ApplicationLocation = Field(
        default_factory=ApplicationLocation,
    )
    glassdoor_location_map: dict[str, str] = Field(default_factory=dict)
    proxy: str | None = None

    @field_validator("proxy")
    @classmethod
    def validate_proxy(cls, value: str | None) -> str | None:
        parse_proxy(value)

        return value

    @field_validator("sites")
    @classmethod
    def valid_sites(cls, values):
        for value in values:
            if value in ATS_SOURCES:
                raise ValueError(
                    f"{value} belongs under ats_sources, not sites",
                )

            if value not in JOBSPY_SOURCES:
                raise ValueError(
                    (
                        "unsupported JobSpy source; choose from "
                        + ", ".join(JOBSPY_SOURCES)
                    ),
                )

        return values

    @field_validator("ats_sources")
    @classmethod
    def valid_ats_sources(cls, values):
        if any(value not in ATS_SOURCES for value in values):
            raise ValueError(
                "ATS sources must be greenhouse, lever or ashby",
            )

        return values


# ---- profile ----
class Personal(_Model):
    full_name: NonEmpty
    email: NonEmpty
    preferred_name: str = ""
    phone: str = ""
    address: str = ""

    city: str = ""
    province_state: str = ""
    country: str = ""
    postal_code: str = ""
    linkedin_url: str = ""

    github_url: str = ""
    portfolio_url: str = ""
    website_url: str = ""


class Compensation(_Model):
    salary_expectation: Nonnegative
    salary_currency: str = "USD"
    salary_range_min: Nonnegative | None = None
    salary_range_max: Nonnegative | None = None
    currency_conversion_note: str = ""

    @model_validator(mode="after")
    def ordered_range(self):
        lo, mid, hi = (
            self.salary_range_min,
            self.salary_expectation,
            self.salary_range_max,
        )

        if (
            mid < 0
            or (lo is not None and not 0 <= lo <= mid)
            or (hi is not None and hi < mid)
        ):
            raise ValueError(
                "salary expectation must be within the nonnegative salary range",
            )

        return self


class WorkAuthorization(_Model):
    legally_authorized_to_work: bool | None = None
    require_sponsorship: bool | None = None
    work_permit_type: str | None = None
    has_valid_sin: bool | None = None


class Experience(_Model):
    years_of_experience_total: str | int | float | None = None
    education_level: str = ""
    current_title: str = ""
    target_role: str = ""


class PortalCredentials(_Model):
    email: str = ""
    password: str = ""


# Explicit conditions may be expressed in text; null means unspecified.
Preference = bool | str | None


class Consent(_Model):
    recruitment_portal_terms: Preference = None
    recruitment_data_processing: Preference = None
    future_opportunities: Preference = None
    marketing_communications: Preference = None
    background_check: Preference = None

    interview_recording: Preference = None
    interview_transcription: Preference = None
    ai_assisted_evaluation: Preference = None
    biometric_analysis: Preference = None
    secondary_data_usage: Preference = None

    legal_waivers: Preference = None
    processing_personal_data_for_job_applications: Preference = None
    storing_applicant_profile: Preference = None
    contact_regarding_current_application: Preference = None
    contact_regarding_future_job_opportunities: Preference = None

    contact_regarding_recruitment_events: Preference = None
    recruitment_data_storage: Preference = None


class EEOVoluntary(_Model):
    gender: str | None = None
    sex: str | None = None
    pronouns: str | None = None
    race_ethnicity: str | None = None
    veteran_status: Preference = None

    disability_status: Preference = None
    gender_identity: str | None = None
    transgender_status: Preference = None
    sexual_orientation: str | None = None
    race: str | None = None
    ethnicity: str | None = None


class EmploymentPreferences(_Model):
    employment_types: list[str] = Field(
        default_factory=lambda: ["permanent"],
    )
    work_schedules: list[str] = Field(
        default_factory=lambda: ["full_time"],
    )


class ProfileConfig(_Model):
    personal: Personal | None = None
    work_authorization: WorkAuthorization | None = None
    compensation: Compensation | None = None
    experience: Experience = Field(default_factory=Experience)
    skills_boundary: dict[str, list[str]] = Field(default_factory=dict)
    earliest_start_date: str | None = Field(
        default=None,
        description="Earliest available employment start date or notice period",
    )

    employment_preferences: EmploymentPreferences = Field(
        default_factory=EmploymentPreferences,
    )

    screening_answers: dict[str, Any] = Field(default_factory=dict)
    application_instructions: list[str] = Field(default_factory=list)

    portal_credentials: PortalCredentials = Field(
        default_factory=PortalCredentials,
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


# ---- Application ----
class ApplicationAgentSettings(_Model):
    backend: str | None = Field(
        default=None,
        description="Browser-driven application agent backend",
    )
    model: str | None = Field(
        default=None,
        description="Application agent model; omit to use the backend default",
    )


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
        description="Enable Simplify Copilot integration",
    )
    gmail_enabled: bool = Field(
        default=False,
        description="Enable recruitment mailbox integration",
    )


class ExperienceSettings(_Model):
    policy: Literal[
        "frequency",
        "posterior_mean",
        "thompson_sampling",
    ] = Field(
        default="thompson_sampling",
        description=(
            "Advisory lesson selection policy: frequency, "
            "posterior_mean or thompson_sampling"
        ),
    )
    efficiency: bool = Field(
        default=False,
        description="Enable secondary context-normalized efficiency ranking",
    )


class ApplicationConfig(_Model):
    agent: ApplicationAgentSettings = Field(
        default_factory=ApplicationAgentSettings,
        description="Application agent configuration",
    )
    execution: ExecutionSettings = Field(
        default_factory=ExecutionSettings,
        description="Application eligibility and execution constraints",
    )
    browser: BrowserSettings = Field(
        default_factory=BrowserSettings,
        description="Browser configuration",
    )
    integrations: IntegrationSettings = Field(
        default_factory=IntegrationSettings,
        description="External service integrations",
    )
    experience: ExperienceSettings = Field(
        default_factory=ExperienceSettings,
        description="Experiential learning configuration",
    )


def validate_config(
    data: Any,
    model: type[BaseModel],
    label: str,
) -> dict:
    try:
        model.model_validate(data)

    except ValidationError as exc:
        # Pydantic's normal error string includes input values, potentially credentials.
        details = []

        for error in exc.errors(
            include_url=False,
            include_input=False,
            include_context=False,
        ):
            loc = (
                ".".join(
                    str(part)
                    for part in error["loc"]
                )
                or "root"
            )
            details.append(f"{loc}: {error['msg']}")
        raise ConfigError(
            f"{label}: " + "; ".join(details),
        ) from None

    return data


def validate_sources(sources: list[str] | None) -> tuple[str, ...]:
    if not sources:
        return DISCOVERY_SOURCES
    invalid = set(sources) - set(DISCOVERY_SOURCES)

    if invalid:
        raise ConfigError(
            (
                "Unknown discovery source. Choose from "
                + ", ".join(DISCOVERY_SOURCES)
            ),
        )

    return tuple(
        source
        for source in DISCOVERY_SOURCES
        if source in sources
    )

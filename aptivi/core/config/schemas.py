from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Self, get_args

from jobspy.model import Site
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

ATSProvider = Literal["greenhouse", "lever", "ashby"]

JobSpySite = Literal[*(site.value for site in Site)]

NonEmpty = Annotated[str, Field(min_length=1)]
Positive = Annotated[int, Field(gt=0)]
Nonnegative = Annotated[int, Field(ge=0)]
Tier = Annotated[int, Field(ge=1, le=3)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# ---- Searches & Scoring----
SearchTerm = Annotated[str, Field(pattern=r"\S")]


class SearchQueries(_Model):
    tier_1: list[SearchTerm] = Field(
        default_factory=list,
        description="Primary targets with high relevance",
    )
    tier_2: list[SearchTerm] = Field(
        default_factory=list,
        description="Related positions with broader scope",
    )
    tier_3: list[SearchTerm] = Field(
        default_factory=list,
        description="Exploratory queries with wider coverage",
    )


class Location(_Model):
    location: NonEmpty = Field(
        description="Geographic search location",
    )
    remote: bool = Field(
        default=False,
        description="Wether or not to include remote positions",
    )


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
            suitability=1.0,
            desirability=0.0,
        ),
        description="Relative assessment weights; must sum to 1.0",
    )
    candidate_preferences: str = Field(
        default="",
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


class DiscoverySettings(_Model):
    workers: Positive = Field(
        default=1,
        description="Number of concurrent discovery workers",
    )
    requests_per_second: Annotated[
        float, Field(gt=0, le=10)
    ] = Field(
        default=1.0,
        description=(
            "Maximum requests per second for Workday globally "
            "and other direct or browser requests per host"
        ),
    )
    jobspy_interval_seconds: Annotated[
        float, Field(ge=1)
    ] = Field(
        default=5.0,
        description="Minimum interval between searches on a JobSpy site",
    )
    jobspy_max_results_per_site: Positive = Field(
        default=50,
        description="Maximum results requested per JobSpy site and query",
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
        description=(
            "Maximum permitted retry delay in seconds; "
            "longer delays defer further requests"
        ),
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
    country: str = Field(
        default="USA",
        description="Country site for Indeed, Glassdoor and SEEK",
    )
    results_per_site: Positive = Field(
        default=50,
        description="Requested results per site and query",
    )
    hours_old: Positive = Field(
        default=168,
        description="Maximum posting age in hours",
    )
    glassdoor_location_map: dict[str, str] = Field(
        default_factory=dict,
        description="Location name overrides for Glassdoor searches",
    )


class LLMSettings(_Model):
    provider: str | None = Field(
        default=None,
        description="LLM provider for extraction and scoring",
    )
    model: str | None = Field(
        default=None,
        description="Model for extraction and scoring",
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

    # Search scope
    queries: SearchQueries = Field(
        default_factory=SearchQueries,
        description="Search queries grouped by priority tier",
    )
    tiers: list[Tier] | None = Field(
        default=None,
        description=(
            "Selected query tiers for JobSpy and public ATS discovery; "
            "null includes all tiers subject to provider limits"
        ),
    )
    locations: list[Location] = Field(
        default_factory=list,
        description="Geographic locations to search",
    )
    include_remote: bool = Field(
        default=True,
        description="Include explicitly fully remote vacancies",
    )
    location_accept: list[str] = Field(
        default_factory=list,
        description="Accepted discovery locations (case-insensitive literal matching)",
    )
    location_reject_non_remote: list[str] = Field(
        default_factory=list,
        description="Excluded non-remote locations (case-insensitive literal matching)",
    )

    # Exclusions
    exclude_employers: list[str] = Field(
        default_factory=list,
        description=(
            "Excluded hiring employers (exact normalized names).\n"
            "Specify employer aliases separately.\n"
            "Existing vacancies remain stored."
        ),
    )
    exclude_titles: list[str] = Field(
        default_factory=list,
        description="Excluded job title keywords (case-insensitive matching)",
    )

    # Discovery
    discovery: DiscoverySettings = Field(
        default_factory=DiscoverySettings,
        description="Discovery concurrency, request budgets and retry policies",
    )

    # JobSpy
    jobspy: JobSpySettings = Field(
        default_factory=JobSpySettings,
        description="JobSpy discovery configuration",
    )

    # Workday
    workday_max_tier: Tier = Field(
        default=2,
        description="Maximum search query tier for Workday discovery",
    )
    workday_location_filter: bool = Field(
        default=True,
        description="Apply physical location filters to Workday vacancies",
    )

    # Public ATS
    ats_sources: list[ATSProvider] = Field(
        default_factory=lambda: list(get_args(ATSProvider)),
        description="Enabled public ATS discovery providers",
    )
    ats_max_tier: Tier = Field(
        default=3,
        description="Maximum query tier for public ATS discovery",
    )
    ats_require_location: bool = Field(
        default=True,
        description="Require location metadata when filtering ATS vacancies",
    )
    ats_remote_countries: list[str] = Field(
        default_factory=list,
        description=(
            "Countries from which the applicant can work remotely.\n"
            "An empty list uses the general location filters."
        ),
    )
    ats_allow_unscoped_remote: bool = Field(
        default=False,
        description=(
            "Accept remote vacancies without explicit geographic scope "
            "when remote country restrictions are configured"
        ),
    )
    ats_max_post_age_hours: Positive | None = Field(
        default=None,
        description=(
            "Maximum ATS posting age in hours; null disables the limit.\n"
            "Vacancies with unknown posting dates are retained."
        ),
    )
    ats_missing_threshold: Positive = Field(
        default=2,
        description=(
            "Consecutive complete ATS snapshots without a vacancy "
            "before marking it closed"
        ),
    )

    # Network
    proxy: ProxyConfig | None = Field(
        default=None,
        description="Optional proxy for vacancy acquisition",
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
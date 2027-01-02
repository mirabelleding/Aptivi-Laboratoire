from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Self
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
            f'Expected one of: {', '.join(sorted(JOBSPY_SITES))}'
        )

    return value


def _get_ats_sources() -> list[str]:
    from aptivi.domain.acquire.boards import SOURCES

    return [
        site for site in SOURCES
        if site != "jobspy"
    ]


def _validate_ats_provider(value: str) -> str:
    if value not in _get_ats_sources():
        raise ConfigError(f'ATS provider: {value} currently not supported')

    return value


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)

    except (ZoneInfoNotFoundError, ValueError) as exc:

        raise ConfigError('Invalid IANA timezone name') from exc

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
    model_config = ConfigDict(extra='forbid', strict=True)


# ---- Searches & Scoring----
class ScoreWeights(_Model):
    suitability: Annotated[
        float, Field(ge=0, le=1, allow_inf_nan=False)
    ] = Field(
        description='Weight assigned to candidate suitability',
    )
    desirability: Annotated[
        float, Field(ge=0, le=1, allow_inf_nan=False)
    ] = Field(
        description='Weight assigned to position desirability',
    )

    @model_validator(mode='after')
    def validate_weight_sum(self) -> Self:
        if not math.isclose(self.suitability + self.desirability, 1.0):
            raise ValueError('Scoring weights must sum to 1.0.')

        return self


class Scoring(_Model):
    weights: ScoreWeights = Field(
        default_factory=lambda: ScoreWeights(
            suitability=1.0,
            desirability=0.0,
        ),
        description=(
            "Relative weights of candidate suitability and position desirability "
            "in the final job-fit score. Weights must sum to 1.0."
        ),
    )
    candidate_preferences: str = Field(
        description=(
            "Describe your preferred roles, responsibilities, working conditions "
            "and career objectives. The LLM uses this information to assess "
            "how well each vacancy aligns with your preferences."
        ),
    )

    @model_validator(mode='after')
    def validate_preferences(self) -> Self:
        if (
            self.weights.desirability > 0
            and not self.candidate_preferences.strip()
        ):
            raise ValueError(
                'Candidate preferences are required '
                'for weighted desirability scoring.'
            )

        return self


class JobSpySettings(_Model):
    sites: list[JobSpySite] = Field(
        default=["indeed", "linkedin", "glassdoor"],
        description=(
            "Job sites to search.\n"
            f"Available sites: {', '.join(sorted(JOBSPY_SITES))}\n"
        ),
    )
    country: NonBlank | None = Field(
        default=None,
        description=(
            "Country site for Indeed, Glassdoor and SEEK. "
            "JobSpy defaults to USA"
        ),
    )
    distance: Positive | None = Field(
        default=None,
        description="Search radius in miles; JobSpy defaults to 50",
    )
    results_per_site: Positive | None = Field(
        default=None,
        description=(
            "Maximum requested results per site and search query.\n"
            "Jobspy defaults to 15"
        ),
    )
    proxies: NonBlank | list[NonBlank] | None = Field(
        default=None,
        description=(
            "Proxy addresses in user:pass@host:port format.\n"
            "Multiple proxies are used in round-robin order.\n"
            "Use 'localhost' for a direct connection.\n"
            "SOCKS proxies for LinkedIn, Indeed and BDJobs require requests[socks]."
        ),
    )
    ca_cert: NonBlank | None = Field(
        default=None,
        description="Path to the CA certificate file for proxy connections",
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
        description='Base URL for a custom LLM endpoint',
    )


class VacancyExclusions(_Model):
    employment_types: list[NonBlank] = Field(
        default_factory=list,
        description="Excluded employment arrangements, e.g. contract, internship, etc.",
    )
    employers: list[NonBlank] = Field(
        default_factory=list,
        description="Excluded employers",
    )
    titles: list[NonBlank] = Field(
        default_factory=list,
        description="Excluded job title keywords or phrases, separate by comma",
    )


class VacancyConfig(_Model):
    llm: LLMSettings = Field(
        default_factory=LLMSettings,
        description='LLM configuration for acquisition and scoring',
    )

    # Eligibility
    max_post_age_hours: Positive | None = Field(
        default=None,
        description=(
            'Maximum posting age in hours; null disables the limit. '
            'Vacancies with unknown posting dates are retained.'
        ),
    )
    location_accept: list[NonBlank] = Field(
        min_length=1,
        description='Accepted geographic locations',
    )
    location_remote_accept: list[NonBlank] = Field(
        default_factory=list,
        description='Additional accepted locations for remote vacancies',
    )
    employment_types: list[NonBlank] | None = Field(
        default=None,
        description=(
            "Accepted employment arrangements, e.g. full-time or part-time. "
            "Leave blank to accept all."
        ),
    )
    workplace_types: list[NonBlank] | None = Field(
        default=None,
        description=(
            "Accepted workplace arrangements, e.g. onsite, hybrid or remote. "
            "Leave blank to accept all."
        ),
    )

    # Exclusions
    exclusions: VacancyExclusions = Field(
        description="Vacancy exclusion criteria",
    )

    # Acquisition
    search_terms: list[NonBlank] = Field(
        default_factory=list,
        description='Search terms for job postings',
    )
    jobspy: JobSpySettings = Field(
        default_factory=JobSpySettings,
        description='Postings retrieved via JobSpy;\nFor more information: '
        'https://github.com/speedyapply/JobSpy',
    )
    ats_sources: list[ATSProvider] = Field(
        default_factory=_get_ats_sources,
        description='Enabled public ATS providers',
    )

    # Scoring
    scoring: Scoring = Field(
        default_factory=Scoring,
        description='Bidirectional job-fit assessment',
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
    recruitment_portal_terms: Preference = Field(
        default=None,
        description="Do you accept the recruitment portal's terms and conditions?",
    )
    application_data_processing: Preference = Field(
        default=None,
        description="Do you consent to the processing of personal data for your application?",
    )
    applicant_profile_storage: Preference = Field(
        default=None,
        description="Do you consent to the employer storing your applicant profile?",
    )
    application_data_retention: Preference = Field(
        default=None,
        description="Do you consent to retaining your application data after recruitment concludes?",
    )

    # Communications
    current_application_contact: Preference = Field(
        default=None,
        description="May the employer contact you regarding your current application?",
    )
    future_opportunities_contact: Preference = Field(
        default=None,
        description="May the employer contact you about future job opportunities?",
    )
    recruitment_events_contact: Preference = Field(
        default=None,
        description="May the employer contact you about recruitment events?",
    )
    marketing_communications: Preference = Field(
        default=None,
        description="Do you agree to receive marketing communications?",
    )

    # Assessment
    background_check: Preference = Field(
        default=None,
        description="Do you consent to employment-related background checks?",
    )
    interview_recording_and_transcription: Preference = Field(
        default=None,
        description="Do you consent to interview recording and transcription?",
    )
    ai_assisted_evaluation: Preference = Field(
        default=None,
        description="Do you consent to AI-assisted screening and evaluation of your application?",
    )
    biometric_analysis: Preference = Field(
        default=None,
        description="Do you consent to biometric analysis of your voice, face or other characteristics?",
    )

    # Other data usage
    secondary_data_usage: Preference = Field(
        default=None,
        description="Do you consent to the use of your personal data beyond recruitment purposes?",
    )


class VoluntarySelfIdentification(_Model):
    gender: str | None = Field(
        description="Gender identity",
    )
    pronouns: str | None = Field(
        description="Preferred personal pronouns",
    )
    race_ethnicity: str | None = Field(
        description="Racial or ethnic identity",
    )
    veteran_status: Preference = Field(
        description="Military service or veteran status",
    )
    lgbtq: Preference = Field(
        description="LGBTQ+ self-identification",
    )
    disability_status: Preference = Field(
        description="Disability status",
    )


class ProfileConfig(_Model):
    personal: Personal = Field(
        description='Personal identification and contact information',
    )
    work_authorization: WorkAuthorization = Field(
        description='Work authorization and sponsorship requirements',
    )
    compensation: Compensation = Field(
        description='Compensation expectations for application responses',
    )

    skills: list[NonBlank] = Field(
        default_factory=list,
        description='Skills for filling application forms',
    )
    earliest_start_date: str | None = Field(
        description='Earliest available employment start date or notice period',
        default=None,
    )

    screening_answers: dict[str, Any] = Field(
        default_factory=dict,
        description='Application screening questions and their predefined answers',
    )
    application_instructions: str | None = Field(
        description='Custom instructions appended to the application agent prompt',
    )

    portal_credentials: PortalCredentials | None = Field(
        description=(
            'Credentials used by the application agent for '
            'recruitment portal registration and sign-in'
        ),
    )
    consent: Consent = Field(
        default_factory=Consent,
        description="Consent preferences for employer application forms.",
    )
    eeo_voluntary: VoluntarySelfIdentification = Field(
        default_factory=VoluntarySelfIdentification,
        description="Voluntary self-identification for equal employment opportunity (EEO) reporting.",
    )

# ---- sources ---
class ATSBoard(_Model):
    name: NonEmpty | None = None
    enabled: bool = True
    region: Literal['global', 'eu'] = 'global'


class WorkdayBoard(_Model):
    name: NonEmpty
    tenant: NonEmpty
    site_id: NonEmpty
    base_url: NonEmpty
    enabled: bool = True


class ScrapeSite(_Model):
    name: NonEmpty
    url: NonEmpty
    type: Literal['search', 'static']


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

    @field_validator('workday', 'greenhouse', 'lever', 'ashby')
    @classmethod
    def validate_board_slugs(cls, value):
        import re

        if any(
            (
                not re.fullmatch(r'[A-Za-z0-9_.-]+', slug)
                or slug in {'.', '..'}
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
        description='API key for the configured preparation LLM provider',
    )
    capsolver_api_key: str | None = Field(
        default=None,
        repr=False,
        description='CapSolver API key for CAPTCHA resolution',
    )
    ssl_cert_file: str | None = Field(
        default=None,
        description='Path to a custom TLS CA certificate bundle',
    )
    timezone: Timezone = Field(
        default='UTC',
        description='Timezone (IANA timezone name format)',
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
        description='Minimum fit score eligible for application',
    )
    max_apply_attempts: Positive = Field(
        default=3,
        description='Maximum application attempts per vacancy',
    )
    poll_interval: Positive = Field(
        default=60,
        description='Polling interval for an empty application queue (seconds)',
    )
    apply_timeout: Positive = Field(
        default=600,
        description='Maximum agent execution duration (seconds)',
    )
    inactivity_timeout: Positive = Field(
        default=120,
        description='Maximum duration without agent progress (seconds)',
    )
    tool_timeout: Positive = Field(
        default=90,
        description='Maximum duration of an individual MCP invocation (seconds)',
    )
    max_tool_calls: Positive = Field(
        default=120,
        description='Maximum observed MCP tool calls per application attempt',
    )


class BrowserSettings(_Model):
    window_size: str = Field(
        default='1024,768',
        pattern=r'^[1-9][0-9]*,[1-9][0-9]*$',
        description='Chrome window dimensions (width,height)',
    )
    viewport: str = Field(
        default='1280x900',
        pattern=r'^[1-9][0-9]*x[1-9][0-9]*$',
        description='Playwright viewport dimensions (width x height)',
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
        'frequency',
        'posterior_mean',
        'thompson_sampling',
    ] = Field(
        default='thompson_sampling',
        description=(
            'Algorithm for selecting knowledge from previous application experiences: '
            'frequency favours frequently encountered records, '
            'posterior_mean favours records with higher estimated success rates, '
            'and thompson_sampling balances proven usefulness with exploration'
        ),
    )
    efficiency_ranking: bool = Field(
        default=False,
        description=(
            'Enable secondary knowledge ranking based on execution efficiency, '
            'considering application duration, token consumption and tool calls '
            'relative to comparable application contexts'
        ),
    )


class ApplicationConfig(_Model):
    agent: ApplicationAgentSettings = Field(
        default_factory=ApplicationAgentSettings,
        description='Application agent configuration',
    )
    execution: ExecutionSettings = Field(
        default_factory=ExecutionSettings,
        description='Application execution criteria and operational limits',
    )
    browser: BrowserSettings = Field(
        default_factory=BrowserSettings,
        description='Browser configuration',
    )
    integrations: IntegrationSettings = Field(
        default_factory=IntegrationSettings,
        description='External service integrations',
    )
    experiential_learning: ExperientialLearningSettings = Field(
        default_factory=ExperientialLearningSettings,
        description='Experiential learning configuration',
    )
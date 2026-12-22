REVIEW_REASONS = {
    "login_issue",
    "account_required",
    "sso_required",
    "site_blocked",
    "application_limit_reached",
    "missing_screening_answer",
    "consent_required",
    "submission_uncertain",
    "interrupted",
    "timeout",
    "execution_timeout",
    "inactivity_timeout",
    "tool_timeout",
    "no_result_line",
    "missing_referral_source",
    "authentication_or_account_access",
    "ambiguous_location",
    "employer_exclusion_review",
    "gmail_unavailable",
    "gmail_auth_required",
    "ambiguous_verification",
    "email_delivery_timeout",
}


HUMAN_REASONS = {
    "captcha",
    "recaptcha",
    "email_verification",
    "mobile_verification",
    "sms_verification",
    "mfa_required",
    "identity_verification",
    "unsafe_verification",
    "unsafe_permissions",
}


EXCLUSION_REASONS = {
    "expired",
    "not_eligible_location",
    "not_eligible_salary",
    "already_applied",
    "not_eligible_work_auth",
    "not_a_job_application",
    "not_eligible_employment_type",
    "not_eligible_work_schedule",
}


REVIEW_PREFIXES = (
    "site_blocked",
    "cloudflare",
    "blocked_by",
)


def classify_result(result: str) -> tuple[str, str]:
    status, _, reason = result.partition(":")
    reason = reason or status

    if status == "human_required" or reason in HUMAN_REASONS:
        return "human_required", reason

    if reason in EXCLUSION_REASONS:
        return "excluded", reason

    if status in {"needs_review", "excluded"}:
        return status, reason

    if reason in REVIEW_REASONS or reason.startswith(REVIEW_PREFIXES):
        return "needs_review", reason

    return "failed", reason

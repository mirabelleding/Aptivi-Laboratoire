def _display(value: object) -> str:
    if value is None:
        return "Unspecified"

    if isinstance(value, bool):
        return "Yes" if value else "No"

    return str(value)


def _build_profile_summary(profile: dict) -> str:
    personal = profile["personal"]
    work_auth = profile["work_authorization"]
    experience = profile.get("experience", {})
    availability = profile.get("availability", {})

    address = ", ".join(
        personal[key]
        for key in (
            "address",
            "city",
            "province_state",
            "country",
            "postal_code",
        )
        if personal.get(key)
    )

    lines = [
        f"Legal name: {personal['full_name']}",
        f"Email: {personal['email']}",
        f"Phone: {personal['phone']}",
        f"Address: {address}",
    ]

    fields = (
        ("Preferred name", personal.get("preferred_name")),
        ("LinkedIn", personal.get("linkedin_url")),
        ("GitHub", personal.get("github_url")),
        ("Portfolio", personal.get("portfolio_url")),
        ("Website", personal.get("website_url")),
        ("Work Auth", work_auth.get("legally_authorized_to_work")),
        ("Sponsorship Needed", work_auth.get("require_sponsorship")),
        ("Work Permit", work_auth.get("work_permit_type")),
        (
            "Years Experience",
            experience.get("years_of_experience_total"),
        ),
        ("Education", experience.get("education_level")),
        ("Available", availability.get("earliest_start_date")),
    )
    lines.extend(
        f"{label}: {_display(value)}"
        for label, value in fields
        if value is not None and value != ""
    )

    for title, entries in (
        (
            "Additional screening answers",
            profile.get("screening_answers", {}),
        ),
        (
            "EEO and demographic preferences",
            profile.get("eeo_voluntary", {}),
        ),
    ):
        if entries:
            lines.append(f"\n{title}:")
            lines.extend(
                f"{key}: {_display(value)}"
                for key, value in entries.items()
                if value is not None
            )

    if aliases := profile.get("education_field_aliases"):
        lines.append("\nField-of-study taxonomy alternatives:")
        lines.extend(
            f"{field}: {', '.join(values)}"
            for field, values in aliases.items()
        )

    if instructions := profile.get("application_instructions"):
        lines.append("\nApplicant-specific application instructions:")
        lines.extend(
            f"- {instruction}"
            for instruction in instructions
        )

    return "\n".join(lines)


def _build_location_check(profile: dict, search_config: dict) -> str:
    location = search_config.get("location", {})
    city = (
        profile["personal"].get("city")
        or location.get("primary", "Unspecified")
    )
    accepted = location.get("accept_patterns") or [city]
    preferences = profile.get("employment_preferences", {})

    employment_types = preferences.get(
        "employment_types",
        ["permanent"],
    )
    schedules = preferences.get("work_schedules", ["full_time"])
    remote = ("Remote work must permit employment from the applicant's current location."
              if search_config.get("include_remote", True)
              else "Fully remote positions are not accepted.")

    excluded_employers = search_config.get("exclude_employers", [])
    employer_rule = (
        "\n- Excluded employers: " + "; ".join(excluded_employers)
        + ". Match explicit employer names case-insensitively, ignoring ordinary corporate "
          "suffixes; do not guess aliases. If the live posting explicitly identifies an "
          "excluded employer, stop before entering applicant data and report "
          "RESULT:NEEDS_REVIEW:employer_exclusion_review."
        if excluded_employers else ""
    )

    return f"""== ELIGIBILITY ==

Applicant location: {city}
Accepted commuting locations: {', '.join(accepted)}
Accepted employment types: {', '.join(employment_types)}
Accepted work schedules: {', '.join(schedules)}

- Prefer the employer's current information over discovery metadata.{employer_rule}
- Onsite and hybrid work must be within accepted commuting locations.
- {remote}
- Hybrid work and generic work-from-home benefits do not establish
  fully remote eligibility. Do not expand commuting locations or
  assume relocation is authorized.
- Evaluate employment type and schedule independently, recognizing
  equivalent classifications. Do not confuse employment eligibility
  with authorization to enter a binding contract.
- Exclude explicit incompatibilities using RESULT:EXCLUDED with
  not_eligible_location, not_eligible_employment_type or
  not_eligible_work_schedule as appropriate.
- If location is unspecified, inspect available employer information.
  Use RESULT:NEEDS_REVIEW:ambiguous_location only if material
  uncertainty remains. Unspecified employment details alone are
  not grounds for exclusion.
- If the posting is explicitly closed, use RESULT:EXCLUDED:expired.
- Do not rescore career fit, desirability or ordinary skill gaps.
  The selection pipeline has already evaluated the opportunity.
"""


def _build_salary_section(profile: dict) -> str:
    comp = profile["compensation"]
    currency = comp.get("salary_currency", "USD")
    target = int(comp["salary_expectation"])
    minimum = comp.get("salary_range_min")
    maximum = comp.get("salary_range_max")

    minimum = target if minimum is None else minimum
    maximum = target if maximum is None else maximum

    return f"""== COMPENSATION ==

Currency: {currency}
Target annual base salary: {target:,}
Minimum acceptable annual base salary: {minimum:,}
Upper bound for requested annual base salary: {maximum:,}

- Supply new compensation answers only when mandatory. Do not audit
  populated expectations. Correct an explicit conflict with the configured
  range or remove an observed unauthorized salary-history disclosure.
- Use the target when employer compensation is unknown. Where an
  advertised base salary range overlaps the configured range, select a
  reasonable expectation within the overlap. Do not inflate expectations
  solely because of seniority or prestige.
- An employer offering more than the configured upper bound is not
  grounds for exclusion. For an unrestricted expectations field, use
  the configured target or a permitted figure; do not represent the
  upper bound as the maximum compensation the applicant would accept.
- For predefined bands, choose one containing a permitted expectation.
  Do not select an incompatible band or invent a new preference. If
  no truthful compatible mandatory answer exists, use
  RESULT:NEEDS_REVIEW:missing_screening_answer.
- For requested ranges, remain within configured bounds. Distinguish
  base salary from total compensation and respect currency and period.
  Convert annual base salary to hourly using 2080 hours when applicable.
{comp.get('currency_conversion_note', '')}
"""


def _build_consent_section(profile: dict) -> str:
    preferences = "\n".join(
        f"- {key.replace('_', ' ').capitalize()}: {_display(value)}"
        for key, value in profile.get("consent", {}).items()
    )

    return f"""== CONSENT ==

Applicant's consent preferences:
{preferences or 'No explicit consent preferences provided.'}

- Explicit applicant preferences, including declined purposes, govern consent.
  Accept ordinary portal terms, recruitment privacy and data processing
  necessary to register, review and submit the current application only
  within that authorization.
- Distinguish routine processing from background checks, recording, AI
  evaluation, biometric processing, marketing, unrelated sharing and binding
  agreements. Accept additional purposes only when authorized. For bundled
  consent, assess every substantive purpose rather than matching labels.
- Leave optional consent unchecked unless already selected and authorized;
  clear observed unauthorized selections, subscriptions, employer-follow
  options, marketing and unrelated engagement preferences.
- Report RESULT:NEEDS_REVIEW:consent_required when a mandatory consent is
  unauthorized or materially ambiguous. Follow AUTHORIZATION for agreements
  and prohibited verification.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

_UUID = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
    re.I,
)


def ats_identity(url: str | None) -> str | None:
    if not url:
        return None

    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").casefold()

    except ValueError:
        return None

    if parsed.scheme not in ("http", "https"):
        return None
    parts = [
        part
        for part in parsed.path.split("/")
        if part
    ]

    if host in {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    }:
        if (
            len(parts) >= 3
            and parts[1] == "jobs"
            and parts[2].isdigit()
        ):
            region = "eu" if ".eu." in host else "global"

            return f"greenhouse:{region}:{parts[0].casefold()}:{parts[2]}"

        if (
            parts
            and parts[0] == "embed"
            and len(parts) > 1
            and parts[1] == "job_app"
        ):
            query = parse_qs(parsed.query)
            slug, job_id = query.get("for", [""])[0], query.get(
                "token",
                [""],
            )[0]

            if slug and job_id.isdigit():
                region = "eu" if ".eu." in host else "global"

                return f"greenhouse:{region}:{slug.casefold()}:{job_id}"

    if (
        host in {
            "jobs.lever.co",
            "jobs.eu.lever.co",
            "jobs.ashbyhq.com",
        }
        and len(parts) >= 2
        and _UUID.fullmatch(parts[1])
    ):
        provider = (
            "ashby"
            if host == "jobs.ashbyhq.com"
            else ("lever-eu" if ".eu." in host else "lever")
        )

        return f"{provider}:{parts[0].casefold()}:{parts[1].casefold()}"

    if host.endswith(".myworkdayjobs.com") and "job" in parts:
        # Keep tenant and site scoped; do not merge different employers or
        # infer a requisition identifier from an arbitrary title suffix.
        index = parts.index("job")
        site = parts[index - 1] if index else ""
        job_path = parts[index + 1:]

        if job_path and job_path[-1] == "apply":
            job_path = job_path[:-1]

        if site and len(job_path) >= 2:
            return f"workday:{host}:{site}:{'/'.join(job_path)}"

    return None


def canonical_job_identity(
    url: str | None,
    application_url: str | None = None,
) -> str | None:
    return ats_identity(application_url) or ats_identity(url)




def normalize_linkedin_url(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""

    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return url

    match = re.fullmatch(
        r"/jobs/view/(?:[^/]+-)?(\d+)/?",
        parsed.path,
    )

    if match:
        return f"https://www.linkedin.com/jobs/view/{match[1]}"

    if parsed.path.startswith(("/signup/", "/login", "/authwall")):
        params = parse_qs(parsed.query)

        for key in ("session_redirect", "redirect", "redirect_uri"):
            for target in params.get(key, []):
                normalized = normalize_linkedin_url(target)

                if re.fullmatch(
                    r"https://www\.linkedin\.com/jobs/view/\d+",
                    normalized,
                ):
                    return normalized

    return url

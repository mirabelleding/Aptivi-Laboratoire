import re

from aptivi.runtime.config import paths as config_paths


def load_profile() -> dict:
    """Load user profile from ~/.aptivi/settings/profile.json."""
    import json

    if not config_paths.PROFILE_PATH.exists():
        raise FileNotFoundError(
            f"Profile not found at {config_paths.PROFILE_PATH}. Run `aptivi init` first."
        )
    from aptivi.runtime.config.schemas import (
        ConfigError,
        ProfileConfig,
        validate_config,
    )

    try:
        data = json.loads(
            config_paths.PROFILE_PATH.read_text(encoding="utf-8"),
        )

    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{config_paths.PROFILE_PATH}: invalid JSON at line {exc.lineno}",
        ) from None

    return validate_config(
        data,
        ProfileConfig,
        str(config_paths.PROFILE_PATH),
    )


def load_search_config() -> dict:
    """Load search configuration from ~/.aptivi/settings/searches.yaml."""
    import yaml

    from aptivi.runtime.config.schemas import (
        ConfigError,
        SearchConfig,
        validate_config,
    )
    path = (
        config_paths.SEARCH_CONFIG_PATH
        if config_paths.SEARCH_CONFIG_PATH.exists()
        else config_paths.CONFIG_DIR / "searches.default.yaml"
    )

    if not path.exists():
        return {}

    try:
        data = yaml.safe_load(
            path.read_text(encoding="utf-8"),
        )

    except yaml.YAMLError:
        raise ConfigError(f"{path}: invalid YAML") from None

    return validate_config(
        data,
        SearchConfig,
        str(path),
    )


def load_sites_config() -> dict:
    """Load sites.yaml configuration (sites list, blocked domains, etc.)."""
    import yaml
    path = config_paths.CONFIG_DIR / "sites.yaml"

    if not path.exists():
        return {}

    return yaml.safe_load(
        path.read_text(encoding="utf-8"),
    ) or {}


def load_blocked_sites() -> tuple[set[str], list[str]]:
    """Load blocked sites and URL patterns from sites.yaml.

    Returns:
        (blocked_site_names, blocked_url_patterns)
    """
    cfg = load_sites_config()
    blocked = cfg.get("blocked", {})
    sites = set(
        blocked.get("sites", []),
    )
    patterns = blocked.get("url_patterns", [])

    return sites, patterns


def load_blocked_sso() -> list[str]:
    """Load blocked SSO domains from sites.yaml."""
    cfg = load_sites_config()

    return cfg.get("blocked_sso", [])


def load_base_urls() -> dict[str, str | None]:
    """Load site base URLs for URL resolution from sites.yaml."""
    cfg = load_sites_config()

    return cfg.get("base_urls", {})


def title_excluded(title: str | None, patterns: list[str]) -> bool:
    return any(
        re.search(rf"\b{re.escape(p)}\b", title or "", re.IGNORECASE)
        for p in patterns
        if p.strip()
    )

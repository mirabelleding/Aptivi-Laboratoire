from dotenv import load_dotenv

from aptivi.runtime.config import paths as config_paths


def load_env() -> None:
    """Load environment variables from ~/.aptivi/settings/.env if it exists."""

    if config_paths.ENV_PATH.exists():
        load_dotenv(config_paths.ENV_PATH)

    # Also try CWD .env as fallback
    load_dotenv()


def initialize_environment() -> None:
    load_env()
    config_paths.ensure_dirs()

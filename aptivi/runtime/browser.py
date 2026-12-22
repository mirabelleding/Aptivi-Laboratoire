import os
import platform
import shutil
from pathlib import Path


def get_chrome_path() -> str:
    """
    Auto-detect Chrome/Chromium executable path, cross-platform.

    Override with CHROME_PATH environment variable.
    """
    env_path = os.environ.get("CHROME_PATH")

    if env_path is not None:
        if (
            not env_path
            or not Path(env_path).is_file()
            or not os.access(env_path, os.X_OK)
        ):
            raise FileNotFoundError("CHROME_PATH must identify an executable browser.")

        return env_path

    system = platform.system()

    if system == "Windows":
        candidates = [
            Path(
                os.environ.get(
                    "PROGRAMFILES",
                    r"C:\Program Files",
                ),
            ) / "Google/Chrome/Application/chrome.exe",
            Path(
                os.environ.get(
                    "PROGRAMFILES(X86)",
                    r"C:\Program Files (x86)",
                ),
            ) / "Google/Chrome/Application/chrome.exe",
            Path(
                os.environ.get(
                    "LOCALAPPDATA",
                    "",
                ),
            ) / "Google/Chrome/Application/chrome.exe",
        ]

    elif system == "Darwin": # macOS
        candidates = [
            Path(
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]

    else:  # Linux
        candidates = []

        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chromium-browser",
            "chromium",
        ):
            found = shutil.which(name)

            if found:
                candidates.append(
                    Path(found),
                )

    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)

    # Fall back to PATH search
    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium-browser",
        "chromium",
        "chrome",
    ):
        found = shutil.which(name)

        if found:
            return found

    raise FileNotFoundError(
        'Chrome/Chromium not found. Install Chrome or set CHROME_PATH environment '
        'variable.'
    )


def get_chrome_user_data() -> Path:
    """Default Chrome user data directory, cross-platform."""
    system = platform.system()

    if system == "Windows":
        return (
            Path(
                os.environ.get("LOCALAPPDATA", ""),
            )
            / "Google"
            / "Chrome"
            / "User Data"
        )

    elif system == "Darwin":
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / "Google"
            / "Chrome"
        )

    else:
        return Path.home() / ".config" / "google-chrome"


BASE_CDP_PORT = 9222

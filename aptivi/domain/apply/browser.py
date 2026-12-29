import logging
import os
import platform
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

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


def _kill_process_tree(pid: int) -> None:
    """
    Kill a process and all its children.

    On Windows, Chrome spawns 10+ child processes (GPU, renderer, etc.),
    so taskkill /T is needed to kill the entire tree. On Unix, os.killpg
    handles the process group.
    """
    import signal as _signal

    try:
        if platform.system() == "Windows":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )

        else:
            # Unix: kill entire process group
            import os

            try:
                os.killpg(
                    os.getpgid(pid),
                    _signal.SIGKILL,
                )

            except (ProcessLookupError, PermissionError):
                # Process already gone or owned by another user
                try:
                    os.kill(pid, _signal.SIGKILL)

                except (ProcessLookupError, PermissionError):
                    pass

    except Exception:
        logger.debug(
            "Failed to kill process tree for PID %d",
            pid,
            exc_info=True,
        )

import json
import logging
import platform
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.request import urlopen

from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config import settings as config_settings
from aptivi.runtime.infrastructure import browser as runtime_browser
from aptivi.runtime.infrastructure.browser import BASE_CDP_PORT
from aptivi.runtime.infrastructure.security import (
    private_append,
    private_directory,
)

logger = logging.getLogger(__name__)

CHROME_STARTUP_TIMEOUT = 20

CDP_POLL_INTERVAL = 0.25

class ChromeStartupError(RuntimeError):
    pass

from aptivi.runtime.infrastructure.processes import _kill_process_tree


def setup_worker_profile(worker_id: int) -> Path:
    """Create an isolated Chrome profile for a worker.

    On first run, clones from an existing worker profile (preferred, since
    it already has session cookies) or from the user's real Chrome profile.
    Subsequent runs reuse the existing worker profile.

    Args:
        worker_id: Numeric worker identifier.

    Returns:
        Path to the worker's Chrome user-data directory.
    """
    profile_dir = config_paths.CHROME_WORKER_DIR / f"worker-{worker_id}"

    if (profile_dir / "Default").exists():
        return profile_dir  # Already initialized

    # Find a source: prefer existing worker (has session cookies), else user profile
    source: Path | None = None

    for wid in range(10):
        if wid == worker_id:
            continue
        candidate = config_paths.CHROME_WORKER_DIR / f"worker-{wid}"

        if (candidate / "Default").exists():
            source = candidate
            break

    if source is None:
        source = runtime_browser.get_chrome_user_data()

    logger.info(
        "[worker-%d] Copying Chrome profile from %s (first time setup)...",
        worker_id,
        source.name,
    )
    private_directory(profile_dir)

    # Copy essential profile dirs -- skip caches and heavy transient data
    skip = {
        "ShaderCache",
        "GrShaderCache",
        "Service Worker",
        "Cache",
        "Code Cache",
        "GPUCache",
        "CacheStorage",
        "Crashpad",
        "BrowserMetrics",
        "SafeBrowsing",
        "Crowd Deny",
        "MEIPreload",
        "SSLErrorAssistant",
        "recovery",
        "Temp",
        "SingletonLock",
        "SingletonSocket",
        "SingletonCookie",
    }

    for item in source.iterdir():
        if item.name in skip:
            continue
        dst = profile_dir / item.name

        try:
            if item.is_dir():
                shutil.copytree(
                    str(item),
                    str(dst),
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(
                        "Cache",
                        "Code Cache",
                        "GPUCache",
                        "Service Worker",
                    ),
                )

            else:
                shutil.copy2(
                    str(item),
                    str(dst),
                )

        except (PermissionError, OSError):
            pass  # skip locked files

    return profile_dir

def _suppress_restore_nag(profile_dir: Path) -> None:
    """Clear Chrome's 'restore pages' nag by fixing Preferences.

    Chrome writes exit_type=Crashed when killed, which triggers a
    'Restore pages?' prompt on next launch. This patches it out.
    """
    prefs_file = profile_dir / "Default" / "Preferences"

    if not prefs_file.exists():
        return

    try:
        prefs = json.loads(
            prefs_file.read_text(encoding="utf-8"),
        )
        prefs.setdefault("profile", {})["exit_type"] = "Normal"
        prefs.setdefault("session", {})["restore_on_startup"] = 4  # 4 = open blank
        prefs.setdefault("session", {}).pop("startup_urls", None)
        prefs["credentials_enable_service"] = False
        prefs.setdefault("password_manager", {})["saving_enabled"] = False
        prefs.setdefault("autofill", {})["profile_enabled"] = False
        prefs_file.write_text(
            json.dumps(prefs),
            encoding="utf-8",
        )

    except Exception:
        logger.debug(
            "Could not patch Chrome preferences",
            exc_info=True,
        )

def wait_for_cdp(
    proc: subprocess.Popen,
    port: int,
    timeout: float = CHROME_STARTUP_TIMEOUT,
) -> None:
    deadline = time.monotonic() + timeout
    endpoint = f"http://localhost:{port}/json/version"

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise ChromeStartupError(
                f"Chrome terminated with exit code {proc.returncode}"
            )

        try:
            with urlopen(endpoint, timeout=1) as response:
                metadata = json.load(response)

            if metadata.get("webSocketDebuggerUrl"):
                return

        except (OSError, ValueError):
            pass

        time.sleep(CDP_POLL_INTERVAL)

    raise ChromeStartupError(
        f"CDP endpoint on port {port} unavailable after {timeout}s"
    )

def reset_worker_dir(worker_id: int) -> Path:
    """Wipe and recreate a worker's isolated working directory.

    Each job gets a fresh working directory so that file conflicts
    (resume PDFs, MCP configs) don't bleed between jobs.

    Args:
        worker_id: Numeric worker identifier.

    Returns:
        Path to the clean worker directory.
    """
    worker_dir = config_paths.APPLY_WORKER_DIR / f"worker-{worker_id}"

    if worker_dir.exists():
        shutil.rmtree(
            str(worker_dir),
            ignore_errors=True,
        )
    private_directory(worker_dir)

    return worker_dir


class BrowserManager:
    """Own Chrome process handles for one application run."""

    def __init__(self):
        self._chrome_procs: dict[int, subprocess.Popen] = {}
        self._chrome_lock = threading.Lock()
        self._closed = False

    def launch_chrome(
        self,
        worker_id: int,
        port: int | None = None,
        headless: bool = False,
        log_dir: Path | None = None,
    ) -> subprocess.Popen:
        """Launch a Chrome instance with remote debugging for a worker.

        Args:
            worker_id: Numeric worker identifier.
            port: CDP port. Defaults to BASE_CDP_PORT + worker_id.
            headless: Run Chrome in headless mode (no visible window).

        Returns:
            subprocess.Popen handle for the Chrome process.
        """

        with self._chrome_lock:
            if self._closed:
                raise ChromeStartupError("Browser manager is closed")

        if port is None:
            port = BASE_CDP_PORT + worker_id

        profile_dir = setup_worker_profile(worker_id)

        # A port number is not proof of process ownership.
        for host in ("127.0.0.1", "::1"):
            try:
                with socket.create_connection(
                    (host, port),
                    timeout=0.25,
                ):
                    pass

            except OSError:
                continue
            raise ChromeStartupError(
                f"CDP port {port} is already occupied; "
                "close its owning process explicitly",
            )

        # Patch preferences to suppress restore nag
        _suppress_restore_nag(profile_dir)

        chrome_exe = runtime_browser.get_chrome_path()

        cmd = [
            chrome_exe,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--profile-directory=Default",
            "--no-first-run",
            "--no-default-browser-check",
            f"--window-size={config_settings.DEFAULTS['window_size']}",
            "--disable-session-crashed-bubble",
            "--disable-features=InfiniteSessionRestore,PasswordManagerOnboarding",
            "--hide-crash-restore-bubble",
            "--noerrdialogs",
            "--password-store=basic",
            "--disable-save-password-bubble",
            "--disable-popup-blocking",
            # Block dangerous permissions at browser level
            "--deny-permission-prompts",
            "--disable-notifications",
        ]

        if headless:
            cmd.append("--headless=new")

        # On Unix, start in a new process group so we can kill the whole tree
        log_dir = log_dir or config_paths.LOG_DIR
        private_directory(log_dir)

        chrome_log = log_dir / f"chrome-{worker_id}.log"

        kwargs = {}

        if platform.system() != "Windows":
            kwargs["start_new_session"] = True

        with private_append(chrome_log) as log:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    **kwargs,
                )

            except OSError as exc:
                raise ChromeStartupError(
                    f"Could not launch Chrome: {exc}"
                ) from exc

        with self._chrome_lock:
            if self._closed:
                _kill_process_tree(proc.pid)
                raise ChromeStartupError(
                    "Run stopped during Chrome startup",
                )
            self._chrome_procs[worker_id] = proc

        try:
            wait_for_cdp(proc, port)

        except ChromeStartupError:
            self.cleanup_worker(
                worker_id,
                proc,
                port=port,
                graceful=False,
            )

            logger.exception(
                "[worker-%d] Chrome initialization failed. See %s",
                worker_id,
                chrome_log,
            )
            raise

        logger.info(
            "[worker-%d] Chrome ready on port %d (pid %d)",
            worker_id,
            port,
            proc.pid,
        )

        return proc

    def cleanup_worker(
        self,
        worker_id: int,
        process: subprocess.Popen | None,
        port: int | None = None,
        *,
        graceful: bool = True,
    ) -> None:
        """Close Chrome gracefully to persist cookies; force cleanup on failure."""

        if process and process.poll() is None:
            if graceful:
                port = (
                    port
                    if port is not None
                    else BASE_CDP_PORT + worker_id
                )

                try:
                    from playwright.sync_api import sync_playwright

                    with sync_playwright() as playwright:
                        browser = playwright.chromium.connect_over_cdp(
                            f"http://127.0.0.1:{port}",
                            timeout=5000,
                        )
                        browser.new_browser_cdp_session().send("Browser.close")

                except Exception:
                    # CDP can disconnect before acknowledging Browser.close.
                    logger.debug(
                        "[worker-%d] Chrome close request ended",
                        worker_id,
                        exc_info=True,
                    )

                try:
                    process.wait(timeout=5)

                except subprocess.TimeoutExpired:
                    _kill_process_tree(process.pid)

            else:
                _kill_process_tree(process.pid)
        with self._chrome_lock:
            self._chrome_procs.pop(worker_id, None)
        logger.info("[worker-%d] Chrome cleaned up", worker_id)

    def kill_all_chrome(self) -> None:
        """Close this run's registry and terminate only its owned processes."""
        with self._chrome_lock:
            self._closed = True
            procs = tuple(self._chrome_procs.values())
            self._chrome_procs.clear()

        for proc in procs:
            if proc.poll() is None:
                _kill_process_tree(proc.pid)

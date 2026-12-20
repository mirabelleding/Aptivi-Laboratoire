import logging
import platform
import subprocess

logger = logging.getLogger(__name__)


def _kill_process_tree(pid: int) -> None:
    """Kill a process and all its children.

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

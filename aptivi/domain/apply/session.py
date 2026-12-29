import json
import logging
import os
import platform
import re
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from aptivi.config import loaders as config_loaders
from aptivi.config import paths as config_paths
from aptivi.config import settings as config_settings
from aptivi.domain.apply import telemetry
from aptivi.domain.apply.chrome import reset_worker_dir
from aptivi.domain.apply.control import RunControl
from aptivi.domain.apply.diagnostics import archive_review
from aptivi.domain.apply.prompt import builder as prompt_mod
from aptivi.domain.apply.stream import SessionStream
from aptivi.domain.apply.watchdog import (
    ExecutionTimeoutError,
    ExecutionWatchdog,
)
from aptivi.domain.knowledge.store import (
    mark_agent_context_dispatched,
    record_agent_reflection,
)
from aptivi.ml.agents.backends import AgentBackend, get_agent_backend
from aptivi.ml.agents.commands import _build_agent_command
from aptivi.ml.agents.mcp import _build_mcp_config
from aptivi.runtime.processes import _kill_process_tree
from aptivi.runtime.security import (
    known_secrets,
    ensure_private_directory,
    private_write_text,
    redact_secrets,
    redacted_log,
)
from aptivi.ui.application import ApplicationDashboard

logger = logging.getLogger(__name__)


def run_job(
    job: dict,
    port: int,
    worker_id: int = 0,
    model: str = "sonnet",
    dry_run: bool = False,
    save_page: bool = False,
    log_dir: Path | None = None,
    agent: str | None = None,
    telemetry_attempt_id: int | None = None,
    control: RunControl | None = None,
    dashboard: ApplicationDashboard | None = None,
) -> tuple[str, int]:
    """Spawn an agent session for one job application.

    Returns:
        Tuple of (status_string, duration_ms).
    """
    control = control if control is not None else RunControl()

    if dashboard is None:
        dashboard = ApplicationDashboard(model=model)
        dashboard.init_worker(worker_id)
    prepared = _prepare_session(
        job,
        port,
        worker_id,
        model,
        dry_run,
        save_page,
        log_dir,
        agent,
        dashboard,
        telemetry_attempt_id,
    )
    worker_dir = prepared.worker_dir
    profile = prepared.profile
    secrets = prepared.secrets
    agent_prompt = prepared.agent_prompt

    backend = prepared.backend
    env = prepared.env
    cmd = prepared.cmd
    last_message_path = prepared.last_message_path
    worker_log = prepared.worker_log
    log_header = prepared.log_header

    start = time.monotonic()
    prompt_dispatched = False
    proc = None
    watchdog = None
    normal_exit = False

    stream = SessionStream(
        backend.name,
        worker_id,
        control,
        dashboard,
        telemetry_attempt_id,
        dry_run,
        secrets,
    )

    try:
        if control.stop_event.is_set():
            return (
                (
                    "usage_exhausted"
                    if control.quota_exhausted.is_set()
                    else "skipped"
                ),
                0,
            )

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(worker_dir),
            start_new_session=platform.system() != "Windows",
        )

        if not control.register(worker_id, proc):
            return (
                (
                    "usage_exhausted"
                    if control.quota_exhausted.is_set()
                    else "skipped"
                ),
                0,
            )

        watchdog = ExecutionWatchdog(
            proc,
            absolute_timeout=config_settings.DEFAULTS["apply_timeout"],
            inactivity_timeout=config_settings.DEFAULTS["inactivity_timeout"],
            tool_timeout=config_settings.DEFAULTS["tool_timeout"],
            worker_id=worker_id,
        )
        stream.watchdog = watchdog
        watchdog.start()

        prompt_dispatched = True

        try:
            proc.stdin.write(agent_prompt)
            proc.stdin.close()
            mark_agent_context_dispatched(
                telemetry_attempt_id,
                agent_prompt,
            )

        except BrokenPipeError:
            # A backend can exit before reading stdin. Still consume its
            # diagnostic stream to distinguish quota exhaustion from errors.
            pass

        with (
            redacted_log(worker_log, secrets, buffering=1) as lf,
            closing(
                watchdog.lines(proc.stdout),
            ) as lines,
        ):
            lf.write(log_header)
            result = stream.consume(lines, lf)

            if result is not None:
                watchdog.check()

                return result, int(
                    (time.monotonic() - start) * 1000,
                )

        if not control.quota_exhausted.is_set():
            watchdog.wait()

        watchdog.stop()

        if not control.quota_exhausted.is_set():
            watchdog.check()

        returncode = proc.poll()
        normal_exit = (
            returncode == 0
            and not control.quota_exhausted.is_set()
            and watchdog.reason is None
            and not control.was_interrupted(worker_id)
            and not control.stop_event.is_set()
        )

        if returncode is not None:
            proc = None

        if (
            (
                (returncode is not None and returncode < 0)
                or control.was_interrupted(worker_id)
                or control.stop_event.is_set()
            )
            and not control.quota_exhausted.is_set()
        ):
            logger.warning(
                "Agent interrupted; submission_uncertain=%s",
                stream.submission_possible or prompt_dispatched,
            )
            record_agent_reflection(
                "",
                "needs_review:interrupted",
                dry_run=dry_run,
                attempt_id=telemetry_attempt_id,
                submission_possible=stream.submission_possible or prompt_dispatched,
            )

            return "needs_review:interrupted", int(
                (time.monotonic() - start) * 1000,
            )

        if last_message_path and last_message_path.exists():
            last_message = last_message_path.read_text(
                encoding="utf-8"
            ).strip()
            stream.final_message = last_message

            if last_message and not any(
                part.strip() == last_message for part in stream.text_parts
            ):
                stream.text_parts.append(last_message)

                with redacted_log(worker_log, secrets) as lf:
                    lf.write(last_message + "\n")

        return _resolve_result(
            stream,
            control,
            prompt_dispatched,
            start,
            worker_id,
            job,
            profile,
            dry_run,
            dashboard,
        )

    except KeyboardInterrupt:
        return "needs_review:interrupted", int(
            (time.monotonic() - start) * 1000,
        )

    except Exception as e:
        return _execution_error(
            e,
            stream,
            control,
            prompt_dispatched,
            start,
            watchdog.reason if watchdog is not None else None,
            worker_id,
            secrets,
            dry_run,
            dashboard,
        )

    finally:
        if watchdog is not None:
            watchdog.stop()

        control.unregister(worker_id)

        if proc is not None:
            if proc.poll() is None:
                _kill_process_tree(proc.pid)

            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                logger.warning(
                    "Agent process %s did not terminate",
                    proc.pid,
                )

        if watchdog is not None:
            watchdog.join_reader()

        telemetry.finish_execution(
            telemetry_attempt_id,
            stream.tool_calls,
            normal_exit=normal_exit,
        )

        if last_message_path is not None:
            try:
                last_message_path.unlink(missing_ok=True)
            except OSError:
                logger.warning(
                    "Could not remove %s",
                    last_message_path,
                )

        if save_page:
            try:
                archive_review(worker_dir, worker_id, job)
            except OSError:
                logger.exception("Could not archive application review")


@dataclass(frozen=True)
class PreparedSession:
    worker_dir: Path
    profile: dict
    secrets: tuple[str, ...]
    agent_prompt: str
    backend: AgentBackend

    env: dict[str, str]
    cmd: list[str]
    last_message_path: Path | None
    worker_log: Path
    log_header: str


def _prepare_session(
    job,
    port,
    worker_id,
    model,
    dry_run,
    save_page,
    log_dir,
    agent,
    dashboard,
    attempt_id=None,
):
    worker_dir = reset_worker_dir(worker_id)
    profile = config_loaders.load_profile()
    secrets = known_secrets(profile)

    agent_prompt = prompt_mod.build_prompt(
        job=job,
        worker_dir=worker_dir,
        save_page=save_page,
        dry_run=dry_run,
        profile=profile,
        attempt_id=attempt_id,
    )

    backend = get_agent_backend(agent, model=model)
    from aptivi.domain.apply.integrations.recruitment_mail import (
        build_mail_context,
    )
    mail_context = build_mail_context(job)

    mcp_config_path = config_paths.APP_DIR / f".mcp-apply-{worker_id}.json"

    if backend.name == "claude":
        private_write_text(
            mcp_config_path,
            json.dumps(
                _build_mcp_config(port, mail_context),
            ),
        )

    env = os.environ.copy()
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)

    cmd, last_message_path = _build_agent_command(
        backend.name,
        backend.binary,
        backend.model,
        port,
        worker_id,
        worker_dir,
        mail_context,
    )

    dashboard.update_state(
        worker_id,
        status="applying",
        job_title=job["title"],
        company=job.get("site", ""),
        score=job.get("fit_score", 0),
        start_time=time.time(),
        actions=0,
        last_action="starting",
    )

    dashboard.add_event(
        f"[W{worker_id}] Starting: "
        f"{job['title'][:40]} @ {job.get('site', '')}"
    )

    log_dir = log_dir or config_paths.LOG_DIR
    ensure_private_directory(log_dir)

    worker_log = log_dir / f"worker-{worker_id}.log"
    ts_header = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_header = (
        f"\n{'=' * 60}\n"
        f"[{ts_header}] {job['title']} @ {job.get('site', '')}\n"
        f"URL: {job.get('application_url') or job['url']}\n"
        f"Score: {job.get('fit_score', 'N/A')}/10\n"
        f"{'=' * 60}\n"
    )

    return PreparedSession(
        worker_dir,
        profile,
        secrets,
        agent_prompt,
        backend,
        env,
        cmd,
        last_message_path,
        worker_log,
        log_header,
    )


def _resolve_result(
    stream,
    control,
    prompt_dispatched,
    start,
    worker_id,
    job,
    profile,
    dry_run,
    dashboard,
):
    output = "\n".join(stream.text_parts)

    elapsed = int(
        time.monotonic() - start,
    )
    duration_ms = int(
        (time.monotonic() - start) * 1000,
    )

    matches = re.findall(
        r"(?m)^RESULT:"
        r"(APPLIED|DRY_RUN|FAILED|EXPIRED|CAPTCHA|LOGIN_ISSUE|"
        r"NEEDS_REVIEW|EXCLUDED|HUMAN_REQUIRED)"
        r"(?::([a-z][a-z0-9_]*))?[ \t]*$",
        output,
    )

    if matches:
        status, reason = matches[-1]
        status = status.lower()
        reason = re.sub(
            r'[*`"]+$',
            "",
            reason.strip(),
        ).strip()

        dashboard.add_event(
            f"[W{worker_id}] {status.upper()} ({elapsed}s): "
            f"{reason or job['title'][:30]}"
        )

        dashboard.update_state(
            worker_id,
            status=status,
            last_action=reason or status,
        )

        result = f"{status}:{reason}" if reason else status
        record_agent_reflection(
            stream.final_message,
            result,
            dry_run=dry_run,
            profile=profile,
            attempt_id=stream.telemetry_attempt_id,
            submission_possible=stream.submission_possible,
        )

        return result, duration_ms

    if control.quota_exhausted.is_set():
        uncertain = (
            stream.submission_possible
            or (prompt_dispatched and not stream.local_quota)
        )

        result = (
            "usage_exhausted:submission_uncertain"
            if uncertain
            else "usage_exhausted"
        )

        return result, duration_ms

    dashboard.update_state(
        worker_id,
        status="failed",
        last_action=f"no result ({elapsed}s)",
    )

    record_agent_reflection(
        stream.final_message,
        "failed:no_result_line",
        dry_run=dry_run,
        profile=profile,
        attempt_id=stream.telemetry_attempt_id,
    )

    return "failed:no_result_line", duration_ms



def _execution_error(
    e,
    stream,
    control,
    prompt_dispatched,
    start,
    timeout_reason,
    worker_id,
    secrets,
    dry_run,
    dashboard,
):
    duration_ms = int(
        (time.monotonic() - start) * 1000,
    )

    if control.quota_exhausted.is_set():
        uncertain = (
            stream.submission_possible
            or (prompt_dispatched and not stream.local_quota)
        )

        result = (
            "usage_exhausted:submission_uncertain"
            if uncertain
            else "usage_exhausted"
        )

        return result, duration_ms

    if (
        (control.stop_event.is_set() or control.was_interrupted(worker_id))
        and not timeout_reason
    ):
        logger.warning(
            "Agent interrupted; submission_uncertain=%s",
            stream.submission_possible or prompt_dispatched,
        )

        return "needs_review:interrupted", duration_ms

    if timeout_reason or isinstance(
        e,
        (ExecutionTimeoutError, subprocess.TimeoutExpired),
    ):
        reason = timeout_reason or "execution_timeout"
        result = f"needs_review:{reason}"
        # A dispatched prompt can have unobserved effects if the stream stalls.
        uncertain = stream.submission_possible or prompt_dispatched
        logger.warning(
            "Agent stopped: %s; submission_uncertain=%s",
            reason,
            uncertain,
            extra={"worker_id": worker_id},
        )
        dashboard.add_event(f"[W{worker_id}] {reason.replace('_', ' ')}")
        dashboard.update_state(
            worker_id,
            status="needs_review",
            last_action=reason,
        )

        record_agent_reflection(
            "",
            result,
            dry_run=dry_run,
            attempt_id=stream.telemetry_attempt_id,
        )

        return result, duration_ms

    safe_error = redact_secrets(
        str(e),
        secrets,
    )

    logger.error(
        "Agent execution failed: %s: %s",
        type(e).__name__,
        safe_error,
        extra={"worker_id": worker_id},
    )
    dashboard.add_event(f"[W{worker_id}] ERROR: {safe_error[:40]}")

    dashboard.update_state(
        worker_id,
        status="needs_review",
        last_action=f"ERROR: {safe_error[:25]}",
    )

    record_agent_reflection(
        "",
        "needs_review:execution_error",
        dry_run=dry_run,
        attempt_id=stream.telemetry_attempt_id,
    )

    return "needs_review:execution_error", duration_ms

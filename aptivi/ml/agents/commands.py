import shlex
from pathlib import Path

from aptivi.config import paths as config_paths
from aptivi.ml.agents.backends import get_agent_backend
from aptivi.ml.agents.mcp import _build_codex_overrides
from aptivi.runtime.browser import BASE_CDP_PORT


def build_manual_command(
    *,
    agent: str | None = None,
    model: str = "sonnet",
    worker_id: int = 0,
    prompt_file: Path,
) -> str:
    backend = get_agent_backend(agent, model=model)
    port = BASE_CDP_PORT + worker_id
    mcp_path = config_paths.APP_DIR / f".mcp-apply-{worker_id}.json"

    if backend.name == "codex":
        return (
            f"codex exec --model {backend.model} --dangerously-bypass-approvals-and-sandbox "
            f'--cd "{config_paths.APP_DIR}" --skip-git-repo-check '
            f"{shlex.join(_build_codex_overrides(port))} "
            f'--output-last-message "{prompt_file.with_suffix(".last-message.txt")}" '
            f'< "{prompt_file}"'
        )

    return (
        f"claude --model {backend.model} -p "
        f"--mcp-config {mcp_path} "
        f"--permission-mode bypassPermissions < {prompt_file}"
    )


def _build_agent_command(
    backend_name: str,
    binary: str,
    model: str,
    port: int,
    worker_id: int,
    worker_dir: Path,
    mail_context: str = "",
) -> tuple[list[str], Path | None]:
    """Build the runtime command for the selected backend."""

    if backend_name == "codex":
        last_message_path = worker_dir / "last-message.txt"
        cmd = [
            binary,
            "exec",
            "--json",
            "--model",
            model,
            "--dangerously-bypass-approvals-and-sandbox",
            "--cd",
            str(worker_dir),
            "--skip-git-repo-check",
            "--output-last-message",
            str(last_message_path),
            *_build_codex_overrides(port, mail_context),
            "-",
        ]

        return cmd, last_message_path

    mcp_config_path = config_paths.APP_DIR / f".mcp-apply-{worker_id}.json"
    cmd = [
        binary,
        "--model",
        model,
        "-p",
        "--mcp-config",
        str(mcp_config_path),
        "--permission-mode",
        "bypassPermissions",
        "--no-session-persistence",
        "--disallowedTools",
        (
            "mcp__gmail__draft_email,mcp__gmail__modify_email,"
            "mcp__gmail__delete_email,mcp__gmail__download_attachment,"
            "mcp__gmail__batch_modify_emails,mcp__gmail__batch_delete_emails,"
            "mcp__gmail__create_label,mcp__gmail__update_label,"
            "mcp__gmail__delete_label,mcp__gmail__get_or_create_label,"
            "mcp__gmail__list_email_labels,mcp__gmail__create_filter,"
            "mcp__gmail__list_filters,mcp__gmail__get_filter,"
            "mcp__gmail__delete_filter"
        ),
        "--output-format",
        "stream-json",
        "--verbose",
        "-",
    ]

    return cmd, None

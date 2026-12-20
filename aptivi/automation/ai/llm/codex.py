import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class CodexLLMClient:
    """Thin wrapper that turns Codex CLI into an LLM provider."""

    def __init__(self, model: str) -> None:
        self.model = model
        self._codex_bin = shutil.which("codex") or "codex"

        from aptivi.runtime.infrastructure.capabilities import (
            codex_login_status,
        )

        ok, detail = codex_login_status()

        if not ok:
            raise RuntimeError(
                "Codex provider selected, but Codex is not logged in. "
                f"Run `codex login` first ({detail})."
            )

    @staticmethod
    def _messages_to_prompt(messages: list[dict]) -> str:
        blocks: list[str] = []

        for message in messages:
            role = str(
                message.get("role", "user"),
            ).upper()
            content = str(
                message.get("content", ""),
            ).strip()

            if not content:
                continue
            blocks.append(f"{role}:\n{content}")
        blocks.append("ASSISTANT:")

        return "\n\n".join(blocks).strip() + "\n"

    @staticmethod
    def _extract_jsonl_message(stdout: str) -> str:
        """Best-effort extraction of the last assistant message from JSONL."""
        last_text = ""

        for line in stdout.splitlines():
            line = line.strip()

            if not line:
                continue

            try:
                event = json.loads(line)

            except json.JSONDecodeError:
                continue

            item = (
                event.get("item")
                if isinstance(event, dict)
                else None
            )

            if not isinstance(item, dict):
                continue

            if item.get("type") in {"agent_message", "message"}:
                text = item.get("text") or item.get("content") or ""

                if isinstance(text, str) and text.strip():
                    last_text = text.strip()

        return last_text

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> str:
        """Send a chat completion request through the Codex CLI."""
        del temperature, max_tokens

        prompt = self._messages_to_prompt(messages)
        fd, last_message = tempfile.mkstemp(
            prefix="aptivi-codex-",
            suffix=".txt",
        )
        os.close(fd)
        last_message_path = Path(last_message)

        try:
            cmd = [
                self._codex_bin,
                "exec",
                "--json",
                "--ephemeral",
                "--ignore-user-config",
                "--ignore-rules",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--model",
                self.model,
                "--output-last-message",
                str(last_message_path),
                "-",
            ]

            proc = subprocess.run(
                cmd,
                input=prompt,
                text=True,
                capture_output=True,
                check=False,
            )

            if last_message_path.exists():
                last_message = last_message_path.read_text(encoding="utf-8").strip()

                if last_message and proc.returncode == 0:
                    return last_message

            fallback = self._extract_jsonl_message(proc.stdout or "")

            if fallback and proc.returncode == 0:
                return fallback

            detail = (proc.stderr or proc.stdout or "").strip()

            if not detail:
                detail = "Codex returned no assistant message."
            raise RuntimeError(
                f"Codex request failed with exit code {proc.returncode}: {detail[:500]}"
            )

        finally:
            try:
                last_message_path.unlink(missing_ok=True)

            except OSError:
                pass

    def ask(self, prompt: str, **kwargs) -> str:
        """Convenience: single user prompt -> assistant response."""

        return self.chat(
            [
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            **kwargs,
        )

    def close(self) -> None:
        return None

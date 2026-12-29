import json
import os
import stat

import pytest

from aptivi.runtime.security import (
    known_secrets,
    private_append,
    ensure_private_directory,
    private_write_text,
    redact_secrets,
    redacted_log,
)


def test_secret_redaction(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-provider-key")
    password = 'p"a\\ss\nword'
    secrets = known_secrets({
        "portal_credentials": {"password": password},
    })

    assert password in secrets and "test-provider-key" in secrets

    source = f"raw={password} encoded={json.dumps(password)} key=test-provider-key"
    result = redact_secrets(source, secrets)

    assert password not in result
    assert json.dumps(password)[1:-1] not in result
    assert "test-provider-key" not in result
    assert result.count("[REDACTED]") == 3
    assert (
        redact_secrets("unrelated message", ("",))
        == "unrelated message"
    )


def test_private_files_and_redacted_log(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir()
    ensure_private_directory(directory)
    target = directory / "profile.json"
    target.write_text("old", encoding="utf-8")

    private_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    log = directory / "worker.log"
    with redacted_log(log, ("my-password",), buffering=1) as writer:
        writer.write("secret=my-password\n")
        writer.flush()
    with private_append(log) as writer:
        writer.write("ordinary message\n")
    assert (
        log.read_text(encoding="utf-8")
        == "secret=[REDACTED]\nordinary message\n"
    )

    if os.name == "posix":
        assert stat.S_IMODE(
            directory.stat().st_mode,
        ) == 0o700
        assert stat.S_IMODE(
            target.stat().st_mode,
        ) == 0o600
        assert stat.S_IMODE(
            log.stat().st_mode,
        ) == 0o600


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics",
)
def test_diagnostic_paths_do_not_follow_symlinks(tmp_path):
    victim = tmp_path / "outside"
    victim.write_text("untouched", encoding="utf-8")
    link = tmp_path / "log"
    link.symlink_to(victim)
    with pytest.raises(OSError):
        private_append(link)
    private_write_text(link, "replacement")

    assert not link.is_symlink()
    assert victim.read_text(encoding="utf-8") == "untouched"
    directory = tmp_path / "directory"
    directory.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError):
        ensure_private_directory(directory)

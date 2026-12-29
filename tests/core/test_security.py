import errno
import json
import os
import stat
from pathlib import Path

import pytest
from aptivi.core import security

POSIX = pytest.mark.skipif(
    os.name != "posix",
    reason="Requires POSIX filesystem semantics",
)


def test_ensure_private_directory_creates_directory(tmp_path):
    path = tmp_path / "parent" / "private"
    security.ensure_private_directory(path)

    assert path.is_dir()

    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o700


@POSIX
def test_ensure_private_directory_restricts_only_target(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    parent.chmod(0o755)
    path = parent / "private"
    path.mkdir()
    path.chmod(0o755)

    security.ensure_private_directory(path)

    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert stat.S_IMODE(parent.stat().st_mode) == 0o755


def test_ensure_private_directory_respects_exist_ok(tmp_path):
    path = tmp_path / "private"
    path.mkdir()

    with pytest.raises(FileExistsError):
        security.ensure_private_directory(path, exist_ok=False)


def test_ensure_private_directory_rejects_regular_file(tmp_path):
    path = tmp_path / "file"
    path.write_text("untouched", encoding="utf-8")

    with pytest.raises(OSError):
        security.ensure_private_directory(path)

    assert path.read_text(encoding="utf-8") == "untouched"


@POSIX
def test_ensure_private_directory_rejects_symlink(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    target.chmod(0o755)
    link = tmp_path / "private"
    link.symlink_to(target, target_is_directory=True)

    with pytest.raises(
        OSError, match="private application directory",
    ):
        security.ensure_private_directory(link)

    assert link.is_symlink()
    assert stat.S_IMODE(target.stat().st_mode) == 0o755


@pytest.mark.parametrize("existing", [False, True])
def test_write_private_text_file(tmp_path, existing):
    path = tmp_path / "profile.yaml"

    if existing:
        path.write_text("old text", encoding="utf-8")

        if os.name == "posix":
            path.chmod(0o644)

    text = "Résumé\nNew configuration\n"
    security.write_private_text_file(path, text)

    assert path.read_text(encoding="utf-8") == text
    assert list(tmp_path.iterdir()) == [path]

    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@POSIX
def test_write_private_text_file_does_not_follow_symlink(tmp_path):
    target = tmp_path / "target"
    target.write_text("untouched", encoding="utf-8")
    link = tmp_path / "profile.yaml"
    link.symlink_to(target)

    security.write_private_text_file(link, "replacement")

    assert not link.is_symlink()
    assert link.read_text(encoding="utf-8") == "replacement"
    assert target.read_text(encoding="utf-8") == "untouched"


@POSIX
def test_write_private_text_file_replaces_hard_link(tmp_path):
    target = tmp_path / "target"
    target.write_text("untouched", encoding="utf-8")
    link = tmp_path / "profile.yaml"
    os.link(target, link)

    security.write_private_text_file(link, "replacement")

    assert link.read_text(encoding="utf-8") == "replacement"
    assert target.read_text(encoding="utf-8") == "untouched"
    assert link.stat().st_ino != target.stat().st_ino


@pytest.mark.parametrize(
    "operation",
    ["fsync", "replace", pytest.param("fchmod", marks=POSIX)],
)
def test_write_private_text_file_cleans_up_on_failure(
    tmp_path, monkeypatch, operation,
):
    path = tmp_path / "profile.yaml"
    path.write_text("original", encoding="utf-8")
    failure = OSError("Simulated write failure")

    def fail(*args, **kwargs):
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(security.os, operation, fail)

        with pytest.raises(OSError) as err:
            security.write_private_text_file(path, "replacement")

    assert err.value is failure
    assert path.read_text(encoding="utf-8") == "original"
    assert list(tmp_path.iterdir()) == [path]


def test_write_private_text_file_requires_parent_directory(tmp_path):
    path = tmp_path / "missing" / "profile.yaml"

    with pytest.raises(FileNotFoundError):
        security.write_private_text_file(path, "text")

    assert not path.parent.exists()


@pytest.mark.parametrize("existing", [False, True])
def test_open_private_append_stream_appends(tmp_path, existing):
    path = tmp_path / "worker.log"
    original = "previous\n" if existing else ""

    if existing:
        path.write_text(original, encoding="utf-8")

        if os.name == "posix":
            path.chmod(0o644)

    with security.open_private_append_stream(path) as stream:
        stream.write("new entry\n")

    assert stream.closed
    assert (
        path.read_text(encoding="utf-8") == original + "new entry\n"
    )

    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@POSIX
@pytest.mark.parametrize("target_exists", [True, False])
def test_open_private_append_stream_rejects_symlink(
    tmp_path, target_exists,
):
    target = tmp_path / "target"

    if target_exists:
        target.write_text("untouched", encoding="utf-8")
        target.chmod(0o644)

    link = tmp_path / "worker.log"
    link.symlink_to(target)

    with pytest.raises(OSError, match="symlink"):
        security.open_private_append_stream(link)

    assert link.is_symlink()

    if target_exists:
        assert target.read_text(encoding="utf-8") == "untouched"
        assert stat.S_IMODE(target.stat().st_mode) == 0o644

    else:
        assert not target.exists()


@pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "O_NOFOLLOW"),
    reason="Requires O_NOFOLLOW",
)
def test_open_private_append_stream_rejects_link_at_open(
    tmp_path, monkeypatch,
):
    target = tmp_path / "target"
    target.write_text("untouched", encoding="utf-8")
    target.chmod(0o644)
    link = tmp_path / "worker.log"
    link.symlink_to(target)

    # Simulate a symlink appearing after the preliminary path check.
    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_symlink", lambda self: False)

        with pytest.raises(OSError):
            security.open_private_append_stream(link)

    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "untouched"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@POSIX
def test_open_private_append_stream_rejects_hard_link(tmp_path):
    target = tmp_path / "target"
    target.write_text("untouched", encoding="utf-8")
    target.chmod(0o644)
    link = tmp_path / "worker.log"
    os.link(target, link)

    with pytest.raises(
        OSError, match="regular file with a single link",
    ):
        security.open_private_append_stream(link)

    assert target.read_text(encoding="utf-8") == "untouched"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@POSIX
def test_open_private_append_stream_rejects_fifo(tmp_path):
    path = tmp_path / "worker.log"
    os.mkfifo(path)

    # An open read end prevents the writer from blocking at os.open.
    reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)

    try:
        with pytest.raises(OSError, match="regular file"):
            security.open_private_append_stream(path)

    finally:
        os.close(reader)

    assert stat.S_ISFIFO(path.stat().st_mode)


@pytest.mark.parametrize(
    "operation",
    ["fstat", pytest.param("fchmod", marks=POSIX), "fdopen"],
)
def test_open_private_append_stream_closes_descriptor_on_failure(
    tmp_path, monkeypatch, operation,
):
    path = tmp_path / "worker.log"
    failure = OSError("Simulated stream failure")
    descriptors = []

    def fail(fd, *args, **kwargs):
        descriptors.append(fd)
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(security.os, operation, fail)

        with pytest.raises(OSError) as err:
            security.open_private_append_stream(path)

    assert err.value is failure
    assert len(descriptors) == 1

    with pytest.raises(OSError) as err:
        os.fstat(descriptors[0])

    assert err.value.errno == errno.EBADF


def test_open_private_append_stream_rejects_unbuffered_text(tmp_path):
    path = tmp_path / "worker.log"

    with pytest.raises(ValueError):
        security.open_private_append_stream(path, buffering=0)

    assert not path.exists()


@pytest.mark.parametrize("secrets", [(), ("",)])
def test_secret_redactor_preserves_text_without_secrets(secrets):
    redactor = security.SecretRedactor(secrets)

    assert redactor.redact("ordinary message") == "ordinary message"


def test_secret_redactor_masks_plain_and_json_escaped_values():
    secret = 'synthetic"\\\né'
    redactor = security.SecretRedactor([secret])
    variants = (
        secret,
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
    )

    for variant in variants:
        assert (
            redactor.redact(f"value={variant}") == "value=[REDACTED]"
        )


def test_secret_redactor_prioritizes_longer_overlapping_values():
    redactor = security.SecretRedactor([
        "synthetic-key", "synthetic-key-extended", "synthetic-key",
    ])

    assert (
        redactor.redact("synthetic-key-extended synthetic-key")
        == "[REDACTED] [REDACTED]"
    )


def test_secret_redactor_matches_regex_characters_literally():
    redactor = security.SecretRedactor(["test.[key]*+"])

    assert (
        redactor.redact("test.[key]*+ unrelated test.key")
        == "[REDACTED] unrelated test.key"
    )


def test_secret_redactor_collects_runtime_credentials(monkeypatch):
    for key in tuple(os.environ):
        if key.endswith("_KEY"):
            monkeypatch.delenv(key, raising=False)

    for key, value in {
        "LLM_API_KEY": "synthetic-provider-key",
        "CUSTOM_API_KEY": "synthetic-custom-key",
        "EMPTY_KEY": "",
        "UNRELATED_SETTING": "not-a-credential",
    }.items():
        monkeypatch.setenv(key, value)

    redactor = security.SecretRedactor.from_runtime({
        "portal_credentials": {"password": "synthetic-password"},
    })
    text = (
        "synthetic-provider-key synthetic-custom-key "
        "synthetic-password not-a-credential"
    )

    assert (
        redactor.redact(text)
        == "[REDACTED] [REDACTED] [REDACTED] not-a-credential"
    )


@pytest.mark.parametrize(
    "profile",
    [
        {},
        {"portal_credentials": {}},
        {"portal_credentials": {"password": ""}},
        {"portal_credentials": {"password": None}},
        {"portal_credentials": {"password": False}},
    ],
)
def test_secret_redactor_ignores_missing_profile_credentials(
    monkeypatch, profile,
):
    for key in tuple(os.environ):
        if key.endswith("_KEY"):
            monkeypatch.delenv(key, raising=False)

    redactor = security.SecretRedactor.from_runtime(profile)

    assert redactor.redact("ordinary message") == "ordinary message"


def test_open_redacted_log_redacts_and_appends(tmp_path):
    path = tmp_path / "worker.log"
    path.write_text("previous\n", encoding="utf-8")

    with security.open_redacted_log(
        path, ["synthetic-password"], buffering=1,
    ) as writer:
        writer.write("password=synthetic-password\n")
        writer.flush()
        writer.write("ordinary message\n")

    assert (
        path.read_text(encoding="utf-8")
        == "previous\npassword=[REDACTED]\nordinary message\n"
    )

    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    with pytest.raises(ValueError):
        writer.flush()


def test_open_redacted_log_closes_stream_on_exception(tmp_path):
    path = tmp_path / "worker.log"

    with pytest.raises(RuntimeError, match="simulated interruption"):
        with security.open_redacted_log(
            path, ["synthetic-password"],
        ) as writer:
            writer.write("synthetic-password\n")
            raise RuntimeError("simulated interruption")

    assert path.read_text(encoding="utf-8") == "[REDACTED]\n"

    with pytest.raises(ValueError):
        writer.flush()

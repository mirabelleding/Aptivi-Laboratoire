import logging
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from rich.logging import RichHandler
from typer.testing import CliRunner

from aptivi.cli import app
from aptivi.config import loaders, paths
from aptivi.domain.apply import manual
from aptivi.domain.apply import runner as application_runner
from aptivi.domain.pipeline import runner
from aptivi.domain.pipeline import services as pipeline
from aptivi.runtime import capabilities

client = CliRunner()
application_cli = import_module("aptivi.domain.apply.services")


@pytest.fixture
def operations(monkeypatch) -> Mock:
    operations = Mock()
    operations.prepare.return_value = {"errors": {}}
    monkeypatch.setattr(runner, "run_pipeline", operations.prepare)
    monkeypatch.setattr(pipeline, "load_env", operations.load_env)
    monkeypatch.setattr(pipeline, "load_search_config", dict)
    monkeypatch.setattr(capabilities, "check_tier", operations.check_tier)
    monkeypatch.setattr(pipeline, "run_apply", operations.apply)

    return operations


@pytest.mark.parametrize(
    "stage",
    ["acquire", "score"],
)
def test_independent_preparation(stage: str, operations: Mock) -> None:
    result = client.invoke(app, [stage])

    assert result.exit_code == 0, result.output
    operations.prepare.assert_called_once_with(
        stages=[stage],
        workers=1,
        sources=None,
        concurrent=False,
    )

    if stage == "score":
        operations.check_tier.assert_called_once_with(2, "AI scoring")

    else:
        operations.check_tier.assert_not_called()

    operations.apply.assert_not_called()


@pytest.mark.parametrize(
    "stages",
    [
        ["acquire"], ["score"], ["apply"],
        ["acquire", "score"], ["acquire", "apply"], ["score", "apply"],
        ["acquire", "score", "apply"],
    ],
)
def test_pipe_selects_only_requested_stages(
    stages: list[str],
    operations: Mock,
) -> None:
    result = client.invoke(app, ["pipe", *stages])

    assert result.exit_code == 0, result.output
    preparation = [stage for stage in stages if stage != "apply"]
    expected = []

    if preparation:
        expected.append(call.load_env())

        if "score" in preparation:
            expected.append(call.check_tier(2, "AI scoring"))

        expected.append(call.prepare(
            stages=preparation,
            workers=1,
            sources=None,
            concurrent=False,
        ))

    if "apply" in stages:
        expected.append(call.apply(
            limit=None,
            workers=1,
            min_score=7,
            model=None,
            agent="auto",
            continuous=False,
            dry_run=False,
            headless=False,
            show_log=False,
            url=None,
            save_page=False,
        ))

    assert operations.mock_calls == expected


def test_pipe_options_route_to_the_correct_stage(operations: Mock) -> None:
    result = client.invoke(app, [
        "pipe", "--concurrent",
        "acquire",
        "-w", "4",
        "--source", "greenhouse",
        "--source", "lever",
        "score",
        "apply",
        "-w", "3",
        "--limit", "10",
        "--min-score", "8",
        "--agent", "codex",
        "--model", "test-model",
        "--dry-run",
        "--headless",
        "--continuous",
        "--show-log",
        "--url", "https://example.com/job",
        "--save-page",
    ])

    assert result.exit_code == 0, result.output
    operations.prepare.assert_called_once_with(
        stages=["acquire", "score"],
        workers=4,
        sources=["greenhouse", "lever"],
        concurrent=True,
    )
    operations.apply.assert_called_once_with(
        limit=10,
        workers=3,
        min_score=8,
        model="test-model",
        agent="codex",
        continuous=True,
        dry_run=True,
        headless=True,
        show_log=True,
        url="https://example.com/job",
        save_page=True,
    )
    assert [operation[0] for operation in operations.mock_calls] == [
        "load_env", "check_tier", "prepare", "apply",
    ]


def test_acquire_worker_and_source_options(operations: Mock) -> None:
    result = client.invoke(app, [
        "acquire", "--workers", "4", "--source", "workday",
    ])

    assert result.exit_code == 0, result.output
    operations.prepare.assert_called_once_with(
        stages=["acquire"],
        workers=4,
        sources=["workday"],
        concurrent=False,
    )


@pytest.mark.parametrize(
    "args",
    [
        ["run"],
        ["pipe"],
        ["pipe", "unknown"],
        ["pipe", "all"],
        ["pipe", "score", "acquire"],
        ["pipe", "apply", "score"],
        ["pipe", "acquire", "acquire"],
        ["pipe", "apply", "apply"],
        ["pipe", "acquire", "status"],
        ["acquire", "score"],
        ["acquire", "--dry-run"],
        ["score", "--dry-run"],
        ["--dry-run", "apply"],
        ["pipe", "acquire", "score", "--dry-run"],
        ["pipe", "acquire", "--limit", "1"],
        ["pipe", "acquire", "--apply-workers", "1"],
        ["pipe", "score", "--headless"],
        ["pipe", "score", "--agent", "auto"],
        ["pipe", "score", "--workers", "1"],
        ["pipe", "score", "--source", "greenhouse"],
        ["pipe", "apply", "--source", "lever"],
        ["pipe", "--concurrent", "acquire", "apply"],
        ["pipe", "--concurrent", "score", "apply"],
        ["pipe", "acquire", "apply", "--workers", "0"],
        ["pipe", "acquire", "--discovery-workers", "2"],
        ["acquire", "--enrichment-workers", "2"],
        ["acquire", "--workers", "0"],
        ["pipe", "acquire", "apply", "--apply-workers", "0"],
        ["pipe", "acquire", "apply", "--export-prompt"],
        ["pipe", "apply", "--mark-applied", "https://example.com/job"],
        ["pipe", "apply", "--gen"],
    ],
)
def test_invalid_commands_do_not_execute(
    args: list[str],
    operations: Mock,
) -> None:
    result = client.invoke(app, args)

    assert result.exit_code != 0, result.output
    assert operations.mock_calls == []


def test_invalid_provider_prevents_all_stages(operations: Mock) -> None:
    result = client.invoke(app, [
        "pipe",
        "acquire", "--source", "unknown",
        "score",
        "apply",
    ])

    assert result.exit_code != 0
    assert "Unknown discovery source" in result.output

    operations.prepare.assert_not_called()
    operations.check_tier.assert_not_called()
    operations.apply.assert_not_called()


@pytest.mark.parametrize("concurrent", [False, True])
@pytest.mark.parametrize("status", ["failed", "interrupted"])
def test_preparation_failure_prevents_application(
    concurrent: bool,
    status: str,
    operations: Mock,
) -> None:
    operations.prepare.return_value = {"errors": {"acquire": status}}
    args = ["pipe", "acquire", "score", "apply"]

    if concurrent:
        args.insert(1, "--concurrent")

    result = client.invoke(app, args)

    assert result.exit_code == 1
    operations.apply.assert_not_called()


def test_partial_preparation_uses_existing_application_queue(
    operations: Mock,
) -> None:
    operations.prepare.return_value = {
        "stages": [{"stage": "acquire", "status": "partial"}],
        "errors": {},
    }
    result = client.invoke(app, ["pipe", "acquire", "apply"])

    assert result.exit_code == 0, result.output
    operations.apply.assert_called_once()


@pytest.fixture
def application_runtime(tmp_path, monkeypatch) -> Mock:
    operations = Mock()
    backend = SimpleNamespace(name="codex", model="test-model")
    monkeypatch.setattr(
        application_cli,
        "initialize_environment",
        operations.initialize,
    )
    monkeypatch.setattr(
        application_cli,
        "get_agent_backend",
        lambda **_: backend,
    )
    monkeypatch.setattr(capabilities, "check_tier", operations.check_tier)
    monkeypatch.setattr(loaders, "load_search_config", dict)
    monkeypatch.setattr(
        loaders, "load_profile",
        lambda: {
            "personal": {},
            "work_authorization": {},
            "compensation": {},
        },
    )

    for name in ("PROFILE_PATH", "RESUME_PATH", "RESUME_PDF_PATH"):
        path = tmp_path / name
        path.touch()
        monkeypatch.setattr(paths, name, path)

    monkeypatch.setenv("APTIVI_AGENT", "")
    monkeypatch.setattr(application_runner, "main", operations.run)

    for handler in logging.getLogger().handlers:
        if isinstance(handler, RichHandler):
            monkeypatch.setattr(handler, "level", handler.level)

    return operations


@pytest.mark.parametrize("prefix", [["apply"], ["pipe", "apply"]])
def test_application_entry_points_share_execution(
    prefix: list[str],
    application_runtime: Mock,
) -> None:
    result = client.invoke(app, [
        *prefix,
        "--workers", "2",
        "--dry-run",
        "-l", "1",
    ])

    assert result.exit_code == 0, result.output
    application_runtime.run.assert_called_once_with(
        limit=1,
        target_url=None,
        min_score=7,
        headless=False,
        model="test-model",
        dry_run=True,
        continuous=False,
        workers=2,
        agent="codex",
        save_page=False,
    )


def test_export_prompt_uses_actual_function_signature(
    tmp_path,
    monkeypatch,
    application_runtime: Mock,
) -> None:
    url = "https://example.com/job"
    prompt = tmp_path / "prompt.txt"
    exported = Mock()

    def export(target_url, min_score=7, worker_id=0, dry_run=False):
        exported(target_url, min_score, worker_id, dry_run)

        return prompt

    monkeypatch.setattr(manual, "export_application_prompt", export)
    commands = import_module("aptivi.ml.agents.commands")
    monkeypatch.setattr(
        commands, "build_manual_command", lambda **_: "manual command",
    )
    result = client.invoke(app, [
        "apply", "--export-prompt", "--url", url, "--dry-run",
        "--min-score", "9",
    ])

    assert result.exit_code == 0, result.output
    assert "manual command" in result.output
    exported.assert_called_once_with(url, 9, 0, True)
    application_runtime.run.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["apply", "--gen"],
        ["apply", "--export-prompt"],
        ["apply", "--export-prompt", "--reset-failed"],
        ["apply", "--mark-applied", "https://example.com/job", "--dry-run"],
        ["apply", "--workers", "0"],
        ["apply", "--mark-applied", ""],
        ["apply", "--fail-reason", "manual"],
        ["apply", "--url", ""],
    ],
)
def test_invalid_application_utilities_do_not_initialize(
    args: list[str],
    application_runtime: Mock,
) -> None:
    result = client.invoke(app, args)

    assert result.exit_code != 0, result.output
    application_runtime.initialize.assert_not_called()


def test_manual_marking_remains_standalone(
    monkeypatch,
    application_runtime: Mock,
) -> None:
    mark = Mock()
    monkeypatch.setattr(manual, "mark_job", mark)
    url = "https://example.com/job"
    result = client.invoke(app, ["apply", "--mark-applied", url])

    assert result.exit_code == 0, result.output
    mark.assert_called_once_with(url, "applied")
    application_runtime.run.assert_not_called()

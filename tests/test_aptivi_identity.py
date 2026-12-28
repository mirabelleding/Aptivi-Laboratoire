import subprocess
import sys
from importlib.metadata import distribution

from typer.testing import CliRunner

from aptivi import __version__
from aptivi.cli import app


def test_distribution_entry_point() -> None:
    entry_points = {
        entry.name: entry.value
        for entry in distribution("aptivi-laboratoire").entry_points
        if entry.group == "console_scripts"
    }

    assert entry_points["aptivi"] == "aptivi.cli:app"
    assert not {"applypilot", "pilot"} & entry_points.keys()


def test_cli_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0, result.output
    assert f"aptivi {__version__}" in result.output


def test_services_import_without_cli_initialization() -> None:
    subprocess.run(
        [
            sys.executable, "-c",
            "import sys\n"
            "import aptivi.domain.apply.services\n"
            "import aptivi.domain.pipeline.services\n"
            "assert 'aptivi.cli.app' not in sys.modules",
        ],
        check=True,
    )

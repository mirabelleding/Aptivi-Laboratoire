from __future__ import annotations

import json
import os
import sys

from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config import settings as config_settings


def build_playwright_override_args(cdp_port: int) -> list[str]:
    """Build `codex exec -c` overrides for the Playwright MCP server."""
    args = [
        "@playwright/mcp@latest",
        f"--cdp-endpoint=http://localhost:{cdp_port}",
        f"--viewport-size={config_settings.DEFAULTS['viewport']}",
        "--caps=vision",
    ]

    return [
        "-c",
        'mcp_servers.playwright.command="npx"',
        "-c",
        f"mcp_servers.playwright.args={json.dumps(args)}",
    ]


def build_simplify_mcp_config(cdp_port: int) -> dict:
    return {
        "command": sys.executable,
        "args": [
            "-m",
            "aptivi.automation.integrations.simplify_mcp",
            "--cdp-port",
            str(cdp_port),
        ],
    }


def build_simplify_override_args(cdp_port: int) -> list[str]:
    server = build_simplify_mcp_config(cdp_port)

    return [
        "-c",
        f'mcp_servers.simplify.command={json.dumps(server["command"])}',
        "-c",
        f'mcp_servers.simplify.args={json.dumps(server["args"])}',
        "-c",
        'mcp_servers.simplify.tools.autofill.approval_mode="approve"',
    ]


def build_gmail_override_args(mail_context: str = "") -> list[str]:
    return [
        "-c",
        f"mcp_servers.gmail.command={json.dumps(sys.executable)}",
        "-c",
        'mcp_servers.gmail.args=["-m", '
        '"aptivi.automation.integrations.gmail_mcp"]',
        "-c",
        (
            "mcp_servers.gmail.env.APTIVI_DIR="
            f"{json.dumps(str(config_paths.APP_DIR.resolve()))}"
        ),
        "-c",
        'mcp_servers.gmail.tools.mailbox_status.approval_mode="approve"',
        "-c",
        'mcp_servers.gmail.tools.check_test_email.approval_mode="approve"',
        "-c",
        'mcp_servers.gmail.tools.check_recruitment_email.approval_mode="approve"',
        "-c",
        f"mcp_servers.gmail.env.APTIVI_MAIL_CONTEXT={json.dumps(mail_context)}",
    ]


def build_screening_mcp_config() -> dict:
    return {
        "command": sys.executable,
        "args": [
            "-m",
            "aptivi.automation.integrations.screening_mcp",
        ],
        "env": {"APTIVI_DIR": str(config_paths.APP_DIR.resolve())},
    }


def build_screening_override_args() -> list[str]:
    server = build_screening_mcp_config()

    return [
        "-c",
        f'mcp_servers.screening.command={json.dumps(server["command"])}',
        "-c",
        f'mcp_servers.screening.args={json.dumps(server["args"])}',
        "-c",
        f'mcp_servers.screening.env.APTIVI_DIR={json.dumps(server["env"]["APTIVI_DIR"])}',
        "-c",
        'mcp_servers.screening.tools.search_screening_answers.approval_mode="approve"',
    ]


def _make_mcp_config(cdp_port: int, mail_context: str = "") -> dict:
    """Build MCP config dict for a specific CDP port."""
    mcp_config = {
        "mcpServers": {
            "playwright": {
                "command": "npx",
                "args": [
                    "@playwright/mcp@latest",
                    f"--cdp-endpoint=http://localhost:{cdp_port}",
                    f"--viewport-size={config_settings.DEFAULTS['viewport']}",
                ],
            },
        }
    }

    mcp_config["mcpServers"]["screening"] = build_screening_mcp_config()

    if config_settings.SIMPLIFY_ENABLED:
        mcp_config["mcpServers"]["simplify"] = build_simplify_mcp_config(cdp_port)
        mcp_config["mcpServers"]["playwright"]["args"].append("--caps=vision")

    if (
        os.getenv("APTIVI_GMAIL_ENABLED", "false").lower()
        == "true"
    ):
        mcp_config["mcpServers"]["gmail"] = {
            "command": sys.executable,
            "args": [
                "-m",
                "aptivi.automation.integrations.gmail_mcp",
            ],
            "env": {
                "APTIVI_DIR": str(config_paths.APP_DIR.resolve()),
                "APTIVI_MAIL_CONTEXT": mail_context,
            },
        }

    return mcp_config


def _make_codex_overrides(
    cdp_port: int,
    mail_context: str = "",
) -> list[str]:
    """Build `codex exec -c` overrides for Playwright MCP."""
    args = build_playwright_override_args(cdp_port)
    args.extend(
        build_screening_override_args(),
    )

    if config_settings.SIMPLIFY_ENABLED:
        args.extend(
            build_simplify_override_args(cdp_port),
        )

    if (
        os.getenv("APTIVI_GMAIL_ENABLED", "false").lower()
        == "true"
    ):
        args.extend(
            build_gmail_override_args(mail_context),
        )

    return args

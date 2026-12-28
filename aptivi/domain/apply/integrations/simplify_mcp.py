from __future__ import annotations

import argparse

from mcp.server import MCPServer

from aptivi.domain.apply.integrations.simplify import simplify_autofill


def build_server(cdp_port: int) -> MCPServer:
    server = MCPServer("Aptivi Simplify")

    @server.tool()
    def autofill(page_url: str) -> dict:
        """Autofill the already-open application page. Never advance or submit."""

        return simplify_autofill(cdp_port, page_url)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Aptivi Simplify MCP",
    )
    parser.add_argument("--cdp-port", type=int, required=True)
    args = parser.parse_args(argv)

    if not 1 <= args.cdp_port <= 65535:
        parser.error("--cdp-port must be between 1 and 65535")

    build_server(args.cdp_port).run(transport="stdio")


if __name__ == "__main__":
    main()

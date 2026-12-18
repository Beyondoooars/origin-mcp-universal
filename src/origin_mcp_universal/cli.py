"""Command line entry point for the stdio MCP server."""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="origin-mcp-universal", description="Origin MCP Universal (stdio MCP server)")
    parser.add_argument("--version", action="store_true", help="print version and exit")
    parser.add_argument("--doctor", action="store_true", help="connect to Origin and print status JSON, then exit")
    args = parser.parse_args(argv)

    if args.version:
        from . import __version__
        print(__version__)
        return 0

    if args.doctor:
        from .config import configure_logging
        from .envelope import error_envelope
        from .errors import ToolError
        from .server import get_service, close_service
        configure_logging()
        try:
            print(json.dumps(get_service().status(), ensure_ascii=False, indent=2))
            return 0
        except ToolError as exc:
            print(json.dumps(error_envelope(exc), ensure_ascii=False, indent=2))
            return 1
        finally:
            close_service()

    from .server import run_stdio
    run_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

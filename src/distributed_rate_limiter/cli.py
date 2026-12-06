import argparse
import os
import sys
from collections.abc import Sequence

from distributed_rate_limiter.config import load_config
from distributed_rate_limiter.core import ConfigError


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drl")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--config", required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.add_argument("--workers", type=int, default=1)
    sub.add_parser("validate").add_argument("config")
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            config = load_config(args.config)
            print(f"ok: {len(config.limits)} limits, {len(config.rules)} rules")
            return 0
        load_config(args.config)
        os.environ["DRL_CONFIG"] = args.config
        from distributed_rate_limiter.server import ServerSettings
        ServerSettings.from_env()
        import uvicorn
        uvicorn.run("distributed_rate_limiter.server:create_app", factory=True, host=args.host, port=args.port, workers=args.workers)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0

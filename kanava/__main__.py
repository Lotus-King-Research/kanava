"""Run Kanava on this computer."""
import argparse
import os
import sys
from pathlib import Path

import uvicorn

from .api import create_app


def main():
    if sys.argv[1:2] == ["agent"]:
        from .agent_cli import main as agent_main
        return agent_main(sys.argv[2:])

    parser = argparse.ArgumentParser(description="Kanava local translation workbench")
    parser.add_argument("--library", type=Path, default=Path(os.environ.get("KANAVA_LIBRARY", "~/.local/share/kanava")).expanduser())
    parser.add_argument("--port", type=int, default=8743)
    args = parser.parse_args()
    app = create_app(args.library, allowed_origins=[f"http://127.0.0.1:{args.port}", f"http://localhost:{args.port}",
                                                   "http://127.0.0.1:4173", "http://localhost:4173"])
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    sys.exit(main())

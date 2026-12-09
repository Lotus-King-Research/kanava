"""Run Kanava on this computer."""

import argparse
import json
import os
import sys
from pathlib import Path

import uvicorn

from .api import create_app


def _agent(argv):
    from .agent_cli import main

    return main(argv)


def _concordance_index(argv):
    from .concordance_index import build_index
    from .concordance_repository import add_github_options, sync_index
    from .errors import KanavaError

    parser = argparse.ArgumentParser(
        prog="kanava concordance-index",
        description="Install a read-only Tibetan corpus index in a Kanava library.",
    )
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--corpus", type=Path, help="Local directory of Tibetan Markdown sources.")
    add_github_options(parser, sources)
    parser.add_argument("--library", type=Path, required=True, help="Destination Kanava library.")
    parser.add_argument("--repository", help="GitHub owner/name for source links.")
    parser.add_argument(
        "--source-revision", help="Full Git commit of the supplied Markdown for source links."
    )
    args = parser.parse_args(argv)
    try:
        if args.github is not None:
            if args.repository or args.source_revision:
                parser.error('--github determines the repository and source revision from Git.')
            result = sync_index(
                args.library, args.github, ref=args.ref, ssh_key=args.ssh_key, known_hosts=args.known_hosts
            )
        else:
            if args.ref != 'HEAD' or args.ssh_key or args.known_hosts:
                parser.error('--ref and SSH options are only used with --github.')
            result = build_index(
                args.corpus, args.library, repository=args.repository, source_revision=args.source_revision
            )
    except KanavaError as exc:
        print(json.dumps({"error": exc.payload()}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _serve(argv):
    from .hosted import create_hosted_app

    parser = argparse.ArgumentParser(prog="kanava serve", description="Kanava hosted accounts")
    parser.add_argument("--root", type=Path, default=Path("/var/lib/kanava"))
    parser.add_argument("--origin", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8743)
    args = parser.parse_args(argv)
    uvicorn.run(
        create_hosted_app(args.root, args.origin),
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "*"),
    )


_COMMANDS = {
    "agent": (_agent, "Work with a library through the Kanava API."),
    "concordance-index": (_concordance_index, "Install a searchable Tibetan corpus in a library."),
    "serve": (_serve, "Start Kanava in hosted account mode."),
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in _COMMANDS:
        return _COMMANDS[argv[0]][0](argv[1:])

    help_lines = "\n".join(f"  {name:<19}{help_text}" for name, (_, help_text) in _COMMANDS.items())
    parser = argparse.ArgumentParser(
        description="Kanava local translation workbench",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"commands:\n{help_lines}",
    )
    parser.add_argument(
        "--library",
        type=Path,
        default=Path(os.environ.get("KANAVA_LIBRARY", "~/.local/share/kanava")).expanduser(),
    )
    parser.add_argument("--port", type=int, default=8743)
    args = parser.parse_args(argv)
    app = create_app(
        args.library,
        allowed_origins=[
            f"http://127.0.0.1:{args.port}",
            f"http://localhost:{args.port}",
            "http://127.0.0.1:4173",
            "http://localhost:4173",
        ],
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    sys.exit(main())

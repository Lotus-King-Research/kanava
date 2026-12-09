"""One publication attempt. Only its exact live task may commit its output batch."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 4:
        raise SystemExit('Expected library, task ID, and attempt ID.')
    from .api import Services

    services = Services(Path(sys.argv[1]))
    result = services.publication_tasks.render_attempt(sys.argv[2], sys.argv[3])
    print(json.dumps({'publication_id': result.publication_id}))


if __name__ == '__main__':
    main()

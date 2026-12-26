"""Tiến trình worker: python -m klacut.remake.worker <thư_mục_remake> <job_id>"""
from __future__ import annotations

import sys
import traceback


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Dùng: python -m klacut.remake.worker <thư_mục_remake> <job_id>", file=sys.stderr)
        return 2
    from .jobs import run_job
    try:
        run_job(argv[0], argv[1])
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

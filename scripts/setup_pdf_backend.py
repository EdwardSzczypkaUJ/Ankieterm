#!/usr/bin/env python3
"""Install the optional Playwright Chromium PDF backend."""

from __future__ import annotations

import argparse
import subprocess
import sys


def run(command: list[str], *, check: bool = True) -> int:
    print("$", subprocess.list2cmdline(command), flush=True)
    result = subprocess.run(command, check=False)
    if check and result.returncode != 0:
        raise SystemExit(result.returncode)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-browser-download", action="store_true")
    args = parser.parse_args()

    run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "playwright>=1.50,<2",
        ]
    )
    if not args.skip_browser_download:
        code = run(
            [
                sys.executable,
                "-m",
                "playwright",
                "install",
                "--only-shell",
                "chromium",
            ],
            check=False,
        )
        if code != 0:
            run(
                [
                    sys.executable,
                    "-m",
                    "playwright",
                    "install",
                    "chromium",
                ]
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

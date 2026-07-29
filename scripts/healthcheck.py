from __future__ import annotations

import argparse
import sys
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Streamlit health endpoint")
    parser.add_argument("--url", default="http://127.0.0.1:8501/_stcore/health")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    try:
        with urlopen(args.url, timeout=args.timeout) as response:  # noqa: S310 - operator-supplied local URL
            body = response.read().decode("utf-8", errors="replace").strip()
            print(f"HTTP {response.status}: {body}")
            return 0 if response.status == 200 else 1
    except Exception as exc:
        print(f"Healthcheck failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

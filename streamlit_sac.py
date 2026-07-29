from __future__ import annotations

import os
import sys
from pathlib import Path


def _is_running_in_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx  # type: ignore
        return get_script_run_ctx() is not None
    except Exception:
        return False


def _run_as_streamlit_app() -> None:
    os.environ.setdefault("UI_DEBUG", "1")
    from core.kernel import AppKernel
    AppKernel.get().run()  # GET 8


def _bootstrap_and_launch_streamlit() -> None:
    from core.bootstrap import ensure_minimal_requirements

    base_dir = Path(__file__).parent
    req_min = base_dir / "requirements_min.txt"
    req_full = base_dir / "requirements.txt"

    result = ensure_minimal_requirements(req_min, req_full)
    if result != "ok":
        sys.exit(1)

    import subprocess
    script_path = Path(__file__).resolve()
    cmd = [sys.executable, "-m", "streamlit", "run", str(script_path)]
    subprocess.run(cmd, check=False)


def main() -> None:
    if _is_running_in_streamlit():
        _run_as_streamlit_app()
    else:
        _bootstrap_and_launch_streamlit()


if __name__ == "__main__":
    main()

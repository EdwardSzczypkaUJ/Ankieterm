#!/usr/bin/env python3
"""Strictly isolated release gate for Ankieterm.

This wrapper reuses the repository-declared test inventory from
``scripts/run_block_platform_v3_tests.py`` but executes every test module in a
fresh interpreter. Files using Streamlit AppTest or mutating process-wide
environment variables are executed one test node at a time.

The goal is not to hide failures. It prevents one test from leaking
``ANKIETERM_HOME``, ``BlockLibrary``, ``Projects_Graph``, AppState singletons or
Streamlit runtime state into the next test. A node that fails in its own clean
process still fails the release.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
LEGACY_GATE = ROOT / "scripts" / "run_block_platform_v3_tests.py"


def _load_legacy_gate():
    if not LEGACY_GATE.is_file():
        raise RuntimeError(f"Missing declared test inventory: {LEGACY_GATE}")
    spec = importlib.util.spec_from_file_location("ankieterm_declared_release_gate", LEGACY_GATE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load declared test inventory: {LEGACY_GATE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _release_version() -> str:
    try:
        from ankieterm_blocks.version import BLOCK_PLATFORM_VERSION
        value = str(BLOCK_PLATFORM_VERSION).strip()
        if re.fullmatch(r"\d+\.\d+\.\d+", value):
            return value
    except Exception:
        pass
    return "unknown"


VERSION = _release_version()
VERSION_TOKEN = VERSION.replace(".", "_")
LOG_DIR = ROOT / "validation" / f"isolated_test_units_{VERSION_TOKEN}"
RESULT_DIR = ROOT / "validation" / f"isolated_test_batches_{VERSION_TOKEN}"
def _create_short_run_temp_root() -> Path:
    """Create a very short test root, especially on Windows.

    Windows still encounters MAX_PATH in several Python/filelock operations.
    The gate therefore must not embed full test node names below a long
    ``%LOCALAPPDATA%\\Temp`` prefix.  An explicit environment override is
    supported, then a short directory on the system drive is tried, and only
    then the normal temp directory is used.
    """
    candidates: list[Path] = []
    explicit = str(os.environ.get("ANKIETERM_TEST_TEMP_ROOT") or "").strip()
    if explicit:
        candidates.append(Path(explicit))
    if os.name == "nt":
        system_drive = str(os.environ.get("SystemDrive") or "C:").rstrip("\\/")
        candidates.append(Path(system_drive + "\\AT"))
    candidates.append(Path(tempfile.gettempdir()) / "AT")

    errors: list[str] = []
    for base in candidates:
        try:
            base = base.expanduser().resolve()
            base.mkdir(parents=True, exist_ok=True)
            root = Path(tempfile.mkdtemp(prefix=f"r{VERSION_TOKEN}_", dir=str(base)))
            # Keep a generous reserve for pytest's own names and project files.
            if os.name != "nt" or len(str(root)) <= 80:
                return root
            shutil.rmtree(root, ignore_errors=True)
            errors.append(f"too long: {root}")
        except OSError as exc:
            errors.append(f"{base}: {exc}")
    raise RuntimeError("Cannot create a short release-gate temp root: " + "; ".join(errors))


RUN_TEMP_ROOT = _create_short_run_temp_root()

HEARTBEAT_SECONDS = 10.0
QUIET_PROGRESS = False
PROGRESS_STARTED_AT = time.monotonic()
PROGRESS_TOTAL_BATCHES = 0
PROGRESS_TOTAL_FILES = 0


def _duration_text(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes:d}m {secs:02d}s"
    return f"{secs:d}s"


def _console(message: str, *, always: bool = False) -> None:
    if QUIET_PROGRESS and not always:
        return
    print(message, flush=True)



def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _print_json(payload: dict[str, Any]) -> None:
    """Print JSON without depending on the Windows console code page."""
    encoding = str(getattr(sys.stdout, "encoding", "") or "").lower()
    ensure_ascii = not encoding.startswith("utf")
    text = json.dumps(payload, ensure_ascii=ensure_ascii, indent=2)
    try:
        print(text)
    except UnicodeEncodeError:
        print(json.dumps(payload, ensure_ascii=True, indent=2))


def _summary_count(output: str, label: str) -> int:
    matches = re.findall(rf"(?<!\d)(\d+)\s+{re.escape(label)}\b", output)
    return int(matches[-1]) if matches else 0


def _safe_slug(value: str, *, limit: int = 48) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.")
    if len(cleaned) > limit:
        suffix = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
        head = max(8, limit - len(suffix) - 1)
        cleaned = cleaned[:head] + "_" + suffix
    return cleaned or "test"


def _unit_dir_name(kind: str, index: int, target: str) -> str:
    digest = hashlib.sha256(target.encode("utf-8")).hexdigest()[:10]
    return f"{kind}{index:03d}_{digest}"


def _clean_environment(unit_root: Path) -> dict[str, str]:
    env = dict(os.environ)
    # Project/runtime locations and provider credentials must never leak from
    # the developer's active installation into a release test sandbox.
    for key in list(env):
        upper = key.upper()
        if (
            upper.startswith("ANKIETERM_")
            or upper.startswith("MML_")
            or upper.startswith("OPENAI_")
            or upper.startswith("OLLAMA_")
            or upper in {"OPENAI_API_KEY", "MISTRAL_API_KEY"}
        ):
            env.pop(key, None)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    pycache_dir = unit_root / "pycache"
    pycache_dir.mkdir(parents=True, exist_ok=True)
    env.update(
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PYTHONHASHSEED="0",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONPYCACHEPREFIX=str(pycache_dir),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
        STREAMLIT_BROWSER_GATHER_USAGE_STATS="false",
        ANKIETERM_RELEASE_GATE="1",
        MML_PROVIDER="disabled",
        MML_MODEL="",
        MML_OPENAI_API_KEY="",
        OPENAI_API_KEY="",
        AI_API_KEY="",
    )
    temp_dir = unit_root / "t"
    temp_dir.mkdir(parents=True, exist_ok=True)
    for key in ("TMP", "TEMP", "TMPDIR"):
        env[key] = str(temp_dir)
    return env


def _terminate_process_tree(process: subprocess.Popen[Any]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=3)
    except Exception:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except Exception:
            process.kill()


def _schedule_cleanup(path: Path) -> None:
    """Delete a potentially large pytest workspace outside the critical path."""
    code = (
        "import shutil, sys, time; "
        "time.sleep(1.0); "
        "shutil.rmtree(sys.argv[1], ignore_errors=True)"
    )
    kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([sys.executable, "-c", code, str(path)], **kwargs)
    except Exception:
        # Temp cleanup must never turn a successful release gate into a failure.
        pass


def _pytest_terminal_summary(output: str) -> bool:
    for raw in reversed(output.splitlines()[-30:]):
        line = raw.strip().strip("=").strip()
        if "no tests ran in" in line or "no tests collected in" in line:
            return True
        if re.search(r"\b\d+\s+(?:passed|failed|skipped|errors?|xfailed|xpassed)\b", line) and re.search(r"\bin\s+\d", line):
            return True
    return False


def _returncode_from_summary(output: str) -> int:
    failed = _summary_count(output, "failed")
    errors = _summary_count(output, "error") + _summary_count(output, "errors")
    if failed or errors:
        return 1
    if "no tests ran in" in output or "no tests collected in" in output:
        return 5
    return 0


def _read_log_tail(path: Path, limit: int = 16384) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _run_process(command: list[str], *, timeout: int, env: dict[str, str], output_path: Path) -> tuple[int, str, bool, float]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    completed_but_stuck = False
    creationflags = 0
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    with output_path.open("w", encoding="utf-8", newline="\n") as captured:
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            text=True,
            stdout=captured,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            **kwargs,
        )
        deadline = started + max(1, timeout)
        summary_seen_at: float | None = None
        last_heartbeat = started
        while True:
            returncode_raw = process.poll()
            if returncode_raw is not None:
                returncode = int(returncode_raw)
                break
            now = time.monotonic()
            if now - last_heartbeat >= max(1.0, HEARTBEAT_SECONDS):
                _console(
                    f"[HEARTBEAT] {output_path.name} | elapsed={_duration_text(now - started)}"
                )
                last_heartbeat = now
            tail_text = _read_log_tail(output_path)
            if _pytest_terminal_summary(tail_text):
                if summary_seen_at is None:
                    summary_seen_at = now
                elif now - summary_seen_at >= 3.0:
                    # Pytest has already printed its terminal result, but a
                    # non-daemon Streamlit/Plotly thread or child process keeps
                    # the interpreter alive. Preserve the terminal result and
                    # end only this isolated process tree.
                    returncode = _returncode_from_summary(tail_text)
                    completed_but_stuck = True
                    _terminate_process_tree(process)
                    break
            if now >= deadline:
                timed_out = True
                _terminate_process_tree(process)
                try:
                    returncode = int(process.wait(timeout=5))
                except Exception:
                    returncode = 124
                break
            time.sleep(0.2)
    output = output_path.read_text(encoding="utf-8", errors="replace")
    if completed_but_stuck:
        output += "\nNOTICE: pytest printed its terminal summary but the process remained alive; the isolated process tree was terminated after a 3-second grace period.\n"
        output_path.write_text(output, encoding="utf-8")
    if timed_out:
        output += f"\nERROR: isolated test unit exceeded {timeout} seconds and was terminated.\n"
        output_path.write_text(output, encoding="utf-8")
        returncode = 124
    return returncode, output, timed_out, time.monotonic() - started


def _accepted(returncode: int, output: str) -> bool:
    skipped = _summary_count(output, "skipped")
    failed = _summary_count(output, "failed")
    errors = _summary_count(output, "error") + _summary_count(output, "errors")
    return returncode == 0 or (returncode == 5 and skipped > 0 and failed == 0 and errors == 0)


def _unit_result(*, label: str, target: str, command: list[str], returncode: int, output: str, timed_out: bool, duration: float, log_path: Path, mode: str) -> dict[str, Any]:
    return {
        "file": label,
        "target": target,
        "mode": mode,
        "command": command,
        "returncode": returncode,
        "accepted": _accepted(returncode, output),
        "passed": _summary_count(output, "passed"),
        "skipped": _summary_count(output, "skipped"),
        "failed": _summary_count(output, "failed"),
        "errors": _summary_count(output, "error") + _summary_count(output, "errors"),
        "duration_seconds": round(duration, 3),
        "timed_out": timed_out,
        "log": str(log_path.relative_to(ROOT)),
        "log_sha256": _sha256(log_path),
        "tail": "\n".join(output.strip().splitlines()[-20:]),
    }


def _run_target(target: str, *, timeout: int, batch: int, unit_index: int, mode: str) -> dict[str, Any]:
    _console(
        f"[START] batch={batch}/{PROGRESS_TOTAL_BATCHES or '?'} "
        f"unit={unit_index} mode={mode} target={target}"
    )
    unit_root = RUN_TEMP_ROOT / f"b{batch:02d}" / _unit_dir_name("u", unit_index, target)
    unit_root.mkdir(parents=True, exist_ok=True)
    basetemp = unit_root / "p"
    label = target.split("::", 1)[0]
    log_path = LOG_DIR / f"b{batch:02d}" / f"{unit_index:03d}_{_safe_slug(target)}.log"
    runner_code = (
        "import os, pytest, sys; "
        "code = pytest.main(sys.argv[1:]); "
        "sys.stdout.flush(); sys.stderr.flush(); "
        "os._exit(int(code))"
    )
    command = [
        sys.executable,
        "-c",
        runner_code,
        "-q",
        "--disable-warnings",
        "--tb=long",
        "--basetemp",
        str(basetemp),
        target,
    ]
    returncode, output, timed_out, duration = _run_process(
        command,
        timeout=timeout,
        env=_clean_environment(unit_root),
        output_path=log_path,
    )
    result = _unit_result(
        label=label,
        target=target,
        command=command,
        returncode=returncode,
        output=output,
        timed_out=timed_out,
        duration=duration,
        log_path=log_path,
        mode=mode,
    )
    result["workspace"] = str(unit_root)
    state = "PASS" if result["accepted"] else ("TIMEOUT" if timed_out else "FAIL")
    _console(
        f"[{state}] batch={batch}/{PROGRESS_TOTAL_BATCHES or '?'} unit={unit_index} "
        f"passed={result.get('passed', 0)} skipped={result.get('skipped', 0)} "
        f"failed={result.get('failed', 0)} errors={result.get('errors', 0)} "
        f"duration={_duration_text(duration)} target={target}"
    )
    if not result["accepted"]:
        _console(f"       log={result.get('log', '')}", always=True)
    return result


def _collect_nodes(file_name: str, *, timeout: int, batch: int, unit_index: int) -> list[str]:
    _console(f"[COLLECT] batch={batch}/{PROGRESS_TOTAL_BATCHES or '?'} file={file_name}")
    unit_root = RUN_TEMP_ROOT / f"b{batch:02d}" / _unit_dir_name("c", unit_index, file_name)
    unit_root.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"b{batch:02d}" / f"{unit_index:03d}_{_safe_slug(file_name)}_collect.log"
    runner_code = (
        "import os, pytest, sys; "
        "code = pytest.main(sys.argv[1:]); "
        "sys.stdout.flush(); sys.stderr.flush(); "
        "os._exit(int(code))"
    )
    command = [
        sys.executable,
        "-c",
        runner_code,
        "--collect-only",
        "-q",
        "--basetemp",
        str(unit_root / "p"),
        file_name,
    ]
    returncode, output, _timed_out, _duration = _run_process(
        command,
        timeout=min(timeout, 120),
        env=_clean_environment(unit_root),
        output_path=log_path,
    )
    if returncode not in (0, 5):
        return []
    normalized_file = file_name.replace("\\", "/")
    prefix = normalized_file + "::"
    nodes: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        # Normalize only the filesystem portion. Escapes such as ``\\U0001f4c1``
        # are part of parametrized pytest node IDs, not path separators.
        file_part, separator, node_suffix = line.partition("::")
        normalized_line = file_part.replace("\\", "/")
        if separator:
            normalized_line += separator + node_suffix
        if normalized_line.startswith(prefix):
            nodes.append(normalized_line)
    return nodes


def _requires_node_isolation(file_name: str) -> bool:
    path = ROOT / file_name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    markers = (
        "streamlit.testing",
        "AppTest",
        "os.environ[",
        "os.environ.pop(",
        "AppState._instance",
    )
    return any(marker in text for marker in markers)


def _run_file(file_name: str, *, timeout: int, batch: int, unit_index: int) -> tuple[list[dict[str, Any]], int]:
    # Known process-global tests are isolated at node level immediately.
    if _requires_node_isolation(file_name):
        nodes = _collect_nodes(file_name, timeout=timeout, batch=batch, unit_index=unit_index)
        if nodes:
            results = [
                _run_target(node, timeout=timeout, batch=batch, unit_index=unit_index + offset, mode="node-isolated")
                for offset, node in enumerate(nodes)
            ]
            return results, unit_index + len(nodes)

    primary = _run_target(file_name, timeout=timeout, batch=batch, unit_index=unit_index, mode="file-isolated")
    unit_index += 1
    if primary["accepted"]:
        return [primary], unit_index

    # If a module still fails, distinguish a genuine failing test from state
    # pollution between tests in the same module. Every node must pass in a
    # fresh process for the file to be accepted.
    nodes = _collect_nodes(file_name, timeout=timeout, batch=batch, unit_index=unit_index)
    if len(nodes) <= 1:
        return [primary], unit_index
    primary["diagnostic_only"] = True
    isolated = [
        _run_target(node, timeout=timeout, batch=batch, unit_index=unit_index + offset, mode="node-fallback")
        for offset, node in enumerate(nodes)
    ]
    unit_index += len(nodes)
    if all(item["accepted"] for item in isolated):
        primary["accepted"] = True
        primary["note"] = "The file-level run exposed intra-module state leakage; every test node passed in a fresh process."
        return [primary, *isolated], unit_index
    return [primary, *isolated], unit_index


def _run_batch(index: int, files: list[str], timeout: int, *, scope: str) -> dict[str, Any]:
    started = time.monotonic()
    _console(
        f"[BATCH START] {index}/{PROGRESS_TOTAL_BATCHES or '?'} | files={len(files)} | scope={scope}",
        always=True,
    )
    results: list[dict[str, Any]] = []
    unit_index = 1
    for file_name in files:
        file_results, unit_index = _run_file(
            file_name,
            timeout=timeout,
            batch=index,
            unit_index=unit_index,
        )
        results.extend(file_results)

    effective_results = [item for item in results if not bool(item.get("diagnostic_only"))]
    accepted = all(bool(item.get("accepted")) for item in effective_results)
    passed = sum(int(item.get("passed") or 0) for item in effective_results)
    skipped = sum(int(item.get("skipped") or 0) for item in effective_results)
    failed = sum(int(item.get("failed") or 0) for item in effective_results if not item.get("accepted"))
    errors = sum(int(item.get("errors") or 0) for item in effective_results if not item.get("accepted"))
    payload = {
        "scope": scope,
        "batch": index,
        "files": files,
        "execution_model": "fresh interpreter per module; AppTest/environment-mutating modules per test node",
        "file_results": results,
        "returncode": 0 if accepted else 1,
        "passed": passed,
        "skipped": skipped,
        "failed": failed,
        "errors": errors,
        "duration_seconds": round(time.monotonic() - started, 3),
        "timed_out": any(bool(item.get("timed_out")) for item in results),
        "tail": "\n".join(
            str(item.get("tail") or "")
            for item in results
            if not item.get("accepted")
        )[-12000:],
    }
    _write_json(RESULT_DIR / f"{scope}_batch_{index}.json", payload)
    state = "PASS" if payload["returncode"] == 0 else "FAIL"
    _console(
        f"[BATCH {state}] {index}/{PROGRESS_TOTAL_BATCHES or '?'} | "
        f"passed={passed} skipped={skipped} failed={failed} errors={errors} | "
        f"duration={_duration_text(payload['duration_seconds'])}",
        always=True,
    )
    return payload


def _all_test_files() -> list[str]:
    tests_dir = ROOT / "tests"
    return [
        path.relative_to(ROOT).as_posix()
        for path in sorted(tests_dir.glob("test_*.py"))
        if path.is_file()
    ]


def _partition_files(files: list[str], batch_count: int) -> list[list[str]]:
    if not files:
        return []
    count = max(1, min(int(batch_count), len(files)))
    base, remainder = divmod(len(files), count)
    batches: list[list[str]] = []
    cursor = 0
    for index in range(count):
        size = base + (1 if index < remainder else 0)
        batches.append(files[cursor:cursor + size])
        cursor += size
    return batches


def _failure_category(text: str, *, timed_out: bool = False) -> str:
    value = text.lower()
    if timed_out:
        return "timeout"
    if "winerror 206" in value or "name too long" in value or "nazwa pliku" in value and "za dług" in value:
        return "windows_path_length"
    if "modulenotfounderror" in value or "importerror" in value or "cannot import name" in value:
        return "import_or_module_contract"
    if "streamlitduplicateelementkey" in value or "duplicateelementkey" in value:
        return "streamlit_duplicate_key"
    if "assert 'waiting' == 'ready'" in value or "assert \"waiting\" == \"ready\"" in value:
        return "waiting_vs_ready_contract"
    if "add block to project" in value and "not in list" in value:
        return "run_vs_edit_ui_contract"
    if "fileexistserror" in value or "definition already exists" in value:
        return "workspace_or_idempotency"
    if "unicodeencodeerror" in value or "unicodedecodeerror" in value:
        return "encoding"
    if "assertionerror" in value:
        return "assertion_or_behavior"
    return "other"


def _failed_target_inventory(batches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for batch in batches:
        for item in batch.get("file_results", []):
            if bool(item.get("accepted")) or bool(item.get("diagnostic_only")):
                continue
            target = str(item.get("target") or item.get("file") or "unknown")
            log = str(item.get("log") or "")
            key = (target, log)
            if key in seen:
                continue
            seen.add(key)
            tail_text = str(item.get("tail") or "")
            failures.append(
                {
                    "batch": int(batch.get("batch") or 0),
                    "target": target,
                    "file": str(item.get("file") or ""),
                    "mode": str(item.get("mode") or ""),
                    "category": _failure_category(
                        tail_text,
                        timed_out=bool(item.get("timed_out")),
                    ),
                    "returncode": int(item.get("returncode") or 0),
                    "passed": int(item.get("passed") or 0),
                    "failed": int(item.get("failed") or 0),
                    "errors": int(item.get("errors") or 0),
                    "timed_out": bool(item.get("timed_out")),
                    "log": log,
                    "log_sha256": str(item.get("log_sha256") or ""),
                    "workspace": str(item.get("workspace") or ""),
                    "tail": tail_text[-12000:],
                }
            )
    return failures


def _write_markdown_summary(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Ankieterm {VERSION} — exhaustive isolated test sweep",
        "",
        f"- Status: **{payload.get('status', 'UNKNOWN')}**",
        f"- Inventory: `{payload.get('inventory', 'unknown')}`",
        f"- Test files: **{payload.get('test_file_count', 0)}**",
        f"- Batches: **{payload.get('executed_batches', 0)}/{payload.get('expected_batches', 0)}**",
        f"- Passed: **{payload.get('total_passed', 0)}**",
        f"- Skipped: **{payload.get('total_skipped', 0)}**",
        f"- Failed assertions: **{payload.get('total_failed', 0)}**",
        f"- Errors: **{payload.get('total_errors', 0)}**",
        f"- Timed out units: **{payload.get('timed_out_units', 0)}**",
        f"- Unique failing targets: **{payload.get('failed_target_count', 0)}**",
        "",
        "## Failing targets",
        "",
    ]
    failures = list(payload.get("failed_targets") or [])
    if not failures:
        lines.append("No failing targets.")
    else:
        lines.extend([
            "| # | Batch | Category | Target | Log |",
            "|---:|---:|---|---|---|",
        ])
        for index, item in enumerate(failures, start=1):
            target = str(item.get("target") or "").replace("|", "\\|")
            category = str(item.get("category") or "other").replace("|", "\\|")
            log = str(item.get("log") or "").replace("|", "\\|")
            lines.append(
                f"| {index} | {item.get('batch', 0)} | `{category}` | `{target}` | `{log}` |"
            )
        lines.extend(["", "## Details", ""])
        for index, item in enumerate(failures, start=1):
            lines.extend([
                f"### {index}. `{item.get('target', 'unknown')}`",
                "",
                f"- Category: `{item.get('category', 'other')}`",
                f"- Mode: `{item.get('mode', '')}`",
                f"- Return code: `{item.get('returncode', 0)}`",
                f"- Log: `{item.get('log', '')}`",
                f"- Workspace: `{item.get('workspace', '')}`",
                "",
                "```text",
                str(item.get("tail") or "").rstrip(),
                "```",
                "",
            ])
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _combine(
    batches: list[dict[str, Any]],
    *,
    scope: str,
    inventory: str,
    expected_batches: int,
    historical: list[str],
    test_file_count: int,
) -> dict[str, Any]:
    complete = len(batches) == expected_batches
    failures = _failed_target_inventory(batches)
    ok = complete and not failures and all(int(item.get("returncode") or 0) == 0 for item in batches)
    payload: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "suite": f"Ankieterm Block Platform {VERSION} exhaustive isolated regression",
        "scope": scope,
        "inventory": inventory,
        "execution_model": (
            "fresh interpreter per module; AppTest/environment-mutating modules per test node; "
            "all batches continue after failures unless --fail-fast is explicitly requested"
        ),
        "expected_batches": expected_batches,
        "executed_batches": len(batches),
        "test_file_count": test_file_count,
        "batches": sorted(batches, key=lambda item: int(item.get("batch") or 0)),
        "total_passed": sum(int(item.get("passed") or 0) for item in batches),
        "total_skipped": sum(int(item.get("skipped") or 0) for item in batches),
        "total_failed": sum(int(item.get("failed") or 0) for item in batches),
        "total_errors": sum(int(item.get("errors") or 0) for item in batches),
        "timed_out_units": sum(
            1
            for batch in batches
            for item in batch.get("file_results", [])
            if bool(item.get("timed_out")) and not bool(item.get("diagnostic_only"))
        ),
        "failed_target_count": len(failures),
        "failed_targets": failures,
        "legacy_gate_historical_ui_tests": historical,
        "test_workspace_root": str(RUN_TEMP_ROOT),
        "test_workspace_root_length": len(str(RUN_TEMP_ROOT)),
        "test_workspace_cleanup": "scheduled on PASS; retained on FAIL for diagnostics",
        "status": "PASS" if ok else "FAIL",
    }
    if not complete:
        payload["incomplete"] = {
            "expected_batches": expected_batches,
            "executed_batches": len(batches),
        }
    return payload



def _print_run_summary(
    payload: dict[str, Any],
    *,
    output: Path,
    markdown: Path | None = None,
    print_json: bool = False,
) -> None:
    _console("", always=True)
    _console(
        f"RESULT {payload.get('status', 'UNKNOWN')} | "
        f"batches={payload.get('executed_batches', 0)}/{payload.get('expected_batches', 0)} | "
        f"passed={payload.get('total_passed', payload.get('passed', 0))} "
        f"skipped={payload.get('total_skipped', payload.get('skipped', 0))} "
        f"failed={payload.get('total_failed', payload.get('failed', 0))} "
        f"errors={payload.get('total_errors', payload.get('errors', 0))} | "
        f"elapsed={_duration_text(time.monotonic() - PROGRESS_STARTED_AT)}",
        always=True,
    )
    _console(f"JSON: {output}", always=True)
    if markdown is not None:
        _console(f"Markdown: {markdown}", always=True)
    if print_json:
        _print_json(payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(ROOT / "validation" / f"block_platform_{VERSION_TOKEN}_exhaustive_test_results.json"),
    )
    parser.add_argument("--timeout", type=int, default=300, help="Maximum seconds for one test module or node")
    parser.add_argument("--core-only", action="store_true")
    parser.add_argument(
        "--inventory",
        choices=["all", "release"],
        default="all",
        help="all = every tests/test_*.py file; release = legacy declared release inventory",
    )
    parser.add_argument("--batch-count", type=int, default=9)
    parser.add_argument("--fail-fast", action="store_true", help="Diagnostic only; stop after first failing batch")
    parser.add_argument("--batch", type=int)
    parser.add_argument("--combine-existing", action="store_true")
    parser.add_argument("--heartbeat-seconds", type=float, default=10.0)
    parser.add_argument("--quiet-progress", action="store_true")
    parser.add_argument("--print-json", action="store_true")
    args = parser.parse_args()

    global HEARTBEAT_SECONDS, QUIET_PROGRESS, PROGRESS_TOTAL_BATCHES, PROGRESS_TOTAL_FILES
    HEARTBEAT_SECONDS = max(1.0, float(args.heartbeat_seconds))
    QUIET_PROGRESS = bool(args.quiet_progress)

    legacy = _load_legacy_gate()
    historical = list(getattr(legacy, "HISTORICAL_UI_TESTS_NOT_IN_RELEASE_GATE", []))

    if args.inventory == "all" and not args.core_only:
        scope = "all"
        files = _all_test_files()
        batches = _partition_files(files, max(1, args.batch_count))
        inventory = "all tests/test_*.py"
    else:
        scope, batches = legacy._selected_batches(bool(args.core_only))
        files = [item for batch in batches for item in batch]
        inventory = "legacy declared release inventory"

    if not batches:
        raise SystemExit("No tests were discovered for the selected inventory")

    PROGRESS_TOTAL_BATCHES = len(batches)
    PROGRESS_TOTAL_FILES = len(files)
    output = Path(args.output).expanduser().resolve()
    markdown_output = output.with_suffix(".md")
    _console(
        f"START Ankieterm {VERSION} exhaustive isolated test sweep | "
        f"inventory={inventory} | files={len(files)} | batches={len(batches)} | "
        f"heartbeat={HEARTBEAT_SECONDS:g}s",
        always=True,
    )
    _console(f"Workspace: {RUN_TEMP_ROOT}", always=True)
    _console(f"Result files: {output} and {markdown_output}", always=True)
    _console("Progress is live. Press Ctrl+C to stop safely; completed logs remain on disk.", always=True)

    if args.batch is not None:
        if args.batch < 1 or args.batch > len(batches):
            raise SystemExit(f"--batch must be between 1 and {len(batches)} for scope {scope}")
        result = _run_batch(args.batch, batches[args.batch - 1], max(1, args.timeout), scope=scope)
        _print_run_summary(
            result,
            output=RESULT_DIR / f"{scope}_batch_{args.batch}.json",
            print_json=bool(args.print_json),
        )
        if result["returncode"] == 0:
            _schedule_cleanup(RUN_TEMP_ROOT)
        return 0 if result["returncode"] == 0 else 1

    if args.combine_existing:
        evidence = []
        for index in range(1, len(batches) + 1):
            path = RESULT_DIR / f"{scope}_batch_{index}.json"
            if not path.is_file():
                raise SystemExit(f"Missing batch evidence: {path}")
            evidence.append(json.loads(path.read_text(encoding="utf-8")))
        result = _combine(
            evidence,
            scope=scope,
            inventory=inventory,
            expected_batches=len(batches),
            historical=historical,
            test_file_count=len(files),
        )
        _write_json(output, result)
        _write_markdown_summary(markdown_output, result)
        _print_run_summary(
            result,
            output=output,
            markdown=markdown_output,
            print_json=bool(args.print_json),
        )
        if result["status"] == "PASS":
            _schedule_cleanup(RUN_TEMP_ROOT)
        return 0 if result["status"] == "PASS" else 1

    evidence: list[dict[str, Any]] = []
    for index, batch_files in enumerate(batches, start=1):
        item = _run_batch(index, batch_files, max(1, args.timeout), scope=scope)
        evidence.append(item)
        partial = _combine(
            evidence,
            scope=scope,
            inventory=inventory,
            expected_batches=len(batches),
            historical=historical,
            test_file_count=len(files),
        )
        _write_json(output, partial)
        _write_markdown_summary(markdown_output, partial)
        _console(
            f"[TOTAL] batches={len(evidence)}/{len(batches)} | "
            f"passed={partial.get('total_passed', 0)} skipped={partial.get('total_skipped', 0)} "
            f"failed={partial.get('total_failed', 0)} errors={partial.get('total_errors', 0)} | "
            f"failing-targets={partial.get('failed_target_count', 0)} | "
            f"elapsed={_duration_text(time.monotonic() - PROGRESS_STARTED_AT)}",
            always=True,
        )
        if args.fail_fast and int(item.get("returncode") or 0) != 0:
            break

    result = _combine(
        evidence,
        scope=scope,
        inventory=inventory,
        expected_batches=len(batches),
        historical=historical,
        test_file_count=len(files),
    )
    _write_json(output, result)
    _write_markdown_summary(markdown_output, result)
    _print_run_summary(
        result,
        output=output,
        markdown=markdown_output,
        print_json=bool(args.print_json),
    )
    if result["status"] == "PASS":
        _schedule_cleanup(RUN_TEMP_ROOT)
    return 0 if result["status"] == "PASS" else 1

if __name__ == "__main__":
    raise SystemExit(main())

"""CodeEval Lite — evaluation engine.

Submitted code is executed in a *separate subprocess* (one child process per
test case) — never directly inside the Streamlit process. Each test case has
a wall-clock timeout (3 seconds by default), standard output / standard error
are captured, and the child runs with a minimal environment in an empty
temporary working directory.

IMPORTANT SECURITY NOTE
-----------------------
Subprocess execution is **not** a complete security sandbox. Submitted code
still runs as the same OS user as this application and could, in principle,
read files that user can read, use the network, fork processes, or consume
resources until its timeout kills it.

For any public deployment you MUST run evaluations inside an isolated
container (for example Docker / gVisor / Firecracker) with, at minimum:

* a non-root, unprivileged user,
* no network access,
* a read-only / ephemeral filesystem,
* CPU, memory and process-count limits,
* a seccomp profile and dropped Linux capabilities.

This module deliberately keeps the local developer experience simple while
being honest about that boundary: no host credentials are passed to the
child through the environment, and the child does not inherit the parent's
working directory contents, but that alone is not isolation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

__all__ = [
    "DEFAULT_TASKS_PATH",
    "DEFAULT_TIMEOUT_PER_TEST",
    "load_tasks",
    "validate_tasks",
    "get_task",
    "evaluate_submission",
]

DEFAULT_TASKS_PATH = Path(__file__).resolve().parent / "benchmark" / "tasks.json"
DEFAULT_TIMEOUT_PER_TEST = 3.0

_ALLOWED_DIFFICULTIES = {"Easy", "Medium", "Hard"}
_REQUIRED_TASK_FIELDS = (
    "id",
    "title",
    "description",
    "difficulty",
    "function_name",
    "starter_code",
    "test_cases",
)

# ---------------------------------------------------------------------------
# Runner executed *inside* the child process.
#
# The parent sends one JSON payload on stdin:
#   {"code": <str>, "function_name": <str>, "args": <list>}
# The runner redirects stdout while the submission runs (so prints from the
# submission cannot corrupt the result channel), calls the target function,
# and writes a single JSON result object as the last line of stdout:
#   {"status": "ok"|"error", "actual": ..., "stdout": ..., "error": ...}
# ---------------------------------------------------------------------------
_RUNNER_SOURCE = r"""
import contextlib
import io
import json
import sys
import traceback


def _serialize(value):
    try:
        json.dumps(value)
        return value, None
    except (TypeError, ValueError):
        return repr(value), (
            "Return value of type %s is not JSON-serializable; "
            "showing its repr()." % type(value).__name__
        )


def _main():
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception as exc:  # pragma: no cover - parent always sends JSON
        print(json.dumps({"status": "error", "actual": None,
                            "stdout": "", "error": "Bad payload: %r" % (exc,)}))
        return

    code = payload.get("code", "")
    function_name = payload.get("function_name", "")
    args = payload.get("args", [])

    buffer = io.StringIO()
    result = {"status": "error", "actual": None, "stdout": "", "error": None}
    try:
        with contextlib.redirect_stdout(buffer):
            namespace = {"__name__": "__submission__"}
            exec(compile(code, "<submission>", "exec"), namespace)
            func = namespace.get(function_name)
            if not callable(func):
                result["error"] = (
                    "Function '%s' was not found or is not callable. "
                    "Define it with: def %s(...):" % (function_name, function_name)
                )
            else:
                actual = func(*args)
                serialized, note = _serialize(actual)
                result["status"] = "ok"
                result["actual"] = serialized
                if note:
                    result["serialization_note"] = note
    except SystemExit as exc:
        result["error"] = "SystemExit raised by submitted code (code=%r)." % (exc.code,)
    except BaseException as exc:  # submissions may raise anything
        result["error"] = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        ).strip()
    result["stdout"] = buffer.getvalue()
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    _main()
"""


# ---------------------------------------------------------------------------
# Dataset loading / validation
# ---------------------------------------------------------------------------
def validate_tasks(tasks: object) -> list[dict]:
    """Validate a parsed benchmark dataset. Raises ``ValueError`` on problems."""
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("Benchmark dataset must contain a non-empty list of tasks.")

    seen_ids: set[str] = set()
    seen_functions: set[str] = set()

    for position, task in enumerate(tasks, start=1):
        where = f"task #{position} ({task.get('id', '?') if isinstance(task, dict) else '?'})"
        if not isinstance(task, dict):
            raise ValueError(f"{where}: each task must be a JSON object.")
        for field in _REQUIRED_TASK_FIELDS:
            if field not in task:
                raise ValueError(f"{where}: missing required field '{field}'.")
        if task["difficulty"] not in _ALLOWED_DIFFICULTIES:
            raise ValueError(
                f"{where}: difficulty must be one of {sorted(_ALLOWED_DIFFICULTIES)}."
            )
        if not isinstance(task["function_name"], str) or not task["function_name"].isidentifier():
            raise ValueError(f"{where}: function_name must be a valid Python identifier.")
        if task["id"] in seen_ids:
            raise ValueError(f"{where}: duplicate task id '{task['id']}'.")
        if task["function_name"] in seen_functions:
            raise ValueError(f"{where}: duplicate function_name '{task['function_name']}'.")
        seen_ids.add(task["id"])
        seen_functions.add(task["function_name"])

        test_cases = task["test_cases"]
        if not isinstance(test_cases, list) or len(test_cases) < 3:
            raise ValueError(f"{where}: each task needs at least 3 test cases.")
        for i, case in enumerate(test_cases, start=1):
            if not isinstance(case, dict) or "expected" not in case:
                raise ValueError(f"{where}, test case {i}: must define 'expected'.")
            if not isinstance(case.get("input"), list):
                raise ValueError(
                    f"{where}, test case {i}: 'input' must be a list of arguments."
                )
    return tasks


def load_tasks(path: str | Path = DEFAULT_TASKS_PATH) -> list[dict]:
    """Load and validate ``benchmark/tasks.json``.

    Accepts either a top-level JSON list or an object with a ``"tasks"`` key.
    """
    raw = Path(path).read_text(encoding="utf-8")
    data = json.loads(raw)
    tasks = data.get("tasks") if isinstance(data, dict) else data
    return validate_tasks(tasks)


def get_task(tasks: list[dict], task_id: str) -> dict:
    """Return the task with ``task_id`` or raise ``KeyError``."""
    for task in tasks:
        if task["id"] == task_id:
            return task
    raise KeyError(f"Unknown task id: {task_id!r}")


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------
def _values_match(actual: object, expected: object) -> bool:
    """Strict equality: ``True`` must not pass where ``1`` is expected (and vice versa)."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(actual) is type(expected) and actual == expected
    return bool(actual == expected)


def _child_env() -> dict[str, str]:
    """Minimal environment for the child: no inherited credentials/secrets."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
    }
    if "SYSTEMROOT" in os.environ:  # Windows needs it to start processes
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def _run_single_test(
    code: str,
    function_name: str,
    args: list,
    expected: object,
    timeout: float,
    cwd: str,
) -> dict:
    """Run one test case in a child process and return its result dict."""
    payload = json.dumps({"code": code, "function_name": function_name, "args": args})
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-u", "-c", _RUNNER_SOURCE],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=_child_env(),
        )
    except subprocess.TimeoutExpired:
        return {
            "args": args,
            "expected": expected,
            "actual": None,
            "passed": False,
            "status": "FAIL",
            "error": f"Timeout after {timeout:g} second(s).",
            "stdout": "",
            "stderr": "",
            "duration_sec": round(time.perf_counter() - started, 4),
        }
    duration = round(time.perf_counter() - started, 4)

    # The runner's JSON result is the last non-empty line of stdout.
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    parsed = None
    if lines:
        try:
            parsed = json.loads(lines[-1])
        except json.JSONDecodeError:
            parsed = None

    if parsed is None:
        detail = (completed.stderr or "").strip()
        message = (
            f"Submission process exited without returning a result "
            f"(exit code {completed.returncode})."
        )
        if detail:
            message += f"\n{detail}"
        return {
            "args": args,
            "expected": expected,
            "actual": None,
            "passed": False,
            "status": "FAIL",
            "error": message[-2000:],
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "duration_sec": duration,
        }

    stdout = parsed.get("stdout") or ""
    stderr = completed.stderr or ""

    if parsed.get("status") != "ok":
        return {
            "args": args,
            "expected": expected,
            "actual": None,
            "passed": False,
            "status": "FAIL",
            "error": (parsed.get("error") or "Unknown error in submission.").strip(),
            "stdout": stdout,
            "stderr": stderr,
            "duration_sec": duration,
        }

    actual = parsed.get("actual")
    passed = _values_match(actual, expected)
    return {
        "args": args,
        "expected": expected,
        "actual": actual,
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "error": parsed.get("serialization_note"),
        "stdout": stdout,
        "stderr": stderr,
        "duration_sec": duration,
    }


def evaluate_submission(
    code: str,
    task: dict,
    timeout_per_test: float = DEFAULT_TIMEOUT_PER_TEST,
) -> dict:
    """Evaluate ``code`` against ``task``'s test cases, in subprocesses.

    Returns a JSON-serializable dict::

        {
          "task_id": ..., "task_title": ..., "function_name": ...,
          "total_tests": int, "passed_tests": int, "failed_tests": int,
          "score": float,                # (passed / total) * 100
          "passed": bool,                # True only if every test passed
          "execution_time_sec": float,   # sum of per-test wall times
          "results": [ {index, args, expected, actual, passed, status,
                        error, stdout, stderr, duration_sec}, ... ]
        }
    """
    if timeout_per_test <= 0:
        raise ValueError("timeout_per_test must be positive.")

    results: list[dict] = []
    # One empty temporary directory serves as the child's cwd for every test:
    # submitted code never starts in (and cannot accidentally rely on) the
    # application directory. This is hygiene, not a sandbox — see module docs.
    with tempfile.TemporaryDirectory(prefix="codeeval-") as cwd:
        for index, case in enumerate(task["test_cases"], start=1):
            result = _run_single_test(
                code=code if isinstance(code, str) else "",
                function_name=task["function_name"],
                args=case["input"],
                expected=case["expected"],
                timeout=timeout_per_test,
                cwd=cwd,
            )
            result = {"index": index, **result}
            results.append(result)

    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    return {
        "task_id": task["id"],
        "task_title": task.get("title", task["id"]),
        "function_name": task["function_name"],
        "total_tests": total,
        "passed_tests": passed,
        "failed_tests": total - passed,
        "score": round((passed / total) * 100, 2) if total else 0.0,
        "passed": total > 0 and passed == total,
        "execution_time_sec": round(sum(r["duration_sec"] for r in results), 4),
        "results": results,
    }

# CodeEval Lite

A simple but functional **AI coding evaluation benchmark** for beginner Python
problems: a Streamlit web UI, a JSON benchmark dataset, and a subprocess-based
evaluator with objective automated grading.

- **Stack:** Python 3.11+, Streamlit, JSON, standard library only, Pytest
- **Grading:** every test case has equal weight — `Score = (Passed / Total) × 100`
- **Execution:** submitted code runs in a separate subprocess, never in the
  Streamlit process, with a **3-second timeout per test case**

> ⚠️ **Security note:** subprocess execution is **not** a complete security
> sandbox. Submitted code still runs as the same OS user (see
> [Security model](#security-model)). For public deployment, run evaluations
> inside an isolated container.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

streamlit run app.py
```

Then open the URL printed in your terminal (default <http://localhost:8501>).
Pick a benchmark task, write a solution in the editor, press
**▶ Run Evaluation**, and inspect the per-test PASS/FAIL results, expected vs.
actual output, errors, and timing. Every run is kept in **Evaluation History**
for the current session.

## Project structure

```
codeeval-lite/
├── benchmark/
│   └── tasks.json        # the 10-task benchmark dataset
├── submissions/          # local copies of submitted code (git-ignored)
├── evaluator.py          # dataset loading + subprocess evaluation engine
├── app.py                # Streamlit UI (dashboard, tasks, submission, history)
├── .streamlit/
│   └── config.toml       # dark theme configuration
├── tests/
│   ├── test_evaluator.py       # dataset + grading + failure-mode tests
│   └── test_app_helpers.py     # UI helper tests
├── requirements.txt
└── README.md
```

## Benchmark dataset

Ten beginner-friendly tasks, each with at least three test cases
(54 test cases in total). Defined in `benchmark/tasks.json`; each task has a
unique ID, title, description, difficulty, expected function name, starter
code, and test cases as `{"input": [<positional args>], "expected": <value>}`.

| ID | Title | Function | Difficulty | Tests |
|---|---|---|---|---|
| task-01 | Add Two Numbers | `add(a, b)` | Easy | 5 |
| task-02 | Subtract Two Numbers | `subtract(a, b)` | Easy | 4 |
| task-03 | Reverse a String | `reverse_string(s)` | Easy | 5 |
| task-04 | Even or Odd | `is_even(n)` | Easy | 6 |
| task-05 | Find the Maximum | `find_maximum(numbers)` | Easy | 5 |
| task-06 | Check Palindrome | `is_palindrome(text)` | Medium | 6 |
| task-07 | Calculate Factorial | `factorial(n)` | Medium | 5 |
| task-08 | Count Vowels | `count_vowels(text)` | Easy | 5 |
| task-09 | Check Prime Number | `is_prime(n)` | Medium | 8 |
| task-10 | Sum a List | `sum_list(numbers)` | Easy | 5 |

Grading rules worth knowing:

- **Score** = `(Passed Tests / Total Tests) × 100`, displayed as a percentage.
- Comparison is type-strict for booleans: returning `1` where `True` is
  expected (or vice versa) **fails**, because `bool` is a subclass of `int`.
- Palindrome checking is case-insensitive; vowel counting is case-insensitive.
- `factorial(0)` is `1`; numbers `< 2` are not prime; an empty list sums to `0`.

## How evaluation works

`evaluator.evaluate_submission(code, task)` runs **one child process per test
case** (`python -I -u -c <runner>`). The parent sends the submission code, the
expected function name, and the test arguments as JSON on the child's stdin.
Inside the child, the submission is compiled/executed in a fresh namespace,
stdout is redirected to a buffer while it runs (so `print()` calls from the
submission are reported separately and cannot corrupt the result channel),
the target function is called, and a single JSON result line is written back.

Captured per test case: PASS/FAIL, expected vs. actual output, error message
(syntax errors, exceptions, missing function, `SystemExit`, timeouts), stdout,
stderr, and execution time. A timeout kills that test's subprocess and marks
the test failed with a clear timeout message; evaluation of remaining tests
continues.

The child process:

- runs with a **minimal environment** (no inherited credentials/secrets),
- runs in an **empty temporary working directory**, not the app directory,
- has a **3-second wall-clock timeout** per test case,
- uses Python's isolated mode (`-I`): ignores `PYTHONPATH` etc. and user site-packages.

## Security model

**Subprocess execution is not a complete security sandbox.** The child runs as
the same OS user as the Streamlit app: untrusted code could read files that
user can read, attempt network access, spawn processes, or burn CPU until the
timeout kills it. The measures above are hygiene for local use, nothing more.

For any **public deployment**, require isolated container execution, e.g.
Docker (or gVisor/Firecracker), with at minimum:

- a non-root, unprivileged user and dropped capabilities (`--cap-drop=ALL`),
- no network (`--network=none`),
- a read-only root filesystem with an ephemeral, size-limited tmpfs workdir,
- CPU, memory, PID and disk limits (`--cpus`, `--memory`, `--pids-limit`),
- a restrictive seccomp profile,
- a hard wall-clock timeout that kills the whole container.

## Interface

Dark, minimalist developer-tool style: dark background with blue/purple
accents, rounded metric cards with subtle borders, green for PASS and red for
FAIL, and simple built-in charts (session score history).

- **Dashboard** — Total Tasks, Total Tests, Passed Tests, Overall Score
  (latest run), task table, and a session-progress chart.
- **Benchmark Tasks** — all 10 tasks with ID, title, difficulty, description,
  expected function, and test-case count; select a task for full details and
  its input → expected-output table plus starter code.
- **Submit Code** — task selector, task brief, and a Python editor
  (`st.text_area`, pre-filled with the task's starter code; each task keeps its
  own draft). **▶ Run Evaluation** grades the solution.
- **Evaluation Results** — PASS/FAIL banner, score %, passed/total, execution
  time, and expandable per-test cards (input, expected, actual, error, stdout).
- **Evaluation History** — every run this session, with a score chart and
  per-run details; can be cleared. History lives in the Streamlit session and
  resets when the session ends. A copy of each submitted file is also written
  best-effort to `submissions/` for local inspection (git-ignored).

## Testing

```bash
pytest -q
```

The suite (no fake results — everything really executes) covers:

- dataset integrity: exactly 10 tasks, expected function names, unique IDs,
  ≥ 3 test cases each, schema validation errors,
- a **reference solution for every task passing 100%**,
- partial credit / score formula (e.g. always returning `0` for `add` → 2/5 → 40%),
- syntax errors, missing functions, exceptions, and empty submissions failing
  gracefully with useful messages,
- printed output not corrupting grading, bool-vs-int strictness,
- infinite loops hitting the timeout,
- the shipped starter code scoring 0 on every task.

## Development notes

- Python 3.11+; dependencies are only `streamlit` (UI) and `pytest` (tests).
  Everything else uses the standard library.
- `evaluator.py` has no Streamlit dependency and can be used from the CLI:

  ```python
  from evaluator import load_tasks, get_task, evaluate_submission

  task = get_task(load_tasks(), "task-01")
  result = evaluate_submission("def add(a, b):\n    return a + b\n", task)
  print(result["score"], result["passed_tests"], "/", result["total_tests"])
  ```

- To add a task: append an entry to `benchmark/tasks.json` (unique ID and
  function name, ≥ 3 test cases), then add its reference solution to
  `tests/test_evaluator.py`. `validate_tasks()` will reject malformed datasets
  at load time.

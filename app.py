"""CodeEval Lite — Streamlit interface for a beginner AI coding benchmark.

Run locally with::

    streamlit run app.py

The interface never executes submitted code itself: every evaluation is
delegated to :mod:`evaluator`, which runs each test case in a separate
subprocess with a timeout. See ``evaluator.py`` / ``README.md`` for the
security model (subprocess execution is *not* a complete sandbox; public
deployments need isolated containers).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from evaluator import evaluate_submission, get_task, load_tasks

SUBMISSIONS_DIR = Path(__file__).resolve().parent / "submissions"
PAGE_DASHBOARD = "Dashboard"
PAGE_TASKS = "Benchmark Tasks"
PAGE_SUBMIT = "Submit Code"
PAGE_HISTORY = "Evaluation History"
PAGES = [PAGE_DASHBOARD, PAGE_TASKS, PAGE_SUBMIT, PAGE_HISTORY]

_CSS = """
<style>
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1100px; }
.metric-card {
    background: #141A29; border: 1px solid #263048; border-radius: 16px;
    padding: 1.1rem 1.25rem; height: 100%;
}
.metric-label { color: #8FA3C7; font-size: 0.78rem; letter-spacing: .08em;
                text-transform: uppercase; font-weight: 600; margin-bottom: .35rem; }
.metric-value { color: #F2F5FB; font-size: 2rem; font-weight: 700; line-height: 1.1; }
.metric-sub { color: #8FA3C7; font-size: 0.82rem; margin-top: .3rem; }
.pill { display: inline-block; padding: .12rem .6rem; border-radius: 999px;
        font-size: .78rem; font-weight: 700; letter-spacing: .04em; }
.pill-pass { background: rgba(34,197,94,.16); color: #4ADE80; border: 1px solid rgba(74,222,128,.4); }
.pill-fail { background: rgba(239,68,68,.16); color: #F87171; border: 1px solid rgba(248,113,113,.4); }
.pill-easy { background: rgba(34,197,94,.14); color: #4ADE80; border: 1px solid rgba(74,222,128,.35); }
.pill-medium { background: rgba(245,158,11,.14); color: #FBBF24; border: 1px solid rgba(251,191,36,.35); }
.pill-hard { background: rgba(239,68,68,.14); color: #F87171; border: 1px solid rgba(248,113,113,.35); }
.task-card {
    background: #111827; border: 1px solid #263048; border-radius: 14px;
    padding: 1rem 1.2rem; margin-bottom: .7rem;
}
.muted { color: #8FA3C7; }
code.inline { background:#0B0F19; border:1px solid #263048; border-radius:6px;
              padding:.1rem .4rem; color:#A5B4FC; }
div[data-testid="stExpander"] { border: 1px solid #263048; border-radius: 10px; }
</style>
"""


# ---------------------------------------------------------------------------
# Pure helpers (kept UI-agnostic so they stay easy to reason about / test)
# ---------------------------------------------------------------------------
def format_value(value: object) -> str:
    """Render a value the way it appears in the JSON dataset."""
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def task_label(task: dict) -> str:
    return f"{task['id']} · {task['title']}"


def difficulty_pill(difficulty: str) -> str:
    cls = {"Easy": "pill-easy", "Medium": "pill-medium", "Hard": "pill-hard"}.get(
        difficulty, "pill-medium"
    )
    return f'<span class="pill {cls}">{difficulty}</span>'


def result_pill(passed: bool) -> str:
    if passed:
        return '<span class="pill pill-pass">PASS</span>'
    return '<span class="pill pill-fail">FAIL</span>'


def _save_submission(code: str, task_id: str) -> Path | None:
    """Best-effort copy of a submission into ``submissions/`` (local record)."""
    try:
        SUBMISSIONS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        path = SUBMISSIONS_DIR / f"{stamp}_{task_id}.py"
        path.write_text(code, encoding="utf-8")
        return path
    except OSError:
        return None


def _go_to(page: str) -> None:
    """Sidebar-navigation callback (runs before the script, so it may set the widget)."""
    st.session_state["page_nav"] = page


def _reset_editor() -> None:
    task_id = st.session_state.get("selected_task_selector")
    if task_id:
        st.session_state.pop(f"code_{task_id}", None)


# ---------------------------------------------------------------------------
# Shared UI pieces
# ---------------------------------------------------------------------------
def _render_task_selector(tasks: list[dict]) -> dict:
    """One shared selector widget (same key on every page keeps pages in sync)."""
    label_by_id = {t["id"]: task_label(t) for t in tasks}
    chosen_id = st.selectbox(
        "Select a task",
        options=[t["id"] for t in tasks],
        key="selected_task_selector",
        format_func=lambda task_id: label_by_id[task_id],
    )
    return get_task(tasks, chosen_id)


def _render_task_header(task: dict) -> None:
    col_id, col_diff = st.columns([4, 1])
    with col_id:
        st.markdown(
            f"**{task['id']}** &nbsp;·&nbsp; expected function "
            f"<code class='inline'>{task['function_name']}(...)</code> &nbsp;·&nbsp; "
            f"{len(task['test_cases'])} test cases"
        )
    with col_diff:
        st.markdown(difficulty_pill(task["difficulty"]), unsafe_allow_html=True)
    st.markdown(task["description"])


def _render_test_examples(task: dict) -> None:
    rows = [
        {
            "Test": i,
            "Input": ", ".join(format_value(a) for a in case["input"]),
            "Expected output": format_value(case["expected"]),
        }
        for i, case in enumerate(task["test_cases"], start=1)
    ]
    st.dataframe(rows, width="stretch", hide_index=True)


def _render_result_detail(result: dict) -> None:
    """Detailed view of one evaluation (used on Submit page and in History)."""
    passed_all = result["passed"]
    score = result["score"]
    if passed_all:
        st.success(
            f"PASS — {result['passed_tests']}/{result['total_tests']} tests passed "
            f"· Score {score:.1f}% · {result['execution_time_sec']:.2f}s"
        )
    else:
        st.error(
            f"FAIL — {result['passed_tests']}/{result['total_tests']} tests passed "
            f"· Score {score:.1f}% · {result['execution_time_sec']:.2f}s"
        )

    for r in result["results"]:
        icon = "✅" if r["passed"] else "❌"
        with st.expander(
            f"{icon} Test {r['index']} — {'PASS' if r['passed'] else 'FAIL'} "
            f"({r['duration_sec']:.2f}s)",
            expanded=not r["passed"],
        ):
            st.markdown(
                f"**Input:** `{r['args']}` &nbsp;&nbsp; {result_pill(r['passed'])}",
                unsafe_allow_html=True,
            )
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**Expected output**")
                st.code(format_value(r["expected"]), language="python")
            with c2:
                st.markdown("**Actual output**")
                st.code(format_value(r["actual"]), language="python")
            if r.get("error"):
                st.markdown("**Error**")
                st.code(str(r["error"]), language="text")
            if r.get("stdout"):
                st.markdown("**Program output (stdout)**")
                st.code(str(r["stdout"]).strip(), language="text")
            if r.get("stderr"):
                st.markdown("**Stderr**")
                st.code(str(r["stderr"]).strip(), language="text")


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def _page_dashboard(tasks: list[dict]) -> None:
    st.header("Dashboard")
    st.caption("CodeEval Lite · beginner Python benchmark · 3s timeout per test case")

    history: list[dict] = st.session_state.get("history", [])
    last = history[-1] if history else None
    total_tasks = len(tasks)
    total_tests = sum(len(t["test_cases"]) for t in tasks)
    passed_tests = last["passed_tests"] if last else 0
    overall = last["score"] if last else 0.0

    cards = [
        (f"{total_tasks}", "Total Tasks", "beginner challenges"),
        (f"{total_tests}", "Total Tests", "across all tasks"),
        (f"{passed_tests}", "Passed Tests", "in your latest run" if last else "run a task to see results"),
        (f"{overall:.0f}%", "Overall Score", f"{last['task_id']} · latest run" if last else "no evaluations yet"),
    ]
    cols = st.columns(4)
    for col, (value, label, sub) in zip(cols, cards):
        with col:
            st.markdown(
                f'<div class="metric-card"><div class="metric-label">{label}</div>'
                f'<div class="metric-value">{value}</div>'
                f'<div class="metric-sub">{sub}</div></div>',
                unsafe_allow_html=True,
            )

    st.markdown("")
    left, right = st.columns(2)
    with left:
        st.subheader("Benchmark tasks")
        st.dataframe(
            [
                {
                    "Task ID": t["id"],
                    "Title": t["title"],
                    "Difficulty": t["difficulty"],
                    "Function": t["function_name"],
                    "Tests": len(t["test_cases"]),
                }
                for t in tasks
            ],
            width="stretch",
            hide_index=True,
        )
    with right:
        st.subheader("Session progress")
        if history:
            st.bar_chart(
                {f"{h['task_id']} ({i + 1})": h["score"] for i, h in enumerate(history)}
            )
            st.caption(
                f"{len(history)} evaluation(s) this session · "
                f"best score {max(h['score'] for h in history):.0f}%"
            )
        else:
            st.info("No evaluations yet. Open **Submit Code**, pick a task, and run your first solution.")
        if st.button("Go to Benchmark Tasks", on_click=_go_to, args=(PAGE_TASKS,), width="stretch"):
            pass
        if st.button("Submit a solution", type="primary", on_click=_go_to, args=(PAGE_SUBMIT,), width="stretch"):
            pass


def _page_tasks(tasks: list[dict]) -> None:
    st.header("Benchmark Tasks")
    st.caption(f"{len(tasks)} beginner-friendly Python challenges")

    for t in tasks:
        st.markdown(
            f'<div class="task-card"><b>{t["id"]}</b> · <b>{t["title"]}</b> '
            f"{difficulty_pill(t['difficulty'])}<br>"
            f"<span class='muted'>{t['description']}</span><br>"
            f"<span class='muted'>Function:</span> <code class='inline'>{t['function_name']}(...)</code> "
            f"&nbsp;·&nbsp; <span class='muted'>{len(t['test_cases'])} test cases</span></div>",
            unsafe_allow_html=True,
        )

    st.divider()
    st.subheader("Task details")
    task = _render_task_selector(tasks)
    _render_task_header(task)
    st.markdown("**Test cases (input → expected output)**")
    _render_test_examples(task)
    with st.expander("Starter code"):
        st.code(task["starter_code"], language="python")
    if st.button("Open this task in Code Submission →", type="primary", on_click=_go_to, args=(PAGE_SUBMIT,)):
        pass


def _page_submit(tasks: list[dict]) -> None:
    st.header("Code Submission")
    st.caption(
        "Your code runs in a separate subprocess with a 3-second timeout per test case. "
        "Subprocess execution is not a complete security sandbox — see README."
    )

    task = _render_task_selector(tasks)
    _render_task_header(task)

    st.markdown(f"**Solution — define `{task['function_name']}`**")
    code = st.text_area(
        "Python solution",
        value=task["starter_code"],
        height=300,
        key=f"code_{task['id']}",
        label_visibility="collapsed",
    )

    col_run, col_reset = st.columns([3, 1])
    with col_run:
        run = st.button("▶  Run Evaluation", type="primary", width="stretch")
    with col_reset:
        st.button("Reset starter code", on_click=_reset_editor, width="stretch")

    if run:
        if not code.strip():
            st.warning("Please write some code before running the evaluation.")
        else:
            with st.spinner(f"Evaluating {task['function_name']} …"):
                result = evaluate_submission(code, task)
            entry = {
                **result,
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            st.session_state.setdefault("history", []).append(entry)
            st.session_state["last_result"] = entry
            _save_submission(code, task["id"])
            st.rerun()

    last = st.session_state.get("last_result")
    if last is not None:
        st.divider()
        st.subheader("Evaluation Results")
        st.caption(
            f"{last['task_id']} · {last['task_title']} · "
            f"evaluated at {last.get('timestamp', '—')}"
        )
        _render_result_detail(last)


def _page_history(tasks: list[dict]) -> None:  # tasks unused; kept for a uniform signature
    del tasks
    st.header("Evaluation History")
    st.caption("Previous evaluations from this session (cleared when the session ends)")

    history: list[dict] = st.session_state.get("history", [])
    if not history:
        st.info("No evaluations yet this session. Results will appear here after you submit code.")
        return

    if st.button("Clear history"):
        st.session_state["history"] = []
        st.session_state.pop("last_result", None)
        st.rerun()

    st.dataframe(
        [
            {
                "#": i,
                "Time (UTC)": h.get("timestamp", "—"),
                "Task": h["task_id"],
                "Title": h["task_title"],
                "Passed": f'{h["passed_tests"]}/{h["total_tests"]}',
                "Score %": h["score"],
                "Result": "PASS" if h["passed"] else "FAIL",
            }
            for i, h in enumerate(history, start=1)
        ],
        width="stretch",
        hide_index=True,
    )
    st.bar_chart({f"{h['task_id']} ({i + 1})": h["score"] for i, h in enumerate(history)})

    st.subheader("Run details")
    for i, h in enumerate(history, start=1):
        status_text = "PASS" if h["passed"] else "FAIL"
        with st.expander(
            f"Run {i} · {h['task_id']} {h['task_title']} — {status_text} · {h['score']:.1f}%",
            expanded=(i == len(history)),
        ):
            _render_result_detail(h)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(page_title="CodeEval Lite", page_icon="🧪", layout="wide")
    st.markdown(_CSS, unsafe_allow_html=True)

    try:
        tasks = load_tasks()
    except Exception as exc:  # missing/corrupt dataset: fail loudly, not silently
        st.error(f"Could not load the benchmark dataset (`benchmark/tasks.json`): {exc}")
        st.stop()

    st.session_state.setdefault("history", [])

    with st.sidebar:
        st.markdown("## 🧪 CodeEval Lite")
        st.caption("AI coding evaluation benchmark")
        page = st.radio("Navigate", PAGES, key="page_nav", label_visibility="collapsed")
        st.divider()
        st.caption(
            f"{len(tasks)} tasks · "
            f"{sum(len(t['test_cases']) for t in tasks)} tests · "
            f"3s per test"
        )
        st.caption("Subprocess execution is not a complete sandbox. "
                   "For public deployment use isolated containers.")

    if page == PAGE_DASHBOARD:
        _page_dashboard(tasks)
    elif page == PAGE_TASKS:
        _page_tasks(tasks)
    elif page == PAGE_SUBMIT:
        _page_submit(tasks)
    else:
        _page_history(tasks)


if __name__ == "__main__":
    main()

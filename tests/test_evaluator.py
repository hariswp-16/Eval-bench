"""Tests for the benchmark dataset and the subprocess evaluator."""

from pathlib import Path

import pytest

from evaluator import evaluate_submission, get_task, load_tasks, validate_tasks

# ---------------------------------------------------------------------------
# Reference (correct) solutions — one per benchmark task.
# ---------------------------------------------------------------------------
REFERENCE_SOLUTIONS = {
    "task-01": "def add(a, b):\n    return a + b\n",
    "task-02": "def subtract(a, b):\n    return a - b\n",
    "task-03": "def reverse_string(s):\n    return s[::-1]\n",
    "task-04": "def is_even(n):\n    return n % 2 == 0\n",
    "task-05": "def find_maximum(numbers):\n    return max(numbers)\n",
    "task-06": "def is_palindrome(text):\n    t = text.lower()\n    return t == t[::-1]\n",
    "task-07": (
        "def factorial(n):\n"
        "    result = 1\n"
        "    for i in range(2, n + 1):\n"
        "        result *= i\n"
        "    return result\n"
    ),
    "task-08": (
        "def count_vowels(text):\n"
        "    return sum(1 for ch in text.lower() if ch in 'aeiou')\n"
    ),
    "task-09": (
        "def is_prime(n):\n"
        "    if n < 2:\n"
        "        return False\n"
        "    for i in range(2, int(n ** 0.5) + 1):\n"
        "        if n % i == 0:\n"
        "            return False\n"
        "    return True\n"
    ),
    "task-10": "def sum_list(numbers):\n    return sum(numbers)\n",
}

EXPECTED_FUNCTIONS = {
    "task-01": "add",
    "task-02": "subtract",
    "task-03": "reverse_string",
    "task-04": "is_even",
    "task-05": "find_maximum",
    "task-06": "is_palindrome",
    "task-07": "factorial",
    "task-08": "count_vowels",
    "task-09": "is_prime",
    "task-10": "sum_list",
}


@pytest.fixture(scope="module")
def tasks():
    return load_tasks()


# ---------------------------------------------------------------------------
# Dataset checks
# ---------------------------------------------------------------------------
def test_benchmark_file_exists():
    assert (Path(__file__).resolve().parent.parent / "benchmark" / "tasks.json").is_file()


def test_ten_tasks_with_expected_topics(tasks):
    assert len(tasks) == 10
    assert {t["id"] for t in tasks} == {f"task-{i:02d}" for i in range(1, 11)}
    assert {t["id"]: t["function_name"] for t in tasks} == EXPECTED_FUNCTIONS


def test_each_task_is_complete(tasks):
    for task in tasks:
        assert task["title"] and task["description"], task["id"]
        assert task["difficulty"] in {"Easy", "Medium", "Hard"}
        assert task["function_name"].isidentifier()
        assert len(task["test_cases"]) >= 3, task["id"]
        assert task["starter_code"], task["id"]
        for case in task["test_cases"]:
            assert isinstance(case["input"], list)
            assert "expected" in case


def test_dataset_validation_rejects_duplicates(tasks):
    broken = [dict(tasks[0]), dict(tasks[0])]
    with pytest.raises(ValueError, match="duplicate"):
        validate_tasks(broken)


def test_dataset_validation_rejects_too_few_tests(tasks):
    broken = dict(tasks[0], test_cases=tasks[0]["test_cases"][:2])
    with pytest.raises(ValueError, match="at least 3"):
        validate_tasks([broken])


# ---------------------------------------------------------------------------
# Correct solutions pass 100%
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("task_id", sorted(REFERENCE_SOLUTIONS))
def test_reference_solution_passes(tasks, task_id):
    task = get_task(tasks, task_id)
    result = evaluate_submission(REFERENCE_SOLUTIONS[task_id], task)
    assert result["passed"] is True, result["results"]
    assert result["score"] == 100.0
    assert result["passed_tests"] == result["total_tests"] == len(task["test_cases"])
    assert result["failed_tests"] == 0
    assert all(r["status"] == "PASS" for r in result["results"])


# ---------------------------------------------------------------------------
# Failure modes: grading, errors, missing function, stdout, timeout
# ---------------------------------------------------------------------------
def test_wrong_solution_gets_partial_score(tasks):
    task = get_task(tasks, "task-01")  # add: 5 test cases
    # Always returns 0 -> passes only add(-1, 1) and add(0, 0): 2 of 5.
    result = evaluate_submission("def add(a, b):\n    return 0\n", task)
    assert result["passed"] is False
    assert result["passed_tests"] == 2
    assert result["failed_tests"] == 3
    assert result["score"] == pytest.approx(40.0)
    failed = [r for r in result["results"] if not r["passed"]]
    assert all(r["status"] == "FAIL" for r in failed)
    assert failed[0]["expected"] == 5 and failed[0]["actual"] == 0


def test_syntax_error_fails_gracefully(tasks):
    task = get_task(tasks, "task-01")
    result = evaluate_submission("def add(a, b\n    return a + b\n", task)
    assert result["passed_tests"] == 0
    assert result["score"] == 0.0
    assert all(r["error"] and "SyntaxError" in r["error"] for r in result["results"])


def test_missing_function_is_reported(tasks):
    task = get_task(tasks, "task-04")
    result = evaluate_submission("def something_else(n):\n    return True\n", task)
    assert result["passed_tests"] == 0
    assert all("is_even" in (r["error"] or "") for r in result["results"])


def test_exception_in_function_is_reported(tasks):
    task = get_task(tasks, "task-05")
    code = "def find_maximum(numbers):\n    raise RuntimeError('boom')\n"
    result = evaluate_submission(code, task)
    assert result["passed_tests"] == 0
    assert all("RuntimeError" in (r["error"] or "") and "boom" in r["error"] for r in result["results"])


def test_empty_submission_fails_gracefully(tasks):
    task = get_task(tasks, "task-10")
    result = evaluate_submission("", task)
    assert result["passed_tests"] == 0
    assert all(r["error"] for r in result["results"])


def test_printed_output_does_not_corrupt_grading(tasks):
    """Prints from user code are captured, not confused with the result."""
    task = get_task(tasks, "task-01")
    code = "def add(a, b):\n    print('adding', a, b)\n    return a + b\n"
    result = evaluate_submission(code, task)
    assert result["passed"] is True
    assert result["results"][0]["stdout"] == "adding 2 3\n"


def test_bool_result_is_not_confused_with_int(tasks):
    """is_even returning 1/0 must not pass: bool is a subclass of int in Python."""
    task = get_task(tasks, "task-04")
    code = "def is_even(n):\n    return 1 if n % 2 == 0 else 0\n"
    result = evaluate_submission(code, task)
    assert result["passed_tests"] == 0


def test_infinite_loop_times_out(tasks):
    task = get_task(tasks, "task-01")
    code = "def add(a, b):\n    while True:\n        pass\n"
    result = evaluate_submission(code, task, timeout_per_test=1)
    assert result["passed_tests"] == 0
    assert all("Timeout" in (r["error"] or "") for r in result["results"])


def test_starter_code_alone_does_not_pass(tasks):
    """The skeleton shipped in tasks.json (a bare ``pass``) must score 0."""
    for task in tasks:
        result = evaluate_submission(task["starter_code"], task)
        assert result["passed_tests"] == 0, task["id"]

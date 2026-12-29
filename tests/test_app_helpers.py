"""Tests for the small pure helpers in app.py (no Streamlit runtime needed)."""

import app


def test_format_value_uses_json_style():
    assert app.format_value(5) == "5"
    assert app.format_value("hello") == '"hello"'
    assert app.format_value([1, 2]) == "[1, 2]"
    assert app.format_value(True) == "true"
    assert app.format_value(None) == "null"


def test_task_label():
    assert app.task_label({"id": "task-01", "title": "Add Two Numbers"}) == (
        "task-01 · Add Two Numbers"
    )


def test_pills_render_expected_classes():
    assert "pill-pass" in app.result_pill(True)
    assert "pill-fail" in app.result_pill(False)
    assert "pill-easy" in app.difficulty_pill("Easy")
    assert "pill-medium" in app.difficulty_pill("Medium")

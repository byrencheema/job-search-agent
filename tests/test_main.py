"""Tests for the final report."""

from types import SimpleNamespace
from unittest.mock import patch

import main


def test_final_report_includes_every_agent(tmp_path):
    """The combined report should contain all four agents' output."""
    outputs = ["job listings", "skills roadmap", "interview questions", "career advice"]
    crew_output = SimpleNamespace(tasks_output=[SimpleNamespace(raw=text) for text in outputs])

    with patch("main.OUTPUT_DIR", tmp_path):
        report = main.save_final_report(crew_output, "Intern", "Los Angeles").read_text(encoding="utf-8")

    for text in outputs:
        assert text in report

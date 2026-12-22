"""Tests for the candidate profile."""

from unittest.mock import patch

from src.agents import create_all_agents
from src.tasks import create_all_tasks


def build_descriptions(profile):
    with patch("src.tasks.CANDIDATE_PROFILE", profile):
        tasks = create_all_tasks(create_all_agents(), "Intern", "Los Angeles", 5)
    return [task.description for task in tasks]


def test_profile_reaches_every_agent():
    """Filled-in fields go to all four agents and blank ones are left out."""
    for description in build_descriptions({"Skills": "Python, SQL", "Dealbreakers": ""}):
        assert "- Skills: Python, SQL" in description
        assert "- Dealbreakers:" not in description


def test_blank_profile_changes_nothing():
    """A blank profile adds nothing to the prompts."""
    for description in build_descriptions({"Skills": "", "Dealbreakers": " "}):
        assert "candidate_profile" not in description

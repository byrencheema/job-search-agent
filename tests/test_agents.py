"""Tests for the Claude LLM setup."""

from src.agents import llm


def test_llm_request_works_with_newer_claude_models():
    """Newer Claude models reject temperature and a trailing assistant message."""
    params = llm._prepare_completion_params(
        [
            {"role": "system", "content": "You find jobs."},
            {"role": "user", "content": "Find jobs."},
            {"role": "assistant", "content": "Observation: 5 jobs"},
        ]
    )

    assert "temperature" not in params
    assert params["max_tokens"] >= 16000
    assert params["messages"][-1]["role"] == "user"

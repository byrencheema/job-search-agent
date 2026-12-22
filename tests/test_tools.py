"""
Tests for the Job Search tools.

This file contains basic tests for the Adzuna API integration.
Students can run these tests to verify their setup is working.

Usage:
    pytest tests/test_tools.py
    or
    uv run pytest tests/test_tools.py

Author: Claude Builder Club @ UC Irvine
Workshop: Intro to AI Agents (October 20, 2025)
"""

import pytest
import requests
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch, MagicMock

from src.tools import search_jobs, _validate_search_input, _format_job_listing


# =============================================================================
# TEST INPUT VALIDATION
# =============================================================================

def test_validate_search_input_valid():
    """Test that valid input passes validation."""
    input_data = {
        "role": "Data Scientist",
        "location": "Los Angeles",
        "num_results": 5
    }
    is_valid, error_message = _validate_search_input(input_data)
    assert is_valid is True
    assert error_message == ""


def test_validate_search_input_missing_field():
    """Test that missing required fields are caught."""
    input_data = {
        "role": "Data Scientist",
        "location": "Los Angeles"
        # missing num_results
    }
    is_valid, error_message = _validate_search_input(input_data)
    assert is_valid is False
    assert "num_results" in error_message


def test_validate_search_input_empty_role():
    """Test that empty role string is caught."""
    input_data = {
        "role": "",
        "location": "Los Angeles",
        "num_results": 5
    }
    is_valid, error_message = _validate_search_input(input_data)
    assert is_valid is False
    assert "role" in error_message.lower()


def test_validate_search_input_invalid_num_results():
    """Test that invalid num_results are caught."""
    # Test too low
    input_data = {
        "role": "Data Scientist",
        "location": "Los Angeles",
        "num_results": 0
    }
    is_valid, error_message = _validate_search_input(input_data)
    assert is_valid is False
    assert "num_results" in error_message

    # Test too high
    input_data["num_results"] = 100
    is_valid, error_message = _validate_search_input(input_data)
    assert is_valid is False
    assert "num_results" in error_message


# =============================================================================
# TEST JOB FORMATTING
# =============================================================================

def test_format_job_listing():
    """Test that job listings are formatted correctly."""
    job_data = {
        "title": "Senior Data Scientist",
        "company": {"display_name": "Tech Corp"},
        "location": {"display_name": "San Francisco, CA"},
        "description": "Great opportunity for a data scientist...",
        "salary_min": 120000,
        "salary_max": 180000,
        "redirect_url": "https://example.com/job/123",
        "created": "2025-10-15"
    }

    formatted = _format_job_listing(job_data)

    # Check that key information is in the output
    assert "Senior Data Scientist" in formatted
    assert "Tech Corp" in formatted
    assert "San Francisco, CA" in formatted
    assert "$120,000 - $180,000" in formatted
    assert "https://example.com/job/123" in formatted

    # Check XML-style structure
    assert "<job>" in formatted
    assert "<title>" in formatted
    assert "</job>" in formatted


def test_format_job_listing_missing_salary():
    """Test formatting when salary information is missing."""
    job_data = {
        "title": "Data Analyst",
        "company": {"display_name": "Startup Inc"},
        "location": {"display_name": "Remote"},
        "description": "Remote position...",
        "redirect_url": "https://example.com/job/456",
        "created": "2025-10-18"
    }

    formatted = _format_job_listing(job_data)

    assert "Data Analyst" in formatted
    assert "Not specified" in formatted  # Default salary text


# =============================================================================
# TEST SEARCH JOBS TOOL
# =============================================================================

def test_search_jobs_empty_role():
    """Test that an empty role is handled gracefully."""
    result = search_jobs.func(role="", location="Los Angeles", num_results=5)
    assert "ERROR" in result
    assert "role" in result.lower()


def test_search_jobs_empty_location():
    """Test that an empty location is caught."""
    result = search_jobs.func(role="Data Scientist", location="", num_results=5)
    assert "ERROR" in result
    assert "location" in result.lower()


@patch('src.tools.ADZUNA_APP_ID', None)
@patch('src.tools.ADZUNA_API_KEY', None)
def test_search_jobs_missing_credentials():
    """Test that missing API credentials are detected."""
    result = search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=5)
    assert "ERROR" in result
    assert "credentials" in result.lower()


@patch('src.tools._make_api_request_with_retry')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'test_key')
def test_search_jobs_success(mock_api_request):
    """Test successful job search with mocked API response."""
    # Mock API response
    mock_api_request.return_value = {
        "count": 100,
        "results": [
            {
                "title": "Data Scientist",
                "company": {"display_name": "Tech Company"},
                "location": {"display_name": "Los Angeles, CA"},
                "description": "Looking for an experienced data scientist...",
                "salary_min": 100000,
                "salary_max": 150000,
                "redirect_url": "https://example.com/job/1",
                "created": "2025-10-15"
            },
            {
                "title": "Senior Data Scientist",
                "company": {"display_name": "Startup Inc"},
                "location": {"display_name": "Santa Monica, CA"},
                "description": "Lead our data science team...",
                "redirect_url": "https://example.com/job/2",
                "created": "2025-10-16"
            }
        ]
    }

    result = search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=2)

    # Check success indicators
    assert "ERROR" not in result
    assert "Successfully found" in result
    assert "Data Scientist" in result
    assert "Tech Company" in result
    assert "Startup Inc" in result
    assert result.count("Successfully found") == 1
    assert result.index("Successfully found") < result.index("[Job 1/2]") < result.index("[Job 2/2]")


@patch('src.tools.requests.get')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'test_key')
def test_search_jobs_special_characters(mock_get):
    """Test that characters like + and & reach the API intact."""
    mock_get.return_value.json.return_value = {"count": 0, "results": []}

    search_jobs.func(role="C++ R&D Engineer", location="Los Angeles", num_results=1)

    request = requests.Request("GET", mock_get.call_args.args[0], params=mock_get.call_args.kwargs["params"])
    query = parse_qs(urlparse(request.prepare().url).query)
    assert query["what"] == ["C++ R&D Engineer"]
    assert query["app_key"] == ["test_key"]


@pytest.mark.parametrize("min_salary", [None, 120000])
@patch('src.tools._make_api_request_with_retry')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'test_key')
def test_search_jobs_min_salary(mock_api_request, min_salary):
    """Test that the salary filter is only sent when it is set."""
    mock_api_request.return_value = {"count": 0, "results": []}

    with patch('src.tools.MIN_SALARY', min_salary):
        search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=1)

    assert mock_api_request.call_args.args[1].get("salary_min") == min_salary


@patch('src.tools.requests.get')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'secret_key')
def test_search_jobs_error_hides_api_key(mock_get, capsys):
    """Test that a failed request doesn't print the API key."""
    response = requests.Response()
    response.status_code = 401
    response.reason = "Unauthorized"
    response.url = "https://api.adzuna.com/?app_key=secret_key"
    mock_get.return_value = response

    result = search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=1)

    assert "Failed to fetch" in result
    assert "secret_key" not in capsys.readouterr().out


@patch('src.tools._make_api_request_with_retry')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'test_key')
def test_search_jobs_no_results(mock_api_request):
    """Test handling of search with no results."""
    # Mock API response with no results
    mock_api_request.return_value = {
        "count": 0,
        "results": []
    }

    result = search_jobs.func(
        role="Extremely Rare Job Title", location="Middle of Nowhere", num_results=5
    )

    assert "No job listings found" in result
    assert "Suggestions" in result


@patch('src.tools._make_api_request_with_retry')
@patch('src.tools.ADZUNA_APP_ID', 'test_id')
@patch('src.tools.ADZUNA_API_KEY', 'test_key')
def test_search_jobs_api_failure(mock_api_request):
    """Test handling of API request failures."""
    # Mock API failure
    mock_api_request.return_value = None

    result = search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=5)

    assert "ERROR" in result
    assert "Failed to fetch" in result


# =============================================================================
# INTEGRATION TEST (Optional - requires actual API keys)
# =============================================================================

@pytest.mark.integration
@pytest.mark.skipif(
    True,  # Set to False to run integration tests
    reason="Integration test requires actual API keys"
)
def test_search_jobs_integration():
    """
    Integration test with real API call.

    To run this test:
    1. Set your API keys in .env
    2. Change skipif to False above
    3. Run: pytest tests/test_tools.py -m integration
    """
    result = search_jobs.func(role="Data Scientist", location="Los Angeles", num_results=2)

    # Should get real results
    assert "ERROR" not in result
    assert "Successfully found" in result or "No job listings found" in result


# =============================================================================
# RUN TESTS
# =============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v"])

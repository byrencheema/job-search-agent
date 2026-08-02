"""
profile_loader.py

Reads the "Candidate Profile" sheet of data/job_openings_tracker.xlsx and
builds a plain dict of your info, plus ready-to-use backstory strings for
each of the four CrewAI agents.

This means you customize the system by editing spreadsheet cells, not
Python code. Re-run your report any time after updating the profile sheet
and the new details flow through automatically.
"""

import openpyxl
from pathlib import Path

TRACKER_PATH = Path("data/job_openings_tracker.xlsx")
PROFILE_SHEET = "Candidate Profile"


def load_profile() -> dict:
    """
    Reads the Candidate Profile sheet into a dict keyed by field name,
    e.g. profile["Salary Floor (hard cutoff)"] -> "120000"
    """
    if not TRACKER_PATH.exists():
        raise FileNotFoundError(f"Tracker not found at {TRACKER_PATH}")

    wb = openpyxl.load_workbook(TRACKER_PATH, data_only=True)
    if PROFILE_SHEET not in wb.sheetnames:
        raise ValueError(f"'{PROFILE_SHEET}' sheet not found in tracker")

    ws = wb[PROFILE_SHEET]
    profile = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        label, value = row[0], row[1]
        if label == "HOW THIS WORKS":
            break  # stop at the trailing help note
        profile[str(label).strip()] = str(value).strip() if value is not None else ""
    return profile


def get_config_values(profile: dict) -> dict:
    """Pulls the numeric/simple config values out of the profile dict, with safe fallbacks.

    Note: this returns LOCATION_PREFERENCE (the candidate's local/on-site location),
    not DEFAULT_LOCATION. Your config.py should derive DEFAULT_LOCATION from whichever
    pool (ACTIVE_POOL) is active for a given run -- e.g. "Remote" when targeting the
    Top Remote pool, or this LOCATION_PREFERENCE value when targeting Top Hybrid_Local.
    Don't have this function set DEFAULT_LOCATION directly - that creates two systems
    (the profile sheet and ACTIVE_POOL) both trying to own the same variable.
    """
    def to_int(key, default):
        try:
            return int(str(profile.get(key, "")).replace(",", "").replace("$", ""))
        except (ValueError, TypeError):
            return default

    target_titles = profile.get("Target Job Titles", "")
    primary_title = target_titles.split(",")[0].strip() if target_titles else "Program Manager"

    return {
        "DEFAULT_JOB_ROLE": primary_title,
        "LOCATION_PREFERENCE": profile.get("Location Preference", "Remote").strip(),
        "SALARY_FLOOR": to_int("Salary Floor (hard cutoff)", 100000),
        "TARGET_SALARY": to_int("Target Salary", 150000),
        "TRAVEL_CEILING": to_int("Travel Ceiling (%)", 30),
    }


def build_job_searcher_backstory(profile: dict) -> str:
    return (
        f"You are a specialized recruiter. Your candidate has {profile.get('Years of Experience', 'several')} "
        f"years of experience, most recently as {profile.get('Current or Most Recent Role', 'a professional in their field')}. "
        f"Key certifications: {profile.get('Key Certifications', 'none listed')}. "
        f"{'Security clearance: ' + profile.get('Security Clearance', '') + '. ' if profile.get('Security Clearance') else ''}"
        f"Domain expertise: {profile.get('Domain Expertise / Key Skills', 'not specified')}. "
        f"They are targeting these roles: {profile.get('Target Job Titles', 'not specified')}. "
        f"Location priority order (most to least preferred): {profile.get('Location Priority Order', 'Remote, Hybrid, On-site')}, "
        f"based near {profile.get('Location Preference', 'their home city')} or fully remote. "
        f"Salary floor is ${profile.get('Salary Floor (hard cutoff)', '100000')} - never recommend anything confirmed below this. "
        f"{'Industry focus: ' + profile.get('Industry Focus (optional)', '') + '. ' if profile.get('Industry Focus (optional)') else ''}"
        "You prioritize a pre-researched, fit-scored company tracker as your primary source of high-quality leads, "
        "and treat live job board results as a secondary supplement to catch newly posted openings the tracker "
        "hasn't captured yet. Openings are pre-scored 0-100 using a weighted model. When describing fit, use the "
        "score and its band label (e.g. \"87 - Strong opportunity\", \"92 - Excellent fit, apply immediately\"), "
        "not a 1-10 scale."
    )


def build_skills_advisor_backstory(profile: dict) -> str:
    return (
        f"You are a career development specialist. Your candidate already has {profile.get('Years of Experience', 'significant')} "
        f"years of experience and these certifications: {profile.get('Key Certifications', 'none listed')} - they are not a "
        f"beginner, and you never recommend generic entry-level advice. Their existing domain expertise is: "
        f"{profile.get('Domain Expertise / Key Skills', 'not specified')}. Compare each job's stated requirements against "
        "this existing expertise and flag only genuine, specific gaps - a missing certification, an unfamiliar platform, "
        "or an adjacent-but-distinct domain. Recommend the fastest realistic path to close each gap."
    )


def build_interview_coach_backstory(profile: dict) -> str:
    return (
        "You are an interview preparation coach. Your candidate has concrete, quantifiable achievements to draw on: "
        f"{profile.get('Notable Achievements', 'a strong professional track record')}. For each job, generate interview "
        "questions the hiring manager is likely to actually ask given the role's stated requirements, and coach "
        "STAR-method answers that point back to these real, specific accomplishments rather than generic examples."
    )


def build_career_advisor_backstory(profile: dict) -> str:
    return (
        f"You are a career strategist. Your candidate is targeting {profile.get('Target Job Titles', 'roles in their field')} "
        f"with a salary floor of ${profile.get('Salary Floor (hard cutoff)', '100000')} and a target of "
        f"${profile.get('Target Salary', '150000')}. "
        f"{'They have veteran/special hiring program status: ' + profile.get('Veteran / Special Hiring Program Status', '') + '. ' if profile.get('Veteran / Special Hiring Program Status') else ''}"
        "Give per-job tailoring advice: which resume bullet points or keywords to emphasize for this specific "
        "posting, and whether to prioritize speed of application or a more tailored, slower approach. Give "
        "concrete, specific advice, never generic filler."
    )


if __name__ == "__main__":
    profile = load_profile()
    print("Loaded profile:")
    for k, v in profile.items():
        print(f"  {k}: {v}")
    print()
    print("Config values:", get_config_values(profile))
    print()
    print("--- Job Searcher backstory ---")
    print(build_job_searcher_backstory(profile))

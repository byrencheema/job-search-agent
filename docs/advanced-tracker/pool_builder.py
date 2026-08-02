"""
pool_builder.py

Reads the "Openings" sheet of data/job_openings_tracker.xlsx, applies hard
disqualifiers and a weighted 100-point scoring model, dedupes to one best
role per company, and writes two ranked, deduped sheets: "Top Remote" and
"Top Hybrid_Local", plus the "Application Pipeline" tab for already-applied
roles.

Scoring weights, keyword lists, and hard-disqualifier toggles are read from
the "Scoring Config" sheet at runtime (see DEFAULT_SCORING_CONFIG below for
the fallback used when that sheet - or any individual row in it - is
missing). Edit the "Scoring Config" sheet directly in Excel; you shouldn't
need to touch this file to retune the model.
"""

import copy
import openpyxl
import re
from collections import defaultdict
from openpyxl.styles import Font, PatternFill
from pathlib import Path

TRACKER_PATH = Path("data/job_openings_tracker.xlsx")
SCORING_CONFIG_SHEET_NAME = "Scoring Config"

# [CUSTOMIZE] Your target salary - used as the ratio denominator for the
# Salary scoring tiers. Not part of the Scoring Config sheet (the tier point
# values and breakpoints are; this denominator stays a code-level constant).
TARGET_SALARY = 150000

# [CUSTOMIZE] Add entries here as you notice the same company appearing
# under multiple names in your Openings sheet (e.g. "RTX" vs "RTX (parent
# of Collins Aerospace)"). Empty is fine when you're just starting out.
ALIASES = {
    # 'Raw Name As It Appears In Openings': 'Clean Canonical Name',
}


def canon_name(name):
    """
    Cleans up noisy company-name suffixes (e.g. "(bonus find)") and collapses
    known duplicate names for the same real company into one canonical name.

    [CUSTOMIZE] Add your own entries to ALIASES (module-level, above) as you
    notice the same company appearing under slightly different names in
    your tracker (e.g. "RTX (parent of Collins Aerospace)" and "Collins
    Aerospace (RTX)" are the same employer and should map to one canonical
    name).
    """
    name = str(name).strip()
    name = re.sub(
        r'\s*\([^)]*(bonus find|not on original list|additional finding)[^)]*\)',
        '', name, flags=re.I
    )
    name = name.strip()
    return ALIASES.get(name, name)


def parse_salary_low(text):
    """Pulls the lowest dollar figure that looks like a salary out of free text."""
    text = text or ''
    nums = re.findall(r'\$?([\d]{2,3}),?(\d{3})', text)
    vals = []
    for whole, frac in nums:
        try:
            v = int(whole) * 1000 + int(frac)
            if 15000 <= v <= 400000:
                vals.append(v)
        except ValueError:
            continue
    return min(vals) if vals else None


# =============================================================================
# SCORING CONFIG - defaults
# =============================================================================
# Used whenever the "Scoring Config" sheet is missing entirely, or a specific
# row/field within it is missing/blank. The tab is a strict opt-in
# customization layer on top of these defaults - removing it (or deleting a
# row from it) never breaks a rebuild, it just falls back to the values here.

DEFAULT_SCORING_CONFIG = {
    'work_location': {'Remote': 25, 'Hybrid': 15, 'On-site': 8, 'other': 12},
    'skill_max': 20,
    'type_of_work': {
        'strong_points': 15,
        'default_points': 8,
        'sales_points': 6,
        'admin_points': 4,
        # [CUSTOMIZE] These are generic placeholder examples, not a real
        # title taxonomy - replace them with keywords matching YOUR target
        # job titles (e.g. pulled from your own resume/past titles).
        'strong_keywords': ['manager', 'director', 'lead', 'specialist'],
        'sales_keywords': ['account executive', 'sales representative', 'business development representative'],
        'admin_keywords': ['coordinator', 'assistant', 'clerk'],
    },
    'salary': {
        'tier_120_points': 15, 'tier_110_points': 13, 'tier_100_points': 11,
        'below_target_points': 8, 'unconfirmed_points': 10,
    },
    'travel': {
        'tier_10_points': 10, 'tier_20_points': 8, 'tier_30_points': 4,
        'above_points': 2, 'unconfirmed_points': 6,
    },
    'culture': {
        'positive_points': 10, 'neutral_points': 6, 'negative_points': 4,
        # [CUSTOMIZE] Generic sentiment signals - customize with your own
        # words/phrases if you're looking for different culture signals.
        'positive_keywords': ['great culture', 'supportive', 'work-life balance', 'collaborative'],
        'negative_keywords': ['toxic', 'high turnover', 'poor management', 'understaffed'],
    },
    'other_benefits': {
        'max_points': 5, 'unresearched_points': 2,
        'keywords': ['espp', 'legal', 'identity theft', 'veteran', 'ad&d', 'pension', 'tuition', 'stock'],
    },
    'benefit_gates': {
        'dental_absent': ['no dental', 'dental not offered'],
        'k401_absent': ['no 401k', '401k not offered', 'no retirement plan'],
        'low_pto': ['pto capped', 'limited pto', 'no pto', 'below 3 weeks'],
    },
    'hard_disqualifiers': {
        'relocation_required': {'on': True},
        'tdy_deployment': {
            'on': True,
            'keywords': ['tdy', 'down-range', 'downrange', 'extended deployment', 'overseas field service'],
        },
        'travel_ceiling': {'on': True, 'threshold_pct': 30, 'mode': 'hard_stop'},
        'salary_floor': {'on': True, 'threshold': 120000, 'mode': 'hard_stop'},
        'visa_sponsorship': {
            'on': False,
            'keywords': ['visa sponsorship', 'requires sponsorship', 'h-1b sponsorship'],
        },
        'credential_not_held': {'on': False, 'keywords': []},
        'language_not_met': {
            'on': False,
            'candidate_languages': ['english'],
            'recognized_languages': ['english', 'spanish', 'french', 'german', 'mandarin', 'chinese',
                                      'japanese', 'korean', 'arabic', 'portuguese', 'russian', 'italian'],
        },
        'clearance_mismatch': {
            'on': False,
            'keywords': ['secret clearance', 'top secret', 'ts/sci', 'public trust',
                         'active clearance required', 'security clearance required'],
        },
        'onsite_hard_exclude': {'on': False},
        'industry_company_exclusion': {'on': False, 'keywords': []},
        'employment_type': {
            'on': False,
            'required_type': 'Permanent/W2',
            'contract_keywords': ['1099', 'contractor', 'contract-to-hire', 'corp-to-corp', 'c2c'],
        },
    },
}


def _split_list(raw):
    """Splits a semicolon-separated cell value into a clean list of lowercase strings."""
    if not raw:
        return []
    return [s.strip().lower() for s in str(raw).split(';') if s.strip()]


def _read_scoring_config_sheet(wb):
    """
    Reads the "Scoring Config" sheet into a flat {label: (col_b, col_c, col_d,
    col_e, col_f)} dict, keyed by the trimmed text of column A. Returns None
    if the sheet doesn't exist.
    """
    if SCORING_CONFIG_SHEET_NAME not in wb.sheetnames:
        return None
    ws = wb[SCORING_CONFIG_SHEET_NAME]
    raw = {}
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, values_only=True):
        label = row[0]
        if not label or not str(label).strip():
            continue
        padded = list(row[1:6]) + [None] * (5 - len(row[1:6]))
        raw[str(label).strip()] = tuple(padded)
    return raw


def _cell(raw, label, col_index):
    if raw is None or label not in raw:
        return None
    val = raw[label][col_index]
    if val is None or str(val).strip() == '':
        return None
    return val


def _num(raw, label, default, col_index=0):
    val = _cell(raw, label, col_index)
    if val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _bool_on(raw, label, default, col_index=0):
    val = _cell(raw, label, col_index)
    if val is None:
        return default
    return str(val).strip().upper() == 'ON'


def _keywords(raw, label, default, col_index=0):
    val = _cell(raw, label, col_index)
    if val is None:
        return list(default)
    return _split_list(val)


def _text(raw, label, default, col_index=0):
    val = _cell(raw, label, col_index)
    if val is None:
        return default
    return str(val).strip()


def load_scoring_config(wb):
    """
    Builds the effective scoring config by starting from
    DEFAULT_SCORING_CONFIG and overlaying any values found in the "Scoring
    Config" sheet. Missing sheet, missing rows, and blank cells all fall
    back to the matching default value/list - the tab is a strict opt-in
    customization layer, never a requirement.
    """
    cfg = copy.deepcopy(DEFAULT_SCORING_CONFIG)
    raw = _read_scoring_config_sheet(wb)

    wl = cfg['work_location']
    wl['Remote'] = _num(raw, 'Work Location - Remote', wl['Remote'])
    wl['Hybrid'] = _num(raw, 'Work Location - Hybrid', wl['Hybrid'])
    wl['On-site'] = _num(raw, 'Work Location - On-site', wl['On-site'])
    wl['other'] = _num(raw, 'Work Location - Other/Blank (fallback)', wl['other'])

    cfg['skill_max'] = _num(raw, 'Skill Alignment - Max Points', cfg['skill_max'])

    tw = cfg['type_of_work']
    tw['strong_points'] = _num(raw, 'Type of Work - Strong Match Points', tw['strong_points'])
    tw['default_points'] = _num(raw, 'Type of Work - Default Points', tw['default_points'])
    tw['sales_points'] = _num(raw, 'Type of Work - Sales-Flavored Points', tw['sales_points'])
    tw['admin_points'] = _num(raw, 'Type of Work - Admin/Generic Points', tw['admin_points'])
    tw['strong_keywords'] = _keywords(raw, 'Type of Work - Strong Match Keywords', tw['strong_keywords'])
    tw['sales_keywords'] = _keywords(raw, 'Type of Work - Sales-Flavored Keywords', tw['sales_keywords'])
    tw['admin_keywords'] = _keywords(raw, 'Type of Work - Admin/Generic Keywords', tw['admin_keywords'])

    sal = cfg['salary']
    sal['tier_120_points'] = _num(raw, 'Salary - Tier >=120% of Target Points', sal['tier_120_points'])
    sal['tier_110_points'] = _num(raw, 'Salary - Tier >=110% of Target Points', sal['tier_110_points'])
    sal['tier_100_points'] = _num(raw, 'Salary - Tier >=100% of Target Points', sal['tier_100_points'])
    sal['below_target_points'] = _num(raw, 'Salary - Below Target Points', sal['below_target_points'])
    sal['unconfirmed_points'] = _num(raw, 'Salary - Unconfirmed (Neutral) Points', sal['unconfirmed_points'])

    trav = cfg['travel']
    trav['tier_10_points'] = _num(raw, 'Travel - Tier <=10% Points', trav['tier_10_points'])
    trav['tier_20_points'] = _num(raw, 'Travel - Tier <=20% Points', trav['tier_20_points'])
    trav['tier_30_points'] = _num(raw, 'Travel - Tier <=30% Points', trav['tier_30_points'])
    trav['above_points'] = _num(raw, 'Travel - Above Ceiling Points', trav['above_points'])
    trav['unconfirmed_points'] = _num(raw, 'Travel - Unconfirmed (Neutral) Points', trav['unconfirmed_points'])

    cult = cfg['culture']
    cult['positive_points'] = _num(raw, 'Culture - Positive Signal Points', cult['positive_points'])
    cult['neutral_points'] = _num(raw, 'Culture - Neutral/Unresearched Points', cult['neutral_points'])
    cult['negative_points'] = _num(raw, 'Culture - Negative Signal Points', cult['negative_points'])
    cult['positive_keywords'] = _keywords(raw, 'Culture - Positive Keywords', cult['positive_keywords'])
    cult['negative_keywords'] = _keywords(raw, 'Culture - Negative Keywords', cult['negative_keywords'])

    ob = cfg['other_benefits']
    ob['max_points'] = _num(raw, 'Other Benefits - Max Points', ob['max_points'])
    ob['unresearched_points'] = _num(raw, 'Other Benefits - Unresearched Default Points', ob['unresearched_points'])
    ob['keywords'] = _keywords(raw, 'Other Benefits - Bonus Keywords', ob['keywords'])

    bg = cfg['benefit_gates']
    bg['dental_absent'] = _keywords(raw, 'Benefit Gates - Dental Absent Phrases', bg['dental_absent'])
    bg['k401_absent'] = _keywords(raw, 'Benefit Gates - 401k Absent Phrases', bg['k401_absent'])
    bg['low_pto'] = _keywords(raw, 'Benefit Gates - Low PTO Phrases', bg['low_pto'])

    hd = cfg['hard_disqualifiers']

    d = hd['relocation_required']
    d['on'] = _bool_on(raw, 'Relocation Required (Location Fit = No)', d['on'], col_index=0)

    d = hd['tdy_deployment']
    d['on'] = _bool_on(raw, 'TDY / Extended Deployment Language', d['on'], col_index=0)
    d['keywords'] = _keywords(raw, 'TDY / Extended Deployment Language', d['keywords'], col_index=2)

    d = hd['travel_ceiling']
    d['on'] = _bool_on(raw, 'Travel Ceiling Breach', d['on'], col_index=0)
    d['threshold_pct'] = _num(raw, 'Travel Ceiling Breach', d['threshold_pct'], col_index=1)
    mode_val = _text(raw, 'Travel Ceiling Breach', None, col_index=3)
    if mode_val:
        d['mode'] = 'soft_penalty' if mode_val.strip().lower().startswith('soft') else 'hard_stop'

    d = hd['salary_floor']
    d['on'] = _bool_on(raw, 'Salary Floor Breach', d['on'], col_index=0)
    d['threshold'] = _num(raw, 'Salary Floor Breach', d['threshold'], col_index=1)
    mode_val = _text(raw, 'Salary Floor Breach', None, col_index=3)
    if mode_val:
        d['mode'] = 'soft_penalty' if mode_val.strip().lower().startswith('soft') else 'hard_stop'

    d = hd['visa_sponsorship']
    d['on'] = _bool_on(raw, 'Visa Sponsorship Required', d['on'], col_index=0)
    d['keywords'] = _keywords(raw, 'Visa Sponsorship Required', d['keywords'], col_index=2)

    d = hd['credential_not_held']
    d['on'] = _bool_on(raw, 'Required Credential Not Held', d['on'], col_index=0)
    d['keywords'] = _keywords(raw, 'Required Credential Not Held', d['keywords'], col_index=2)

    d = hd['language_not_met']
    d['on'] = _bool_on(raw, 'Required Language Not Met', d['on'], col_index=0)
    d['candidate_languages'] = _keywords(raw, 'Required Language Not Met', d['candidate_languages'], col_index=1)

    d = hd['clearance_mismatch']
    d['on'] = _bool_on(raw, 'Security Clearance Mismatch', d['on'], col_index=0)
    d['keywords'] = _keywords(raw, 'Security Clearance Mismatch', d['keywords'], col_index=2)

    d = hd['onsite_hard_exclude']
    d['on'] = _bool_on(raw, 'On-Site-Only Hard Exclude', d['on'], col_index=0)

    d = hd['industry_company_exclusion']
    d['on'] = _bool_on(raw, 'Industry/Company Exclusion List', d['on'], col_index=0)
    d['keywords'] = _keywords(raw, 'Industry/Company Exclusion List', d['keywords'], col_index=2)

    d = hd['employment_type']
    d['on'] = _bool_on(raw, 'Employment Type Restriction', d['on'], col_index=0)
    d['required_type'] = _text(raw, 'Employment Type Restriction', d['required_type'], col_index=1)
    d['contract_keywords'] = _keywords(raw, 'Employment Type Restriction', d['contract_keywords'], col_index=2)

    return cfg


def _phrase_excludes(text, phrases):
    """
    True if any phrase appears in text as a plain substring, EXCEPT when
    immediately preceded by "un" (so a list entry like "limited pto" won't
    false-match inside "unlimited pto"). Applied to every gate/exclusion
    phrase list (not just PTO originally) so the same false-positive bug
    class can't reappear when someone adds a new phrase later (e.g.
    "unrestricted" vs. a hypothetical "restricted" gate phrase).
    """
    for phrase in phrases:
        if re.search(r'(?<!un)' + re.escape(phrase), text):
            return True
    return False


def stage1_pass(d, cfg):
    """
    Hard disqualifiers. A role failing any ENABLED check is excluded
    entirely, regardless of score. Toggles/thresholds/keyword lists come
    from cfg['hard_disqualifiers'] (Scoring Config sheet, or defaults).

    "Fail" in Hard Filter Status is a manual human override and always
    applies - it isn't one of the toggleable disqualifiers.
    """
    hfs = str(d.get('Hard Filter Status') or '')
    if 'fail' in hfs.lower():
        return False

    hd = cfg['hard_disqualifiers']
    text = (str(d.get('Summary') or '') + ' ' + str(d.get('Role') or '')).lower()

    if hd['relocation_required']['on']:
        # Mirrors the human-researched Location Fit judgment call (a "No"
        # can reflect relocation OR another location mismatch, e.g. time
        # zone) - this toggle governs "exclude anything flagged as a
        # location mismatch," not a literal relocation-keyword scan.
        if str(d.get('Location Fit') or '').lower().startswith('no'):
            return False

    if hd['tdy_deployment']['on']:
        if any(kw in text for kw in hd['tdy_deployment']['keywords']):
            return False

    tc = hd['travel_ceiling']
    if tc['on']:
        m = re.search(r'travel[^.]{0,25}?(\d{1,3})\s*%', text)
        if m and int(m.group(1)) > tc['threshold_pct'] and 'exception granted' not in hfs.lower():
            if tc.get('mode', 'hard_stop') == 'hard_stop':
                return False
            # soft_penalty: no exclusion - travel_score() naturally scores
            # this at its lowest ("above ceiling") tier when scoring runs.

    sf = hd['salary_floor']
    if sf['on']:
        low = parse_salary_low(str(d.get('Summary') or ''))
        if low is not None and low < sf['threshold']:
            if sf.get('mode', 'hard_stop') == 'hard_stop':
                return False
            # soft_penalty: no exclusion - salary_score() naturally falls
            # into its lowest ("below target") tier when scoring runs.

    vs = hd['visa_sponsorship']
    if vs['on'] and any(kw in text for kw in vs['keywords']):
        return False

    ch = hd['credential_not_held']
    if ch['on'] and any(kw in text for kw in ch['keywords']):
        return False

    lm = hd['language_not_met']
    if lm['on']:
        candidate_langs = set(lm['candidate_languages'])
        for lang in lm.get('recognized_languages', []):
            if lang in candidate_langs or lang not in text:
                continue
            if re.search(
                r'(required|fluent|fluency|speak|bilingual|proficien\w*)\W{0,20}' + re.escape(lang)
                + r'|' + re.escape(lang) + r'\W{0,20}(required|fluent|fluency|speak|bilingual|proficien\w*)',
                text
            ):
                return False

    cm = hd['clearance_mismatch']
    if cm['on'] and any(kw in text for kw in cm['keywords']):
        return False

    if hd['onsite_hard_exclude']['on'] and d.get('Work Arrangement') == 'On-site':
        return False

    ic = hd['industry_company_exclusion']
    if ic['on'] and ic['keywords']:
        company_text = str(d.get('Company') or '').lower()
        if any(kw in company_text or kw in text for kw in ic['keywords']):
            return False

    et = hd['employment_type']
    if et['on']:
        required = et.get('required_type', 'Permanent/W2').strip().lower()
        if required.startswith('permanent') or required.startswith('w2') or required.startswith('w-2'):
            if any(kw in text for kw in et['contract_keywords']):
                return False
        else:
            permanent_only_kw = ['w2 only', 'w-2 only', 'no contractors', 'no c2c', 'employees only']
            if any(kw in text for kw in permanent_only_kw):
                return False

    return True


def benefit_gates_ok(d, cfg):
    text = str(d.get('Benefits Details (researched)') or '').lower()
    if not text:
        return True
    bg = cfg['benefit_gates']
    if _phrase_excludes(text, bg['dental_absent']):
        return False
    if _phrase_excludes(text, bg['k401_absent']):
        return False
    if _phrase_excludes(text, bg['low_pto']):
        return False
    return True


def type_of_work(d, cfg):
    title = str(d.get('Role') or '').lower()
    tw = cfg['type_of_work']
    if any(k in title for k in tw['sales_keywords']):
        return tw['sales_points']
    if any(k in title for k in tw['admin_keywords']):
        return tw['admin_points']
    if any(k in title for k in tw['strong_keywords']):
        return tw['strong_points']
    return tw['default_points']


def skill_score(d, cfg):
    """Scales your own Fit Score (1-10, filled in by hand per role) to the configured max."""
    fit = d.get('Fit Score (1-10)')
    try:
        fit = float(fit)
    except (TypeError, ValueError):
        fit = 7.0
    return round(min(cfg['skill_max'], fit * 2))


def salary_score(d, cfg):
    low = parse_salary_low(str(d.get('Summary') or ''))
    sal = cfg['salary']
    if low is None:
        return sal['unconfirmed_points']
    ratio = low / TARGET_SALARY
    if ratio >= 1.20:
        return sal['tier_120_points']
    if ratio >= 1.10:
        return sal['tier_110_points']
    if ratio >= 1.00:
        return sal['tier_100_points']
    return sal['below_target_points']


def culture_score(d, cfg):
    text = str(d.get('Benefits Details (researched)') or '').lower()
    cult = cfg['culture']
    if not text:
        return cult['neutral_points']
    if any(k in text for k in cult['negative_keywords']):
        return cult['negative_points']
    if any(k in text for k in cult['positive_keywords']):
        return cult['positive_points']
    return cult['neutral_points']


def location_score(d, cfg):
    wl = cfg['work_location']
    return {'Remote': wl['Remote'], 'Hybrid': wl['Hybrid'], 'On-site': wl['On-site']}.get(
        d.get('Work Arrangement'), wl['other'])


def travel_score(d, cfg):
    text = (str(d.get('Summary') or '') + ' ' + str(d.get('Hard Filter Status') or '')).lower()
    m = re.search(r'travel[^.]{0,25}?(\d{1,3})\s*%', text)
    trav = cfg['travel']
    if not m:
        return trav['unconfirmed_points']
    pct = int(m.group(1))
    if pct <= 10:
        return trav['tier_10_points']
    if pct <= 20:
        return trav['tier_20_points']
    if pct <= 30:
        return trav['tier_30_points']
    return trav['above_points']


def other_ben_score(d, cfg):
    text = str(d.get('Benefits Details (researched)') or '').lower()
    ob = cfg['other_benefits']
    if not text:
        return ob['unresearched_points']
    return min(ob['max_points'], sum(1 for k in ob['keywords'] if k in text))


def rebuild_pools():
    if not ALIASES:
        print("Note: ALIASES is empty - if you notice duplicate company entries in "
              "your pools, add name mappings here.")

    if not TRACKER_PATH.exists():
        raise FileNotFoundError(
            f"Tracker not found at {TRACKER_PATH.resolve()}. Run this from the "
            "project root (so the relative path resolves), and confirm the "
            "tracker file actually exists at data/job_openings_tracker.xlsx."
        )

    wb = openpyxl.load_workbook(TRACKER_PATH, data_only=True)
    cfg = load_scoring_config(wb)

    ws = wb['Openings']
    headers = [c.value for c in ws[1]]
    idx = {h: i for i, h in enumerate(headers)}

    all_rows = []
    for r_idx, row in enumerate(ws.iter_rows(min_row=2, max_row=ws.max_row, values_only=True), start=2):
        d = dict(zip(headers, row))
        if not d.get('Company'):
            # First blank-Company row marks the end of real job data - rows
            # after this point are the sheet's "HOW TO USE THIS SHEET" legend/
            # instructional text, not real openings.
            break
        all_rows.append((r_idx, d))

    scored = []
    pipeline_rows = []
    raw_map = defaultdict(set)
    for r_idx, d in all_rows:
        canon = canon_name(d['Company'])
        raw_map[canon].add(str(d['Company']).strip())

        listing_status = str(d.get('Listing Status') or '').strip()
        if listing_status.lower().startswith('closed'):
            # A closed listing never appears in a ranked pool OR the
            # Application Pipeline - it's a "is this still open" question,
            # separate from Application Status ("where am I in the
            # process"). It stays only in the raw Openings sheet as a record.
            continue

        app_status = str(d.get('Application Status') or '').strip()
        if app_status and app_status.lower() != 'not applied':
            # Already applied/rejected/interviewing - goes to the Application
            # Pipeline tab instead of a ranked pool (regardless of Included
            # in Report), since ranked pools are for still-open opportunities.
            # Score is computed for context only, not used for ranking here.
            overall = (location_score(d, cfg) + skill_score(d, cfg) + type_of_work(d, cfg) + salary_score(d, cfg)
                       + travel_score(d, cfg) + culture_score(d, cfg) + other_ben_score(d, cfg))
            pipeline_rows.append({
                'company': canon, 'role': d.get('Role'), 'status': app_status,
                'req': d.get('Req #'), 'date_added': d.get('Date Added'),
                'overall': overall, 'raw_name': str(d['Company']).strip(),
            })
            continue

        if str(d.get('Included in Report') or '').strip().lower() == 'yes':
            continue
        if not stage1_pass(d, cfg):
            continue
        if not benefit_gates_ok(d, cfg):
            continue

        loc = location_score(d, cfg)
        sk = skill_score(d, cfg)
        tw = type_of_work(d, cfg)
        sal = salary_score(d, cfg)
        trav = travel_score(d, cfg)
        cult = culture_score(d, cfg)
        ob = other_ben_score(d, cfg)
        overall = loc + sk + tw + sal + trav + cult + ob

        scored.append({
            'company': canon, 'role': d['Role'], 'location': d['Location'],
            'arrangement': d.get('Work Arrangement'), 'overall': overall,
            'loc_score': loc, 'skill': sk, 'work_type': tw, 'salary': sal,
            'travel': trav, 'culture': cult, 'other_ben': ob,
        })

    by_company = defaultdict(list)
    for s in scored:
        by_company[s['company']].append(s)

    primaries, secondaries = [], {}
    for company, rows in by_company.items():
        rows.sort(key=lambda r: -r['overall'])
        primaries.append(rows[0])
        if len(rows) > 1:
            secondaries[company] = rows[1:]

    remote = sorted([p for p in primaries if p['arrangement'] == 'Remote'], key=lambda r: -r['overall'])
    hybrid_local = sorted([p for p in primaries if p['arrangement'] != 'Remote'], key=lambda r: -r['overall'])

    wb2 = openpyxl.load_workbook(TRACKER_PATH)
    header_fill = PatternFill(start_color='1F4E78', end_color='1F4E78', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True)
    header_row = ['#', 'Company', 'Primary Role', 'Location', 'Arrangement', 'Overall /100',
                  'Work Location (25)', 'Skill (20)', 'Type of Work (15)', 'Salary (15)', 'Travel (10)',
                  'Culture (10)', 'Other Benefits (5)',
                  'Additional Roles at Company (pursue after resume is in their system)',
                  'Raw Company Name(s) in Openings Sheet (for code cross-reference)']
    widths = [4, 28, 45, 14, 12, 10, 12, 9, 12, 9, 9, 9, 11, 60, 60]

    def build_sheet(name, rows):
        if name in wb2.sheetnames:
            del wb2[name]
        ws2 = wb2.create_sheet(name, 0)
        ws2.append(header_row)
        for i, r in enumerate(rows, 1):
            extra = secondaries.get(r['company'], [])
            extra_text = '; '.join(f"{x['role']} (score {x['overall']})" for x in extra) if extra else ''
            raw_names = '; '.join(sorted(raw_map.get(r['company'], {r['company']})))
            ws2.append([i, r['company'], r['role'], r['location'], r['arrangement'], r['overall'],
                        r['loc_score'], r['skill'], r['work_type'], r['salary'], r['travel'], r['culture'],
                        r['other_ben'], extra_text, raw_names])
        for cell in ws2[1]:
            cell.fill = header_fill
            cell.font = header_font
        for i, w in enumerate(widths, 1):
            ws2.column_dimensions[chr(64 + i)].width = w

    build_sheet('Top Hybrid_Local', hybrid_local)
    build_sheet('Top Remote', remote)

    if 'Application Pipeline' in wb2.sheetnames:
        ws3 = wb2['Application Pipeline']
        # Clear existing data rows (row 3+) but keep the header (row 1) and
        # the explanatory note (row 2) intact.
        if ws3.max_row >= 3:
            ws3.delete_rows(3, ws3.max_row - 2)
        for r in pipeline_rows:
            ws3.append([r['company'], r['role'], r['status'], r['req'], r['date_added'],
                        r['overall'], r['raw_name']])

    wb2.save(TRACKER_PATH)
    print(f"Rebuilt pools: {len(remote)} remote, {len(hybrid_local)} hybrid/local companies, "
          f"{len(pipeline_rows)} in Application Pipeline")


if __name__ == "__main__":
    rebuild_pools()

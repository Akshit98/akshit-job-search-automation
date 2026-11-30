from __future__ import annotations

import html
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


INDIA_TERMS = (
    "india", "hyderabad", "bengaluru", "bangalore", "chennai", "pune",
    "mumbai", "delhi", "new delhi", "noida", "gurgaon", "gurugram",
    "kolkata", "ahmedabad", "kochi", "coimbatore", "jaipur", "chandigarh",
    "vadodara", "surat", "indore", "bhopal", "lucknow", "mysuru", "mysore",
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh",
    "goa", "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka",
    "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram",
    "nagaland", "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu",
    "telangana", "tripura", "uttar pradesh", "uttarakhand", "west bengal",
)
REMOTE_TERMS = ("remote", "work from home", "work-from-home", "distributed")
GLOBAL_TERMS = ("anywhere", "worldwide", "global remote", "work from anywhere", "any location")
INTERNSHIP_TERMS = ("intern", "internship", "trainee")


def clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def contains_term(text: str, term: str) -> bool:
    """Match short acronyms as complete tokens and longer phrases literally."""
    if term.isalnum() and len(term) <= 4:
        return re.search(rf"\b{re.escape(term)}\b", text, re.I) is not None
    return term in text


@dataclass
class Job:
    id: str
    source: str
    company: str
    title: str
    location: str
    workplace: str
    description: str
    url: str
    employment_type: str = ""
    compensation: str = ""
    compensation_source: str = "employer_posted"
    published_at: str = ""
    location_tier: str = ""
    international_eligibility: str = "not_assessed"
    eligibility_category: str = ""
    eligibility_evidence: list[str] | None = None
    opportunity_tier: int = 6
    screening_score: int = 0
    screening_reasons: list[str] | None = None
    ats_similarity: int | None = None
    ats_similarity_status: str = "not_assessed"
    actual_hiring_fit: int | None = None
    actual_hiring_fit_status: str = "not_assessed"
    actual_hiring_fit_raw: int | None = None
    actual_hiring_fit_cap: int | None = None
    actual_hiring_fit_cap_reasons: list[str] | None = None
    fit_category_scores: dict[str, int] | None = None
    fit_assessment: dict[str, Any] | None = None
    requirement_coverage_confidence: float | None = None
    unclassified_material_requirements: list[str] | None = None
    mandatory_gaps: list[str] | None = None
    material_gaps: list[str] | None = None
    career_value: str = "not_assessed"
    compensation_assessment: str = "not_disclosed"
    monthly_inr: int | None = None
    annual_inr: int | None = None
    minimum_experience_years: int | None = None
    is_new: bool = False
    active_status: str = "unverified"
    verification_reason: str = "verification_not_attempted"
    verified_at: str = ""
    final_url: str = ""
    canonical_employer_url: str = ""
    canonical_resolution_status: str = "verification_not_attempted"
    canonical_location: str = ""
    verification_original_host: str = ""
    verification_attempted_host: str = ""
    verification_stage: str = "not_attempted"
    verification_http_class: str = ""
    listing_age_days: int | None = None
    freshness: str = "unknown"
    screening_queue: str = "suppressed"
    hard_excluded: bool = False
    exclusion_signals: list[str] | None = None
    domain_compatibility: str = "unknown"
    domain_conflicts: list[str] | None = None
    seniority_assessment: str = "individual_contributor_or_unknown"
    evidence_quality: str = "insufficient"
    title_relevance: list[str] | None = None
    skill_overlap: list[str] | None = None
    canonical_employer: str = ""
    ats_board_id: str = ""
    source_type: str = "unknown"
    source_priority: int = 0
    original_source_url: str = ""
    canonical_url: str = ""
    description_provenance: str = "source_payload"
    description_retrieval_status: str = "not_attempted"
    description_retrieved_at: str = ""
    source_quality_confidence: str = "unknown"
    source_id: str = ""
    review_disposition: str = ""
    verification_schedule_status: str = "not_scheduled"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def location_tier(job: Job) -> str | None:
    advertised = f"{job.location} {job.workplace}".lower().strip()
    canonical = clean_text(job.canonical_location).lower()
    description = job.description[:1600].lower()
    # Structured/source location is authoritative. Canonical employer metadata
    # is the fallback; prose is used only when no location metadata exists.
    location_text = advertised or canonical
    inference_text = location_text or description
    is_remote = any(term in location_text for term in REMOTE_TERMS)
    if not location_text:
        is_remote = any(term in description for term in REMOTE_TERMS)
    is_india = any(re.search(rf"\b{re.escape(term)}\b", location_text) for term in INDIA_TERMS)
    explicitly_foreign = any(term in advertised for term in (
        "united states", "usa", "u.s.", "north america", "noram", "emea",
        "europe", "uk", "united kingdom", "canada", "latin america", "latam",
        "australia", "apac"
    ))
    restriction_text = f"{advertised} {description}"
    non_india_only = any(term in restriction_text for term in (
        "latin america and the philippines", "latam and the philippines", "latam or the philippines",
        "philippines and latin america", "philippines or latin america", "philippines only",
        "hiring from latin america", "open only to candidates in latin america",
    )) and not re.search(r"\bindia\b", advertised)
    if non_india_only:
        return None
    if is_remote and is_india:
        return "remote_india"
    if explicitly_foreign and not any(term in advertised for term in GLOBAL_TERMS):
        return None
    if is_remote and any(term in inference_text for term in GLOBAL_TERMS):
        return "global_work_from_anywhere"
    if "hyderabad" in location_text:
        return "hyderabad"
    if "bengaluru" in location_text or "bangalore" in location_text:
        return "bengaluru"
    if is_india:
        return "other_india"
    # Description inference is intentionally last and cannot override an
    # explicit source location such as Coimbatore or Pune.
    if not location_text:
        if "hyderabad" in description:
            return "hyderabad"
        if "bengaluru" in description or "bangalore" in description:
            return "bengaluru"
        if any(re.search(rf"\b{re.escape(term)}\b", description) for term in INDIA_TERMS):
            return "other_india"
    return None


SENSITIVE_URL_KEYS = (
    "api_key", "apikey", "app_key", "token", "access_token", "auth",
    "authorization", "credential", "password", "secret", "signature",
)
TRACKING_URL_KEYS = (
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gclid", "fbclid", "msclkid", "ref", "referrer", "source",
)


def sanitize_public_url(value: str) -> str:
    """Remove credentials and credential-like query values from a public URL."""
    try:
        parsed = urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    try:
        default_port = 443 if parsed.scheme.lower() == "https" else 80
        if parsed.port and parsed.port != default_port:
            host += f":{parsed.port}"
    except ValueError:
        return ""
    query = sorted(
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not any(secret in key.lower() for secret in SENSITIVE_URL_KEYS)
        and key.lower() not in TRACKING_URL_KEYS
    )
    return urlunsplit((parsed.scheme.lower(), host, parsed.path, urlencode(query), ""))


def normalize_company_name(value: str) -> str:
    """Conservative employer identity used only for matching and clustering."""
    company = re.sub(r"[^a-z0-9]+", " ", clean_text(value).lower().replace("&", " and ")).strip()
    safe_typos = {"priavte": "private", "limted": "limited", "ltded": "limited"}
    company = " ".join(safe_typos.get(token, token) for token in company.split())
    legal = r"\b(?:private|pvt|limited|ltd|llc|llp|incorporated|inc|corporation|corp|plc)\b"
    return re.sub(r"\s+", " ", re.sub(legal, " ", company)).strip()


def normalize_job_title(value: str) -> str:
    title = f" {re.sub(r'[^a-z0-9]+', ' ', clean_text(value).lower()).strip()} "
    aliases = {
        " sr ": " senior ", " jr ": " junior ", " ops ": " operations ",
        " revops ": " revenue operations ", " assoc ": " associate ",
        " coord ": " coordinator ",
    }
    for alias, canonical in aliases.items():
        title = title.replace(alias, canonical)
    return re.sub(r"\s+", " ", title).strip()


def is_internship(job: Job) -> bool:
    blob = f"{job.title} {job.employment_type}".lower()
    return any(term in blob for term in INTERNSHIP_TERMS)


def monthly_compensation_inr(text: str) -> int | None:
    """Return a conservative monthly INR value from explicit advertised pay."""
    annual = annual_compensation_inr(text)
    return int(annual / 12) if annual is not None else None


def annual_compensation_inr(text: str) -> int | None:
    """Return the lower-bound annual INR amount when pay is explicitly stated."""
    value = clean_text(text).lower().replace(",", "").replace("p.a.", "pa").replace("p.a", "pa")
    currency = r"(?:inr|₹|rs\.?|rupees?)"
    unit = r"(k|lakh|lakhs|lac|lacs)?"
    period = r"(month|monthly|pm|year|annual|annum|pa|p\.a\.|lpa)"
    patterns = [
        rf"{currency}\s*(\d+(?:\.\d+)?)\s*[-–]\s*\d+(?:\.\d+)?\s*(k|lakh|lakhs|lac|lacs)\s*(?:/|per|a)?\s*{period}\b",
        rf"{currency}\s*(\d+(?:\.\d+)?)\s*{unit}(?:\s*[-–]\s*{currency}?\s*\d+(?:\.\d+)?\s*(?:k|lakh|lakhs|lac|lacs)?)?\s*(?:/|per|a)?\s*{period}\b",
        rf"(\d+(?:\.\d+)?)\s*{unit}(?:\s*[-–]\s*\d+(?:\.\d+)?\s*(?:k|lakh|lakhs|lac|lacs)?)?\s*{currency}\s*(?:/|per|a)?\s*{period}\b",
        rf"(\d+(?:\.\d+)?)\s*(lakh|lakhs|lac|lacs)(?:\s*[-–]\s*\d+(?:\.\d+)?\s*(?:lakh|lakhs|lac|lacs)?)?\s*(?:/|per|a)?\s*{period}\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, value, re.I)
        if not match:
            continue
        amount = float(match.group(1))
        amount_unit = (match.group(2) or "").lower()
        pay_period = match.group(3).lower()
        if amount_unit == "k":
            amount *= 1_000
        elif amount_unit in ("lakh", "lakhs", "lac", "lacs"):
            amount *= 100_000
        if pay_period in ("month", "monthly", "pm"):
            amount *= 12
        return int(amount)
    return None


def minimum_required_experience_years(text: str) -> int | None:
    """Extract the advertised minimum years without treating all numbers as experience."""
    value = clean_text(text).lower()
    patterns = (
        r"(\d+)\s*(?:-|–|to)\s*\d+\s+years?(?:\s+of)?\s+experience",
        r"(\d+)\s*\+\s*years?(?:\s+of)?\s+experience",
        r"(?:minimum|min\.?|at least)\s+(?:of\s+)?(\d+)\s+years?",
        r"(\d+)\s+years?(?:\s+of)?\s+(?:relevant\s+|professional\s+|work\s+)?experience",
    )
    matches = [int(match.group(1)) for pattern in patterns if (match := re.search(pattern, value, re.I))]
    return min(matches) if matches else None


def screening_score(job: Job, profile: dict[str, Any]) -> tuple[int, list[str]]:
    title = job.title.lower()
    blob = f"{job.title} {job.description}".lower()
    primary_terms = profile.get("primary_role_terms", profile.get("role_terms", []))
    adjacent_terms = profile.get("adjacent_role_terms", [])
    strong_skills = profile.get("strong_skills", profile.get("skills", []))
    supporting_skills = profile.get("supporting_skills", [])
    learning_skills = profile.get("learning_skills", [])
    primary_hits = [term for term in primary_terms if contains_term(blob, term)]
    adjacent_hits = [term for term in adjacent_terms if contains_term(blob, term)]
    strong_hits = [term for term in strong_skills if contains_term(blob, term)]
    supporting_hits = [term for term in supporting_skills if contains_term(blob, term)]
    learning_hits = [term for term in learning_skills if contains_term(blob, term)]
    gap_hits = [
        term for term in profile.get("experience_gap_terms", [])
        if contains_term(blob, term)
    ]
    title_primary_hits = [term for term in primary_terms if contains_term(title, term)]
    title_adjacent_hits = [term for term in adjacent_terms if contains_term(title, term)]
    job.title_relevance = title_primary_hits or title_adjacent_hits
    job.skill_overlap = strong_hits + supporting_hits

    if title_primary_hits:
        role_score = 34 + min(8, (len(primary_hits) - 1) * 4)
    elif title_adjacent_hits:
        role_score = 25 + min(10, len(primary_hits) * 5)
    else:
        role_score = min(28, len(primary_hits) * 10 + len(adjacent_hits) * 5)

    score = role_score
    score += min(28, len(strong_hits) * 5)
    score += min(10, len(supporting_hits) * 2)
    score += min(4, len(learning_hits))
    if any(term in title for term in profile.get("excluded_titles", [])):
        score -= 30
    seniority_penalties = {"senior": 8, "lead": 12, "manager": 18, "director_or_head": 25}
    score -= seniority_penalties.get(job.seniority_assessment, 0)
    if job.domain_conflicts:
        score -= 15
    preferred_years = int(profile.get("preferred_required_experience_years", 4))
    if job.minimum_experience_years is not None:
        if job.minimum_experience_years <= preferred_years:
            score += 5
        else:
            score -= 6

    if job.annual_inr is None:
        job.compensation_assessment = "not_disclosed"
    elif job.compensation_source == "aggregator_estimate":
        job.compensation_assessment = "estimate_only"
    elif profile.get("broad_discovery") or profile.get("full_time_salary_target_lpa") in (None, 0, ""):
        job.compensation_assessment = "disclosed_no_threshold"
    else:
        target = float(profile.get("full_time_salary_target_lpa", 10)) * 100_000
        if job.annual_inr >= target:
            job.compensation_assessment = "meets_target"
            score += 6 if not profile.get("broad_discovery") else 0
        else:
            job.compensation_assessment = "below_target"
            score -= 8 if not profile.get("broad_discovery") else 0

    score -= min(16, len(gap_hits) * 4)
    reasons = []
    if title_primary_hits:
        reasons.append("title/function relevance: primary — " + ", ".join(title_primary_hits[:3]))
    elif title_adjacent_hits:
        reasons.append("title/function relevance: adjacent — " + ", ".join(title_adjacent_hits[:3]))
    elif primary_hits:
        reasons.append("description relevance: primary — " + ", ".join(primary_hits[:3]))
    elif adjacent_hits:
        reasons.append("description relevance: adjacent — " + ", ".join(adjacent_hits[:3]))
    if strong_hits:
        reasons.append("verified candidate-skill overlap: " + ", ".join(strong_hits[:6]))
    if supporting_hits:
        reasons.append("supporting candidate-skill overlap: " + ", ".join(supporting_hits[:4]))
    if learning_hits:
        reasons.append("learning only: " + ", ".join(learning_hits[:3]))
    if gap_hits:
        reasons.append("experience gaps: " + ", ".join(gap_hits[:3]))
    reasons.append("domain compatibility: " + ("conflict — " + ", ".join(job.domain_conflicts) if job.domain_conflicts else "compatible or unknown"))
    reasons.append("seniority: " + job.seniority_assessment)
    reasons.append("evidence quality: " + job.evidence_quality)
    if job.exclusion_signals:
        reasons.append("exclusion signals: " + ", ".join(job.exclusion_signals))
    if job.minimum_experience_years is not None:
        reasons.append(f"minimum experience: {job.minimum_experience_years} years")
    if job.compensation_assessment == "meets_target":
        reasons.append(f"employer-posted pay meets INR {float(profile.get('full_time_salary_target_lpa', 10)):.1f} LPA target")
    elif job.compensation_assessment == "below_target":
        reasons.append(f"employer-posted pay is below INR {float(profile.get('full_time_salary_target_lpa', 10)):.1f} LPA target")
    elif job.compensation_assessment == "estimate_only":
        reasons.append("aggregator pay estimate excluded from screening score")
    elif job.compensation_assessment == "disclosed_no_threshold":
        reasons.append("employer-posted pay disclosed; no automated salary threshold")
    else:
        reasons.append("pay not disclosed; no score penalty")
    reasons.append("location classification: " + (job.location_tier or "rejected"))
    return max(0, min(100, score)), reasons


def term_is_mandatory(text: str, term: str) -> bool:
    """Conservatively identify a mandatory term without treating preferences as requirements."""
    value = clean_text(text).lower()
    for match in re.finditer(re.escape(term.lower()), value):
        context = value[max(0, match.start() - 90):match.end() + 90]
        if re.search(r"(?:preferred|nice to have|bonus|optional|not required).{0,50}" + re.escape(term.lower()), context):
            continue
        if re.search(re.escape(term.lower()) + r".{0,50}(?:preferred|nice to have|bonus|optional|not required)", context):
            continue
        if re.search(r"\b(?:required|must|mandatory|need(?:ed|s)?|minimum)\b", context):
            return True
    return False


def evidence_quality(job: Job) -> str:
    text = clean_text(job.description).lower()
    if not text or len(text) < 120:
        return "insufficient"
    aggregator_boilerplate = (
        "how jobgether works",
        "our system identifies the top-fitting candidates",
        "shortlist is then shared directly with the hiring company",
    )
    if any(marker in text for marker in aggregator_boilerplate):
        return "insufficient"
    responsibility_markers = (
        "responsibilities", "you will", "your role", "what you'll do", "what you will do",
        "responsible for", "duties", "day-to-day",
    )
    requirement_markers = (
        "requirements", "qualifications", "experience", "required", "you have", "must have",
    )
    has_responsibilities = any(marker in text for marker in responsibility_markers)
    has_requirements = any(marker in text for marker in requirement_markers)
    if len(text) >= 500 and has_responsibilities and has_requirements:
        return "sufficient"
    return "partial"


def outbound_responsibility_signals(job: Job) -> list[str]:
    title = job.title.lower()
    text = clean_text(job.description).lower()
    title_terms = (
        "sales development representative", "business development representative", "sdr", "bdr",
        "outbound sales", "appointment setter", "business development executive",
    )
    if any(contains_term(title, term) for term in title_terms):
        return ["outbound_sales"]
    outbound_terms = (
        "cold calling", "cold calls", "cold email", "outbound prospecting", "outbound lead generation",
        "meeting setting", "setting meetings", "appointment setting", "quota-carrying",
        "sales quota", "prospect conversion", "convert prospects", "recruiter outreach",
        "candidate sourcing", "contacting candidates", "direct outreach",
        "cold email campaign", "cold-email campaign", "outbound sequence", "outbound campaign execution",
        "prospect reply management", "managing prospect replies", "monitoring deliverability",
        "email deliverability", "inbox provisioning",
    )
    hits = {term for term in outbound_terms if term in text}
    responsibility_cues = (
        "responsibilities", "you will", "your role", "responsible for", "duties", "focus on",
        "role involves", "work includes", "conduct", "perform", "execute", "direct outreach",
    )
    if len(hits) >= 2 or (hits and any(cue in text for cue in responsibility_cues)):
        return ["outbound_sales"]
    return []


def domain_conflict_signals(job: Job) -> list[str]:
    title = job.title.lower()
    text = clean_text(job.description).lower()
    conflicts = []
    title_patterns = {
        "cybersecurity": ("security operations", "cyber defense", "cybersecurity", "soc analyst"),
        "crypto_digital_assets": ("digital assets", "crypto operations", "cryptocurrency", "blockchain operations"),
        "finance_accounting": (
            "accounts receivable", "accounts payable", "bill to pay", "billing operations",
            "payment operations", "finance operations", "accounting operations", "margin recovery",
        ),
        "people_hr": ("people operations", "human resources", "hr operations", "talent operations"),
    }
    evidence_terms = {
        "cybersecurity": ("cyber threat", "security incident", "incident response", "security monitoring"),
        "crypto_digital_assets": ("cryptocurrency", "digital assets", "crypto market", "blockchain"),
        "finance_accounting": ("billing", "payments", "reconciliation", "collections", "accounts receivable", "bookkeeping"),
        "people_hr": ("employee programs", "hr policies", "human resources", "people programs", "employee lifecycle"),
    }
    for name, patterns in title_patterns.items():
        title_hits = [pattern for pattern in patterns if pattern in title]
        evidence_hits = sum(term in text for term in evidence_terms[name])
        if title_hits:
            conflicts.append(name)
        elif evidence_hits >= 2:
            conflicts.append(name)
    return conflicts


def seniority_signals(job: Job) -> tuple[str, list[str]]:
    title = job.title.lower()
    text = clean_text(job.description).lower()
    level = "individual_contributor_or_unknown"
    if re.search(r"\b(?:director|head|vice president|vp)\b", title):
        level = "director_or_head"
    elif re.search(r"\bmanager\b", title):
        level = "manager"
    elif re.search(r"\blead\b", title):
        level = "lead"
    elif re.search(r"\b(?:senior|sr\.?)(?:\s|$)", title):
        level = "senior"
    leadership_terms = (
        "direct reports", "people management", "manage a team", "manage the team", "lead a team",
        "hiring responsibility", "performance management", "team of ", "build and lead",
    )
    exclusions = ["unsupported_people_leadership"] if any(term in text for term in leadership_terms) else []
    if level == "director_or_head":
        exclusions.append("unsupported_executive_seniority")
    return level, exclusions


def assign_screening_queue(job: Job, profile: dict[str, Any] | None = None) -> str:
    thresholds = (profile or {}).get("screening_queue_thresholds", {})
    strong_threshold = int(thresholds.get("strong_shortlist", 45))
    review_threshold = int(thresholds.get("review_queue", 30))
    broad = (profile or {}).get("broad_discovery", False)
    relevant = bool(job.title_relevance or len(job.skill_overlap or []) >= 2 or any(reason.startswith("description relevance:") for reason in (job.screening_reasons or [])))
    if broad:
        if job.eligibility_category in {"F", "G", "H"} or job.evidence_quality == "insufficient":
            job.opportunity_tier = 6
        elif is_internship(job) or re.search(r"\b(?:trainee|apprentice|graduate programme|graduate program|returnship)\b", job.title.lower()):
            job.opportunity_tier = 5
        elif job.hard_excluded or job.exclusion_signals:
            job.opportunity_tier = 4
        elif job.screening_score >= strong_threshold and job.title_relevance:
            job.opportunity_tier = 1
        elif len(job.skill_overlap or []) >= 2:
            job.opportunity_tier = 2
        else:
            job.opportunity_tier = 3
    if broad and job.eligibility_category == "H":
        job.screening_queue = "suppressed"
    elif broad and relevant and (job.hard_excluded or job.exclusion_signals or job.location_tier == "international_or_eligibility_unknown" or job.eligibility_category in {"F", "G"} or job.screening_score < review_threshold):
        job.screening_queue = "review_queue"
    elif job.hard_excluded or job.exclusion_signals or job.location_tier == "international_or_eligibility_unknown":
        job.screening_queue = "suppressed"
    elif job.screening_score < review_threshold:
        job.screening_queue = "suppressed"
    elif job.screening_score >= strong_threshold and job.active_status == "active" and job.evidence_quality != "insufficient":
        job.screening_queue = "strong_shortlist"
    else:
        job.screening_queue = "review_queue"
    dynamic_prefixes = ("freshness:", "verification:", "screening queue:")
    job.screening_reasons = [
        reason for reason in (job.screening_reasons or [])
        if not reason.startswith(dynamic_prefixes)
    ]
    job.screening_reasons.extend([
        f"freshness: {job.freshness}",
        f"verification: {job.active_status}",
        f"screening queue: {job.screening_queue}",
    ])
    return job.screening_queue


def job_fingerprint(job: Job) -> str:
    """Cross-source deduplication key for the same advertised opening."""
    # Boards frequently advertise the same remote opening as "Worldwide",
    # "Remote", or a city. The evaluated tier is a safer cross-source key.
    location = (job.location_tier if job.location_tier != "international_or_eligibility_unknown" else "") or re.sub(r"[^a-z0-9]+", " ", job.location.lower()).strip().replace("bangalore", "bengaluru")
    return "|".join((normalize_company_name(job.company), normalize_job_title(job.title), location))


def legacy_job_fingerprint(job: Job) -> str:
    """Fingerprint written by the deployed pre-hardening implementation."""
    def normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
    company = normalize(job.company)
    company = re.sub(
        r"\b(?:private limited|pvt ltd|limited|ltd|incorporated|inc|corporation|corp|llc|plc)\b",
        " ", company,
    )
    company = re.sub(r"\s+", " ", company).strip()
    title = f" {normalize(job.title)} "
    for alias, canonical in {
        " sr ": " senior ", " jr ": " junior ", " ops ": " operations ",
        " revops ": " revenue operations ", " assoc ": " associate ",
        " coord ": " coordinator ",
    }.items():
        title = title.replace(alias, canonical)
    title = re.sub(r"\s+", " ", title).strip()
    location = job.location_tier or normalize(job.location).replace("bangalore", "bengaluru")
    return "|".join((company, title, location))


def seen_identity_keys(job: Job) -> set[str]:
    """All stable and migration-compatible identities recognized as seen."""
    current = job_fingerprint(job)
    legacy = legacy_job_fingerprint(job)
    return {job.id, f"fp:v2:{current}", f"fp:{current}", f"fp:{legacy}"}


def _url_identity(value: str) -> str:
    safe = sanitize_public_url(value)
    if not safe:
        return ""
    parsed = urlsplit(safe)
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.hostname or ''}{parsed.path.rstrip('/')}{query}".lower()


def _description_similarity(left: str, right: str) -> float:
    def tokens(value: str) -> set[str]:
        return {
            token for token in re.findall(r"[a-z0-9]{3,}", clean_text(value).lower())
            if token not in {"the", "and", "for", "with", "this", "that", "from", "you", "your", "our"}
        }
    a, b = tokens(left), tokens(right)
    if not a or not b or min(len(a), len(b)) < 8:
        return 0.0
    intersection = len(a & b)
    return max(intersection / len(a | b), intersection / min(len(a), len(b)))


def _description_token_count(value: str) -> int:
    return len(re.findall(r"[a-z0-9]{3,}", clean_text(value).lower()))


def _shared_description_passage_count(left: str, right: str, width: int = 8) -> int:
    """Count distinct shared passages while ignoring isolated boilerplate."""
    def shingles(value: str) -> set[tuple[str, ...]]:
        words = re.findall(r"[a-z0-9]{3,}", clean_text(value).lower())
        return {tuple(words[index:index + width]) for index in range(len(words) - width + 1)}
    a, b = shingles(left), shingles(right)
    return len(a.intersection(b)) if a and b else 0


def _has_shared_description_passage(left: str, right: str, width: int = 8) -> bool:
    """Require multiple passages plus broader content agreement."""
    return _shared_description_passage_count(left, right, width) >= 3 and _description_similarity(left, right) >= 0.35


def same_vacancy(left: Job, right: Job) -> bool:
    """Conservatively cluster cross-source/location copies of one vacancy."""
    left_url = _url_identity(left.canonical_employer_url)
    right_url = _url_identity(right.canonical_employer_url)
    if left_url and right_url:
        # Two official vacancy identities are authoritative: similarity,
        # boilerplate, and source priority cannot override a conflict.
        return left_url == right_url
    if left.id and left.id == right.id:
        return True

    company_matches = normalize_company_name(left.company) == normalize_company_name(right.company)
    title_matches = normalize_job_title(left.title) == normalize_job_title(right.title)
    if not company_matches or not title_matches:
        return False

    # Distinct direct-employer requisitions remain distinct unless their
    # canonical application URL proves they are the same opening.
    if left.source_type == right.source_type == "direct_employer" and left.id != right.id:
        return False
    substantial_content = min(
        _description_token_count(left.description),
        _description_token_count(right.description),
    ) >= 40
    if not substantial_content:
        return False
    similarity = _description_similarity(left.description, right.description)
    if "direct_employer" in (left.source_type, right.source_type):
        # Employer/title equality alone is not enough: companies can publish
        # multiple live requisitions under the same title. Require matching
        # content unless the canonical URL already proved identity above.
        return similarity >= 0.72 or _has_shared_description_passage(left.description, right.description)
    nationwide = {"remote_india", "global_work_from_anywhere"}
    broad_location = (
        left.location_tier in nationwide or right.location_tier in nationwide
        or clean_text(left.location).lower() in ("india", "remote - india", "remote india")
        or clean_text(right.location).lower() in ("india", "remote - india", "remote india")
    )
    return similarity >= (0.72 if broad_location else 0.86) or _has_shared_description_passage(left.description, right.description)


def prefer_canonical_job(left: Job, right: Job) -> Job:
    """Prefer an authoritative representative while preserving an employer JD."""
    left_key = (left.source_priority, left.source_type == "direct_employer", len(left.description))
    right_key = (right.source_priority, right.source_type == "direct_employer", len(right.description))
    winner, other = (right, left) if right_key > left_key else (left, right)
    # A representative is NEW only when every record in its duplicate group is
    # new. This preserves seen state when the preferred source changes.
    winner.is_new = winner.is_new and other.is_new
    if len(other.description) > len(winner.description) and other.description_provenance in ("employer_payload", "employer_job_page"):
        winner.description = other.description
        winner.description_provenance = other.description_provenance
    return winner


def canonicalize_jobs(jobs: list[Job]) -> tuple[list[Job], list[tuple[Job, Job]]]:
    """Select one human-facing representative and retain loser/winner pairs."""
    representatives: list[Job] = []
    duplicates: list[tuple[Job, Job]] = []
    for candidate in jobs:
        match_index = next((index for index, existing in enumerate(representatives) if same_vacancy(existing, candidate)), None)
        if match_index is None:
            representatives.append(candidate)
            continue
        existing = representatives[match_index]
        winner = prefer_canonical_job(existing, candidate)
        loser = candidate if winner is existing else existing
        representatives[match_index] = winner
        duplicates.append((loser, winner))
    return representatives, duplicates


def geographic_eligibility(job: Job) -> tuple[str, str, list[str]]:
    """Return the approved A-H category using vacancy-level evidence only."""
    structured = clean_text(f"{job.location} {job.workplace}").lower()
    text = clean_text(f"{structured} {job.description}").lower()
    remote = bool(re.search(r"\b(?:remote|work from anywhere|work from home|distributed)\b", text))
    india_tier = job.location_tier in {"remote_india", "hyderabad", "bengaluru", "other_india"}
    structured_india = bool(re.search(r"\b(?:india|india-based)\b", structured))
    india_remote_explicit = bool(re.search(
        r"\b(?:india-based candidates|candidates based in india|remote (?:from|within) india|work from india|"
        r"open to candidates in india|hiring in india|india[- ]remote)\b",
        text,
    ))
    worldwide = bool(re.search(r"\b(?:worldwide|anywhere in the world|work from anywhere|globally remote|all countries)\b", text))
    eor = bool(re.search(r"\b(?:employer of record|eor|deel|remote\.com|india-compatible contractor|contractor (?:arrangement|engagement))\b", text))
    india_compatible_arrangement = bool(re.search(r"\bindia-compatible\b|\b(?:contractor|employer of record|eor)\b.{0,50}\bindia\b|\bindia\b.{0,50}\b(?:contractor|employer of record|eor)\b", text))
    sponsorship = bool(re.search(r"\b(?:visa sponsorship (?:is )?(?:available|provided|offered)|we (?:will|can) sponsor|sponsorship provided|work visa (?:is )?(?:provided|supported)|immigration support)\b", text))
    no_sponsorship = bool(re.search(r"\b(?:no visa sponsorship|visa sponsorship (?:is )?not (?:available|provided|offered)|unable to sponsor|cannot sponsor|without sponsorship|existing work authori[sz]ation required|must (?:already )?be authori[sz]ed to work)\b", text))
    restricted_phrase = bool(re.search(
        r"\b(?:us|usa|uk|united states|united kingdom|europe|canada|emea|latam)[ -]+(?:remote[ -]+)?only\b|"
        r"\b(?:only|must reside|must be based|restricted to|candidates in)\b.{0,80}\b(?:usa|united states|uk|united kingdom|europe|canada|emea|latam|pakistan|brazil|spain)\b",
        text,
    ))
    foreign_structured = bool(structured and not structured_india and re.search(
        r"\b(?:united states|usa|canada|united kingdom|uk|europe|emea|latam|pakistan|brazil|spain|romania|poland|australia|new zealand|philippines)\b",
        structured,
    ))
    evidence: list[str] = []
    if india_tier:
        return "india_location", "A", ["vacancy location is in India"]
    if remote:
        # A structured source restriction is stronger than generic worldwide
        # language copied into the description. Conflicts fail closed.
        if restricted_phrase or foreign_structured:
            return "remote_geographic_restriction", "H", ["remote vacancy is restricted to locations that exclude India"]
        if eor and india_compatible_arrangement:
            return "remote_india_eor", "D", ["vacancy confirms an India-compatible contractor or employer-of-record arrangement"]
        if india_remote_explicit:
            return "remote_india_confirmed", "B", ["vacancy explicitly permits India-based remote work"]
        if worldwide:
            return "remote_worldwide_confirmed", "C", ["vacancy explicitly permits worldwide remote work"]
        return "remote_eligibility_requires_verification", "G", ["remote geography does not confirm India eligibility"]
    if no_sponsorship:
        return "sponsorship_unavailable", "H", ["vacancy requires existing work authorization or declines sponsorship"]
    if sponsorship:
        return "relocation_sponsorship_confirmed", "E", ["vacancy explicitly offers visa or work-authorization support"]
    evidence.append("international relocation requires sponsorship verification")
    return "relocation_sponsorship_requires_verification", "F", evidence


def international_eligibility(job: Job) -> str:
    return geographic_eligibility(job)[0]


def evaluate(job: Job, profile: dict[str, Any]) -> Job | None:
    job.location_tier = location_tier(job) or ""
    broad = profile.get("broad_discovery", False)
    if not job.location_tier:
        if not broad:
            return None
        job.location_tier = "international_or_eligibility_unknown"
    if broad:
        job.international_eligibility, job.eligibility_category, job.eligibility_evidence = geographic_eligibility(job)
    internship = is_internship(job)
    title = job.title.lower()
    full_text = f"{job.title} {job.description}"
    job.evidence_quality = evidence_quality(job)
    job.exclusion_signals = []
    job.domain_conflicts = domain_conflict_signals(job)
    job.domain_compatibility = "conflict" if job.domain_conflicts else "compatible_or_unknown"
    job.seniority_assessment, leadership_exclusions = seniority_signals(job)
    job.exclusion_signals.extend(leadership_exclusions)
    if any(term in title for term in profile.get("excluded_titles", [])):
        job.exclusion_signals.append("excluded_title")
    job.exclusion_signals.extend(outbound_responsibility_signals(job))
    for term in profile.get("screening_exclusion_terms", []):
        if contains_term(title, term) or term_is_mandatory(full_text, term):
            job.exclusion_signals.append("excluded_responsibility")
    for term in profile.get("mandatory_advanced_skill_terms", []):
        if term_is_mandatory(full_text, term):
            job.exclusion_signals.append("mandatory_unsupported_capability")
    hard_domain_conflicts = {"cybersecurity", "crypto_digital_assets", "finance_accounting"}
    if hard_domain_conflicts.intersection(job.domain_conflicts):
        job.exclusion_signals.append("outside_target_domain")
    job.exclusion_signals = sorted(set(job.exclusion_signals))
    job.hard_excluded = bool(job.exclusion_signals)
    employment_type = f"{job.employment_type} {job.title}".lower()
    description_start = job.description[:700].lower()
    excluded_employment = profile.get(
        "excluded_employment_terms",
        ("part-time", "part time", "freelance", "temporary", "fixed-term", "fixed term"),
    )
    job.minimum_experience_years = minimum_required_experience_years(
        f"{job.title} {job.description[:3000]}"
    )
    maximum_years = int(profile.get("maximum_required_experience_years", 5))
    if not broad and job.minimum_experience_years is not None and job.minimum_experience_years > maximum_years:
        return None
    job.annual_inr = annual_compensation_inr(f"{job.compensation} {job.description[:1200]}")
    if internship:
        job.monthly_inr = monthly_compensation_inr(f"{job.compensation} {job.description}")
        legacy_threshold = int(profile.get("internship_min_monthly_inr", 40000))
        remote_threshold = int(profile.get("internship_min_monthly_inr_remote", legacy_threshold))
        onsite_threshold = int(profile.get("internship_min_monthly_inr_onsite", legacy_threshold))
        is_remote = job.location_tier in ("remote_india", "global_work_from_anywhere")
        if not broad and job.monthly_inr is None:
            return None
        if not broad and is_remote and job.monthly_inr < remote_threshold:
            return None
        if not broad and not is_remote and job.monthly_inr <= onsite_threshold:
            return None
    else:
        if not broad and any(term in employment_type for term in excluded_employment):
            return None
        contract_markers = (
            "employment type: contract",
            "job type: contract",
            "contract position",
            "contract role",
            "independent contractor",
        )
        if not broad and ("contract" in employment_type or any(term in description_start for term in contract_markers)):
            return None
    job.screening_score, job.screening_reasons = screening_score(job, profile)
    assign_screening_queue(job, profile)
    return job


def sort_jobs(jobs: list[Job], priority: list[str]) -> list[Job]:
    rank = {tier: index for index, tier in enumerate(priority)}
    freshness_rank = {"fresh": 0, "recent": 1, "older": 2, "unknown": 3}
    return sorted(
        jobs,
        key=lambda j: (
            -j.screening_score,
            freshness_rank.get(j.freshness, 3),
            rank.get(j.location_tier, 99),
            j.company.lower(),
            j.title.lower(),
        ),
    )


def generated_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

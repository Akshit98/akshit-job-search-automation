from __future__ import annotations

import json
import math
import os
from pathlib import Path
from urllib.request import Request, urlopen

from .report import report_section


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "output" / "jobs.json"


def hiring_fit_text(job: dict) -> str:
    value = job.get("actual_hiring_fit")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 100:
        rendered = int(value) if float(value).is_integer() else value
        return f"Hiring fit: {rendered}/100"
    if job.get("actual_hiring_fit_status") == "insufficient_evidence":
        return "Hiring fit: insufficient evidence"
    return "Hiring fit: not assessed"


def build_slack_message(payload: dict, failure_reason: str = "") -> str | None:
    if failure_reason:
        return f":rotating_light: *Job search production failure*: {failure_reason}. The previous published report remains current."
    new_jobs = [
        job for job in report_section(payload, "jobs")
        if job.get("is_new") and job.get("active_status") == "active"
    ]
    new_review = [job for job in report_section(payload, "human_review") if job.get("is_new")]
    source_errors = [
        error for error in payload.get("errors", [])
        if not error.startswith(("Removed ", "Could not independently verify "))
    ]
    if not new_jobs and not new_review and not source_errors:
        return None
    lines = [
        f":briefcase: *Job search update*: {len(new_jobs)} new verified strong match(es), "
        f"{len(new_review)} new human-review role(s)"
    ]
    displayed = new_jobs[:5]
    if not displayed:
        displayed = new_review[:5]
    for job in displayed:
        title = str(job.get("title") or "Untitled role").replace("<", "").replace(">", "")
        company = str(job.get("company") or "Unknown company").replace("<", "").replace(">", "")
        url = str(job.get("url") or "")
        score = job.get("screening_score", "?")
        tier = str(job.get("location_tier") or "location unclassified")
        label = f"<{url}|{title}>" if url.startswith(("https://", "http://")) else title
        lines.append(f"• {label} — {company} ({tier}, screening {score}/100; {hiring_fit_text(job)})")
    remaining = (len(new_jobs) if new_jobs else len(new_review)) - len(displayed)
    if remaining > 0:
        lines.append(f"• Plus {remaining} more in the GitHub report")
    if source_errors:
        lines.append(f":warning: {len(source_errors)} source warning(s); check the Actions summary.")
    return "\n".join(lines)


def main() -> int:
    webhook = os.getenv("SLACK_WEBHOOK_URL", "").strip()
    if not webhook:
        print("SLACK_WEBHOOK_URL is not configured; skipping Slack notification.")
        return 0
    search_outcome = os.getenv("JOB_SEARCH_RUN_OUTCOME", "success").strip().lower()
    publication_outcome = os.getenv("JOB_SEARCH_PUBLICATION_OUTCOME", "success").strip().lower()
    failure_reason = ""
    if search_outcome != "success":
        failure_reason = "search execution failed"
    elif publication_outcome != "success":
        failure_reason = "generated reports exceeded publication safeguards"
    payload = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.is_file() else {}
    message = build_slack_message(payload, failure_reason)
    if not message:
        print("No new jobs or source warnings; skipping Slack notification.")
        return 0
    request = Request(
        webhook,
        data=json.dumps({"text": message}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=15) as response:
        if response.getcode() >= 300:
            raise RuntimeError(f"Slack returned HTTP {response.getcode()}")
    print("Slack notification sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

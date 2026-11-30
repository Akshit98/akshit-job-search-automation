from __future__ import annotations

import json
import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ALLOWED_STATES = {
    "new", "reviewed", "saved", "applied", "interview", "offer",
    "rejected", "closed", "not_pursuing",
}
PRIVATE_STATE_ENV = "JOB_SEARCH_PRIVATE_STATE"
FORBIDDEN_REPOSITORY_DIRS = ("output", "data", "config", ".github")


def resolve_private_state_path(root: Path) -> Path:
    configured = os.getenv(PRIVATE_STATE_ENV, "").strip()
    path = Path(configured).expanduser() if configured else root / "private" / "application_state.json"
    return path.resolve()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_private_state_path(path: Path, root: Path) -> Path:
    resolved = path.expanduser().resolve()
    repository = root.resolve()
    for directory in FORBIDDEN_REPOSITORY_DIRS:
        if _is_within(resolved, repository / directory):
            raise ValueError(f"Private tracking cannot be stored under repository/{directory}")
    if resolved == repository / "application_state.json":
        raise ValueError("Private tracking cannot be stored at the repository root")
    if _is_within(resolved, repository) and not _is_within(resolved, repository / "private"):
        try:
            relative = resolved.relative_to(repository)
            check = subprocess.run(
                ["git", "check-ignore", "--quiet", "--", str(relative)],
                cwd=repository, check=False, capture_output=True,
            )
        except OSError as error:
            raise ValueError("Cannot verify that the in-repository private-state path is Git-ignored") from error
        if check.returncode != 0:
            raise ValueError("An in-repository private-state path must be excluded by Git ignore rules")
    return resolved


class TrackingStore:
    def __init__(self, path: Path, root: Path):
        self.path = validate_private_state_path(path, root)

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "jobs": {}}
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload.get("jobs"), dict):
            raise ValueError("Private tracking file must contain a jobs object")
        return payload

    def set_status(self, job_id: str, state: str, note: str | None = None) -> dict[str, Any]:
        if state not in ALLOWED_STATES:
            raise ValueError(f"Invalid state {state!r}; allowed states: {', '.join(sorted(ALLOWED_STATES))}")
        if not job_id.strip():
            raise ValueError("Job ID cannot be empty")
        payload = self.load()
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        record = payload["jobs"].setdefault(job_id, {"history": []})
        event: dict[str, Any] = {"state": state, "timestamp": timestamp}
        if note:
            event["note"] = note
        record["state"] = state
        record["updated_at"] = timestamp
        record.setdefault("history", []).append(event)
        if note:
            record["note"] = note
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)
        return record


NON_ACTIONABLE_STATES = {"applied", "interview", "offer", "rejected", "closed", "not_pursuing"}


def public_suppression_hashes(job) -> set[str]:
    """Return irreversible hashes for exact requisition identifiers only."""
    from .core import sanitize_public_url
    keys = {f"id:{job.id}"}
    for value in (job.canonical_employer_url, job.url):
        safe = sanitize_public_url(value)
        if safe:
            keys.add(f"url:{safe}")
    return {
        hashlib.sha256(f"application-suppression:v1:{key}".encode("utf-8")).hexdigest()
        for key in keys
    }


def load_public_suppressions(path: Path) -> set[str]:
    """Load public-safe exact-vacancy hashes without application metadata."""
    if not path.exists():
        return set()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1 or not isinstance(payload.get("vacancy_identity_hashes"), list):
        raise ValueError("Application suppression file has an unsupported schema")
    hashes = set(payload["vacancy_identity_hashes"])
    if any(not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value) for value in hashes):
        raise ValueError("Application suppression file contains an invalid vacancy identity hash")
    return hashes


def is_publicly_suppressed(job, hashes: set[str]) -> bool:
    return not public_suppression_hashes(job).isdisjoint(hashes)


def actionable_jobs(jobs, payload):
    """Filter private views using explicit tracker identities, never notes."""
    from .core import seen_identity_keys
    excluded = {key for key, record in payload["jobs"].items()
                if record.get("state") in NON_ACTIONABLE_STATES}
    return [job for job in jobs if seen_identity_keys(job).isdisjoint(excluded)]

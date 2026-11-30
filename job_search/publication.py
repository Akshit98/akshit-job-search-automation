from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


MIB = 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 50 * MIB
DEFAULT_MAX_TOTAL_BYTES = 75 * MIB


class PublicationSizeError(RuntimeError):
    """Raised before public reports or state are replaced by oversized output."""


def _positive_limit(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def publication_limits() -> tuple[int, int]:
    return (
        _positive_limit("JOB_SEARCH_MAX_PUBLIC_FILE_BYTES", DEFAULT_MAX_FILE_BYTES),
        _positive_limit("JOB_SEARCH_MAX_PUBLIC_TOTAL_BYTES", DEFAULT_MAX_TOTAL_BYTES),
    )


def validate_payload_sizes(payloads: dict[str, bytes]) -> dict[str, int]:
    per_file, total_limit = publication_limits()
    sizes = {name: len(content) for name, content in payloads.items()}
    oversized = [(name, size) for name, size in sizes.items() if size > per_file]
    total = sum(sizes.values())
    if oversized:
        name, size = max(oversized, key=lambda item: item[1])
        raise PublicationSizeError(
            f"Public artifact {name} is {size} bytes; configured limit is {per_file} bytes."
        )
    if total > total_limit:
        raise PublicationSizeError(
            f"Public artifacts total {total} bytes; configured limit is {total_limit} bytes."
        )
    return sizes


def validate_paths(paths: list[Path]) -> dict[str, int]:
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise PublicationSizeError("Missing required public artifact(s): " + ", ".join(missing))
    return validate_payload_sizes({str(path): path.read_bytes() for path in paths})


def classify_push_failure(output: str) -> str:
    text = output.lower()
    permanent_markers = (
        "gh001",
        "large files detected",
        "exceeds github's file size limit",
        "file size limit of 100.00 mb",
        "repository rule violations",
        "secret scanning found",
        "permission denied",
        "authentication failed",
    )
    retryable_markers = (
        "non-fast-forward",
        "fetch first",
        "stale info",
        "failed to push some refs",
        "updates were rejected because the remote contains work",
    )
    if any(marker in text for marker in permanent_markers):
        return "permanent"
    if any(marker in text for marker in retryable_markers):
        return "retryable"
    return "permanent"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate safe publication of generated reports")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check")
    check.add_argument("paths", nargs="+", type=Path)
    subparsers.add_parser("classify-push")
    args = parser.parse_args(argv)
    if args.command == "classify-push":
        print(classify_push_failure(sys.stdin.read()))
        return 0
    try:
        sizes = validate_paths(args.paths)
    except (PublicationSizeError, ValueError) as exc:
        print(f"Publication blocked: {exc}", file=sys.stderr)
        return 2
    for name, size in sizes.items():
        print(f"Publication size OK: {name}={size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

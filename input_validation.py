"""Input-file validation for target-list and URL logs.

Validation never edits source files. Malformed values are reported with their
file and row so a reviewer can decide whether a safe normalized interpretation
is appropriate.
"""
from __future__ import annotations

import csv
import os
import re
from typing import Dict, List

REQUIRED_COLUMNS = {
    "target_list.csv": ("target",),
    "match_log.csv": ("url", "sampled_count"),
    "miss_log.csv": ("url", "sampled_count"),
}
HOST_PATTERN = re.compile(r"^[A-Za-z0-9.-]+$")


def _read_csv(path: str) -> tuple[List[str], List[Dict]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    return header, rows


def _check_header(path: str, name: str, header: List[str],
                  errors: List[str], warnings: List[str]) -> bool:
    required = REQUIRED_COLUMNS[name]
    missing = [column for column in required if column not in header]
    for column in missing:
        errors.append(f"{name}: missing required column '{column}'")
    unexpected = [column for column in header if column not in required]
    if unexpected:
        warnings.append(
            f"{name}: unexpected column(s) ignored: {', '.join(unexpected)}")
    return not missing


def _check_url(value: str, location: str, errors: List[str],
               warnings: List[str]) -> None:
    raw = value.strip()
    if not raw:
        errors.append(f"{location}: empty URL")
        return
    if any(character.isspace() for character in raw):
        warnings.append(f"{location}: URL contains whitespace")
    if "://" in raw:
        scheme = raw.split("://", 1)[0].lower()
        if scheme not in ("http", "https"):
            errors.append(f"{location}: malformed or unsupported URL scheme '{scheme}://'")
            return
        authority = raw.split("://", 1)[1].split("/", 1)[0]
    else:
        authority = raw.split("/", 1)[0]
    host = authority.split("@")[-1].split(":", 1)[0].strip()
    if not host:
        errors.append(f"{location}: invalid URL, missing host")
        return
    host_has_space = " " in host or "\t" in host
    if host_has_space:
        warnings.append(f"{location}: domain contains whitespace: {host!r}")
    if not HOST_PATTERN.match(host) and not host_has_space:
        errors.append(f"{location}: invalid domain characters in {host!r}")
    if host.startswith(".") or host.endswith(".") or ".." in host:
        errors.append(f"{location}: invalid domain structure {host!r}")


def _check_target(value: str, row_number: int, seen: Dict[str, int],
                  errors: List[str], warnings: List[str]) -> None:
    target = value.strip()
    location = f"target_list.csv row {row_number}"
    if not target:
        errors.append(f"{location}: empty target")
        return
    if target in seen:
        errors.append(f"{location}: duplicate target '{target}' (first seen row {seen[target]})")
        return
    seen[target] = row_number
    _check_url(target, location, errors, warnings)


def validate_input_files(data_dir: str) -> Dict:
    """Validate the three assignment input files without changing them."""
    errors: List[str] = []
    warnings: List[str] = []
    stats: Dict[str, int] = {}

    for name in REQUIRED_COLUMNS:
        path = os.path.join(data_dir, name)
        if not os.path.exists(path):
            errors.append(f"{name}: file not found at {path}")
            continue
        header, rows = _read_csv(path)
        stats[f"{name}_rows"] = len(rows)
        if not _check_header(path, name, header, errors, warnings):
            continue

        if name == "target_list.csv":
            seen: Dict[str, int] = {}
            for row_number, row in enumerate(rows, start=2):
                _check_target(row.get("target") or "", row_number, seen, errors, warnings)
            continue

        seen_urls: Dict[str, int] = {}
        for row_number, row in enumerate(rows, start=2):
            url = (row.get("url") or "").strip()
            _check_url(url, f"{name} row {row_number}", errors, warnings)
            if url in seen_urls:
                warnings.append(
                    f"{name} row {row_number}: duplicate URL {url!r} "
                    f"(first seen row {seen_urls[url]})")
            else:
                seen_urls[url] = row_number
            raw_count = (row.get("sampled_count") or "").strip()
            try:
                count = int(raw_count)
            except ValueError:
                errors.append(f"{name} row {row_number}: sampled_count is not an integer: {raw_count!r}")
                continue
            if count < 0:
                errors.append(f"{name} row {row_number}: sampled_count is negative: {count}")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
    }


def write_validation_report(result: Dict, output_dir: str) -> str:
    """Write machine-readable validation facts and return the file path."""
    import json

    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "input_validation.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return path

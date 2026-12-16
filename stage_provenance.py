"""Freshness manifests for the complete AtomicAds pipeline.

Each published stage is bound to the exact source data, configuration and
upstream artifacts it consumed. A manifest is written only after its stage
validates, and is removed before a refresh starts. This prevents stale files
from looking current after a failed run, config change or manual edit.

Task 1 -> Task 2 / Task 3 -> final recommendations

The final manifest binds the final CSV and the three upstream manifests. The
independent submission validator checks the whole chain.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, Iterable, List

SCHEMA_VERSION = 2

TASK1_MANIFEST = "task1_manifest.json"
TASK2_MANIFEST = "task2_manifest.json"
TASK3_MANIFEST = "task3_manifest.json"
FINAL_MANIFEST = "final_manifest.json"

SOURCE_FILES = (
    "data/target_list.csv",
    "data/match_log.csv",
    "data/miss_log.csv",
)

# Every Task 1 artifact that can carry decision evidence or diagnostics. The
# pipeline-wide run_report is written after finalization and is not a Task 1
# stage input.
TASK1_CRITICAL_OUTPUTS = (
    "data_profile.md",
    "input_validation.json",
    "scored_matches.csv",
    "scored_misses.csv",
    "audit.jsonl",
    "crawl_report.json",
    "evaluation_report.json",
    "review_sample.csv",
    "task1_recommendations.csv",
    "task1_recommendation_report.md",
)

TASK2_CRITICAL_OUTPUTS = (
    "task2_recommendations.csv",
    "task2_target_audit.csv",
    "task2_review_queue.csv",
    "task2_report.md",
)

TASK3_CRITICAL_OUTPUTS = (
    "task3_recommendations.csv",
    "task3_candidate_audit.csv",
    "task3_review_queue.csv",
    "task3_report.md",
)

FINAL_CRITICAL_OUTPUTS = ("recommendations.csv",)

_TASK1_EVIDENCE = tuple(f"outputs/{name}" for name in TASK1_CRITICAL_OUTPUTS)

STAGE_INPUT_FILES = {
    "task1": SOURCE_FILES,
    "task2": SOURCE_FILES + _TASK1_EVIDENCE + (f"outputs/{TASK1_MANIFEST}",),
    "task3": SOURCE_FILES + _TASK1_EVIDENCE + (f"outputs/{TASK1_MANIFEST}",),
    "final": (
        f"outputs/{TASK1_MANIFEST}",
        f"outputs/{TASK2_MANIFEST}",
        f"outputs/{TASK3_MANIFEST}",
    ),
}


def manifest_name(stage: str) -> str:
    """Return the sidecar filename for a stage."""
    names = {
        "task1": TASK1_MANIFEST,
        "task2": TASK2_MANIFEST,
        "task3": TASK3_MANIFEST,
        "final": FINAL_MANIFEST,
    }
    if stage not in names:
        raise ValueError(f"unknown stage: {stage!r}")
    return names[stage]


def _canonical_text(data: bytes) -> bytes:
    """Normalize text line endings so checkout conversion cannot stale a manifest."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def sha256_file(path: str) -> str:
    """SHA-256 of one text artifact, or an empty string when it does not exist."""
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    digest = hashlib.sha256()
    carry = b""
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            data = carry + chunk
            # Hold a trailing CR until the next chunk so a split CRLF pair is
            # normalized exactly once.
            carry = b"\r" if data.endswith(b"\r") else b""
            if carry:
                data = data[:-1]
            digest.update(_canonical_text(data))
    digest.update(_canonical_text(carry))
    return digest.hexdigest()


def sha256_audit_records(path: str) -> str:
    """Hash audit evidence while excluding volatile run metadata.

    The first JSONL line records run metadata such as wall-clock timestamp.
    Decision evidence starts on the second line.
    """
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    lines = file_path.read_bytes().splitlines(keepends=True)
    payload = _canonical_text(b"".join(lines[1:] if lines else lines))
    return hashlib.sha256(payload).hexdigest()


def sha256_evaluation_report(path: str) -> str:
    """Hash evaluation evidence while excluding measured runtime fields."""
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    try:
        with file_path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return sha256_file(path)
    if not isinstance(payload, dict):
        return sha256_file(path)
    payload.pop("runtimes_seconds", None)
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def artifact_hash(path: str, name: str = "") -> str:
    """Hash one pipeline artifact with stable handling for volatile fields."""
    basename = name.replace("\\", "/").rsplit("/", 1)[-1]
    if basename == "audit.jsonl":
        return sha256_audit_records(path)
    if basename == "evaluation_report.json":
        return sha256_evaluation_report(path)
    return sha256_file(path)


def config_sha256(config: Dict) -> str:
    """Stable hash of the loaded configuration."""
    payload = json.dumps(
        config or {},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _input_path(data_dir: str, output_dir: str, name: str) -> str:
    if name.startswith("data/"):
        return os.path.join(data_dir, name.removeprefix("data/"))
    return os.path.join(output_dir, name.removeprefix("outputs/"))


def input_hashes(data_dir: str, output_dir: str, stage: str) -> Dict[str, str]:
    """Current hashes of all inputs bound to one stage."""
    if stage not in STAGE_INPUT_FILES:
        raise ValueError(f"unknown stage: {stage!r}")
    hashes = {}
    for name in STAGE_INPUT_FILES[stage]:
        path = _input_path(data_dir, output_dir, name)
        hashes[name] = artifact_hash(path, name)
    return hashes


def output_hashes(output_dir: str, names: Iterable[str]) -> Dict[str, str]:
    """Current hashes of the critical outputs produced by a stage."""
    return {
        name: artifact_hash(os.path.join(output_dir, name), name)
        for name in names
    }


def clear_stage_manifest(output_dir: str, stage: str) -> None:
    """Remove one stage manifest and any interrupted temporary write."""
    path = os.path.join(output_dir, manifest_name(stage))
    for candidate in (path + ".tmp", path):
        if os.path.exists(candidate):
            os.remove(candidate)


def write_stage_manifest(output_dir: str, stage: str, config: Dict,
                         data_dir: str, critical_outputs: Iterable[str]) -> str:
    """Write one stage manifest atomically and return its path."""
    if stage not in STAGE_INPUT_FILES:
        raise ValueError(f"unknown stage: {stage!r}")
    os.makedirs(output_dir, exist_ok=True)

    missing = [
        name for name, digest in input_hashes(data_dir, output_dir, stage).items()
        if not digest
    ]
    if missing:
        raise FileNotFoundError(
            f"cannot write {manifest_name(stage)}; missing inputs: "
            + ", ".join(missing))

    payload = {
        "schema_version": SCHEMA_VERSION,
        "stage": stage,
        "config_sha256": config_sha256(config),
        "inputs": input_hashes(data_dir, output_dir, stage),
        "outputs": output_hashes(output_dir, critical_outputs),
    }
    path = os.path.join(output_dir, manifest_name(stage))
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return path


def validate_stage_manifest(output_dir: str, stage: str, config: Dict,
                            data_dir: str,
                            critical_outputs: Iterable[str]) -> List[str]:
    """Return errors proving that a stage artifact is current and unmodified."""
    errors: List[str] = []
    path = os.path.join(output_dir, manifest_name(stage))
    if not os.path.isfile(path):
        return [f"{manifest_name(stage)}: file not found at {path}"]

    try:
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return [f"{manifest_name(stage)}: cannot be read: {exc}"]

    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(
            f"{manifest_name(stage)}: unsupported schema version "
            f"{manifest.get('schema_version')!r}")
    if manifest.get("stage") != stage:
        errors.append(
            f"{manifest_name(stage)}: stage is {manifest.get('stage')!r}, expected {stage!r}")

    expected_config = config_sha256(config)
    if manifest.get("config_sha256") != expected_config:
        errors.append(f"{manifest_name(stage)}: configuration hash does not match")

    expected_inputs = input_hashes(data_dir, output_dir, stage)
    recorded_inputs = manifest.get("inputs")
    if not isinstance(recorded_inputs, dict):
        errors.append(f"{manifest_name(stage)}: input hashes are missing")
    else:
        for name, expected_hash in expected_inputs.items():
            if not expected_hash:
                errors.append(f"{manifest_name(stage)}: input {name} is missing")
            elif recorded_inputs.get(name) != expected_hash:
                errors.append(
                    f"{manifest_name(stage)}: input {name} changed after this stage ran")

    expected_outputs = output_hashes(output_dir, critical_outputs)
    recorded_outputs = manifest.get("outputs")
    if not isinstance(recorded_outputs, dict):
        errors.append(f"{manifest_name(stage)}: output hashes are missing")
    else:
        for name, expected_hash in expected_outputs.items():
            if not expected_hash:
                errors.append(f"{manifest_name(stage)}: output {name} is missing")
            elif recorded_outputs.get(name) != expected_hash:
                errors.append(
                    f"{manifest_name(stage)}: output {name} changed after this stage ran")

    return errors

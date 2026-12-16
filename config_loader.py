"""YAML config loading with one-level-or-deeper ``extends`` support."""
from __future__ import annotations

import copy
import os
from typing import Dict

import yaml


def _deep_merge(base: Dict, override: Dict) -> Dict:
    """Merge nested mappings without dropping unrelated production settings."""
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if (isinstance(merged.get(key), dict) and isinstance(value, dict)):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_config(config_path: str) -> Dict:
    """Load YAML and merge an optional relative ``extends`` parent config."""
    with open(config_path, "r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    parent = raw.pop("extends", None)
    if not parent:
        return raw
    parent_path = parent if os.path.isabs(parent) else os.path.join(
        os.path.dirname(os.path.abspath(config_path)), parent)
    return _deep_merge(load_config(parent_path), raw)

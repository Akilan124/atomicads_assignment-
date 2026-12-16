"""Config inheritance and production/sample threshold tests."""
from pathlib import Path

from config_loader import load_config
from url_features import DEFAULT_CONFIG_PATH


REPO = Path(__file__).resolve().parents[1]
PRODUCTION = str(Path(DEFAULT_CONFIG_PATH))
SAMPLE = str(REPO / "config" / "campaign.sample.yaml")


def test_production_task2_thresholds_require_repeated_evidence():
    config = load_config(PRODUCTION)
    assert config["task2"]["min_urls"] == 5
    assert config["task2"]["min_distinct_urls"] == 5
    assert config["task2"]["min_sampled_count"] == 100
    assert config["task2"]["remove_requires_human_approval"] is True


def test_sample_overlay_keeps_other_production_settings():
    production = load_config(PRODUCTION)
    sample = load_config(SAMPLE)
    assert sample["task2"]["min_urls"] == 1
    assert sample["task2"]["min_distinct_urls"] == 1
    assert sample["task2"]["min_sampled_count"] == 50
    assert sample["task2"]["remove"] == production["task2"]["remove"]
    assert sample["scoring"] == production["scoring"]


def test_sample_overlay_still_has_the_production_removal_approval_gate():
    sample = load_config(SAMPLE)
    assert sample["task2"]["remove_requires_human_approval"] is True

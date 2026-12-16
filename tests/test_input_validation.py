"""Input validation tests: report problems, never rewrite source files."""
import csv
from pathlib import Path

from input_validation import validate_input_files


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def _project(tmp_path, targets=None, match_rows=None, miss_rows=None,
             target_header=None, match_header=None):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    _write_csv(data / "target_list.csv", target_header or ["target"],
               targets or [["example.com"]])
    _write_csv(data / "match_log.csv", match_header or ["url", "sampled_count"],
               match_rows or [["example.com/buy", 10]])
    _write_csv(data / "miss_log.csv", ["url", "sampled_count"],
               miss_rows or [["other.com/page", 10]])
    return data


def test_valid_inputs_pass(tmp_path):
    data = _project(tmp_path)
    result = validate_input_files(str(data))
    assert result["valid"] is True
    assert result["errors"] == []


def test_space_inside_domain_warns_without_rewriting(tmp_path):
    data = _project(tmp_path, targets=[["my movingreviews.com"]])
    path = data / "target_list.csv"
    before = path.read_bytes()

    result = validate_input_files(str(data))

    assert result["valid"] is True
    assert any("domain contains whitespace" in warning
               for warning in result["warnings"])
    assert path.read_bytes() == before
    assert b"my movingreviews.com" in path.read_bytes()


def test_empty_and_duplicate_targets_are_errors(tmp_path):
    data = _project(tmp_path, targets=[["example.com"], [""], ["example.com"]])
    result = validate_input_files(str(data))
    assert result["valid"] is False
    assert any("empty target" in error for error in result["errors"])
    assert any("duplicate target" in error for error in result["errors"])


def test_uppercase_http_scheme_is_valid(tmp_path):
    data = _project(tmp_path, match_rows=[["HTTPS://Example.com/buy", 10]])
    result = validate_input_files(str(data))
    assert result["valid"] is True
    assert result["errors"] == []


def test_malformed_scheme_is_an_error(tmp_path):
    data = _project(tmp_path, match_rows=[["ftp://example.com/file", 10]])
    result = validate_input_files(str(data))
    assert result["valid"] is False
    assert any("unsupported URL scheme" in error for error in result["errors"])


def test_missing_required_column_is_an_error(tmp_path):
    data = _project(tmp_path, match_header=["url"])
    result = validate_input_files(str(data))
    assert result["valid"] is False
    assert any("missing required column 'sampled_count'" in error
               for error in result["errors"])


def test_unexpected_column_is_reported_as_warning(tmp_path):
    data = _project(tmp_path, target_header=["target", "note"])
    result = validate_input_files(str(data))
    assert result["valid"] is True
    assert any("unexpected column(s) ignored: note" in warning
               for warning in result["warnings"])


def test_invalid_sampled_count_is_an_error(tmp_path):
    data = _project(tmp_path, match_rows=[["example.com/buy", "many"]])
    result = validate_input_files(str(data))
    assert result["valid"] is False
    assert any("sampled_count is not an integer" in error
               for error in result["errors"])


def test_missing_file_is_an_error(tmp_path):
    result = validate_input_files(str(tmp_path / "missing"))
    assert result["valid"] is False
    assert any("file not found" in error for error in result["errors"])

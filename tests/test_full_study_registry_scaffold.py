"""Tests for scripts/validate_full_study_registry.py.

These exercise the standalone Phase 2 registry validator against small,
in-memory-style fixture CSVs written to a temp directory -- they never
touch config/institutions_full.csv, config/sources_full.csv, or the pilot
config/universities.csv directly, except for one read-only check that the
real registry files currently pass validation. As of the institution-registry
population step, config/institutions_full.csv holds the 35 populated
full-study institution rows (see tests/test_full_study_institutions_registry.py
for content-level checks on those rows). As of the Iceland source-registry
approval step, config/sources_full.csv holds the researcher-approved Iceland
sources only (see tests/test_full_study_sources_registry.py for content-level
checks on those rows); the other four countries' sources remain unpopulated.
"""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = REPO_ROOT / "scripts" / "validate_full_study_registry.py"

spec = importlib.util.spec_from_file_location("validate_full_study_registry", VALIDATOR_PATH)
validator = importlib.util.module_from_spec(spec)
sys.modules["validate_full_study_registry"] = validator
spec.loader.exec_module(validator)  # type: ignore[union-attr]


def _write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def test_header_only_registries_are_valid(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    (tmp_path / "config").mkdir()
    pilot = tmp_path / "config" / "universities.csv"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [])
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert errors == []


def test_wrong_headers_are_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    _write_csv(inst, ["institution_id", "institution_name"], [])
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("institutions_full.csv headers" in e for e in errors)


def test_duplicate_institution_id_is_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    row = {h: "" for h in validator.REQUIRED_INSTITUTION_HEADERS}
    row["institution_id"] = "se_lu"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [row, dict(row)])
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("duplicate institution_id" in e for e in errors)


def test_orphaned_source_is_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [])
    src_row = {h: "" for h in validator.REQUIRED_SOURCE_HEADERS}
    src_row["source_id"] = "src_1"
    src_row["institution_id"] = "does_not_exist"
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [src_row])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("references unknown institution_id" in e for e in errors)


def test_disallowed_source_role_is_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    inst_row = {h: "" for h in validator.REQUIRED_INSTITUTION_HEADERS}
    inst_row["institution_id"] = "se_lu"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [inst_row])
    src_row = {h: "" for h in validator.REQUIRED_SOURCE_HEADERS}
    src_row["source_id"] = "src_1"
    src_row["institution_id"] = "se_lu"
    src_row["source_role"] = "not_a_real_role"
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [src_row])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("disallowed source_role" in e for e in errors)


def test_two_primary_sources_for_same_institution_is_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    inst_row = {h: "" for h in validator.REQUIRED_INSTITUTION_HEADERS}
    inst_row["institution_id"] = "se_lu"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [inst_row])

    base_src_row = {h: "" for h in validator.REQUIRED_SOURCE_HEADERS}
    base_src_row["institution_id"] = "se_lu"
    base_src_row["source_role"] = "primary_candidate"
    base_src_row["policy_url"] = "https://example.se/policy"
    row_1 = dict(base_src_row, source_id="src_1")
    row_2 = dict(base_src_row, source_id="src_2")
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [row_1, row_2])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("more than one primary source" in e for e in errors)


def test_one_primary_and_any_number_of_supplementary_is_allowed(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    (tmp_path / "config").mkdir()
    pilot = tmp_path / "config" / "universities.csv"
    inst_row = {h: "" for h in validator.REQUIRED_INSTITUTION_HEADERS}
    inst_row["institution_id"] = "se_lu"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [inst_row])

    base_src_row = {h: "" for h in validator.REQUIRED_SOURCE_HEADERS}
    base_src_row["institution_id"] = "se_lu"
    base_src_row["policy_url"] = "https://example.se/policy"
    primary_row = dict(base_src_row, source_id="src_primary", source_role="primary_candidate")
    supp_row_1 = dict(base_src_row, source_id="src_supp_1", source_role="supplementary")
    supp_row_2 = dict(base_src_row, source_id="src_supp_2", source_role="supplementary")
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [primary_row, supp_row_1, supp_row_2])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert errors == []


def test_non_http_policy_url_is_rejected(tmp_path, monkeypatch):
    inst = tmp_path / "institutions_full.csv"
    src = tmp_path / "sources_full.csv"
    pilot = tmp_path / "universities.csv"
    inst_row = {h: "" for h in validator.REQUIRED_INSTITUTION_HEADERS}
    inst_row["institution_id"] = "se_lu"
    _write_csv(inst, validator.REQUIRED_INSTITUTION_HEADERS, [inst_row])

    src_row = {h: "" for h in validator.REQUIRED_SOURCE_HEADERS}
    src_row["source_id"] = "src_1"
    src_row["institution_id"] = "se_lu"
    src_row["source_role"] = "supplementary"
    src_row["policy_url"] = "ftp://example.se/policy.pdf"
    _write_csv(src, validator.REQUIRED_SOURCE_HEADERS, [src_row])
    pilot.write_text("university_id\n")

    monkeypatch.setattr(validator, "INSTITUTIONS_CSV", inst)
    monkeypatch.setattr(validator, "SOURCES_CSV", src)
    monkeypatch.setattr(validator, "REPO_ROOT", tmp_path)

    errors = validator.validate()
    assert any("not a valid http(s) URL" in e for e in errors)


def test_real_scaffolding_files_currently_pass():
    """The actual repo registry files should validate cleanly: correct
    headers, unique ids, no orphaned sources, no disallowed source_role
    values. This no longer implies institutions_full.csv is header-only --
    it now holds the 35 populated full-study institution rows -- only that
    the two files remain internally consistent per the shared validator."""
    errors = validator.validate()
    assert errors == [], errors

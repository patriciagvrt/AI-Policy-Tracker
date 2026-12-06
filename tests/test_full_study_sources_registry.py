"""Content-level tests for the researcher-approved Iceland sources in
config/sources_full.csv (the Iceland source-registry approval step).

Standalone by design (reads the CSV directly via csv.DictReader, no import
of nordic_ai_policy_tracker or the pilot pipeline) -- matches the pattern
used by tests/test_full_study_institutions_registry.py and
tests/test_full_study_registry_scaffold.py. Read-only: never writes to
config/sources_full.csv or config/institutions_full.csv.
"""

from __future__ import annotations

import csv
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCES_CSV = REPO_ROOT / "config" / "sources_full.csv"
REVIEW_CSV = REPO_ROOT / "data" / "candidates" / "iceland_source_review.csv"

ICELAND_INSTITUTION_IDS = {
    "hi_is",
    "ru_is",
    "unak_is",
    "bifrost_is",
    "lhi_is",
    "lbhi_is",
    "holar_is",
}

# Institutions the researcher explicitly approved without an approved
# primary source this round (an unresolved lead, or no accessible document
# at all) -- see outputs/reports/full_study/iceland_sources_registry_update.md.
ICELAND_INSTITUTIONS_WITHOUT_PRIMARY = {"hi_is", "bifrost_is", "lbhi_is", "holar_is"}


def _read_rows() -> list[dict]:
    with SOURCES_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_only_iceland_institutions_are_populated_so_far():
    """The other four countries' sources have not been approved yet -- every
    row currently in sources_full.csv must belong to one of the seven
    Iceland institutions."""
    rows = _read_rows()
    assert rows, "expected sources_full.csv to hold the approved Iceland rows"
    for row in rows:
        assert row["institution_id"] in ICELAND_INSTITUTION_IDS, row


def test_at_most_one_primary_source_per_iceland_institution():
    rows = _read_rows()
    primary_roles = {"primary_candidate", "primary"}
    by_institution: dict[str, list[str]] = {}
    for row in rows:
        if row["source_role"] in primary_roles:
            by_institution.setdefault(row["institution_id"], []).append(row["source_id"])
    for institution_id, source_ids in by_institution.items():
        assert len(source_ids) <= 1, (institution_id, source_ids)


def test_institutions_without_an_approved_primary_source_have_none():
    """hi_is, bifrost_is, lbhi_is, and holar_is are explicitly allowed to
    remain without an approved primary source this round (unresolved leads
    or no document located) -- confirm none slipped in as primary_candidate
    or primary."""
    rows = _read_rows()
    primary_roles = {"primary_candidate", "primary"}
    for row in rows:
        if row["institution_id"] in ICELAND_INSTITUTIONS_WITHOUT_PRIMARY:
            assert row["source_role"] not in primary_roles, row


def test_institutions_with_an_approved_primary_source_have_exactly_one():
    rows = _read_rows()
    primary_roles = {"primary_candidate", "primary"}
    expected_with_primary = ICELAND_INSTITUTION_IDS - ICELAND_INSTITUTIONS_WITHOUT_PRIMARY
    for institution_id in expected_with_primary:
        primary_rows = [
            row
            for row in rows
            if row["institution_id"] == institution_id and row["source_role"] in primary_roles
        ]
        assert len(primary_rows) == 1, (institution_id, primary_rows)


def test_no_unresolved_or_rejected_review_status_was_carried_into_sources_csv():
    """Every URL approved into sources_full.csv must trace back to a
    recommended_primary or recommended_supplementary row in the human
    review file -- never reject, unresolved, or possible_inherited_policy."""
    with REVIEW_CSV.open(newline="", encoding="utf-8") as f:
        review_rows = list(csv.DictReader(f))
    review_status_by_url = {row["candidate_url"]: row["review_status"] for row in review_rows}

    approved_statuses = {"recommended_primary", "recommended_supplementary"}
    sources_rows = _read_rows()
    for row in sources_rows:
        url = row["policy_url"]
        # Official translations (e.g. the UNAK/LHI English versions) are
        # intentionally not separate review-file rows -- they are referenced
        # only in the primary row's notes field, never as policy_url here,
        # so every policy_url in sources_full.csv must be a URL the review
        # file itself scored.
        assert url in review_status_by_url, f"{url!r} not found in the review file"
        assert review_status_by_url[url] in approved_statuses, (
            url,
            review_status_by_url[url],
        )


def test_translations_are_not_registered_as_independent_sources():
    """The official English translations (UNAK, LHI) must never appear as
    their own policy_url row -- only referenced from the primary document's
    notes field."""
    rows = _read_rows()
    translation_urls = {
        "https://www.unak.is/english/university/governance/strategies-policies/responsible-use-of-ai",
        "https://www.lhi.is/wp-content/uploads/2026/01/AI-Policy-of-the-Iceland-University-of-the-Arts.pdf",
    }
    policy_urls = {row["policy_url"] for row in rows}
    assert not (policy_urls & translation_urls), policy_urls & translation_urls

    # They must each be mentioned somewhere in the registry's notes instead.
    all_notes = " ".join(row["notes"] for row in rows)
    for url in translation_urls:
        assert url in all_notes, f"{url!r} should be referenced as a translation in notes"


def test_no_news_event_course_research_or_job_document_types():
    rows = _read_rows()
    disallowed_document_types = {"news", "event", "course", "research", "job", "job_posting"}
    for row in rows:
        assert row["document_type"] not in disallowed_document_types, row


def test_supplementary_rows_are_clearly_labeled():
    rows = _read_rows()
    for row in rows:
        if row["source_role"] == "supplementary":
            assert row["notes"], f"supplementary source {row['source_id']!r} has no notes"

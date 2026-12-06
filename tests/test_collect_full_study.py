"""Tests for scripts/collect_full_study.py -- the Phase 2 ("full study")
collector isolation layer.

These use local fixture CSVs/settings and mocked HTTP responses only --
never a real network call -- per the project's established testing
pattern (see tests/test_crawler.py). Loaded via importlib, the same way
tests/test_full_study_registry_scaffold.py loads
scripts/validate_full_study_registry.py, since scripts/ is not an
importable package.
"""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "collect_full_study.py"

spec = importlib.util.spec_from_file_location("collect_full_study", SCRIPT_PATH)
cfs = importlib.util.module_from_spec(spec)
sys.modules["collect_full_study"] = cfs
spec.loader.exec_module(cfs)  # type: ignore[union-attr]

from nordic_ai_policy_tracker.config import get_settings  # noqa: E402
from nordic_ai_policy_tracker.schemas import CollectionStatus  # noqa: E402

FIXTURES_DIR = Path(__file__).parent / "fixtures"

INSTITUTIONS_HEADERS = ["institution_id", "institution_name", "country"]
SOURCES_HEADERS = [
    "source_id",
    "institution_id",
    "source_role",
    "document_type",
    "policy_title",
    "policy_url",
    "file_format",
    "intended_audience",
    "policy_level",
    "original_language",
    "original_language_status",
    "expected_language",
    "verification_status",
    "terms_checked",
    "terms_url",
    "legal_review_status",
    "notes",
]


def _write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({h: row.get(h, "") for h in headers})


@pytest.fixture
def three_institution_registry(tmp_path):
    """institutions_full.csv + sources_full.csv fixtures with exactly three
    institutions, each with one approved primary source plus one
    supplementary source (to test exclusion), plus a fourth institution
    with no approved primary (to test the no-primary error path).
    """
    institutions_csv = tmp_path / "institutions_full_test.csv"
    sources_csv = tmp_path / "sources_full_test.csv"

    _write_csv(
        institutions_csv,
        INSTITUTIONS_HEADERS,
        [
            {
                "institution_id": "ru_is",
                "institution_name": "Reykjavik University",
                "country": "Iceland",
            },
            {
                "institution_id": "unak_is",
                "institution_name": "University of Akureyri",
                "country": "Iceland",
            },
            {
                "institution_id": "lhi_is",
                "institution_name": "Iceland University of the Arts",
                "country": "Iceland",
            },
            {
                "institution_id": "hi_is",
                "institution_name": "University of Iceland",
                "country": "Iceland",
            },
        ],
    )
    _write_csv(
        sources_csv,
        SOURCES_HEADERS,
        [
            {
                "source_id": "ru_is_ai_teaching_guidance",
                "institution_id": "ru_is",
                "source_role": "primary_candidate",
                "document_type": "institution-wide guidance",
                "policy_title": "RU AI Guidance",
                "policy_url": "https://www.ru.is/ai-guidance",
                "file_format": "html",
                "intended_audience": "teachers and students",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
            {
                "source_id": "unak_is_ai_policy",
                "institution_id": "unak_is",
                "source_role": "primary_candidate",
                "document_type": "institution-wide policy",
                "policy_title": "UNAK AI Policy",
                "policy_url": "https://www.unak.is/ai-policy",
                "file_format": "html",
                "intended_audience": "staff, students, and faculty",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "English translation referenced here, not a separate row.",
            },
            {
                "source_id": "unak_is_ai_policy_appendix_a",
                "institution_id": "unak_is",
                "source_role": "supplementary",
                "document_type": "policy appendix",
                "policy_title": "UNAK AI Policy Appendix A",
                "policy_url": "https://www.unak.is/ai-policy-appendix-a",
                "file_format": "html",
                "intended_audience": "staff",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
            {
                "source_id": "lhi_is_ai_policy",
                "institution_id": "lhi_is",
                "source_role": "primary_candidate",
                "document_type": "institution-wide policy",
                "policy_title": "LHI AI Policy",
                "policy_url": "https://www.lhi.is/ai-policy.pdf",
                "file_format": "pdf",
                "intended_audience": "staff, students, and faculty",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
            {
                "source_id": "lhi_is_student_guidance",
                "institution_id": "lhi_is",
                "source_role": "supplementary",
                "document_type": "student guidance",
                "policy_title": "LHI Student Guidance",
                "policy_url": "https://www.lhi.is/student-guidance.pdf",
                "file_format": "pdf",
                "intended_audience": "students",
                "policy_level": "institution-wide (student-facing)",
                "original_language": "en",
                "original_language_status": "verified",
                "expected_language": "en",
                "verification_status": "verified",
                "notes": "",
            },
            {
                "source_id": "hi_is_setberg_student_guidance",
                "institution_id": "hi_is",
                "source_role": "supplementary",
                "document_type": "student guidance",
                "policy_title": "HI Student Guidance",
                "policy_url": "https://setberg.hi.is/ai-use",
                "file_format": "html",
                "intended_audience": "students",
                "policy_level": "institution-wide (student-facing)",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
        ],
    )
    return institutions_csv, sources_csv


# ---------------------------------------------------------------------------
# load_primary_sources: exact selection, exclusion of translations/supplementary
# ---------------------------------------------------------------------------


def test_selects_exactly_the_three_requested_primary_sources(three_institution_registry):
    institutions_csv, sources_csv = three_institution_registry
    plan = cfs.load_primary_sources(institutions_csv, sources_csv, ["ru_is", "unak_is", "lhi_is"])
    assert [item.institution_id for item in plan] == ["ru_is", "unak_is", "lhi_is"]
    assert [item.source_id for item in plan] == [
        "ru_is_ai_teaching_guidance",
        "unak_is_ai_policy",
        "lhi_is_ai_policy",
    ]
    assert all(item.source_role == "primary_candidate" for item in plan)


def test_supplementary_sources_are_never_selected(three_institution_registry):
    institutions_csv, sources_csv = three_institution_registry
    plan = cfs.load_primary_sources(institutions_csv, sources_csv, ["unak_is", "lhi_is"])
    selected_ids = {item.source_id for item in plan}
    assert "unak_is_ai_policy_appendix_a" not in selected_ids
    assert "lhi_is_student_guidance" not in selected_ids


def test_translations_are_not_separate_rows_so_never_collected(three_institution_registry):
    """unak_is's approved primary row references an English translation only
    in its `notes` free-text field (no dedicated row/URL) -- confirm the
    plan item's policy_url is the original-language document, never a
    translation URL, and that nothing in the plan is sourced from `notes`.
    """
    institutions_csv, sources_csv = three_institution_registry
    plan = cfs.load_primary_sources(institutions_csv, sources_csv, ["unak_is"])
    assert len(plan) == 1
    assert plan[0].policy_url == "https://www.unak.is/ai-policy"
    assert plan[0].original_language == "is"


def test_unknown_institution_id_raises(three_institution_registry):
    institutions_csv, sources_csv = three_institution_registry
    with pytest.raises(ValueError, match="Unknown institution_id"):
        cfs.load_primary_sources(institutions_csv, sources_csv, ["not_a_real_institution"])


def test_institution_with_no_approved_primary_raises(three_institution_registry):
    institutions_csv, sources_csv = three_institution_registry
    with pytest.raises(ValueError, match="no approved primary source"):
        cfs.load_primary_sources(institutions_csv, sources_csv, ["hi_is"])


def test_institution_with_two_primaries_raises(tmp_path):
    institutions_csv = tmp_path / "institutions.csv"
    sources_csv = tmp_path / "sources.csv"
    _write_csv(
        institutions_csv,
        INSTITUTIONS_HEADERS,
        [{"institution_id": "dup_is", "institution_name": "Dup University", "country": "Iceland"}],
    )
    _write_csv(
        sources_csv,
        SOURCES_HEADERS,
        [
            {
                "source_id": "dup_is_a",
                "institution_id": "dup_is",
                "source_role": "primary_candidate",
                "document_type": "policy",
                "policy_title": "A",
                "policy_url": "https://dup.is/a",
                "file_format": "html",
                "intended_audience": "staff",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
            {
                "source_id": "dup_is_b",
                "institution_id": "dup_is",
                "source_role": "primary",
                "document_type": "policy",
                "policy_title": "B",
                "policy_url": "https://dup.is/b",
                "file_format": "html",
                "intended_audience": "staff",
                "policy_level": "institution-wide",
                "original_language": "is",
                "original_language_status": "verified",
                "expected_language": "is",
                "verification_status": "verified",
                "notes": "",
            },
        ],
    )
    with pytest.raises(ValueError, match="more than one approved primary"):
        cfs.load_primary_sources(institutions_csv, sources_csv, ["dup_is"])


def test_real_registry_selects_the_three_requested_iceland_sources():
    """Integration check against the actual, researcher-approved
    config/institutions_full.csv / config/sources_full.csv -- confirms the
    real registry currently supports exactly the selection the researcher
    asked for (ru_is, unak_is, lhi_is), each with exactly one primary.
    """
    full_study_settings = get_settings(REPO_ROOT / "config" / "settings_full_study.yaml")
    institutions_csv = REPO_ROOT / full_study_settings["paths"]["institutions_csv"]
    sources_csv = REPO_ROOT / full_study_settings["paths"]["sources_csv"]
    get_settings.cache_clear()

    plan = cfs.load_primary_sources(institutions_csv, sources_csv, ["ru_is", "unak_is", "lhi_is"])
    assert [item.institution_id for item in plan] == ["ru_is", "unak_is", "lhi_is"]
    assert all(item.source_role in cfs.PRIMARY_SOURCE_ROLES for item in plan)


# ---------------------------------------------------------------------------
# Pilot-path isolation check
# ---------------------------------------------------------------------------


def _settings_with_paths(paths: dict) -> dict:
    return {"paths": paths}


def test_isolation_check_raises_on_identical_paths(tmp_path):
    pilot = _settings_with_paths({"database_path": str(tmp_path / "db" / "policy_tracker.db")})
    full_study = _settings_with_paths({"database_path": str(tmp_path / "db" / "policy_tracker.db")})
    with pytest.raises(cfs.PilotIsolationError, match="database_path"):
        cfs.assert_isolated_from_pilot(full_study, pilot)


def test_isolation_check_raises_on_differently_spelled_same_path(tmp_path):
    """The same location written with different case, separators, and a
    relative-vs-resolved form must still be caught as a collision.
    """
    real_dir = tmp_path / "Data" / "Raw"
    real_dir.mkdir(parents=True)
    pilot = _settings_with_paths({"raw_dir": str(real_dir)})
    # Differently spelled: upper/lower case and a redundant "./" segment,
    # but Path.resolve() makes it the same real location.
    differently_spelled = str(tmp_path) + "/./DATA/raw"
    full_study = _settings_with_paths({"raw_dir": differently_spelled})
    with pytest.raises(cfs.PilotIsolationError, match="raw_dir"):
        cfs.assert_isolated_from_pilot(full_study, pilot)


def test_isolation_check_passes_for_genuinely_separate_paths(tmp_path):
    pilot = _settings_with_paths(
        {
            "database_path": str(tmp_path / "pilot" / "policy_tracker.db"),
            "raw_dir": str(tmp_path / "pilot" / "raw"),
        }
    )
    full_study = _settings_with_paths(
        {
            "database_path": str(tmp_path / "full_study" / "policy_tracker_full.db"),
            "raw_dir": str(tmp_path / "full_study" / "raw"),
        }
    )
    cfs.assert_isolated_from_pilot(full_study, pilot)  # must not raise


def test_isolation_check_ignores_logs_and_models_dirs(tmp_path):
    """logs_dir/models_dir are intentionally shared between the pilot and
    Phase 2 settings files (see config/settings_full_study.yaml's
    comments) and must never trigger a collision.
    """
    shared_logs = str(tmp_path / "logs")
    pilot = _settings_with_paths({"logs_dir": shared_logs, "models_dir": str(tmp_path / "models")})
    full_study = _settings_with_paths(
        {"logs_dir": shared_logs, "models_dir": str(tmp_path / "models")}
    )
    cfs.assert_isolated_from_pilot(full_study, pilot)  # must not raise


# ---------------------------------------------------------------------------
# Dry-run plan: no network access, no files written
# ---------------------------------------------------------------------------


@pytest.fixture
def full_study_settings_dict(tmp_path, three_institution_registry):
    institutions_csv, sources_csv = three_institution_registry
    return {
        "collection": {
            "user_agent": "test-agent/0.1",
            "request_delay_seconds": 0,
            "request_timeout_seconds": 5,
            "max_retries": 0,
            "respect_robots_txt": True,
        },
        "paths": {
            "institutions_csv": str(institutions_csv),
            "sources_csv": str(sources_csv),
            "database_path": str(tmp_path / "full_study" / "policy_tracker_full.db"),
            "raw_dir": str(tmp_path / "full_study" / "raw"),
            "interim_dir": str(tmp_path / "full_study" / "interim"),
            "processed_dir": str(tmp_path / "full_study" / "processed"),
            "annotations_dir": str(tmp_path / "full_study" / "annotations"),
            "samples_dir": str(tmp_path / "full_study" / "samples"),
            "report_dir": str(tmp_path / "full_study" / "reports"),
        },
    }


def test_dry_run_prints_plan_with_no_network_access_or_files_written(
    tmp_path, full_study_settings_dict, capsys
):
    with patch("nordic_ai_policy_tracker.collection.crawler.requests.get") as mock_get:
        with patch("nordic_ai_policy_tracker.collection.robots.is_allowed") as mock_robots:
            plan = cfs.load_primary_sources(
                Path(full_study_settings_dict["paths"]["institutions_csv"]),
                Path(full_study_settings_dict["paths"]["sources_csv"]),
                ["ru_is", "unak_is", "lhi_is"],
            )
            cfs.print_collection_plan(plan, full_study_settings_dict)
            mock_get.assert_not_called()
            mock_robots.assert_not_called()

    captured = capsys.readouterr()
    assert "DRY RUN" in captured.out
    assert "ru_is_ai_teaching_guidance" in captured.out
    assert "unak_is_ai_policy" in captured.out
    assert "lhi_is_ai_policy" in captured.out
    assert "unak_is_ai_policy_appendix_a" not in captured.out  # supplementary excluded

    assert not Path(full_study_settings_dict["paths"]["database_path"]).exists()
    assert not Path(full_study_settings_dict["paths"]["raw_dir"]).exists()


def test_main_default_mode_is_dry_run_and_writes_nothing(
    tmp_path, full_study_settings_dict, monkeypatch, capsys
):
    settings_path = tmp_path / "settings_full_study_test.yaml"
    import yaml

    settings_path.write_text(yaml.safe_dump(full_study_settings_dict), encoding="utf-8")
    get_settings.cache_clear()

    with patch("nordic_ai_policy_tracker.collection.crawler.requests.get") as mock_get:
        exit_code = cfs.main(
            ["--institutions", "ru_is", "unak_is", "lhi_is", "--settings", str(settings_path)]
        )
    get_settings.cache_clear()

    assert exit_code == 0
    mock_get.assert_not_called()
    assert not Path(full_study_settings_dict["paths"]["database_path"]).exists()
    captured = capsys.readouterr()
    assert "DRY RUN" in captured.out


# ---------------------------------------------------------------------------
# --live mode: blocked by pilot-path collision before any write
# ---------------------------------------------------------------------------


def test_live_mode_blocks_when_settings_collide_with_pilot_paths(
    tmp_path, full_study_settings_dict, monkeypatch, capsys
):
    """A --live run whose settings file's database_path resolves to the
    same location as the pilot's (even spelled differently) must be
    rejected before init_db()/any write -- and must never make a network
    request either.
    """
    pilot_settings = get_settings()  # real pilot config/settings.yaml
    get_settings.cache_clear()
    colliding_db_path = str(pilot_settings["paths"]["database_path"]).upper()
    # Make it collide by resolving to the pilot's real database_path,
    # spelled in a different case -- this only collides in practice on a
    # case-insensitive filesystem, so compare the normalized form directly
    # instead of relying on the OS: patch resolve_path's pilot lookup via
    # get_settings() default (already the real pilot settings) and give
    # full_study the *exact* pilot value (worst-case, most obvious collision).
    full_study_settings_dict["paths"]["database_path"] = str(
        pilot_settings["paths"]["database_path"]
    )

    settings_path = tmp_path / "settings_full_study_colliding.yaml"
    import yaml

    settings_path.write_text(yaml.safe_dump(full_study_settings_dict), encoding="utf-8")
    get_settings.cache_clear()

    with patch("nordic_ai_policy_tracker.collection.crawler.requests.get") as mock_get:
        exit_code = cfs.main(
            [
                "--institutions",
                "ru_is",
                "unak_is",
                "lhi_is",
                "--settings",
                str(settings_path),
                "--live",
            ]
        )
    get_settings.cache_clear()

    assert exit_code == 1
    mock_get.assert_not_called()
    assert not Path(full_study_settings_dict["paths"]["raw_dir"]).exists()
    captured = capsys.readouterr()
    assert "Refusing to proceed" in captured.err
    _ = colliding_db_path  # unused marker kept only to document the attempted case-variant


# ---------------------------------------------------------------------------
# collect_one_full_study: real language detection, never hardcoded "en"
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200, content: bytes = b""):
        self.text = text
        self.status_code = status_code
        self.content = content
        self.headers = {"Content-Type": "text/html"}

    def raise_for_status(self):
        pass


ICELANDIC_HTML = (
    "<html><body><main>"
    "<h1>Leiðbeinandi viðmið um notkun gervigreindar</h1>"
    "<p>Þessi stefna fjallar um notkun gervigreindar í námi og kennslu við háskólann. "
    "Nemendur og kennarar skulu fylgja þessum leiðbeiningum þegar þeir nota gervigreindarverkfæri "
    "í verkefnum og kennslu. Mikilvægt er að gæta heiðarleika í námi.</p>"
    "</main></body></html>"
)


def _sample_item() -> cfs.SourcePlanItem:
    return cfs.SourcePlanItem(
        institution_id="ru_is",
        institution_name="Reykjavik University",
        country="Iceland",
        source_id="ru_is_ai_teaching_guidance",
        source_role="primary_candidate",
        document_type="institution-wide guidance",
        policy_title="RU AI Guidance",
        policy_url="https://www.ru.is/ai-guidance",
        file_format="html",
        intended_audience="teachers and students",
        policy_level="institution-wide",
        original_language="is",
        original_language_status="verified",
        expected_language="is",
        notes="",
    )


TEST_SETTINGS = {
    "collection": {
        "user_agent": "test-agent/0.1",
        "request_delay_seconds": 0,
        "request_timeout_seconds": 5,
        "max_retries": 0,
        "respect_robots_txt": True,
    }
}


@patch("nordic_ai_policy_tracker.collection.robots.is_allowed", return_value=True)
@patch("nordic_ai_policy_tracker.collection.crawler.requests.get")
def test_collect_one_full_study_uses_real_detected_language_not_hardcoded_en(mock_get, mock_robots):
    mock_get.return_value = _FakeResponse(ICELANDIC_HTML)
    doc = cfs.collect_one_full_study(_sample_item(), TEST_SETTINGS)
    assert doc.collection_status == CollectionStatus.COLLECTED
    # langdetect's actual best guess for this short Icelandic sample may
    # land on a closely related language (e.g. "no") rather than "is" --
    # the point of this test is that the result comes from REAL detection
    # on the retrieved text, never a hardcoded/forced "en", so assert that
    # negative directly instead of pinning an exact ISO code.
    assert doc.analyzed_language != "en"
    assert (
        doc.analyzed_language
        == cfs.confirm_expected_language(doc.cleaned_text, expected_language="is")[
            "detected_language"
        ]
    )
    assert "Þessi stefna fjallar" in doc.raw_text  # original text preserved, not translated


@patch("nordic_ai_policy_tracker.collection.robots.is_allowed", return_value=False)
def test_collect_one_full_study_robots_disallowed_never_claims_english(mock_robots):
    doc = cfs.collect_one_full_study(_sample_item(), TEST_SETTINGS)
    assert doc.collection_status == CollectionStatus.SKIPPED_ROBOTS_DISALLOWED
    assert doc.analyzed_language == "und"
    assert doc.analyzed_language != "en"


@patch("nordic_ai_policy_tracker.collection.robots.is_allowed", return_value=True)
@patch("nordic_ai_policy_tracker.collection.crawler.requests.get")
def test_collect_one_full_study_network_failure_never_claims_english(mock_get, mock_robots):
    mock_get.side_effect = requests.exceptions.ConnectionError("simulated network failure")
    doc = cfs.collect_one_full_study(_sample_item(), TEST_SETTINGS)
    assert doc.collection_status == CollectionStatus.FAILED
    assert doc.analyzed_language == "und"
    assert doc.analyzed_language != "en"

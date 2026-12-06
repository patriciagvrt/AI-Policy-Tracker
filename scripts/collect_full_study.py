#!/usr/bin/env python
"""Stage 2 (Phase 2 / full study) script: collect researcher-approved
PRIMARY sources from config/sources_full.csv, joined with
config/institutions_full.csv on institution_id, entirely isolated from the
pilot's scripts/collect_documents.py, config/settings.yaml,
config/universities.csv, and data/processed/policy_tracker.db.

This script is new and standalone -- it does NOT modify
scripts/collect_documents.py or
src/nordic_ai_policy_tracker/collection/crawler.py, both of which keep
collecting the pilot's five universities exactly as before. Shared,
schema-agnostic logic (robots.txt checking, HTML/PDF text extraction,
hashing, language detection, the SQLite layer) is imported and reused, not
copy-pasted or reimplemented.

Usage (plan only -- no network access, no files written; this is the
default, and the only mode that runs without --live):
    python scripts/collect_full_study.py --institutions ru_is unak_is lhi_is

Usage (a real collection run; writes to the Phase 2 database and output
directories named in config/settings_full_study.yaml, never the pilot's):
    python scripts/collect_full_study.py --institutions ru_is unak_is lhi_is --live

Selection is always explicit: there is no "collect everything" default.
Only rows whose source_role is an approved primary role
("primary_candidate" or "primary" -- see PRIMARY_SOURCE_ROLES below) are
ever selected; supplementary rows and translations (which are not given
their own row in sources_full.csv by design -- see
outputs/reports/full_study/iceland_sources_registry_update.md) are never
collected by this script.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

import requests  # noqa: E402

from nordic_ai_policy_tracker.collection import robots  # noqa: E402
from nordic_ai_policy_tracker.collection.crawler import (  # noqa: E402
    AccessDeniedError,
    _polite_get,
)
from nordic_ai_policy_tracker.collection.html_extractor import (  # noqa: E402
    extract_main_text,
    extract_title,
)
from nordic_ai_policy_tracker.collection.pdf_extractor import (  # noqa: E402
    extract_text_from_pdf_bytes,
)
from nordic_ai_policy_tracker.config import get_settings, resolve_path  # noqa: E402
from nordic_ai_policy_tracker.database import (  # noqa: E402
    init_db,
    list_collection_audit,
    log_collection_attempt,
    save_document,
)
from nordic_ai_policy_tracker.processing.language import confirm_expected_language  # noqa: E402
from nordic_ai_policy_tracker.schemas import (  # noqa: E402
    CollectionStatus,
    ExtractionMethod,
    NordicCountry,
    PolicyDocument,
    TranslationStatus,
)
from nordic_ai_policy_tracker.utils.logging import get_logger  # noqa: E402
from nordic_ai_policy_tracker.utils.text_hashing import (  # noqa: E402
    compute_document_id,
    compute_text_hash,
)

logger = get_logger("collect_full_study")

# source_role values that mean "a researcher has approved this row as the
# primary document for its institution" -- see
# scripts/validate_full_study_registry.py's ALLOWED_SOURCE_ROLES.
# "primary_candidate" is the registry-time value used so far (Iceland);
# "primary" is reserved for a later collection-stage confirmation. Neither
# "supplementary" nor any other value is ever selected here, and
# translations are never given their own row in sources_full.csv at all
# (they are referenced only in a primary row's free-text `notes` field),
# so excluding non-primary roles is sufficient to exclude translations too.
PRIMARY_SOURCE_ROLES = {"primary_candidate", "primary"}

DEFAULT_FULL_STUDY_SETTINGS_PATH = REPO_ROOT / "config" / "settings_full_study.yaml"

# The settings.yaml `paths` keys that hold Phase 2 data-output locations
# and must never resolve to the same actual location as the pilot's
# equivalents. Deliberately excludes logs_dir/models_dir, which both
# settings files point at the same shared "logs"/"models" directories by
# design (see config/settings_full_study.yaml's comments) -- those are not
# part of the pilot/Phase-2 data isolation this check enforces.
ISOLATION_PATH_KEYS = [
    "database_path",
    "raw_dir",
    "interim_dir",
    "processed_dir",
    "annotations_dir",
    "samples_dir",
]


class PilotIsolationError(Exception):
    """Raised when a Phase 2 settings file's output paths would collide
    with the pilot's -- however differently the two paths are spelled
    (relative vs. absolute, '/' vs '\\\\', upper/lower case). Raised before
    any directory is created or any file is written.
    """


@dataclass(frozen=True)
class SourcePlanItem:
    """One researcher-approved primary source, joined with its
    institution's metadata. This is the unit this script ever selects or
    collects -- never a bare source_id or institution_id alone.
    """

    institution_id: str
    institution_name: str
    country: str
    source_id: str
    source_role: str
    document_type: str
    policy_title: str
    policy_url: str
    file_format: str
    intended_audience: str
    policy_level: str
    original_language: str
    original_language_status: str
    expected_language: str
    notes: str


def _read_csv_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_primary_sources(
    institutions_csv: Path,
    sources_csv: Path,
    institution_ids: list[str],
) -> list[SourcePlanItem]:
    """Join institutions_full.csv with sources_full.csv on institution_id,
    keeping only the explicitly selected institutions' approved PRIMARY
    sources (source_role in PRIMARY_SOURCE_ROLES) -- never a supplementary
    row, and never a translation (translations are not given their own row
    in sources_full.csv by design).

    Selection is never implicit: `institution_ids` must be given explicitly
    by the caller (see main()'s required --institutions argument) -- there
    is no "select every institution in the registry" fallback.

    Raises ValueError (never silently skips) if a requested institution_id
    doesn't exist in institutions_full.csv, if it has no approved primary
    source, or if it has more than one (the registry's own validator,
    scripts/validate_full_study_registry.py, should already guarantee at
    most one -- this is a defense-in-depth check, not the primary one).
    """
    institutions_by_id = {row["institution_id"]: row for row in _read_csv_rows(institutions_csv)}
    source_rows = _read_csv_rows(sources_csv)

    unknown = [iid for iid in institution_ids if iid not in institutions_by_id]
    if unknown:
        raise ValueError(
            f"Unknown institution_id(s), not found in {institutions_csv.name}: {unknown}"
        )

    plan: list[SourcePlanItem] = []
    for institution_id in institution_ids:
        institution = institutions_by_id[institution_id]
        primary_rows = [
            row
            for row in source_rows
            if row["institution_id"] == institution_id
            and row["source_role"] in PRIMARY_SOURCE_ROLES
        ]
        if not primary_rows:
            raise ValueError(
                f"institution_id={institution_id!r} has no approved primary source "
                f"(source_role in {sorted(PRIMARY_SOURCE_ROLES)}) in {sources_csv.name}. "
                "Refusing to proceed -- this script only ever collects "
                "researcher-approved primary sources, never supplementary rows "
                "or translations."
            )
        if len(primary_rows) > 1:
            raise ValueError(
                f"institution_id={institution_id!r} has more than one approved primary "
                f"source in {sources_csv.name}: {[r['source_id'] for r in primary_rows]!r}. "
                "The registry should guarantee at most one primary per institution -- "
                "run scripts/validate_full_study_registry.py."
            )
        row = primary_rows[0]
        plan.append(
            SourcePlanItem(
                institution_id=institution_id,
                institution_name=institution["institution_name"],
                country=institution["country"],
                source_id=row["source_id"],
                source_role=row["source_role"],
                document_type=row["document_type"],
                policy_title=row["policy_title"],
                policy_url=row["policy_url"],
                file_format=row["file_format"],
                intended_audience=row["intended_audience"],
                policy_level=row["policy_level"],
                original_language=row["original_language"],
                original_language_status=row["original_language_status"],
                expected_language=row["expected_language"],
                notes=row.get("notes", ""),
            )
        )
    return plan


def _normalized_path(path: Path) -> str:
    """A deterministic, cross-platform-comparable string for a resolved
    path: absolute, forward slashes, lower-case. Used only to COMPARE two
    paths for collision -- never shown to the user or stored, since
    lower-casing loses information a real path may need elsewhere.

    This is necessary because the real execution environment is Windows
    (case-insensitive filesystem, backslash separators), so "data/raw" and
    "DATA\\Raw\\" must be recognized as the same location even though a
    naive string comparison would call them different.
    """
    return str(path.resolve()).replace("\\", "/").lower()


def assert_isolated_from_pilot(full_study_settings: dict, pilot_settings: dict) -> None:
    """Refuse to proceed if any Phase 2 output path in full_study_settings
    resolves to the same location as the pilot's -- however differently
    the two paths are spelled (relative vs. absolute, separator style, or
    case). Raises PilotIsolationError, naming every colliding key, if any
    collision is found.

    This MUST be called, and must pass, before init_db(), save_document(),
    log_collection_attempt(), or any other function that creates a
    directory or file is ever invoked -- get_connection() in database.py
    creates its parent directory as a side effect of merely being called,
    so "don't write data" is not enough; this check runs first and raises
    before any such function is reached.
    """
    collisions = []
    for key in ISOLATION_PATH_KEYS:
        full_study_value = full_study_settings["paths"].get(key)
        pilot_value = pilot_settings["paths"].get(key)
        if not full_study_value or not pilot_value:
            continue
        if _normalized_path(resolve_path(full_study_value)) == _normalized_path(
            resolve_path(pilot_value)
        ):
            collisions.append((key, full_study_value, pilot_value))
    if collisions:
        details = "; ".join(
            f"{key}: full_study {fs!r} resolves to the same location as pilot {p!r}"
            for key, fs, p in collisions
        )
        raise PilotIsolationError(
            "Refusing to proceed: config/settings_full_study.yaml's output paths "
            f"collide with the pilot's config/settings.yaml for: {details}. The Phase 2 "
            "collector must never read from or write to the pilot's database or "
            "data directories, even if the colliding path is spelled differently."
        )


def print_collection_plan(plan: list[SourcePlanItem], full_study_settings: dict) -> None:
    """Print the dry-run collection plan. Makes no network request and
    writes no file -- it only reads already-loaded settings/CSV data held
    in memory and prints to stdout.
    """
    paths = full_study_settings["paths"]
    print("Phase 2 full-study collection plan -- DRY RUN (no network access, no files written)")
    print("=" * 88)
    print("Settings file: config/settings_full_study.yaml")
    print(f"Sources selected: {len(plan)}")
    print()
    for item in plan:
        print(f"- {item.institution_name} ({item.institution_id})")
        print(f"    source_id:         {item.source_id}")
        print(f"    source_role:       {item.source_role}  (approved primary)")
        print(f"    document_type:     {item.document_type}")
        print(f"    policy_title:      {item.policy_title}")
        print(f"    policy_url:        {item.policy_url}")
        print(f"    file_format:       {item.file_format}")
        print(
            f"    original_language: {item.original_language} "
            f"(status: {item.original_language_status})"
        )
        print(
            f"    expected_language: {item.expected_language}  "
            "[registry expectation only -- a --live run detects the actual language "
            "of the retrieved text rather than assuming this]"
        )
        print()
    print("Output locations (Phase 2 -- separate from the pilot):")
    print(f"    database_path: {resolve_path(paths['database_path'])}")
    print(f"    raw_dir:       {resolve_path(paths['raw_dir'])}")
    print(f"    interim_dir:   {resolve_path(paths['interim_dir'])}")
    print(f"    processed_dir: {resolve_path(paths['processed_dir'])}")
    print(f"    report_dir:    {resolve_path(paths['report_dir'])}")
    print()
    print(
        "No network request was made and no file was written in this dry run. "
        "Re-run with --live to collect for real."
    )


def _failed_full_study_document(
    item: SourcePlanItem,
    url: str,
    document_id: str,
    retrieval_timestamp: datetime,
    error_message: str,
) -> PolicyDocument:
    return PolicyDocument(
        document_id=document_id,
        university_id=item.institution_id,
        university_name=item.institution_name,
        country=NordicCountry(item.country),
        title=item.policy_title,
        source_url=url,
        retrieval_timestamp=retrieval_timestamp,
        original_language=item.original_language or None,
        analyzed_language="und",  # no text was ever retrieved/analyzed -- never "en"
        translation_status=TranslationStatus.UNKNOWN,
        document_type=item.document_type,
        intended_audience=item.intended_audience,
        policy_level=item.policy_level or None,
        file_format=item.file_format or ("pdf" if url.lower().endswith(".pdf") else "html"),
        extraction_method=(
            ExtractionMethod.PDF_HTTP
            if (item.file_format or "").lower() == "pdf"
            else ExtractionMethod.HTML_HTTP
        ),
        collection_status=CollectionStatus.FAILED,
        error_message=error_message,
    )


def collect_one_full_study(item: SourcePlanItem, settings: dict) -> PolicyDocument:
    """Collect a single approved-primary source for the Phase 2 full study.

    Mirrors crawler.collect_one()'s structure and politeness/compliance
    behavior (robots.txt check, _polite_get's no-retry-on-403/429 rule,
    never raising on a per-source failure) but never hardcodes
    analyzed_language="en": the actually-retrieved text is run through
    processing.language.confirm_expected_language(), and analyzed_language
    is set to what was actually detected (or "und" if undetectable or
    never retrieved), never copied from the registry's expected_language
    as though that had been confirmed.
    """
    collection_cfg = settings["collection"]
    user_agent = collection_cfg["user_agent"]
    url = item.policy_url
    document_id = compute_document_id(item.institution_id, url)
    retrieval_timestamp = datetime.now(UTC)

    robots_allowed = robots.is_allowed(
        url, user_agent, timeout_seconds=collection_cfg["request_timeout_seconds"]
    )
    if robots_allowed is False:
        doc = _failed_full_study_document(
            item,
            url,
            document_id,
            retrieval_timestamp,
            "robots.txt disallows this user agent for this path",
        )
        doc.robots_allowed = False
        doc.collection_status = CollectionStatus.SKIPPED_ROBOTS_DISALLOWED
        doc.error_message = "robots.txt disallows this user agent for this path"
        return doc

    try:
        response = _polite_get(
            url,
            user_agent,
            collection_cfg["request_timeout_seconds"],
            collection_cfg["max_retries"],
            collection_cfg["request_delay_seconds"],
        )
    except AccessDeniedError as exc:
        return _failed_full_study_document(item, url, document_id, retrieval_timestamp, str(exc))
    except requests.RequestException as exc:
        return _failed_full_study_document(item, url, document_id, retrieval_timestamp, str(exc))

    is_pdf = "application/pdf" in response.headers.get("Content-Type", "") or url.lower().endswith(
        ".pdf"
    )

    if is_pdf:
        raw_text = extract_text_from_pdf_bytes(response.content)
        title = item.policy_title
        extraction_method = ExtractionMethod.PDF_HTTP
        file_format = "pdf"
        cleaned_text = raw_text
    else:
        raw_text = response.text
        title = extract_title(response.text) or item.policy_title
        extraction_method = ExtractionMethod.HTML_HTTP
        file_format = "html"
        cleaned_text = extract_main_text(raw_text)

    text_hash = compute_text_hash(cleaned_text)
    word_count = len(cleaned_text.split())

    # Real language detection on the retrieved text -- never treat the
    # registry's expected_language as though it had been confirmed.
    lang_report = confirm_expected_language(cleaned_text, expected_language=item.expected_language)
    detected_language = lang_report["detected_language"] or "und"
    language_scope_note = (
        f"Registry expected_language={item.expected_language!r} "
        f"(original_language={item.original_language!r}, "
        f"original_language_status={item.original_language_status!r}). Actual language "
        f"detected from the retrieved text at collection time: "
        f"{lang_report['detected_language']!r} (confidence={lang_report['confidence']}, "
        f"matches_expected={lang_report['matches_expected']}). Original text preserved "
        "as retrieved -- not translated, and analyzed_language reflects detection, "
        "never a hardcoded or assumed value."
    )

    return PolicyDocument(
        document_id=document_id,
        university_id=item.institution_id,
        university_name=item.institution_name,
        country=NordicCountry(item.country),
        title=title,
        source_url=url,
        retrieval_timestamp=retrieval_timestamp,
        original_language=item.original_language or None,
        analyzed_language=detected_language,
        is_official_translation=False,
        # original_language_status=="verified" here means a researcher
        # already confirmed, at registry-approval time, that this
        # particular document IS the original-language drafting (not a
        # translation) -- see outputs/reports/full_study/
        # iceland_sources_registry_update.md. That is a stronger claim
        # than this function can derive from the text alone, so it is
        # taken from the registry's own verified field, not guessed here.
        translation_status=(
            TranslationStatus.ORIGINAL
            if item.original_language_status == "verified"
            else TranslationStatus.UNKNOWN
        ),
        language_scope_note=language_scope_note,
        document_type=item.document_type,
        intended_audience=item.intended_audience,
        policy_level=item.policy_level or None,
        file_format=file_format,
        http_status=response.status_code,
        robots_allowed=robots_allowed,
        extraction_method=extraction_method,
        raw_text=raw_text if not is_pdf else "",
        cleaned_text=cleaned_text,
        text_hash=text_hash,
        word_count=word_count,
        collection_status=CollectionStatus.COLLECTED,
    )


def write_audit_report(db_path: Path, documents: list[PolicyDocument], report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    audit_rows = list_collection_audit(db_path)

    lines = [
        "# Phase 2 (Full Study) Collection Audit Report",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        "",
        "## Summary",
        "",
        f"- Documents attempted: {len(documents)}",
        f"- Collected: "
        f"{sum(1 for d in documents if d.collection_status == CollectionStatus.COLLECTED)}",
        f"- Failed: {sum(1 for d in documents if d.collection_status == CollectionStatus.FAILED)}",
        f"- Skipped (robots disallowed): "
        f"{sum(1 for d in documents if d.collection_status == CollectionStatus.SKIPPED_ROBOTS_DISALLOWED)}",
        "",
        "## Per-document results",
        "",
        "| Institution | Status | Analyzed language | Word count | Notes |",
        "|---|---|---|---|---|",
    ]
    for doc in documents:
        note = doc.error_message or ""
        note = note.replace("\n", " ")[:160]
        lines.append(
            f"| {doc.university_name} | {doc.collection_status.value} | "
            f"{doc.analyzed_language} | {doc.word_count} | {note} |"
        )

    lines += [
        "",
        "## Raw audit log",
        "",
        "| Institution | Attempted at | Outcome | Method |",
        "|---|---|---|---|",
    ]
    for row in audit_rows:
        lines.append(
            f"| {row['university_id']} | {row['attempted_at']} | {row['outcome']} | "
            f"{row['retrieval_method']} |"
        )

    report_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Wrote Phase 2 collection audit report to %s", report_path)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Collect Phase 2 (full study) policy documents from researcher-approved "
            "primary sources in config/sources_full.csv, joined with "
            "config/institutions_full.csv. Entirely separate from the pilot's "
            "scripts/collect_documents.py -- never touches the pilot's settings, "
            "registry, or database."
        )
    )
    parser.add_argument(
        "--institutions",
        nargs="+",
        required=True,
        metavar="INSTITUTION_ID",
        help=(
            "institution_id values to collect, matching config/institutions_full.csv "
            "(e.g. --institutions ru_is unak_is lhi_is). Required -- there is no "
            "implicit 'collect everything' default."
        ),
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=DEFAULT_FULL_STUDY_SETTINGS_PATH,
        help="Path to the Phase 2 settings YAML (default: config/settings_full_study.yaml).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "Actually collect over the network and write to the Phase 2 database and "
            "output directories. Without this flag (the default), only the collection "
            "plan is printed -- no network access, no files written."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    full_study_settings = get_settings(args.settings)
    institutions_csv = resolve_path(full_study_settings["paths"]["institutions_csv"])
    sources_csv = resolve_path(full_study_settings["paths"]["sources_csv"])

    try:
        plan = load_primary_sources(institutions_csv, sources_csv, args.institutions)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not args.live:
        print_collection_plan(plan, full_study_settings)
        return 0

    # --live mode only below this point. The pilot-isolation check must
    # run, and must pass, before any write -- including before init_db(),
    # which creates its parent directory as a side effect of being called.
    pilot_settings = get_settings()  # no path -> the pilot's config/settings.yaml
    try:
        assert_isolated_from_pilot(full_study_settings, pilot_settings)
    except PilotIsolationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    db_path = resolve_path(full_study_settings["paths"]["database_path"])
    init_db(db_path)

    documents: list[PolicyDocument] = []
    for item in plan:
        logger.info("Collecting %s (%s)...", item.institution_name, item.policy_url)
        doc = collect_one_full_study(item, full_study_settings)
        logger.info("  -> %s", doc.collection_status.value)
        documents.append(doc)
        if doc.collection_status == CollectionStatus.COLLECTED:
            outcome = "collected_via_live_http"
        elif doc.collection_status == CollectionStatus.SKIPPED_ROBOTS_DISALLOWED:
            outcome = "skipped_robots_disallowed"
        else:
            outcome = "failed_live_collection"
        log_collection_attempt(
            db_path,
            university_id=doc.university_id,
            source_url=str(doc.source_url),
            outcome=outcome,
            retrieval_method="live_http",
            http_status=doc.http_status,
            error_message=doc.error_message,
        )
        save_document(db_path, doc)

    report_path = resolve_path(full_study_settings["paths"]["report_dir"]) / (
        "collection_audit_full_study.md"
    )
    write_audit_report(db_path, documents, report_path)

    n_collected = sum(1 for d in documents if d.collection_status == CollectionStatus.COLLECTED)
    logger.info("Done. %d/%d documents collected.", n_collected, len(documents))
    print(f"Collected {n_collected}/{len(documents)} documents. Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

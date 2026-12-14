"""Fast hygiene, secrecy, UI parity, and distribution checker for Union EXP OCR."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_DRIVE_URL_RE = re.compile(
    r"https?://(?:docs|drive)\.google\.com/(?:spreadsheets/d|file/d)/([A-Za-z0-9_-]{15,})"
)
_ALLOWED_DUMMY_DRIVE_IDS = frozenset({"AbCdEfGhIjKlMnOpQrStUvWxYz12345"})
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _configure_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _check_glossary_dat() -> list[str]:
    """Verify bundled .dat integrity and ensure no plaintext glossary artifacts exist."""
    errors: list[str] = []
    glossaries_dir = PROJECT_ROOT / "glossaries"
    dat_path = glossaries_dir / "wuthering_waves.dat"

    if not dat_path.is_file():
        errors.append(f"Missing encrypted glossary: {dat_path}")
    else:
        raw = dat_path.read_bytes()
        if not raw.startswith(b"LTG1"):
            errors.append("glossaries/wuthering_waves.dat does not start with LTG1 header")
        if b"docs.google.com" in raw or b"spreadsheets" in raw:
            errors.append("Raw .dat bytes contain forbidden Drive/Sheets marker")
        try:
            from src.glossary import load_glossary_snapshot_file

            payload = load_glossary_snapshot_file(dat_path)
            if payload.get("schema_version") != 3:
                errors.append(
                    f"Unexpected glossary schema_version={payload.get('schema_version')!r} (expected 3)"
                )
            if payload.get("source_mode") != "bundled":
                errors.append(
                    f"Unexpected glossary source_mode={payload.get('source_mode')!r} (expected 'bundled')"
                )
            if payload.get("source_label", "") != "":
                errors.append("Glossary payload has non-empty source_label")
            if int(payload.get("concept_count", 0)) <= 0:
                errors.append("Glossary concept_count must be > 0")
        except Exception as exc:
            errors.append(f"Failed to decrypt/validate {dat_path}: {exc}")

    forbidden_json = glossaries_dir / "wuthering_waves.json"
    if forbidden_json.exists():
        errors.append(f"Forbidden plaintext glossary found: {forbidden_json}")

    if glossaries_dir.is_dir():
        for ext in ("*.xlsx", "*.xlsm", "*.csv"):
            for leaked in glossaries_dir.rglob(ext):
                errors.append(f"Forbidden plaintext/workbook file inside glossaries/: {leaked}")

    return errors


def _check_no_source_leaks() -> list[str]:
    """Scan tracked source and documentation files for leaked Google Drive/Sheets URLs."""
    errors: list[str] = []
    files_to_scan: list[Path] = []
    files_to_scan.extend(sorted(PROJECT_ROOT.glob("*.py")))
    files_to_scan.extend(sorted((PROJECT_ROOT / "src").glob("*.py")))
    files_to_scan.extend(sorted((PROJECT_ROOT / "scripts").glob("*.py")))
    files_to_scan.extend(sorted((PROJECT_ROOT / "tests").glob("*.py")))
    for doc_name in ("AGENTS.md", "CONTEXT.md", "CHANGELOG.md", "README.md"):
        doc_path = PROJECT_ROOT / doc_name
        if doc_path.is_file():
            files_to_scan.append(doc_path)
    files_to_scan.extend(sorted(PROJECT_ROOT.glob("*.bat")))
    agents_dir = PROJECT_ROOT / ".agents"
    if agents_dir.is_dir():
        files_to_scan.extend(sorted(agents_dir.rglob("*.md")))

    for file_path in files_to_scan:
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            errors.append(f"Could not read {file_path}: {exc}")
            continue
        for match in _DRIVE_URL_RE.finditer(text):
            file_id = match.group(1)
            if file_id not in _ALLOWED_DUMMY_DRIVE_IDS:
                errors.append(f"Possible Google Drive/Sheets URL leak in {file_path.relative_to(PROJECT_ROOT)}")

    return errors


def _check_ui_parity_and_version() -> tuple[list[str], str]:
    """Verify VI/EN UI string key parity, shortcut conventions, and version sync."""
    errors: list[str] = []
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    import main
    from src import overlay_widget

    vi_keys = set(main.UI_STRINGS.get("vi", {}))
    en_keys = set(main.UI_STRINGS.get("en", {}))
    if vi_keys != en_keys:
        missing_en = sorted(vi_keys - en_keys)
        missing_vi = sorted(en_keys - vi_keys)
        errors.append(f"UI_STRINGS key mismatch (missing in en={missing_en}, missing in vi={missing_vi})")

    ov_vi_keys = set(overlay_widget._OVERLAY_UI_TEXT.get("vi", {}))
    ov_en_keys = set(overlay_widget._OVERLAY_UI_TEXT.get("en", {}))
    if ov_vi_keys != ov_en_keys:
        missing_en = sorted(ov_vi_keys - ov_en_keys)
        missing_vi = sorted(ov_en_keys - ov_vi_keys)
        errors.append(
            f"_OVERLAY_UI_TEXT key mismatch (missing in en={missing_en}, missing in vi={missing_vi})"
        )

    if "(F / F11)" in str(main.UI_STRINGS) or "(F / F11)" in str(overlay_widget._OVERLAY_UI_TEXT):
        errors.append("Found spaced shortcut '(F / F11)' instead of '(F/F11)'")

    for lang in ("vi", "en"):
        tip = main.UI_STRINGS.get(lang, {}).get("fullscreen_tooltip", "")
        if "(F/F11)" not in tip:
            errors.append(f"UI_STRINGS[{lang!r}]['fullscreen_tooltip'] is missing '(F/F11)'")

    app_ver = str(getattr(main, "APP_VERSION", ""))
    if not _SEMVER_RE.fullmatch(app_ver):
        errors.append(f"APP_VERSION {app_ver!r} does not match X.Y.Z SemVer format")

    context_doc = PROJECT_ROOT / "CONTEXT.md"
    if context_doc.is_file():
        doc_text = context_doc.read_text(encoding="utf-8", errors="replace")
        if f"v{app_ver}" not in doc_text:
            errors.append(f"CONTEXT.md does not mention current version v{app_ver}")

    build_bat = PROJECT_ROOT / "build_exe.bat"
    if build_bat.is_file():
        bat_text = build_bat.read_text(encoding="utf-8", errors="replace")
        bat_match = re.search(r'^set\s+"APP_VER=([^"]+)"', bat_text, re.MULTILINE)
        if not bat_match:
            errors.append('build_exe.bat is missing set "APP_VER=..." fallback')
        elif bat_match.group(1).strip() != app_ver:
            errors.append(
                f"build_exe.bat APP_VER={bat_match.group(1).strip()!r} != main.py APP_VERSION={app_ver!r}"
            )

    return errors, app_ver


def _check_dist_dir(dist_dir: Path) -> list[str]:
    """Verify frozen distribution directory contains .dat and zero forbidden dev/source files."""
    errors: list[str] = []
    if not dist_dir.is_dir():
        return [f"Distribution directory does not exist: {dist_dir}"]

    expected_dat = dist_dir / "_internal" / "glossaries" / "wuthering_waves.dat"
    if not expected_dat.is_file():
        errors.append(f"Missing bundled .dat in distribution: {expected_dat}")

    forbidden_file_names = {
        "wuthering_waves.json",
        "source_url.txt",
        "update_glossary.bat",
        "config.json",
    }
    forbidden_dir_names = {"cache", "scripts", "tests", ".agents", "versions"}
    forbidden_suffixes = {".xlsx", ".xlsm", ".csv"}

    for item in dist_dir.rglob("*"):
        name_low = item.name.lower()
        if item.is_dir() and name_low in forbidden_dir_names:
            errors.append(f"Forbidden directory in dist: {item.relative_to(dist_dir)}")
        elif item.is_file():
            if name_low in forbidden_file_names or item.suffix.lower() in forbidden_suffixes:
                errors.append(f"Forbidden file in dist: {item.relative_to(dist_dir)}")

    return errors


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Run fast hygiene & secrecy checks for Union EXP OCR.")
    parser.add_argument(
        "--check-dist",
        default=None,
        metavar="DIST_DIR",
        help="Also verify a built PyInstaller distribution folder.",
    )
    args = parser.parse_args(argv)

    all_errors: list[str] = []

    dat_errors = _check_glossary_dat()
    if dat_errors:
        all_errors.extend(dat_errors)
        print(f"[FAIL] Glossary .dat & plaintext check ({len(dat_errors)} issue(s))")
    else:
        print("[OK]   Glossary .dat integrity & zero plaintext exports")

    leak_errors = _check_no_source_leaks()
    if leak_errors:
        all_errors.extend(leak_errors)
        print(f"[FAIL] Source leak scan ({len(leak_errors)} issue(s))")
    else:
        print("[OK]   Source secrecy scan clean")

    ui_errors, app_ver = _check_ui_parity_and_version()
    if ui_errors:
        all_errors.extend(ui_errors)
        print(f"[FAIL] Bilingual UI parity & version sync ({len(ui_errors)} issue(s))")
    else:
        print(f"[OK]   Bilingual UI parity & version sync (v{app_ver})")

    if args.check_dist is not None:
        dist_path = Path(args.check_dist)
        if not dist_path.is_absolute():
            dist_path = PROJECT_ROOT / dist_path
        dist_errors = _check_dist_dir(dist_path)
        if dist_errors:
            all_errors.extend(dist_errors)
            print(f"[FAIL] Distribution hygiene ({len(dist_errors)} issue(s))")
        else:
            print(f"[OK]   Distribution hygiene clean: {dist_path.name}")

    if all_errors:
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

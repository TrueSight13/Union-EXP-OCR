"""EN -> VI game glossary engine (Excel/Drive sync, LTG1 encrypted .dat storage, regex compiler)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import sys
import threading
import zlib
import requests

ZIP_MAGIC: bytes = b"PK\x03\x04"
ENCRYPTED_GLOSSARY_MAGIC: bytes = b"LTG1"
_GLOSSARY_NONCE_LEN: int = 16
_GLOSSARY_MAC_LEN: int = 16
GROUP_KEYS: tuple[str, ...] = ("character", "general")

_EXISTING_TOKEN_RE = re.compile(r"ZXQ(\d+)ZXQ", re.IGNORECASE)
_LOCAL_YYMMDD_XLSX_RE = re.compile(r"^(\d{6})_.*\.xlsx$", re.IGNORECASE)
_DRIVE_ID_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,})"),
)
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def _load_dev_drive_url() -> str:
    """Read dev-only Drive URL from glossaries/source_url.txt when running unbundled."""
    if getattr(sys, "frozen", False):
        return ""
    url_file = Path(__file__).resolve().parent.parent / "glossaries" / "source_url.txt"
    if not url_file.is_file():
        return ""
    try:
        for line in url_file.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if clean:
                return clean
    except OSError:
        pass
    return ""


def _save_dev_drive_url(url: str) -> None:
    """Persist dev-only Drive URL atomically into glossaries/source_url.txt when unbundled."""
    if getattr(sys, "frozen", False):
        return
    clean = (url or "").strip()
    if not clean:
        return
    url_file = Path(__file__).resolve().parent.parent / "glossaries" / "source_url.txt"
    url_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = url_file.with_suffix(".tmp")
    tmp_path.write_text(clean + "\n", encoding="utf-8")
    os.replace(str(tmp_path), str(url_file))


def get_glossary_snapshot_path() -> Path:
    """Resolve persistent encrypted .dat glossary next to .exe (frozen) or glossary.py (dev)."""
    base_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    )
    return base_dir / "glossaries" / "wuthering_waves.dat"


def _get_fallback_glossary_path() -> Path:
    """Fallback user-writable encrypted .dat glossary path under %LOCALAPPDATA%."""
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "UnionEXPOCR" / "glossaries" / "wuthering_waves.dat"


def find_latest_local_xlsx(search_dir: str | Path | None = None) -> Path | None:
    """Locate the newest YYMMDD_*.xlsx workbook in the workspace root (ignoring temp files)."""
    root = Path(search_dir) if search_dir is not None else Path(__file__).resolve().parent.parent
    if not root.is_dir():
        return None
    candidates: list[tuple[str, float, Path]] = []
    for entry in root.iterdir():
        if not entry.is_file() or entry.name.startswith("~$"):
            continue
        match = _LOCAL_YYMMDD_XLSX_RE.match(entry.name)
        if not match:
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            mtime = 0.0
        candidates.append((match.group(1), mtime, entry))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def _derive_glossary_key() -> bytes:
    """Derive a 32-byte key from obfuscated byte fragments for local LTG1 packaging."""
    parts = (
        bytes(b ^ 0x5A for b in (0x16, 0x33, 0x2C, 0x3F, 0x0E, 0x28, 0x3B, 0x34)),
        bytes(b ^ 0xA5 for b in (0xD6, 0x89, 0x94, 0x92, 0xC2, 0xD1, 0xF0, 0xE3)),
        bytes(b ^ 0x3C for b in (0x6B, 0x49, 0x53, 0x6F, 0x7A, 0x4E, 0x55, 0x40)),
        bytes(b ^ 0xC3 for b in (0x91, 0xA8, 0xF4, 0xE2, 0x87, 0xBC, 0x9D, 0xA6)),
    )
    return hashlib.sha256(b"".join(parts)).digest()


def _xor_keystream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """XOR data with deterministic SHA-256 CTR blocks keyed by (key, nonce)."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    total = len(data)
    while offset < total:
        block = hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
        chunk_len = min(len(block), total - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def _compute_groups_hash(groups: dict[str, dict[str, dict[str, str]]]) -> str:
    total = sum(
        len(groups.get(gk, {}).get("map_cs", {}))
        + len(groups.get(gk, {}).get("map_ci", {}))
        for gk in GROUP_KEYS
    )
    if total == 0:
        return "empty"
    canonical = json.dumps(groups, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:12]


def sanitize_glossary_payload(payload: dict) -> dict:
    """Strip external paths/URLs and normalize payload to schema_version=3 EN->VI format."""
    raw_groups = payload.get("groups") if isinstance(payload.get("groups"), dict) else {}
    groups: dict[str, dict[str, dict[str, str]]] = {}
    for gk in GROUP_KEYS:
        src_bucket = raw_groups.get(gk) if isinstance(raw_groups.get(gk), dict) else {}
        groups[gk] = {
            "map_cs": {
                str(k): str(v)
                for k, v in (src_bucket.get("map_cs") or {}).items()
                if str(k).strip() and str(v).strip()
            },
            "map_ci": {
                str(k): str(v)
                for k, v in (src_bucket.get("map_ci") or {}).items()
                if str(k).strip() and str(v).strip()
            },
        }

    char_terms = len(groups["character"]["map_cs"]) + len(groups["character"]["map_ci"])
    gen_terms = len(groups["general"]["map_cs"]) + len(groups["general"]["map_ci"])
    term_count = char_terms + gen_terms
    version_hash = str(payload.get("version_hash") or "").strip() or _compute_groups_hash(groups)

    char_concepts = int(payload.get("character_concept_count") or 0)
    gen_concepts = int(payload.get("general_concept_count") or 0)
    concept_count = int(payload.get("concept_count") or 0) or (char_concepts + gen_concepts)

    return {
        "schema_version": 3,
        "version_hash": version_hash,
        "synced_at": str(payload.get("synced_at") or ""),
        "source_mode": "bundled",
        "source_label": "",
        "global_mode": str(payload.get("global_mode") or "toggle"),
        "concept_count": concept_count,
        "term_count": int(payload.get("term_count") or term_count),
        "character_concept_count": char_concepts,
        "character_term_count": int(payload.get("character_term_count") or char_terms),
        "general_concept_count": gen_concepts,
        "general_term_count": int(payload.get("general_term_count") or gen_terms),
        "groups": groups,
    }


def encrypt_glossary_payload(payload: dict) -> bytes:
    """Compress, encrypt, and authenticate a sanitized EN->VI snapshot into LTG1 format."""
    clean = sanitize_glossary_payload(payload)
    raw = json.dumps(clean, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw, level=9)
    key = _derive_glossary_key()
    nonce = os.urandom(_GLOSSARY_NONCE_LEN)
    ciphertext = _xor_keystream(compressed, key, nonce)
    mac = hmac.new(
        key, ENCRYPTED_GLOSSARY_MAGIC + nonce + ciphertext, hashlib.sha256
    ).digest()[:_GLOSSARY_MAC_LEN]
    return ENCRYPTED_GLOSSARY_MAGIC + nonce + mac + ciphertext


def decrypt_glossary_bytes(blob: bytes) -> dict:
    """Verify HMAC and decrypt LTG1 encrypted glossary bytes into a snapshot dict."""
    header_len = len(ENCRYPTED_GLOSSARY_MAGIC) + _GLOSSARY_NONCE_LEN + _GLOSSARY_MAC_LEN
    if len(blob) < header_len or not blob.startswith(ENCRYPTED_GLOSSARY_MAGIC):
        raise ValueError("Invalid encrypted glossary header")
    nonce_start = len(ENCRYPTED_GLOSSARY_MAGIC)
    mac_start = nonce_start + _GLOSSARY_NONCE_LEN
    data_start = mac_start + _GLOSSARY_MAC_LEN
    nonce = blob[nonce_start:mac_start]
    mac = blob[mac_start:data_start]
    ciphertext = blob[data_start:]
    key = _derive_glossary_key()
    expected = hmac.new(
        key, ENCRYPTED_GLOSSARY_MAGIC + nonce + ciphertext, hashlib.sha256
    ).digest()[:_GLOSSARY_MAC_LEN]
    if not hmac.compare_digest(mac, expected):
        raise ValueError("Glossary MAC verification failed")
    compressed = _xor_keystream(ciphertext, key, nonce)
    decoded = json.loads(zlib.decompress(compressed).decode("utf-8"))
    if not isinstance(decoded, dict):
        raise ValueError("Glossary payload is not a JSON object")
    return decoded


def load_glossary_snapshot_file(path: Path) -> dict:
    """Load an encrypted LTG1 .dat glossary snapshot file."""
    raw_bytes = path.read_bytes()
    return decrypt_glossary_bytes(raw_bytes)


def extract_drive_file_id(url: str) -> str | None:
    """Extract Google Drive / Sheets document ID from common URL formats."""
    clean = (url or "").strip()
    if not clean:
        return None
    low = clean.lower()
    if "docs.google.com" not in low and "drive.google.com" not in low:
        return None
    for pattern in _DRIVE_ID_PATTERNS:
        match = pattern.search(clean)
        if match:
            return match.group(1)
    return None


@dataclass(frozen=True)
class GlossarySyncResult:
    """Result returned after a Drive or local Excel glossary synchronization."""

    ok: bool
    message_vi: str
    message_en: str
    concept_count: int
    term_count: int
    character_concept_count: int
    character_term_count: int
    general_concept_count: int
    general_term_count: int
    version_hash: str
    synced_at: str
    source_mode: str
    used_fallback: bool = False


@dataclass(frozen=True)
class _CompiledGlossary:
    """Immutable compiled EN -> VI glossary swapped atomically on load/sync."""

    cs_pattern: re.Pattern[str] | None
    ci_pattern: re.Pattern[str] | None
    map_cs: dict[str, tuple[str, str]]
    map_ci_lower: dict[str, tuple[str, str]]
    all_terms_lower: frozenset[str]
    version_hash: str
    synced_at: str
    source_mode: str
    source_label: str
    global_mode: str
    concept_count: int
    term_count: int
    character_concept_count: int
    character_term_count: int
    general_concept_count: int
    general_term_count: int


def _clean_cell_text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()


def _is_usable_value(text: str) -> bool:
    if not text:
        return False
    low = text.casefold()
    return not low.startswith("mẫu:") and not text.startswith("=")


def _split_aliases(cell_text: str) -> list[str]:
    """Split '|'-separated EN variants and discard empty/sample entries."""
    out: list[str] = []
    for raw_part in (cell_text or "").split("|"):
        clean = _clean_cell_text(raw_part)
        if not clean or clean.casefold().startswith("mẫu:"):
            continue
        out.append(clean)
    return out


def _detect_columns_v3(header_row: tuple[object, ...] | list[object]) -> dict[str, int] | None:
    """Detect the 12-column (A..L) EN -> VI sheet header row."""
    if not header_row:
        return None

    detected: dict[str, int] = {}
    for idx, raw_cell in enumerate(header_row):
        h = _clean_cell_text(raw_cell).casefold()
        if not h:
            continue
        if "src" not in detected and (
            "thuật ngữ gốc" in h or "(en)" in h or h in {"source", "source (en)"}
        ):
            detected["src"] = idx
        elif "tgt" not in detected and (
            "đích chính thức" in h or "đích" in h or "(vi)" in h
        ):
            detected["tgt"] = idx
        elif "toggle" not in detected and (
            "chọn bản dịch" in h or "toggle" in h
        ):
            detected["toggle"] = idx
        elif "en_vi" not in detected and (
            "bản lai" in h or "anh–việt" in h or "anh-việt" in h or "anh - việt" in h
        ):
            detected["en_vi"] = idx
        elif "han_vi" not in detected and "hán" in h:
            detected["han_vi"] = idx
        elif "group" not in detected and ("nhóm" in h or "group" in h):
            detected["group"] = idx
        elif "cs" not in detected and (
            "hoa/thường" in h or "hoa thường" in h or "case" in h
        ):
            detected["cs"] = idx
        elif "status" not in detected and ("trạng thái" in h or "status" in h):
            detected["status"] = idx

    if "src" in detected and "status" in detected and (
        "tgt" in detected or ("en_vi" in detected and "han_vi" in detected)
    ):
        detected.setdefault("tgt", 2)
        detected.setdefault("toggle", 3)
        detected.setdefault("en_vi", 4)
        detected.setdefault("han_vi", 5)
        detected.setdefault("group", 6)
        detected.setdefault("cs", 8)
        return detected
    return None


def _parse_global_mode(raw_d5: str) -> str:
    low = _clean_cell_text(raw_d5).casefold()
    if not low:
        return "toggle"
    if "ép" in low and "anh" in low:
        return "en_vi"
    if "ép" in low and "hán" in low:
        return "han_vi"
    return "toggle"


def _resolve_target_vi(
    *,
    col_c: str,
    col_d: str,
    col_e: str,
    col_f: str,
    global_mode: str,
) -> str:
    """Prefer cached Column C; fall back cleanly to D5 + D/E/F formula logic when empty."""
    if _is_usable_value(col_c):
        return col_c

    clean_e = col_e if _is_usable_value(col_e) else ""
    clean_f = col_f if _is_usable_value(col_f) else ""

    if global_mode == "en_vi":
        return clean_e or clean_f
    if global_mode == "han_vi":
        return clean_f or clean_e

    toggle_cf = col_d.casefold()
    if "hán" in toggle_cf and "anh" not in toggle_cf:
        return clean_f or clean_e
    return clean_e or clean_f


def _resolve_group_key(raw_group: str) -> str:
    low = _clean_cell_text(raw_group).casefold()
    if "nhân vật" in low or "character" in low or "thực thể" in low:
        return "character"
    return "general"


def _parse_xlsx_source(source: io.BytesIO | Path | str) -> dict:
    """Open .xlsx in read_only + data_only mode and build sanitized schema_version=3 EN->VI snapshot."""
    import openpyxl

    groups: dict[str, dict[str, dict[str, str]]] = {
        "character": {"map_cs": {}, "map_ci": {}},
        "general": {"map_cs": {}, "map_ci": {}},
    }
    character_concepts = 0
    general_concepts = 0
    global_mode = "toggle"

    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    try:
        data_sheets: list[tuple[str, int, dict[str, int]]] = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(min_row=1, max_row=5, values_only=True)
            header_idx = -1
            cols: dict[str, int] | None = None
            d5_raw = ""
            for r_idx in range(1, 6):
                try:
                    row = next(rows_iter)
                except StopIteration:
                    break
                if r_idx == 5 and row and len(row) >= 4:
                    d5_raw = _clean_cell_text(row[3])
                detected = _detect_columns_v3(row) if row else None
                if detected is not None:
                    header_idx = r_idx
                    cols = detected
                    break
            if cols is not None and header_idx >= 1:
                data_sheets.append((sheet_name, header_idx, cols))
            elif d5_raw:
                global_mode = _parse_global_mode(d5_raw)

        for sheet_name, header_idx, cols in data_sheets:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(min_row=header_idx + 1, values_only=True)

            src_idx = cols["src"]
            tgt_idx = cols["tgt"]
            toggle_idx = cols["toggle"]
            en_vi_idx = cols["en_vi"]
            han_vi_idx = cols["han_vi"]
            group_idx = cols["group"]
            cs_idx = cols["cs"]
            status_idx = cols["status"]

            for row in rows_iter:
                if not row:
                    continue

                def _cell(i: int) -> str:
                    return _clean_cell_text(row[i]) if 0 <= i < len(row) else ""

                if _cell(status_idx).casefold() != "bật":
                    continue

                aliases = _split_aliases(_cell(src_idx))
                if not aliases:
                    continue

                tgt_vi = _resolve_target_vi(
                    col_c=_cell(tgt_idx),
                    col_d=_cell(toggle_idx),
                    col_e=_cell(en_vi_idx),
                    col_f=_cell(han_vi_idx),
                    global_mode=global_mode,
                )
                if not tgt_vi:
                    continue

                group_key = _resolve_group_key(_cell(group_idx))
                is_cs = _cell(cs_idx).casefold() == "có"
                target_map = groups[group_key]["map_cs" if is_cs else "map_ci"]

                if group_key == "character":
                    character_concepts += 1
                else:
                    general_concepts += 1

                for alias in aliases:
                    alias_cf = alias.casefold()
                    # Ensure each alias lives cleanly in only one group/case bucket.
                    for gk in GROUP_KEYS:
                        groups[gk]["map_cs"].pop(alias, None)
                        if not is_cs:
                            for existing in list(groups[gk]["map_cs"].keys()):
                                if existing.casefold() == alias_cf:
                                    groups[gk]["map_cs"].pop(existing, None)
                        for existing in list(groups[gk]["map_ci"].keys()):
                            if existing.casefold() == alias_cf:
                                groups[gk]["map_ci"].pop(existing, None)
                    target_map[alias] = tgt_vi
    finally:
        wb.close()

    sorted_groups: dict[str, dict[str, dict[str, str]]] = {}
    for gk in GROUP_KEYS:
        sorted_groups[gk] = {}
        for sub_key in ("map_cs", "map_ci"):
            raw_map = groups[gk][sub_key]
            sorted_groups[gk][sub_key] = {
                k: raw_map[k] for k in sorted(raw_map.keys(), key=lambda s: (-len(s), s))
            }

    char_terms = len(sorted_groups["character"]["map_cs"]) + len(
        sorted_groups["character"]["map_ci"]
    )
    gen_terms = len(sorted_groups["general"]["map_cs"]) + len(
        sorted_groups["general"]["map_ci"]
    )
    term_count = char_terms + gen_terms
    concept_count = character_concepts + general_concepts
    version_hash = _compute_groups_hash(sorted_groups)
    synced_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return {
        "schema_version": 3,
        "version_hash": version_hash,
        "synced_at": synced_at,
        "source_mode": "bundled",
        "source_label": "",
        "global_mode": global_mode,
        "concept_count": concept_count,
        "term_count": term_count,
        "character_concept_count": character_concepts,
        "character_term_count": char_terms,
        "general_concept_count": general_concepts,
        "general_term_count": gen_terms,
        "groups": sorted_groups,
    }


def parse_xlsx_bytes(data: bytes) -> dict:
    """Validate ZIP/XLSX signature and parse Excel bytes cleanly."""
    if not data or not data.startswith(ZIP_MAGIC):
        raise ValueError("Invalid XLSX header")
    buf = io.BytesIO(data)
    try:
        return _parse_xlsx_source(buf)
    finally:
        buf.close()


def parse_xlsx_file(path: Path | str) -> dict:
    """Validate local .xlsx file header and parse in read-only mode."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError("Missing Excel workbook")
    with target.open("rb") as fh:
        header = fh.read(4)
    if not header.startswith(ZIP_MAGIC):
        raise ValueError("File is not a valid XLSX archive")
    return _parse_xlsx_source(target)


def _compile_boundary_regex(
    terms: list[str], *, ignore_case: bool
) -> re.Pattern[str] | None:
    if not terms:
        return None
    ordered: list[str] = []
    seen: set[str] = set()
    for term in sorted(terms, key=lambda s: (-len(s), s)):
        clean = _clean_cell_text(term)
        if not clean:
            continue
        key = clean.casefold() if ignore_case else clean
        if key in seen:
            continue
        seen.add(key)
        ordered.append(clean)
    if not ordered:
        return None
    joined = "|".join(re.escape(t) for t in ordered)
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(rf"(?<![A-Za-z0-9_])(?:{joined})(?![A-Za-z0-9_])", flags)


def _compile_snapshot(payload: dict) -> _CompiledGlossary:
    clean_payload = sanitize_glossary_payload(payload)
    groups = clean_payload["groups"]

    map_cs: dict[str, tuple[str, str]] = {}
    map_ci_keys: list[str] = []
    map_ci_lower: dict[str, tuple[str, str]] = {}

    for gk in GROUP_KEYS:
        bucket = groups[gk]
        for k, v in bucket["map_cs"].items():
            ck = _clean_cell_text(k)
            cv = _clean_cell_text(v)
            if ck and cv:
                map_cs[ck] = (cv, gk)
        for k, v in bucket["map_ci"].items():
            ck = _clean_cell_text(k)
            cv = _clean_cell_text(v)
            if ck and cv:
                map_ci_keys.append(ck)
                map_ci_lower[ck.casefold()] = (cv, gk)

    cs_pattern = _compile_boundary_regex(list(map_cs.keys()), ignore_case=False)
    ci_pattern = _compile_boundary_regex(map_ci_keys, ignore_case=True)

    all_terms_set: set[str] = set()
    for raw in (*map_cs.keys(), *map_ci_keys):
        cf = raw.casefold()
        if cf:
            all_terms_set.add(cf)
        for part in re.findall(r"[A-Za-z0-9'-]+", cf):
            if len(part) >= 2:
                all_terms_set.add(part)

    return _CompiledGlossary(
        cs_pattern=cs_pattern,
        ci_pattern=ci_pattern,
        map_cs=map_cs,
        map_ci_lower=map_ci_lower,
        all_terms_lower=frozenset(all_terms_set),
        version_hash=clean_payload["version_hash"],
        synced_at=clean_payload["synced_at"],
        source_mode="bundled",
        source_label="",
        global_mode=clean_payload["global_mode"],
        concept_count=int(clean_payload["concept_count"]),
        term_count=int(clean_payload["term_count"]),
        character_concept_count=int(clean_payload["character_concept_count"]),
        character_term_count=int(clean_payload["character_term_count"]),
        general_concept_count=int(clean_payload["general_concept_count"]),
        general_term_count=int(clean_payload["general_term_count"]),
    )


def _empty_compiled_glossary() -> _CompiledGlossary:
    return _CompiledGlossary(
        cs_pattern=None,
        ci_pattern=None,
        map_cs={},
        map_ci_lower={},
        all_terms_lower=frozenset(),
        version_hash="empty",
        synced_at="",
        source_mode="bundled",
        source_label="",
        global_mode="toggle",
        concept_count=0,
        term_count=0,
        character_concept_count=0,
        character_term_count=0,
        general_concept_count=0,
        general_term_count=0,
    )


def search_glossary_terms(
    query: str,
    path: str | Path | None = None,
) -> list[tuple[str, str, str, str]]:
    """Search encrypted .dat glossary by substring without writing any JSON file."""
    target = Path(path) if path else get_glossary_snapshot_path()
    if not target.is_file():
        return []
    payload = sanitize_glossary_payload(load_glossary_snapshot_file(target))
    q = (query or "").strip().casefold()
    results: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for gk in GROUP_KEYS:
        bucket = payload["groups"][gk]
        for sub_name, cs_tag in (("map_cs", "CS"), ("map_ci", "CI")):
            for src, vi in bucket[sub_name].items():
                if not q or q in src.casefold() or q in vi.casefold():
                    item = (gk, cs_tag, src, vi)
                    if item not in seen:
                        seen.add(item)
                        results.append(item)
    return sorted(results, key=lambda item: (item[0], item[2].casefold(), item[3].casefold()))


class GlossaryManager:
    """Thread-safe EN -> VI glossary manager backed strictly by encrypted LTG1 .dat storage."""

    def __init__(
        self,
        snapshot_path: str | Path | None = None,
        enabled: bool = True,
    ) -> None:
        self._preferred_path = Path(snapshot_path) if snapshot_path else None
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._compiled = _empty_compiled_glossary()
        self._active_snapshot_path: Path | None = None
        self.load_local_snapshot()

    def effective_version_hash(self, *, translate_character_names: bool = False) -> str:
        """Return active hash + character-name toggle state for SQLite cache invalidation."""
        with self._lock:
            if not self._enabled or self._compiled.term_count <= 0:
                return "off"
            char_tag = "char1" if translate_character_names else "char0"
            return f"{self._compiled.version_hash}:{char_tag}"

    def info(self) -> dict[str, object]:
        with self._lock:
            c = self._compiled
            return {
                "enabled": self._enabled,
                "schema_version": 3,
                "concept_count": c.concept_count,
                "term_count": c.term_count,
                "character_concept_count": c.character_concept_count,
                "character_term_count": c.character_term_count,
                "general_concept_count": c.general_concept_count,
                "general_term_count": c.general_term_count,
                "global_mode": c.global_mode,
                "version_hash": c.version_hash,
                "synced_at": c.synced_at,
                "source_mode": c.source_mode,
                "source_label": c.source_label,
                "snapshot_path": str(self._active_snapshot_path or ""),
            }

    def all_terms(self) -> set[str]:
        """Return lowercased EN glossary terms & word parts so OCR never splits them."""
        with self._lock:
            return set(self._compiled.all_terms_lower)

    def _read_candidate_paths(self) -> list[Path]:
        if self._preferred_path is not None:
            return [self._preferred_path]
        paths: list[Path] = []

        def _add(p: Path) -> None:
            if p not in paths:
                paths.append(p)

        _add(get_glossary_snapshot_path())
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                _add(Path(meipass) / "glossaries" / "wuthering_waves.dat")
        _add(_get_fallback_glossary_path())
        return paths

    def _write_candidate_paths(self) -> list[Path]:
        if self._preferred_path is not None:
            return [self._preferred_path]
        primary = get_glossary_snapshot_path()
        fallback = _get_fallback_glossary_path()
        return [primary] if primary == fallback else [primary, fallback]

    def load_local_snapshot(self) -> bool:
        """Load encrypted LTG1 .dat snapshot from disk or bundled PyInstaller resources."""
        for candidate in self._read_candidate_paths():
            if not candidate.is_file():
                continue
            try:
                raw = load_glossary_snapshot_file(candidate)
                if int(raw.get("schema_version") or 0) < 3 or "groups" not in raw:
                    continue
                compiled = _compile_snapshot(raw)
                with self._lock:
                    self._compiled = compiled
                    self._active_snapshot_path = candidate
                return True
            except Exception:
                continue
        return False

    def save_snapshot(self, payload: dict) -> Path | None:
        """Atomically persist sanitized glossary strictly as encrypted LTG1 .dat bytes."""
        blob = encrypt_glossary_payload(payload)
        for candidate in self._write_candidate_paths():
            tmp_path = candidate.with_suffix(".tmp")
            try:
                candidate.parent.mkdir(parents=True, exist_ok=True)
                tmp_path.write_bytes(blob)
                os.replace(str(tmp_path), str(candidate))
                with self._lock:
                    self._active_snapshot_path = candidate
                return candidate
            except (PermissionError, OSError):
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
        return None

    def _download_drive_xlsx(
        self,
        url: str,
        *,
        session: requests.Session | None = None,
        timeout: float = 10.0,
    ) -> bytes | None:
        file_id = extract_drive_file_id(url)
        if not file_id:
            return None

        endpoints = (
            f"https://docs.google.com/spreadsheets/d/{file_id}/export?format=xlsx",
            f"https://drive.google.com/uc?export=download&id={file_id}",
        )
        own_session = session is None
        sess = session or requests.Session()
        if own_session:
            sess.headers.update({"User-Agent": _USER_AGENT})
        try:
            for endpoint in endpoints:
                try:
                    resp = sess.get(
                        endpoint, timeout=timeout, allow_redirects=True
                    )
                except requests.RequestException:
                    continue
                if resp.status_code == 200 and resp.content.startswith(ZIP_MAGIC):
                    return bytes(resp.content)
        finally:
            if own_session:
                try:
                    sess.close()
                except Exception:
                    pass
        return None

    def _result_from_compiled(
        self,
        *,
        ok: bool,
        message_vi: str,
        message_en: str,
        source_mode: str,
        used_fallback: bool,
        compiled: _CompiledGlossary,
    ) -> GlossarySyncResult:
        return GlossarySyncResult(
            ok=ok,
            message_vi=message_vi,
            message_en=message_en,
            concept_count=compiled.concept_count,
            term_count=compiled.term_count,
            character_concept_count=compiled.character_concept_count,
            character_term_count=compiled.character_term_count,
            general_concept_count=compiled.general_concept_count,
            general_term_count=compiled.general_term_count,
            version_hash=compiled.version_hash,
            synced_at=compiled.synced_at,
            source_mode=source_mode,
            used_fallback=used_fallback,
        )

    def sync_from_drive(
        self,
        url: str,
        session: requests.Session | None = None,
        timeout: float = 10.0,
    ) -> GlossarySyncResult:
        """Download .xlsx from Google Drive/Sheets into sanitized .dat; never store source URL."""
        clean_url = (url or "").strip()
        if not extract_drive_file_id(clean_url):
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Link nguồn không hợp lệ — giữ nguyên từ điển hiện tại",
                message_en="Invalid source link — keeping current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )

        data = self._download_drive_xlsx(clean_url, session=session, timeout=timeout)
        if data is None:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không thể tải từ Drive (link hạn chế hoặc lỗi mạng) — đang dùng bản lưu cục bộ",
                message_en="Unable to download from Drive (restricted link or network error) — using local snapshot",
                source_mode="bundled",
                used_fallback=True,
                compiled=c,
            )

        try:
            payload = parse_xlsx_bytes(data)
            compiled = _compile_snapshot(payload)
        except Exception:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Tệp tải về bị lỗi cấu trúc Excel — đang dùng bản lưu cục bộ",
                message_en="Downloaded file is not a valid glossary workbook — using local snapshot",
                source_mode="bundled",
                used_fallback=True,
                compiled=c,
            )

        if self.save_snapshot(payload) is None:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không thể ghi tệp từ điển .dat — giữ nguyên bản hiện tại",
                message_en="Failed to write .dat glossary file — keeping current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )
        with self._lock:
            self._compiled = compiled

        return self._result_from_compiled(
            ok=True,
            message_vi=f"Đã đồng bộ từ điển ({compiled.concept_count} khái niệm / {compiled.term_count} biến thể)",
            message_en=f"Synced glossary ({compiled.concept_count} concepts / {compiled.term_count} terms)",
            source_mode="bundled",
            used_fallback=False,
            compiled=compiled,
        )

    def sync_from_local(self, xlsx_path: str | Path | None = None) -> GlossarySyncResult:
        """Compile local .xlsx workbook directly into encrypted LTG1 .dat snapshot."""
        clean_arg = str(xlsx_path or "").strip()
        target = Path(clean_arg) if clean_arg else find_latest_local_xlsx()
        if target is None:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không tìm thấy file Excel cục bộ — đang dùng bản lưu cục bộ",
                message_en="No local Excel workbook found — using current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )

        try:
            payload = parse_xlsx_file(target)
            compiled = _compile_snapshot(payload)
        except FileNotFoundError:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không tìm thấy file Excel cục bộ — đang dùng bản lưu cục bộ",
                message_en="Local Excel file not found — using current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )
        except Exception:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không thể đọc file Excel cục bộ — đang dùng bản lưu cục bộ",
                message_en="Failed to read local Excel file — using current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )

        if self.save_snapshot(payload) is None:
            with self._lock:
                c = self._compiled
            return self._result_from_compiled(
                ok=False,
                message_vi="Không thể ghi tệp từ điển .dat — giữ nguyên bản hiện tại",
                message_en="Failed to write .dat glossary file — keeping current glossary",
                source_mode="bundled",
                used_fallback=c.term_count > 0,
                compiled=c,
            )
        with self._lock:
            self._compiled = compiled

        return self._result_from_compiled(
            ok=True,
            message_vi=f"Đã đồng bộ từ điển ({compiled.concept_count} khái niệm / {compiled.term_count} biến thể)",
            message_en=f"Synced glossary ({compiled.concept_count} concepts / {compiled.term_count} terms)",
            source_mode="bundled",
            used_fallback=False,
            compiled=compiled,
        )

    def protect_text(
        self,
        text: str,
        *,
        translate_character_names: bool = False,
        source_lang: str = "en",
    ) -> tuple[str, list[tuple[str, str]]]:
        """Replace EN glossary terms with ZXQ{i}ZXQ tokens (longest-match first, character/general aware)."""
        del source_lang
        if not text:
            return text, []

        with self._lock:
            if not self._enabled or self._compiled.term_count <= 0:
                return text, []
            compiled = self._compiled

        blocked_spans: list[tuple[int, int]] = []
        max_existing_idx = -1
        for m in _EXISTING_TOKEN_RE.finditer(text):
            blocked_spans.append((m.start(), m.end()))
            try:
                max_existing_idx = max(max_existing_idx, int(m.group(1)))
            except ValueError:
                pass

        candidates: list[tuple[int, int, int, str]] = []
        if compiled.cs_pattern is not None:
            for m in compiled.cs_pattern.finditer(text):
                candidates.append((m.start(), m.end(), 0, m.group(0)))
        if compiled.ci_pattern is not None:
            for m in compiled.ci_pattern.finditer(text):
                candidates.append((m.start(), m.end(), 1, m.group(0)))

        if not candidates:
            return text, []

        def _overlaps_blocked(s: int, e: int) -> bool:
            return any(s < be and bs < e for bs, be in blocked_spans)

        # Global Longest-Match First; CS (priority 0) beats CI (priority 1) on equal length.
        candidates.sort(key=lambda item: (-(item[1] - item[0]), item[2], item[0]))
        chosen: list[tuple[int, int, int, str]] = []
        for s, e, prio, matched in candidates:
            if _overlaps_blocked(s, e):
                continue
            if any(s < ce and cs < e for cs, ce, _cp, _cm in chosen):
                continue
            chosen.append((s, e, prio, matched))

        if not chosen:
            return text, []

        chosen.sort(key=lambda item: item[0])
        out_parts: list[str] = []
        mapping: list[tuple[str, str]] = []
        cursor = 0
        next_idx = max_existing_idx + 1

        for s, e, prio, matched in chosen:
            out_parts.append(text[cursor:s])
            token = f"ZXQ{next_idx}ZXQ"
            next_idx += 1

            entry: tuple[str, str] | None = None
            if prio == 0:
                entry = compiled.map_cs.get(matched)
            elif prio == 1:
                entry = compiled.map_ci_lower.get(matched.casefold())

            if entry is None:
                target_val = matched
            else:
                mapped_vi, group_key = entry
                if group_key == "character" and not translate_character_names:
                    # Keep original English character name protected when Character Name toggle is OFF.
                    target_val = matched
                else:
                    target_val = mapped_vi

            mapping.append((token, target_val))
            out_parts.append(token)
            cursor = e

        out_parts.append(text[cursor:])
        return "".join(out_parts), mapping

    @staticmethod
    def restore_text(text: str, mapping: list[tuple[str, str]]) -> str:
        """Restore ZXQ{i}ZXQ placeholders back to resolved target/protected strings."""
        if not text or not mapping:
            return text
        restored = text
        for token, replacement in mapping:
            restored = re.sub(
                re.escape(token),
                lambda _m, rep=replacement: rep,
                restored,
                flags=re.IGNORECASE,
            )
        return restored


def _cli_main(argv: list[str] | None = None) -> int:
    """Developer CLI to compile Excel/Drive glossary directly into encrypted LTG1 .dat."""
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Sync EN -> VI Wuthering Waves glossary directly into encrypted .dat snapshot."
    )
    parser.add_argument(
        "--sync-local",
        nargs="?",
        const="",
        default=None,
        metavar="XLSX_PATH",
        help="Compile local .xlsx (or newest YYMMDD_*.xlsx in workspace) into glossaries/wuthering_waves.dat.",
    )
    parser.add_argument(
        "--sync-drive",
        nargs="?",
        const="",
        default=None,
        metavar="URL",
        help="Download .xlsx from Google Drive/Sheets URL into glossaries/wuthering_waves.dat.",
    )
    parser.add_argument(
        "--find",
        default=None,
        metavar="KEYWORD",
        help="Search encrypted .dat glossary terms on terminal without creating any JSON file.",
    )
    args = parser.parse_args(argv)

    if args.find is not None:
        matches = search_glossary_terms(args.find)
        for group_key, cs_tag, src, vi in matches:
            group_label = "character" if group_key == "character" else "general"
            print(f"[{group_label}][{cs_tag}] {src} -> {vi}")
        print(f"total={len(matches)}")
        return 0

    mgr = GlossaryManager()
    if args.sync_local is not None:
        res = mgr.sync_from_local(args.sync_local or None)
    elif args.sync_drive is not None:
        explicit_url = args.sync_drive.strip()
        target_url = explicit_url or _load_dev_drive_url()
        res = mgr.sync_from_drive(target_url)
        if res.ok and explicit_url:
            _save_dev_drive_url(explicit_url)
    else:
        parser.print_help()
        return 0

    print(
        f"ok={res.ok} concepts={res.concept_count} "
        f"(character={res.character_concept_count}, general={res.general_concept_count}) "
        f"terms={res.term_count} "
        f"(character={res.character_term_count}, general={res.general_term_count}) "
        f"hash={res.version_hash} msg={res.message_en}"
    )
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())

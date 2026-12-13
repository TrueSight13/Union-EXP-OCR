"""Live translation service (GoogleTranslator + LRU cache) and QThread worker."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from difflib import SequenceMatcher
import hashlib
import itertools
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import cv2
from deep_translator import GoogleTranslator
import mss
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
import requests
from requests.adapters import HTTPAdapter

from src.capture import MonitorInfo, WindowInfo, cap_stream_dimensions, grab_window_bgr
from src.glossary import GlossaryManager
from src.ocr_engine import OCREngine, TextBlock

COMMON_LANGUAGES: list[tuple[str, str]] = [
    ("Tiếng Việt", "vi"),
    ("Tiếng Anh", "en"),
    ("TQ (Giản)", "zh-CN"),
    ("TQ (Phồn)", "zh-TW"),
    ("Tiếng Nhật", "ja"),
    ("Tiếng Hàn", "ko"),
]

SOURCE_LANGUAGES: list[tuple[str, str]] = [
    ("Tự động", "auto"),
    ("Tiếng Anh", "en"),
    ("TQ (Giản)", "zh-CN"),
    ("TQ (Phồn)", "zh-TW"),
    ("Tiếng Nhật", "ja"),
    ("Tiếng Hàn", "ko"),
]

TARGET_LANGUAGES: list[tuple[str, str]] = list(COMMON_LANGUAGES)


def should_skip_block(
    text: str,
    custom_ignore: list[str] | None = None,
) -> bool:
    """Return True only when text contains no alphanumeric/word characters."""
    del custom_ignore
    s = " ".join((text or "").split())
    if not s:
        return True
    stripped_word = re.sub(r"[\W_]+", "", s, flags=re.UNICODE)
    return not stripped_word


def protect_keywords(
    text: str,
    keywords: list[str],
) -> tuple[str, list[tuple[str, str]]]:
    """Replace player names / custom keywords with safe tokens before translation."""
    if not text or not keywords:
        return text, []

    unique_kws: list[str] = []
    seen_lower: set[str] = set()
    for raw_kw in keywords:
        kw = " ".join(raw_kw.split()).strip()
        if not kw:
            continue
        low = kw.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            unique_kws.append(kw)

    unique_kws.sort(key=len, reverse=True)
    if not unique_kws:
        return text, []

    protected = text
    mapping: list[tuple[str, str]] = []
    token_idx = 0

    for kw in unique_kws:
        escaped = re.escape(kw)
        if re.match(r"^[A-Za-z0-9_].*[A-Za-z0-9_]$", kw) or (
            len(kw) == 1 and kw.isalnum()
        ):
            pattern = re.compile(
                rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])",
                re.IGNORECASE,
            )
        else:
            pattern = re.compile(escaped, re.IGNORECASE)

        def _repl(match: re.Match[str]) -> str:
            nonlocal token_idx
            token = f"ZXQ{token_idx}ZXQ"
            token_idx += 1
            mapping.append((token, match.group(0)))
            return token

        protected = pattern.sub(_repl, protected)

    return protected, mapping


def restore_keywords(text: str, mapping: list[tuple[str, str]]) -> str:
    """Restore protected original player names / keywords after translation."""
    if not text or not mapping:
        return text
    restored = text
    for token, original in mapping:
        restored = re.sub(
            re.escape(token),
            lambda _m, orig=original: orig,
            restored,
            flags=re.IGNORECASE,
        )
    return restored


_BATCH_SEP = "\n\u2063|||\u2063\n"
_BATCH_SPLIT_RE = re.compile(r"\u2063\s*\|\|\|\s*\u2063|\n\s*\|\|\|\s*\n")
_NUM_SEQ_RE = re.compile(r"\d+")
_CJK_KANA_HANGUL_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"
)
_LATIN_LETTER_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]")


def is_latin_ocr_text(text: str) -> bool:
    """Return True when OCR text uses Latin script with no CJK/Kana/Hangul characters."""
    if not text:
        return False
    return bool(_LATIN_LETTER_RE.search(text)) and not bool(
        _CJK_KANA_HANGUL_RE.search(text)
    )

_INVALID_TRANSLATION_MARKERS: tuple[str, ...] = (
    "429 too many requests",
    "phản hồi dịch rỗng",
    "quá thời gian phản hồi dịch",
    "returned empty translation",
    "translationnetworkerror",
)


def get_translation_cache_path() -> Path:
    """Resolve persistent cache DB next to .exe (frozen) or translator.py (dev), never _MEIPASS."""
    base_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    )
    return base_dir / "cache" / "translation_cache.db"


def _get_fallback_cache_path() -> Path:
    """Fallback user-writable cache DB under %LOCALAPPDATA% when install dir is read-only."""
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "UnionEXPOCR" / "cache" / "translation_cache.db"


class TranslationNetworkError(Exception):
    """Raised when translation fails or times out due to network issues."""


class _ProviderRateLimitError(TranslationNetworkError):
    """Raised when a translation provider returns HTTP 429 / TooManyRequests."""


class _BatchMismatchError(Exception):
    """Raised when a batched HTTP response lost separator boundaries."""


def _split_batch_response(
    joined: str,
    expected: int,
    originals: list[str],
) -> list[str] | None:
    """Split a batched translation string back into expected segments."""
    text = (joined or "").strip()
    if not text:
        return None
    if expected <= 1:
        return [text]

    parts = [p.strip() for p in _BATCH_SPLIT_RE.split(text)]
    if len(parts) != expected and all("|||" not in orig for orig in originals):
        parts = [p.strip() for p in text.split("|||")]
    if len(parts) == expected and all(parts):
        return parts
    return None


class TranslatorService:
    """Thread-safe 2-tier translation cache (RAM LRU + persistent SQLite), failover & pacing."""

    _PROVIDER_ORDER: tuple[str, ...] = (
        "clients5",
        "google_at",
        "google_gtx",
        "deep_google",
    )

    def __init__(
        self,
        max_cache_size: int = 1000,
        timeout_seconds: float = 5.0,
        min_request_interval: float = 0.08,
        db_path: Path | None = None,
        persist_cache: bool = True,
        max_db_entries: int = 50000,
        prune_target_entries: int = 45000,
        prune_interval_writes: int = 200,
        touch_min_age_seconds: int = 3600,
        max_fuzzy_scan: int = 80,
        fuzzy_threshold: float = 0.95,
        glossary: GlossaryManager | None = None,
    ) -> None:
        self._max_cache_size = max(1, int(max_cache_size))
        self._timeout_seconds = max(0.5, float(timeout_seconds))
        self._min_request_interval = max(0.0, float(min_request_interval))
        self._max_db_entries = max(10, int(max_db_entries))
        self._prune_target_entries = max(
            1, min(self._max_db_entries, int(prune_target_entries))
        )
        self._prune_interval_writes = max(1, int(prune_interval_writes))
        self._touch_min_age_seconds = max(0, int(touch_min_age_seconds))
        self._max_fuzzy_scan = max(0, int(max_fuzzy_scan))
        self._fuzzy_threshold = max(0.5, min(1.0, float(fuzzy_threshold)))
        self._glossary: GlossaryManager | None = glossary
        self._translate_character_names: bool = False

        self._cache: OrderedDict[tuple[str, str, str, str], str] = OrderedDict()
        self._pending_touch: dict[str, int] = {}
        self._writes_since_prune = 0
        self._db_conn: sqlite3.Connection | None = None
        self._active_db_path: Path | None = None
        self._lock = threading.Lock()
        self._remote_lock = threading.Lock()
        self._last_remote_ts = 0.0
        self._provider_cooldown_until: dict[str, float] = {}
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)
        self._http_timeout: tuple[float, float] = (
            min(2.0, self._timeout_seconds),
            min(3.5, self._timeout_seconds),
        )
        self._session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )
            }
        )
        if persist_cache:
            self._open_sqlite_cache(db_path)

    def _open_sqlite_cache(self, preferred_path: Path | None = None) -> None:
        """Open SQLite persistent tier with WAL & 1MB page cache; fall back safely on error."""
        primary = Path(preferred_path) if preferred_path is not None else get_translation_cache_path()
        fallback = _get_fallback_cache_path()
        candidates = [primary] if primary == fallback else [primary, fallback]

        for candidate in candidates:
            conn: sqlite3.Connection | None = None
            try:
                candidate.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(
                    str(candidate),
                    check_same_thread=False,
                    timeout=5.0,
                )
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA cache_size=-1024;")
                conn.execute("PRAGMA temp_store=FILE;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS translations (
                        cache_key TEXT PRIMARY KEY,
                        src_lang TEXT NOT NULL,
                        tgt_lang TEXT NOT NULL,
                        source_text TEXT NOT NULL,
                        translated_text TEXT NOT NULL,
                        last_used INTEGER NOT NULL
                    );
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_translations_last_used "
                    "ON translations(last_used);"
                )
                conn.commit()
                self._db_conn = conn
                self._active_db_path = candidate
                with self._lock:
                    self._prune_sqlite_unlocked(force=True)
                return
            except (PermissionError, OSError, sqlite3.Error):
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
        self._db_conn = None
        self._active_db_path = None

    def set_glossary(self, glossary: GlossaryManager | None) -> None:
        """Attach or replace the runtime GlossaryManager used for term protection."""
        self._glossary = glossary

    def set_translate_character_names(self, enabled: bool) -> None:
        """Configure whether 'character' group terms map to Vietnamese or stay English."""
        with self._lock:
            self._translate_character_names = bool(enabled)

    def translate_character_names(self) -> bool:
        with self._lock:
            return self._translate_character_names

    def glossary_version_hash(
        self,
        target_lang: str = "vi",
        source_lang: str = "en",
        text: str | None = None,
        translate_character_names: bool | None = None,
    ) -> str:
        """Return active glossary hash when target is 'vi' and source is EN (or auto Latin), else 'off'."""
        if target_lang != "vi" or source_lang not in ("en", "auto"):
            return "off"
        glossary = self._glossary
        if glossary is None:
            return "off"
        if source_lang == "auto" and text is not None and not is_latin_ocr_text(text):
            return "off"
        if translate_character_names is None:
            with self._lock:
                char_on = self._translate_character_names
        else:
            char_on = bool(translate_character_names)
        return glossary.effective_version_hash(translate_character_names=char_on)

    @staticmethod
    def _make_cache_key(
        source_lang: str,
        target_lang: str,
        normalized: str,
        glossary_hash: str = "off",
    ) -> str:
        """Generate collision-resistant key bound to glossary version and protected tokens."""
        raw = (
            f"{glossary_hash}\x1f{source_lang}\x1f{target_lang}\x1f{normalized}"
        ).encode("utf-8")
        return hashlib.blake2b(raw, digest_size=16).hexdigest()

    @staticmethod
    def _is_valid_cached_translation(translated: str) -> bool:
        clean = (translated or "").strip()
        if not clean:
            return False
        low = clean.lower()
        return not any(marker in low for marker in _INVALID_TRANSLATION_MARKERS)

    def _put_ram_unlocked(
        self,
        ram_key: tuple[str, str, str, str],
        translated: str,
    ) -> None:
        self._cache[ram_key] = translated
        self._cache.move_to_end(ram_key)
        while len(self._cache) > self._max_cache_size:
            self._cache.popitem(last=False)

    def _flush_pending_touches_unlocked(self) -> None:
        if self._db_conn is None or not self._pending_touch:
            self._pending_touch.clear()
            return
        rows = [(ts, key) for key, ts in self._pending_touch.items()]
        try:
            self._db_conn.executemany(
                "UPDATE translations SET last_used = ? WHERE cache_key = ?;",
                rows,
            )
            self._db_conn.commit()
        except sqlite3.Error:
            pass
        self._pending_touch.clear()

    def _prune_sqlite_unlocked(self, force: bool = False) -> None:
        if self._db_conn is None:
            return
        if not force and self._writes_since_prune < self._prune_interval_writes:
            return
        self._writes_since_prune = 0
        try:
            row = self._db_conn.execute("SELECT COUNT(*) FROM translations;").fetchone()
            total = int(row[0]) if row else 0
            if total > self._max_db_entries:
                excess = total - self._prune_target_entries
                self._db_conn.execute(
                    """
                    DELETE FROM translations
                    WHERE cache_key IN (
                        SELECT cache_key FROM translations
                        ORDER BY last_used ASC
                        LIMIT ?
                    );
                    """,
                    (excess,),
                )
                self._db_conn.commit()
        except sqlite3.Error:
            pass

    @staticmethod
    def normalize_text(text: str) -> str:
        """Collapse repeated whitespace for consistent caching and comparison."""
        return " ".join(text.split())

    @staticmethod
    def similarity_ratio(text_a: str, text_b: str) -> float:
        """Return normalized SequenceMatcher similarity in [0.0, 1.0]."""
        a = TranslatorService.normalize_text(text_a)
        b = TranslatorService.normalize_text(text_b)
        if not a and not b:
            return 1.0
        if not a or not b:
            return 0.0
        return SequenceMatcher(None, a, b).ratio()

    @classmethod
    def is_significantly_different(
        cls,
        new_text: str,
        previous_text: str,
        threshold: float = 0.85,
    ) -> bool:
        """Return True when new_text differs from previous_text (< threshold)."""
        if not cls.normalize_text(previous_text):
            return bool(cls.normalize_text(new_text))
        return cls.similarity_ratio(new_text, previous_text) < threshold

    def cache_size(self) -> int:
        """Return current number of entries cached in hot RAM tier."""
        with self._lock:
            return len(self._cache)

    def cache_dir_display(self) -> str:
        """Return active persistent cache directory path, or empty string when RAM-only."""
        with self._lock:
            if self._db_conn is not None and self._active_db_path is not None:
                return str(self._active_db_path.parent)
            return ""

    def cache_disk_bytes(self) -> int | None:
        """Return total disk bytes occupied by SQLite DB, WAL, and SHM files, or None if RAM-only."""
        with self._lock:
            if self._db_conn is None or self._active_db_path is None:
                return None
            db_path = self._active_db_path

        total_bytes = 0
        for candidate in (str(db_path), f"{db_path}-wal", f"{db_path}-shm"):
            try:
                total_bytes += os.path.getsize(candidate)
            except OSError:
                pass
        return total_bytes

    def cache_size_display(self) -> str:
        """Return human-readable disk size for persistent cache, or empty string if RAM-only."""
        total = self.cache_disk_bytes()
        if total is None:
            return ""
        if total < 1024:
            return f"{total} B"
        if total < 1024 * 1024:
            kb = total / 1024.0
            return f"{kb:.0f} KB" if total >= 100 * 1024 else f"{kb:.1f} KB"
        mb = total / (1024.0 * 1024.0)
        return f"{mb:.2f} MB"

    def db_count(self) -> int:
        """Return total number of entries stored in persistent SQLite tier."""
        with self._lock:
            if self._db_conn is None:
                return 0
            try:
                row = self._db_conn.execute("SELECT COUNT(*) FROM translations;").fetchone()
                return int(row[0]) if row else 0
            except sqlite3.Error:
                return 0

    def clear_cache(self) -> None:
        """Clear both hot RAM cache and persistent SQLite cache cleanly."""
        with self._lock:
            self._cache.clear()
            self._pending_touch.clear()
            self._writes_since_prune = 0
            if self._db_conn is not None:
                try:
                    self._db_conn.execute("DELETE FROM translations;")
                    self._db_conn.commit()
                    self._db_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    self._db_conn.execute("VACUUM;")
                except sqlite3.Error:
                    pass

    def close(self) -> None:
        """Flush pending timestamp updates, checkpoint WAL, and close SQLite connection."""
        with self._lock:
            conn = self._db_conn
            if conn is None:
                return
            try:
                self._flush_pending_touches_unlocked()
                self._prune_sqlite_unlocked(force=True)
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.commit()
            except sqlite3.Error:
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                self._db_conn = None

    def _call_gtx_translator(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        """Primary Google Translate call via translate.googleapis.com (client=gtx)."""
        try:
            resp = self._session.post(
                "https://translate.googleapis.com/translate_a/single",
                params={
                    "client": "gtx",
                    "sl": source_lang,
                    "tl": target_lang,
                    "dt": "t",
                },
                data={"q": text},
                timeout=self._http_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if not data or not data[0]:
                raise TranslationNetworkError("Phản hồi dịch rỗng")
            translated = "".join(
                seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]
            )
            return translated.strip()
        except TranslationNetworkError:
            raise
        except Exception as exc:
            raise TranslationNetworkError(str(exc)) from exc

    def _call_google_translator(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        """Fallback GoogleTranslator call in a daemon thread bounded by timeout."""
        result_holder: dict[str, object] = {}
        done_event = threading.Event()

        def _worker() -> None:
            try:
                translator = GoogleTranslator(source=source_lang, target=target_lang)
                translated = translator.translate(text)
                result_holder["value"] = translated if translated is not None else text
            except Exception as exc:
                result_holder["error"] = exc
            finally:
                done_event.set()

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        if not done_event.wait(self._timeout_seconds):
            raise TranslationNetworkError("Quá thời gian phản hồi dịch")

        if "error" in result_holder:
            err = result_holder["error"]
            raise TranslationNetworkError(f"{type(err).__name__}: {err}")

        return str(result_holder.get("value", text)).strip()

    def _pace_remote_request(self) -> None:
        """Enforce minimum spacing between consecutive outbound HTTP requests."""
        if self._min_request_interval > 0.0 and self._last_remote_ts > 0.0:
            elapsed = time.monotonic() - self._last_remote_ts
            remaining = self._min_request_interval - elapsed
            if remaining > 0.0:
                time.sleep(remaining)
        self._last_remote_ts = time.monotonic()

    def _batch_clients5(
        self,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        """Batch-translate via clients5.google.com/translate_a/t using repeated q params."""
        try:
            resp = self._session.post(
                "https://clients5.google.com/translate_a/t",
                params={
                    "client": "dict-chrome-ex",
                    "sl": source_lang,
                    "tl": target_lang,
                },
                data=[("q", t) for t in texts],
                timeout=self._http_timeout,
            )
            if resp.status_code == 429:
                raise _ProviderRateLimitError("clients5 429 Too Many Requests")
            resp.raise_for_status()
            data = resp.json()
        except TranslationNetworkError:
            raise
        except Exception as exc:
            raise TranslationNetworkError(str(exc)) from exc

        if not isinstance(data, list) or len(data) != len(texts):
            raise TranslationNetworkError("clients5 invalid response shape")

        out: list[str] = []
        for item in data:
            if isinstance(item, list):
                val = str(item[0]).strip() if item and item[0] is not None else ""
            elif isinstance(item, str):
                val = item.strip()
            else:
                val = ""
            if not val:
                raise TranslationNetworkError("clients5 empty translation item")
            out.append(val)
        return out

    def _batch_single_endpoint(
        self,
        url: str,
        client_id: str,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        """Translate via translate_a/single endpoint (at or gtx) with safe batch splitting."""
        payload = texts[0] if len(texts) == 1 else _BATCH_SEP.join(texts)
        try:
            resp = self._session.post(
                url,
                params={
                    "client": client_id,
                    "sl": source_lang,
                    "tl": target_lang,
                    "dt": "t",
                },
                data={"q": payload},
                timeout=self._http_timeout,
            )
            if resp.status_code == 429:
                raise _ProviderRateLimitError(f"{client_id} 429 Too Many Requests")
            resp.raise_for_status()
            data = resp.json()
        except TranslationNetworkError:
            raise
        except Exception as exc:
            raise TranslationNetworkError(str(exc)) from exc

        if not data or not data[0]:
            raise TranslationNetworkError(f"{client_id} returned empty translation")

        joined = "".join(
            seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]
        ).strip()
        parts = _split_batch_response(joined, len(texts), texts)
        if parts is None:
            raise _BatchMismatchError(f"{client_id} separator count mismatch")
        return parts

    def _batch_deep_google(
        self,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        """Translate via deep_translator GoogleTranslator fallback with rate-limit detection."""
        payload = texts[0] if len(texts) == 1 else _BATCH_SEP.join(texts)
        try:
            joined = self._call_google_translator(payload, source_lang, target_lang)
        except TranslationNetworkError as exc:
            msg = str(exc)
            if "429" in msg or "TooManyRequests" in msg or "Too Many Requests" in msg:
                raise _ProviderRateLimitError(msg) from exc
            raise
        parts = _split_batch_response(joined, len(texts), texts)
        if parts is None:
            raise _BatchMismatchError("deep_google separator count mismatch")
        return parts

    def _invoke_provider_batch(
        self,
        provider: str,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        if provider == "clients5":
            return self._batch_clients5(texts, source_lang, target_lang)
        if provider == "google_at":
            return self._batch_single_endpoint(
                "https://translate.google.com/translate_a/single",
                "at",
                texts,
                source_lang,
                target_lang,
            )
        if provider == "google_gtx":
            return self._batch_single_endpoint(
                "https://translate.googleapis.com/translate_a/single",
                "gtx",
                texts,
                source_lang,
                target_lang,
            )
        if provider == "deep_google":
            return self._batch_deep_google(texts, source_lang, target_lang)
        raise TranslationNetworkError(f"Unknown translation provider: {provider}")

    def _translate_remote_batch(
        self,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        """Translate uncached texts using cooldown-aware multi-provider batch failover."""
        if not texts:
            return []

        with self._remote_lock:
            now = time.monotonic()
            candidates = [
                p
                for p in self._PROVIDER_ORDER
                if now >= self._provider_cooldown_until.get(p, 0.0)
            ]
            if not candidates:
                earliest = min(
                    self._PROVIDER_ORDER,
                    key=lambda p: self._provider_cooldown_until.get(p, 0.0),
                )
                candidates = [earliest]

            last_error: Exception | None = None
            for provider in candidates:
                self._pace_remote_request()
                try:
                    results = self._invoke_provider_batch(
                        provider, texts, source_lang, target_lang
                    )
                    self._provider_cooldown_until.pop(provider, None)
                    return results
                except _BatchMismatchError as exc:
                    last_error = exc
                    if 1 < len(texts) <= 6:
                        try:
                            seq_results: list[str] = []
                            for item in texts:
                                self._pace_remote_request()
                                seq_results.append(
                                    self._invoke_provider_batch(
                                        provider, [item], source_lang, target_lang
                                    )[0]
                                )
                            self._provider_cooldown_until.pop(provider, None)
                            return seq_results
                        except _ProviderRateLimitError as rl_exc:
                            last_error = rl_exc
                            self._provider_cooldown_until[provider] = (
                                time.monotonic() + 20.0
                            )
                        except Exception as seq_exc:
                            last_error = seq_exc
                            self._provider_cooldown_until[provider] = (
                                time.monotonic() + 6.0
                            )
                except _ProviderRateLimitError as exc:
                    last_error = exc
                    self._provider_cooldown_until[provider] = time.monotonic() + 20.0
                except Exception as exc:
                    last_error = exc
                    self._provider_cooldown_until[provider] = time.monotonic() + 6.0

            if isinstance(last_error, TranslationNetworkError):
                raise last_error
            raise TranslationNetworkError(str(last_error or "All providers failed"))

    def _translate_remote_single(
        self,
        normalized: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        """Translate a single text block using the multi-provider failover chain."""
        return self._translate_remote_batch([normalized], source_lang, target_lang)[0]

    def _lookup_unlocked(
        self,
        source_lang: str,
        target_lang: str,
        normalized: str,
        glossary_hash: str = "off",
    ) -> str | None:
        """Lookup order: 1) Hot RAM LRU -> 2) SQLite exact key -> 3) Bounded RAM fuzzy."""
        ram_key = (glossary_hash, source_lang, target_lang, normalized)
        cached = self._cache.get(ram_key)
        if cached is not None:
            self._cache.move_to_end(ram_key)
            return cached

        if self._db_conn is not None:
            db_key = self._make_cache_key(
                source_lang, target_lang, normalized, glossary_hash
            )
            try:
                row = self._db_conn.execute(
                    "SELECT translated_text, last_used FROM translations WHERE cache_key = ?;",
                    (db_key,),
                ).fetchone()
            except sqlite3.Error:
                row = None
            if row is not None:
                translated, row_ts = str(row[0]), int(row[1])
                self._put_ram_unlocked(ram_key, translated)
                now = int(time.time())
                if now - row_ts > self._touch_min_age_seconds:
                    self._pending_touch[db_key] = now
                    if len(self._pending_touch) >= 20:
                        self._flush_pending_touches_unlocked()
                return translated

        if self._max_fuzzy_scan > 0 and len(normalized) >= 8 and self._cache:
            max_len_diff = max(
                4, int(len(normalized) * (1.0 - self._fuzzy_threshold) * 2.0)
            )
            for (k_gloss, k_src, k_tgt, k_norm), k_trans in itertools.islice(
                reversed(self._cache.items()), self._max_fuzzy_scan
            ):
                if (
                    k_gloss != glossary_hash
                    or k_src != source_lang
                    or k_tgt != target_lang
                ):
                    continue
                if abs(len(k_norm) - len(normalized)) > max_len_diff:
                    continue
                if _NUM_SEQ_RE.findall(normalized) != _NUM_SEQ_RE.findall(k_norm):
                    continue
                if SequenceMatcher(None, normalized, k_norm).ratio() >= self._fuzzy_threshold:
                    return k_trans

        return None

    def _store_cache_entries(
        self,
        source_lang: str,
        target_lang: str,
        pairs: list[tuple[str, str]],
        glossary_hash: str | None = None,
    ) -> None:
        valid = [
            (norm, trans.strip())
            for norm, trans in pairs
            if norm and self._is_valid_cached_translation(trans)
        ]
        if not valid:
            return

        effective_hash = (
            self.glossary_version_hash(target_lang)
            if glossary_hash is None
            else glossary_hash
        )
        with self._lock:
            now = int(time.time())
            db_rows: list[tuple[str, str, str, str, str, int]] = []
            for normalized, translated in valid:
                self._put_ram_unlocked(
                    (effective_hash, source_lang, target_lang, normalized), translated
                )
                if self._db_conn is not None:
                    db_key = self._make_cache_key(
                        source_lang, target_lang, normalized, effective_hash
                    )
                    self._pending_touch.pop(db_key, None)
                    db_rows.append(
                        (db_key, source_lang, target_lang, normalized, translated, now)
                    )

            if self._db_conn is not None and db_rows:
                try:
                    self._db_conn.executemany(
                        """
                        INSERT OR REPLACE INTO translations
                            (cache_key, src_lang, tgt_lang, source_text, translated_text, last_used)
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        db_rows,
                    )
                    if self._pending_touch:
                        touch_rows = [(ts, key) for key, ts in self._pending_touch.items()]
                        self._db_conn.executemany(
                            "UPDATE translations SET last_used = ? WHERE cache_key = ?;",
                            touch_rows,
                        )
                        self._pending_touch.clear()
                    self._db_conn.commit()
                    self._writes_since_prune += len(db_rows)
                    self._prune_sqlite_unlocked(force=False)
                except sqlite3.Error:
                    pass

    def translate(
        self,
        text: str,
        source_lang: str = "auto",
        target_lang: str = "vi",
        translate_character_names: bool | None = None,
    ) -> tuple[str, bool]:
        """Translate text using 2-tier cache (RAM + SQLite) + glossary protection; returns (result, cache_hit)."""
        normalized = self.normalize_text(text)
        if not normalized:
            return "", True

        if source_lang != "auto" and source_lang == target_lang:
            return normalized, True

        glossary = self._glossary
        char_on = (
            self.translate_character_names()
            if translate_character_names is None
            else bool(translate_character_names)
        )
        gloss_hash = self.glossary_version_hash(
            target_lang,
            source_lang=source_lang,
            text=normalized,
            translate_character_names=char_on,
        )

        with self._lock:
            hit = self._lookup_unlocked(
                source_lang, target_lang, normalized, glossary_hash=gloss_hash
            )
            if hit is not None:
                return hit, True

        gmap: list[tuple[str, str]] = []
        payload_text = normalized
        if glossary is not None and gloss_hash != "off":
            payload_text, gmap = glossary.protect_text(
                normalized,
                translate_character_names=char_on,
                source_lang=source_lang,
            )

        translated = self._translate_remote_single(
            payload_text, source_lang, target_lang
        )
        if not translated:
            return normalized, False

        if gmap and glossary is not None:
            translated = glossary.restore_text(translated, gmap)

        self._store_cache_entries(
            source_lang,
            target_lang,
            [(normalized, translated)],
            glossary_hash=gloss_hash,
        )
        return translated, False

    def lookup_many_cached(
        self,
        texts: list[str],
        source_lang: str = "auto",
        target_lang: str = "vi",
        translate_character_names: bool | None = None,
    ) -> tuple[list[str | None], bool]:
        """Fast 2-tier cache lookup without network calls; returns (outputs, all_hit)."""
        if not texts:
            return [], True

        normalized_list = [self.normalize_text(t) for t in texts]
        char_on = (
            self.translate_character_names()
            if translate_character_names is None
            else bool(translate_character_names)
        )
        results: list[str | None] = []
        all_hit = True

        with self._lock:
            for norm in normalized_list:
                if not norm:
                    results.append("")
                elif source_lang != "auto" and source_lang == target_lang:
                    results.append(norm)
                else:
                    gloss_hash = self.glossary_version_hash(
                        target_lang,
                        source_lang=source_lang,
                        text=norm,
                        translate_character_names=char_on,
                    )
                    hit = self._lookup_unlocked(
                        source_lang, target_lang, norm, glossary_hash=gloss_hash
                    )
                    results.append(hit)
                    if hit is None:
                        all_hit = False

        return results, all_hit

    def translate_many(
        self,
        texts: list[str],
        source_lang: str = "auto",
        target_lang: str = "vi",
        translate_character_names: bool | None = None,
    ) -> list[str]:
        """Translate multiple text blocks using 2-tier cache + glossary + single batched HTTP call."""
        if not texts:
            return []

        normalized_list = [self.normalize_text(t) for t in texts]
        resolved: dict[str, str] = {}
        uncached_ordered: list[tuple[str, str]] = []
        seen_uncached: set[str] = set()

        glossary = self._glossary
        char_on = (
            self.translate_character_names()
            if translate_character_names is None
            else bool(translate_character_names)
        )

        with self._lock:
            for norm in normalized_list:
                if not norm:
                    resolved[norm] = ""
                    continue
                if source_lang != "auto" and source_lang == target_lang:
                    resolved[norm] = norm
                    continue
                gloss_hash = self.glossary_version_hash(
                    target_lang,
                    source_lang=source_lang,
                    text=norm,
                    translate_character_names=char_on,
                )
                hit = self._lookup_unlocked(
                    source_lang, target_lang, norm, glossary_hash=gloss_hash
                )
                if hit is not None:
                    resolved[norm] = hit
                elif norm not in seen_uncached:
                    seen_uncached.add(norm)
                    uncached_ordered.append((norm, gloss_hash))

        if uncached_ordered:
            protected_payloads: list[str] = []
            mappings: list[list[tuple[str, str]]] = []
            for norm, item_hash in uncached_ordered:
                if glossary is not None and item_hash != "off":
                    prot, gmap = glossary.protect_text(
                        norm,
                        translate_character_names=char_on,
                        source_lang=source_lang,
                    )
                    protected_payloads.append(prot)
                    mappings.append(gmap)
                else:
                    protected_payloads.append(norm)
                    mappings.append([])

            raw_translated = self._translate_remote_batch(
                protected_payloads, source_lang, target_lang
            )
            pairs_by_hash: dict[str, list[tuple[str, str]]] = {}
            for (norm, item_hash), trans_item, gmap in zip(
                uncached_ordered, raw_translated, mappings
            ):
                final_trans = (
                    glossary.restore_text(trans_item, gmap)
                    if gmap and glossary is not None
                    else trans_item
                )
                pairs_by_hash.setdefault(item_hash, []).append((norm, final_trans))
                resolved[norm] = final_trans

            for item_hash, group_pairs in pairs_by_hash.items():
                self._store_cache_entries(
                    source_lang, target_lang, group_pairs, glossary_hash=item_hash
                )

        return [resolved.get(norm, norm) for norm in normalized_list]


_SENTENCE_END_CHARS: tuple[str, ...] = (
    ".",
    "!",
    "?",
    "…",
    '"',
    "”",
    "’",
    "'",
    ")",
    "]",
    "。",
    "！",
    "？",
    "」",
    "』",
    "）",
)


def looks_complete_sentence(text: str) -> bool:
    """Return True when OCR text ends with sentence-closing punctuation (safe for 1-pass confirm)."""
    clean = (text or "").strip()
    if not clean:
        return False
    return clean.endswith(_SENTENCE_END_CHARS)


def needs_new_translation(
    confirmed_text: str,
    reference_text: str,
    same_config: bool,
    similarity_threshold: float = 0.94,
) -> bool:
    """Return True when dialogue grew, differs (>=6%), or config changed."""
    if not same_config or not reference_text:
        return True
    if len(confirmed_text) - len(reference_text) >= 3:
        return True
    return TranslatorService.is_significantly_different(
        confirmed_text, reference_text, threshold=similarity_threshold
    )


def is_major_dialogue_change(
    new_text: str,
    prev_text: str,
    similarity_threshold: float = 0.65,
) -> bool:
    """Return True when dialogue switched to a genuinely new line (not typewriter growth)."""
    new_c = TranslatorService.normalize_text(new_text)
    prev_c = TranslatorService.normalize_text(prev_text)
    if not prev_c or not new_c:
        return False
    prefix_len = max(4, len(prev_c) - 2)
    if (
        len(new_c) >= len(prev_c)
        and new_c.casefold().startswith(prev_c[:prefix_len].casefold())
    ):
        return False
    return TranslatorService.similarity_ratio(new_c, prev_c) < similarity_threshold


def should_confirm_dialogue(
    curr_text: str,
    pending_text: str,
    pending_age_seconds: float,
    max_pending_seconds: float = 0.28,
    stability_threshold: float = 0.94,
) -> bool:
    """Decide whether newly OCR'd dialogue is ready to translate (bounded debounce)."""
    if not curr_text:
        return False
    if looks_complete_sentence(curr_text):
        return True
    if pending_text:
        if (
            TranslatorService.similarity_ratio(curr_text, pending_text)
            >= stability_threshold
        ):
            return True
        if pending_age_seconds >= max_pending_seconds:
            return True
    return False


def decide_ocr_scan(
    *,
    has_anchor: bool,
    frame_changed_from_anchor: bool,
    since_last_ocr: float,
    has_pending: bool,
    empty_streak: int,
    has_active_text: bool,
    retry_due: bool,
    fast_interval: float = 0.12,
    idle_heartbeat: float = 0.30,
    steady_min_interval: float = 0.28,
    steady_heartbeat: float = 0.40,
) -> bool:
    """Adaptive Story/Cutscene scan scheduler preventing drift blindness and stale overlays."""
    if not has_anchor:
        return True
    if retry_due:
        return since_last_ocr >= fast_interval
    if has_pending or empty_streak == 1:
        return since_last_ocr >= fast_interval
    if not has_active_text:
        if frame_changed_from_anchor and since_last_ocr >= fast_interval:
            return True
        return since_last_ocr >= idle_heartbeat
    if since_last_ocr < steady_min_interval:
        return False
    return frame_changed_from_anchor or since_last_ocr >= steady_heartbeat


class TranslationWorker(QThread):
    """Adaptive Story/Cutscene loop performing anchor-based diffing, periodic OCR & async HTTP translation."""

    overlay_updated = pyqtSignal(list)
    status_changed = pyqtSignal(str, str)

    def __init__(
        self,
        ocr_engine: OCREngine | None = None,
        translator: TranslatorService | None = None,
        interval_seconds: float = 0.08,
        frame_provider=None,
        parent=None,
        *,
        fast_interval: float = 0.12,
        idle_heartbeat: float = 0.30,
        steady_min_interval: float = 0.28,
        steady_heartbeat: float = 0.40,
        max_pending_seconds: float = 0.28,
    ) -> None:
        super().__init__(parent)
        self._ocr_engine = ocr_engine or OCREngine()
        self._translator = translator or TranslatorService(
            max_cache_size=1000, timeout_seconds=5.0, min_request_interval=0.08
        )
        self._interval = max(0.04, float(interval_seconds))
        self._fast_interval = max(0.06, float(fast_interval))
        self._idle_heartbeat = max(self._fast_interval, float(idle_heartbeat))
        self._steady_min_interval = max(0.08, float(steady_min_interval))
        self._steady_heartbeat = max(self._steady_min_interval, float(steady_heartbeat))
        self._max_pending_seconds = max(0.12, float(max_pending_seconds))
        self._frame_provider = frame_provider

        self._lock = threading.Lock()
        self._ocr_busy_lock = threading.Lock()
        self._source: MonitorInfo | WindowInfo | None = None
        self._rois: list[tuple[int, int, int, int]] = []
        self._exclude_rois: list[tuple[int, int, int, int]] = []
        self._source_lang = "auto"
        self._target_lang = "vi"
        self._ignore_keywords: list[str] = []
        self._translate_speaker = False
        self._active = False
        self._running = False
        self._reset_requested = True
        self._force_retranslate = False
        self._active_gen = 0
        self._frame_size: tuple[int, int] = (0, 0)
        self._max_stream_height: int | None = None

    def set_max_stream_height(self, max_height: int | None) -> None:
        """Synchronize target stream max height for fallback capture and scaling."""
        clean_h = int(max_height) if max_height is not None else None
        with self._lock:
            if clean_h != self._max_stream_height:
                self._max_stream_height = clean_h
                self._reset_requested = True
                self._active_gen += 1

    def set_frame_size(self, width: int, height: int) -> None:
        """Store full captured frame size for position-band classification."""
        size = (max(0, int(width)), max(0, int(height)))
        with self._lock:
            if size != self._frame_size:
                self._frame_size = size
                self._reset_requested = True

    def set_source(self, source: MonitorInfo | WindowInfo | None) -> None:
        with self._lock:
            self._source = source
            self._reset_requested = True
            self._active_gen += 1

    def set_monitor(self, monitor: MonitorInfo | None) -> None:
        self.set_source(monitor)

    def set_rois(self, rois: list[tuple[int, int, int, int]]) -> None:
        with self._lock:
            self._rois = [
                (int(x), int(y), int(w), int(h))
                for (x, y, w, h) in (rois or [])
                if int(w) >= 5 and int(h) >= 5
            ]
            self._reset_requested = True
            self._active_gen += 1

    def set_roi(self, roi: tuple[int, int, int, int] | None) -> None:
        self.set_rois([roi] if roi is not None else [])

    def set_exclude_rois(self, rois: list[tuple[int, int, int, int]]) -> None:
        with self._lock:
            self._exclude_rois = [
                (int(x), int(y), int(w), int(h))
                for (x, y, w, h) in (rois or [])
                if int(w) > 0 and int(h) > 0
            ]
            self._reset_requested = True
            self._active_gen += 1

    def set_languages(self, source_lang: str, target_lang: str) -> None:
        with self._lock:
            self._source_lang = source_lang
            self._target_lang = target_lang
            self._reset_requested = True
            self._active_gen += 1

    def set_ignore_keywords(self, keywords: list[str]) -> None:
        with self._lock:
            self._ignore_keywords = [
                " ".join(k.split()).strip() for k in keywords if k.strip()
            ]
            self._reset_requested = True
            self._active_gen += 1

    def set_translate_speaker(self, enabled: bool) -> None:
        with self._lock:
            self._translate_speaker = bool(enabled)
            self._reset_requested = True
            self._active_gen += 1
        self._translator.set_translate_character_names(bool(enabled))

    def set_active(self, active: bool) -> None:
        with self._lock:
            self._active = active
            if active:
                self._reset_requested = True
            else:
                self._active_gen += 1

    def request_retranslate(self) -> None:
        """Force re-evaluation of current visible dialogue (e.g. after glossary sync/toggle)."""
        with self._lock:
            self._reset_requested = True
            self._force_retranslate = True
            self._active_gen += 1

    def stop(self) -> None:
        self._running = False
        with self._lock:
            self._active_gen += 1
        self.wait(3000)

    def _sleep_interruptible(self, total_seconds: float) -> None:
        end_at = time.perf_counter() + total_seconds
        while self._running:
            remaining = end_at - time.perf_counter()
            if remaining <= 0:
                break
            time.sleep(min(0.04, remaining))

    @staticmethod
    def _preprocess_gray(roi_bgr: np.ndarray) -> np.ndarray:
        """Downscale + grayscale + GaussianBlur to ignore small background motion noise."""
        h, w = roi_bgr.shape[:2]
        if w > 480:
            new_h = max(1, int(round(h * (480.0 / float(w)))))
            small = cv2.resize(roi_bgr, (480, new_h), interpolation=cv2.INTER_AREA)
        else:
            small = roi_bgr
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(gray, (5, 5), 0)

    @staticmethod
    def _is_frame_changed(
        anchor_gray: np.ndarray | None,
        curr_gray: np.ndarray,
        mean_threshold: float = 2.5,
        pixel_threshold: int = 16,
        ratio_threshold: float = 0.008,
    ) -> bool:
        """Return True when ROI changed noticeably relative to the last OCR anchor frame."""
        if anchor_gray is None or anchor_gray.shape != curr_gray.shape:
            return True
        diff = cv2.absdiff(curr_gray, anchor_gray)
        if float(np.mean(diff)) >= mean_threshold:
            return True
        changed_ratio = float(np.count_nonzero(diff > pixel_threshold)) / float(diff.size)
        return changed_ratio >= ratio_threshold

    @staticmethod
    def _mask_outside_rois(
        bbox_bgr: np.ndarray,
        bx: int,
        by: int,
        rois: list[tuple[int, int, int, int]],
    ) -> np.ndarray:
        """Zero out regions outside selected ROIs inside a multi-ROI bounding box."""
        if len(rois) <= 1 or bbox_bgr is None or bbox_bgr.size == 0:
            return bbox_bgr
        h, w = bbox_bgr.shape[:2]
        masked = np.zeros_like(bbox_bgr)
        for rx, ry, rw, rh in rois:
            lx1 = max(0, int(rx) - bx)
            ly1 = max(0, int(ry) - by)
            lx2 = min(w, int(rx + rw) - bx)
            ly2 = min(h, int(ry + rh) - by)
            if lx2 > lx1 and ly2 > ly1:
                masked[ly1:ly2, lx1:lx2] = bbox_bgr[ly1:ly2, lx1:lx2]
        return masked

    @staticmethod
    def _apply_exclusion_masks(
        roi_bgr: np.ndarray,
        rx: int,
        ry: int,
        exclude_rois: list[tuple[int, int, int, int]],
    ) -> np.ndarray:
        """Mask out user-defined exclusion zones before frame diffing and OCR."""
        if not exclude_rois or roi_bgr is None or roi_bgr.size == 0:
            return roi_bgr
        h, w = roi_bgr.shape[:2]
        masked: np.ndarray | None = None
        for ex, ey, ew, eh in exclude_rois:
            lx1 = max(0, int(ex) - rx)
            ly1 = max(0, int(ey) - ry)
            lx2 = min(w, int(ex + ew) - rx)
            ly2 = min(h, int(ey + eh) - ry)
            if lx2 > lx1 and ly2 > ly1:
                if masked is None:
                    masked = roi_bgr.copy()
                masked[ly1:ly2, lx1:lx2] = 0
        return masked if masked is not None else roi_bgr

    @staticmethod
    def _is_block_excluded(
        blk: TextBlock,
        rx: int,
        ry: int,
        exclude_rois: list[tuple[int, int, int, int]],
    ) -> bool:
        """Return True when a detected block lies inside any exclusion zone."""
        if not exclude_rois:
            return False
        bx1 = rx + blk.x
        by1 = ry + blk.y
        bx2 = bx1 + blk.w
        by2 = by1 + blk.h
        cx = bx1 + blk.w / 2.0
        cy = by1 + blk.h / 2.0
        b_area = max(1.0, float(blk.w * blk.h))
        for ex, ey, ew, eh in exclude_rois:
            if ex <= cx <= ex + ew and ey <= cy <= ey + eh:
                return True
            ix1 = max(bx1, ex)
            iy1 = max(by1, ey)
            ix2 = min(bx2, ex + ew)
            iy2 = min(by2, ey + eh)
            if ix2 > ix1 and iy2 > iy1:
                if (float(ix2 - ix1) * float(iy2 - iy1)) / b_area >= 0.35:
                    return True
        return False

    @staticmethod
    def _build_translated_blocks(
        kept_blocks: list[TextBlock],
        batch_outputs: list[str],
        dialogue_jobs: list[tuple[int, list[tuple[str, str]]]],
        speaker_jobs: list[tuple[int, list[tuple[str, str]]]],
        rx: int,
        ry: int,
    ) -> list[TextBlock]:
        translated_blocks: list[TextBlock] = []
        for idx, blk in enumerate(kept_blocks):
            d_idx, d_map = dialogue_jobs[idx]
            trans_dlg = (
                restore_keywords(batch_outputs[d_idx], d_map) if d_idx >= 0 else ""
            )

            s_idx, s_map = speaker_jobs[idx]
            if s_idx >= 0:
                trans_spk = restore_keywords(batch_outputs[s_idx], s_map)
            else:
                trans_spk = blk.speaker

            shifted = blk.offset(rx, ry)
            translated_blocks.append(
                replace(
                    shifted,
                    translated_text=trans_dlg,
                    translated_speaker=trans_spk,
                )
            )
        return translated_blocks

    def run(self) -> None:
        self._running = True
        # Warm up RapidOCR ONNX models in background so first dialogue translates immediately.
        threading.Thread(target=self._ocr_engine.initialize, daemon=True).start()

        anchor_gray: np.ndarray | None = None
        last_ocr_ts = 0.0
        pending_text = ""
        pending_blocks: list[TextBlock] = []
        pending_since = 0.0
        empty_streak = 0

        state_lock = threading.Lock()
        last_dispatched_text = ""
        last_config_sig: tuple[
            str,
            str,
            tuple[str, ...],
            bool,
            tuple[tuple[int, int, int, int], ...],
            tuple[tuple[int, int, int, int], ...],
            str,
        ] = ("", "", (), False, (), (), "")
        last_status: tuple[str, str] = ("", "")
        retry_after = 0.0
        backoff_seconds = 0.6
        had_network_error = False
        http_busy = False

        job_cond = threading.Condition()
        latest_job: tuple | None = None
        http_stop = False

        def is_http_busy() -> bool:
            with job_cond:
                if latest_job is not None:
                    return True
                with state_lock:
                    return http_busy

        def emit_status(code: str, kind: str) -> None:
            nonlocal last_status
            with state_lock:
                state = (code, kind)
                if state != last_status:
                    last_status = state
                    self.status_changed.emit(code, kind)

        def is_job_current(job_gen: int) -> bool:
            if not self._running:
                return False
            with self._lock:
                return self._active and job_gen == self._active_gen

        def _http_loop() -> None:
            nonlocal latest_job, retry_after, backoff_seconds, last_dispatched_text, http_busy, had_network_error
            while True:
                with job_cond:
                    while latest_job is None and not http_stop:
                        job_cond.wait(timeout=0.5)
                    if http_stop:
                        return
                    with state_lock:
                        http_busy = True
                    job = latest_job
                    latest_job = None

                (
                    job_gen,
                    batch_inputs,
                    kept_blocks,
                    dialogue_jobs,
                    speaker_jobs,
                    job_rx,
                    job_ry,
                    job_src_lang,
                    job_tgt_lang,
                    job_translate_speaker,
                ) = job
                try:
                    if not is_job_current(job_gen):
                        continue
                    try:
                        batch_outputs = self._translator.translate_many(
                            batch_inputs,
                            source_lang=job_src_lang,
                            target_lang=job_tgt_lang,
                            translate_character_names=job_translate_speaker,
                        )
                        if not is_job_current(job_gen):
                            continue

                        translated_blocks = self._build_translated_blocks(
                            kept_blocks,
                            batch_outputs,
                            dialogue_jobs,
                            speaker_jobs,
                            job_rx,
                            job_ry,
                        )
                        with state_lock:
                            retry_after = 0.0
                            backoff_seconds = 0.6
                            had_network_error = False
                        if is_job_current(job_gen):
                            self.overlay_updated.emit(translated_blocks)
                            emit_status("active", "active")
                    except TranslationNetworkError:
                        if not is_job_current(job_gen):
                            continue
                        with state_lock:
                            last_dispatched_text = ""
                            had_network_error = True
                            retry_after = time.perf_counter() + backoff_seconds
                            backoff_seconds = min(3.5, backoff_seconds * 1.8)
                        emit_status("network_error", "error")
                finally:
                    with state_lock:
                        http_busy = False

        http_thread = threading.Thread(
            target=_http_loop, name="TranslateHTTP", daemon=True
        )
        http_thread.start()

        try:
            with mss.MSS() as sct:
                while self._running:
                    tick_start = time.perf_counter()

                    with self._lock:
                        active = self._active
                        source = self._source
                        rois = list(self._rois)
                        exclude_rois = list(self._exclude_rois)
                        src_lang = self._source_lang
                        tgt_lang = self._target_lang
                        ignore_keywords = list(self._ignore_keywords)
                        translate_speaker = self._translate_speaker
                        reset_needed = self._reset_requested
                        self._reset_requested = False
                        force_retrans = self._force_retranslate
                        self._force_retranslate = False
                        frame_h = int(self._frame_size[1])
                        max_stream_height = self._max_stream_height

                    glossary_hash = self._translator.glossary_version_hash(
                        tgt_lang,
                        source_lang=src_lang,
                        translate_character_names=translate_speaker,
                    )
                    config_sig = (
                        src_lang,
                        tgt_lang,
                        tuple(ignore_keywords),
                        translate_speaker,
                        tuple(rois),
                        tuple(exclude_rois),
                        glossary_hash,
                    )

                    if reset_needed:
                        anchor_gray = None
                        last_ocr_ts = 0.0
                        pending_text = ""
                        pending_blocks = []
                        pending_since = 0.0
                        empty_streak = 0
                        with state_lock:
                            retry_after = 0.0
                            backoff_seconds = 0.6
                            had_network_error = False
                            if force_retrans or config_sig != last_config_sig:
                                last_dispatched_text = ""

                    if not active or source is None or not rois:
                        self._sleep_interruptible(0.06)
                        continue

                    bx = min(r[0] for r in rois)
                    by = min(r[1] for r in rois)
                    bx2 = max(r[0] + r[2] for r in rois)
                    by2 = max(r[1] + r[3] for r in rois)
                    bw = max(1, bx2 - bx)
                    bh = max(1, by2 - by)
                    if bw < 5 or bh < 5:
                        self._sleep_interruptible(0.06)
                        continue
                    bbox = (bx, by, bw, bh)
                    rx, ry, rw, rh = bbox
                    if frame_h <= 0:
                        frame_h = int(
                            cap_stream_dimensions(
                                source.width, source.height, max_height=max_stream_height
                            )[1]
                        )

                    try:
                        roi_bgr = (
                            self._frame_provider(source, bbox)
                            if self._frame_provider is not None
                            else None
                        )
                        if roi_bgr is None:
                            if isinstance(source, MonitorInfo):
                                sw, sh = cap_stream_dimensions(
                                    source.width,
                                    source.height,
                                    max_height=max_stream_height,
                                )
                                if (
                                    (sw, sh) != (source.width, source.height)
                                    and sw > 0
                                    and sh > 0
                                ):
                                    import cv2 as _cv2

                                    sx = source.width / float(sw)
                                    sy = source.height / float(sh)
                                    px = max(
                                        0, min(source.width - 1, int(round(rx * sx)))
                                    )
                                    py = max(
                                        0, min(source.height - 1, int(round(ry * sy)))
                                    )
                                    pw = max(
                                        1, min(source.width - px, int(round(rw * sx)))
                                    )
                                    ph = max(
                                        1, min(source.height - py, int(round(rh * sy)))
                                    )
                                    raw = sct.grab(source.roi_to_mss_dict(px, py, pw, ph))
                                    phys_bgr = np.ascontiguousarray(np.asarray(raw)[:, :, :3])
                                    roi_bgr = _cv2.resize(
                                        phys_bgr,
                                        (rw, rh),
                                        interpolation=_cv2.INTER_AREA,
                                    )
                                else:
                                    raw = sct.grab(source.roi_to_mss_dict(rx, ry, rw, rh))
                                    # mss returns BGRA; slice to contiguous BGR for OpenCV & RapidOCR.
                                    roi_bgr = np.ascontiguousarray(np.asarray(raw)[:, :, :3])
                            else:
                                full_bgr = grab_window_bgr(
                                    source.hwnd, max_height=max_stream_height
                                )
                                if full_bgr is None:
                                    emit_status("window_unavailable", "error")
                                    self._sleep_interruptible(self._interval)
                                    continue
                                fh, fw = full_bgr.shape[:2]
                                cx = max(0, min(fw - 1, int(rx)))
                                cy = max(0, min(fh - 1, int(ry)))
                                cw = max(1, min(fw - cx, int(rw)))
                                ch = max(1, min(fh - cy, int(rh)))
                                roi_bgr = np.ascontiguousarray(
                                    full_bgr[cy : cy + ch, cx : cx + cw]
                                )
                    except Exception:
                        emit_status("roi_error", "error")
                        self._sleep_interruptible(self._interval)
                        continue

                    roi_bgr = self._mask_outside_rois(roi_bgr, bx, by, rois)
                    roi_bgr = self._apply_exclusion_masks(roi_bgr, bx, by, exclude_rois)
                    curr_gray = self._preprocess_gray(roi_bgr)

                    now_ts = time.perf_counter()
                    with state_lock:
                        cur_retry_after = retry_after
                        is_net_err = had_network_error
                        has_active_text = bool(last_dispatched_text)
                        retry_due = is_net_err and now_ts >= cur_retry_after
                        waiting_retry_backoff = (
                            is_net_err
                            and now_ts < cur_retry_after
                            and bool(pending_blocks)
                        )

                    if waiting_retry_backoff:
                        should_scan = False
                    else:
                        has_anchor = (
                            anchor_gray is not None and anchor_gray.shape == curr_gray.shape
                        )
                        frame_changed = (
                            True
                            if not has_anchor
                            else self._is_frame_changed(anchor_gray, curr_gray)
                        )
                        since_last_ocr = (
                            (now_ts - last_ocr_ts) if last_ocr_ts > 0.0 else 999.0
                        )
                        should_scan = decide_ocr_scan(
                            has_anchor=has_anchor,
                            frame_changed_from_anchor=frame_changed,
                            since_last_ocr=since_last_ocr,
                            has_pending=bool(pending_blocks),
                            empty_streak=empty_streak,
                            has_active_text=has_active_text,
                            retry_due=retry_due,
                            fast_interval=self._fast_interval,
                            idle_heartbeat=self._idle_heartbeat,
                            steady_min_interval=self._steady_min_interval,
                            steady_heartbeat=self._steady_heartbeat,
                        )

                    confirmed_blocks: list[TextBlock] | None = None
                    confirmed_text = ""

                    if not should_scan:
                        with state_lock:
                            err_active = last_status[1] == "error"
                            net_err_active = had_network_error
                        if err_active and not is_http_busy() and not net_err_active:
                            emit_status("active", "active")
                        elapsed = time.perf_counter() - tick_start
                        self._sleep_interruptible(max(0.02, self._interval - elapsed))
                        continue

                    if not self._ocr_busy_lock.acquire(blocking=False):
                        self._sleep_interruptible(self._interval)
                        continue
                    try:
                        if not is_http_busy():
                            emit_status("scanning", "scanning")
                        try:
                            blocks = []
                            b_h_img, b_w_img = roi_bgr.shape[:2]
                            for rx_i, ry_i, rw_i, rh_i in rois:
                                if len(rois) == 1 and (rx_i, ry_i, rw_i, rh_i) == bbox:
                                    sub_bgr = roi_bgr
                                else:
                                    lx1 = max(0, int(rx_i) - bx)
                                    ly1 = max(0, int(ry_i) - by)
                                    lx2 = min(b_w_img, lx1 + int(rw_i))
                                    ly2 = min(b_h_img, ly1 + int(rh_i))
                                    if lx2 <= lx1 or ly2 <= ly1:
                                        continue
                                    sub_bgr = np.ascontiguousarray(roi_bgr[ly1:ly2, lx1:lx2])
                                sub_blocks = self._ocr_engine.detect_and_group(
                                    sub_bgr,
                                    frame_height=frame_h if frame_h > 0 else None,
                                    y_offset=ry_i,
                                    exclude_rois=exclude_rois,
                                    x_offset=rx_i,
                                )
                                if exclude_rois and sub_blocks:
                                    sub_blocks = [
                                        b
                                        for b in sub_blocks
                                        if not self._is_block_excluded(
                                            b, rx_i, ry_i, exclude_rois
                                        )
                                    ]
                                blocks.extend(b.offset(rx_i, ry_i) for b in sub_blocks)
                            blocks.sort(key=lambda b: (b.y, b.x))
                        except Exception:
                            blocks = []
                    finally:
                        self._ocr_busy_lock.release()

                    # Update anchor ONLY after an actual OCR pass to prevent fade-in/typewriter drift blindness.
                    anchor_gray = curr_gray
                    last_ocr_ts = time.perf_counter()

                    curr_text = TranslatorService.normalize_text(
                        " ".join(b.text for b in blocks)
                    )

                    if not curr_text:
                        empty_streak += 1
                        pending_text = ""
                        pending_blocks = []
                        pending_since = 0.0
                        if empty_streak >= 2:
                            cleared_empty = False
                            with self._lock:
                                self._active_gen += 1
                            with job_cond:
                                latest_job = None
                            with state_lock:
                                had_network_error = False
                                retry_after = 0.0
                                backoff_seconds = 0.6
                                if last_dispatched_text:
                                    last_dispatched_text = ""
                                    cleared_empty = True
                            if cleared_empty:
                                self.overlay_updated.emit([])
                        if not is_http_busy():
                            emit_status("active", "active")
                        elapsed = time.perf_counter() - tick_start
                        self._sleep_interruptible(max(0.02, self._interval - elapsed))
                        continue

                    empty_streak = 0
                    ocr_done_ts = time.perf_counter()
                    if not pending_text or is_major_dialogue_change(curr_text, pending_text):
                        pending_since = ocr_done_ts
                    pending_age = max(0.0, ocr_done_ts - pending_since) if pending_since > 0.0 else 0.0

                    if should_confirm_dialogue(
                        curr_text,
                        pending_text,
                        pending_age,
                        max_pending_seconds=self._max_pending_seconds,
                    ):
                        pending_text = ""
                        pending_blocks = []
                        pending_since = 0.0
                        confirmed_blocks = blocks
                        confirmed_text = curr_text
                    else:
                        # Short bounded typewriter/fade-in guard; heartbeat will confirm within max_pending_seconds.
                        pending_text = curr_text
                        pending_blocks = blocks
                        clear_stale_for_new_line = False
                        with state_lock:
                            if last_dispatched_text and is_major_dialogue_change(
                                curr_text, last_dispatched_text
                            ):
                                last_dispatched_text = ""
                                clear_stale_for_new_line = True
                        if clear_stale_for_new_line:
                            with self._lock:
                                self._active_gen += 1
                            with job_cond:
                                latest_job = None
                            self.overlay_updated.emit([])
                        if not is_http_busy():
                            emit_status("active", "active")
                        elapsed = time.perf_counter() - tick_start
                        self._sleep_interruptible(max(0.02, self._interval - elapsed))
                        continue

                    if confirmed_blocks is not None and confirmed_text:
                        with state_lock:
                            cur_retry_after = retry_after
                            prev_ref_text = last_dispatched_text
                            same_config = config_sig == last_config_sig
                        if time.perf_counter() < cur_retry_after:
                            pending_text = confirmed_text
                            pending_blocks = confirmed_blocks
                            if pending_since <= 0.0:
                                pending_since = time.perf_counter()
                            elapsed = time.perf_counter() - tick_start
                            self._sleep_interruptible(max(0.02, self._interval - elapsed))
                            continue

                        if not needs_new_translation(
                            confirmed_text,
                            prev_ref_text,
                            same_config,
                            similarity_threshold=0.94,
                        ):
                            if not is_http_busy():
                                emit_status("active", "active")
                        else:
                            kept_blocks: list[TextBlock] = []
                            for blk in confirmed_blocks:
                                if blk.role == "speaker":
                                    if not translate_speaker:
                                        # Keep game's original speaker name untouched when toggle is OFF.
                                        continue
                                    spk_text = (blk.speaker or blk.text).strip()
                                    if should_skip_block(spk_text, ignore_keywords):
                                        continue
                                    kept_blocks.append(blk)
                                    continue

                                if should_skip_block(blk.text, ignore_keywords):
                                    continue
                                kept_blocks.append(blk)

                            if not kept_blocks:
                                with self._lock:
                                    self._active_gen += 1
                                with job_cond:
                                    latest_job = None
                                clear_now = False
                                with state_lock:
                                    if last_dispatched_text:
                                        last_dispatched_text = ""
                                        clear_now = True
                                    last_config_sig = config_sig
                                if clear_now:
                                    self.overlay_updated.emit([])
                                emit_status("active", "active")
                            else:
                                batch_inputs: list[str] = []
                                dialogue_jobs: list[tuple[int, list[tuple[str, str]]]] = []
                                speaker_jobs: list[tuple[int, list[tuple[str, str]]]] = []

                                for blk in kept_blocks:
                                    if blk.role == "speaker":
                                        dialogue_jobs.append((-1, []))
                                        spk_src = blk.speaker or blk.text
                                        prot_spk, spk_map = protect_keywords(
                                            spk_src, ignore_keywords
                                        )
                                        speaker_jobs.append((len(batch_inputs), spk_map))
                                        batch_inputs.append(prot_spk)
                                        continue

                                    dlg_src = blk.dialogue or blk.text
                                    prot_dlg, dlg_map = protect_keywords(
                                        dlg_src, ignore_keywords
                                    )
                                    dialogue_jobs.append((len(batch_inputs), dlg_map))
                                    batch_inputs.append(prot_dlg)
                                    speaker_jobs.append((-1, []))

                                # Cache-hit 0ms fast path (zero HTTP thread wakeups, zero 'translating' flicker).
                                cached_outputs, all_hit = (
                                    self._translator.lookup_many_cached(
                                        batch_inputs,
                                        source_lang=src_lang,
                                        target_lang=tgt_lang,
                                        translate_character_names=translate_speaker,
                                    )
                                )
                                if all_hit:
                                    with self._lock:
                                        if not self._active:
                                            continue
                                        self._active_gen += 1
                                    with job_cond:
                                        latest_job = None
                                    translated_blocks = self._build_translated_blocks(
                                        kept_blocks,
                                        [str(x or "") for x in cached_outputs],
                                        dialogue_jobs,
                                        speaker_jobs,
                                        0,
                                        0,
                                    )
                                    with state_lock:
                                        last_dispatched_text = confirmed_text
                                        last_config_sig = config_sig
                                        had_network_error = False
                                        retry_after = 0.0
                                        backoff_seconds = 0.6
                                    self.overlay_updated.emit(translated_blocks)
                                    emit_status("active", "active")
                                else:
                                    with self._lock:
                                        if not self._active:
                                            continue
                                        self._active_gen += 1
                                        job_gen = self._active_gen

                                    # Clear stale previous-sentence overlay immediately on a genuine scene/line switch.
                                    if is_major_dialogue_change(confirmed_text, prev_ref_text):
                                        self.overlay_updated.emit([])

                                    with state_lock:
                                        last_dispatched_text = confirmed_text
                                        last_config_sig = config_sig

                                    emit_status("translating", "translating")
                                    with job_cond:
                                        latest_job = (
                                            job_gen,
                                            batch_inputs,
                                            kept_blocks,
                                            dialogue_jobs,
                                            speaker_jobs,
                                            0,
                                            0,
                                            src_lang,
                                            tgt_lang,
                                            translate_speaker,
                                        )
                                        job_cond.notify()

                    elapsed = time.perf_counter() - tick_start
                    self._sleep_interruptible(max(0.02, self._interval - elapsed))
        finally:
            with job_cond:
                http_stop = True
                latest_job = None
                job_cond.notify_all()

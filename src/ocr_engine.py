"""OCR engine wrapper (RapidOCR) with line and paragraph bounding-box grouping."""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
import re
import threading
from typing import Iterable

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

_CJK_CHAR_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"
)
_CAMEL_JOIN_RE = re.compile(r"(?<=[a-z])(?=[A-Z][a-z])")
_PUNCT_SPACE_RE = re.compile(r"([,;!?])([A-Za-z])")
_DOT_SPACE_RE = re.compile(r"([a-z]{2,})\.([A-Z][a-z])")
_GLUED_LONG_ASCII_RE = re.compile(r"[A-Za-z]{13,}")

_COMMON_EN_WORDS: frozenset[str] = frozenset(
    {
        "a", "about", "above", "across", "actually", "after", "again", "against", "ago",
        "all", "almost", "alone", "along", "already", "also", "although", "always", "am",
        "among", "an", "and", "another", "answer", "any", "anybody", "anyone", "anything",
        "anyway", "anywhere", "are", "aren't", "around", "as", "ask", "at", "audience",
        "away", "back", "bad", "be", "became", "because", "become", "been", "before",
        "began", "begin", "behind", "being", "believe", "below", "beside", "best", "better",
        "between", "beyond", "big", "bit", "black", "blood", "body", "both", "brand",
        "break", "bring", "brother", "brought", "build", "but", "by", "call", "called",
        "came", "can", "cannot", "care", "careful", "case", "cause", "certain", "certainly",
        "chance", "change", "child", "choice", "choose", "city", "clear", "close", "cold",
        "come", "coming", "control", "could", "course", "dark", "day", "dead", "deal",
        "dear", "death", "decide", "deep", "did", "different", "difficult", "do", "does",
        "doing", "done", "door", "doubt", "down", "dream", "during", "each", "early",
        "earth", "easy", "either", "else", "end", "enemy", "enough", "enter", "escape",
        "even", "evening", "ever", "every", "everybody", "everyone", "everything", "evil",
        "exactly", "except", "eye", "eyes", "face", "fact", "fall", "false", "family",
        "far", "fascinating", "fast", "fate", "father", "fear", "feel", "feeling", "few",
        "fight", "figure", "finally", "find", "fine", "fire", "first", "five", "follow",
        "for", "force", "forever", "forget", "form", "found", "four", "free", "friend",
        "friends", "from", "front", "full", "further", "future", "game", "gave", "get",
        "getting", "girl", "give", "given", "glad", "go", "god", "going", "gone", "good",
        "got", "great", "ground", "group", "grow", "guess", "guy", "had", "half", "hand",
        "hands", "happen", "happened", "happy", "hard", "has", "have", "having", "he",
        "head", "hear", "heard", "heart", "heavy", "help", "her", "here", "herself", "hey",
        "high", "him", "himself", "his", "hold", "home", "hope", "hour", "hours", "house",
        "how", "however", "human", "hundred", "hurt", "i", "idea", "if", "important", "in",
        "indeed", "inside", "instead", "into", "is", "it", "its", "itself", "job", "just",
        "keep", "kept", "key", "kill", "killed", "kind", "king", "knew", "know", "known",
        "land", "large", "last", "late", "later", "laugh", "law", "lead", "learn", "least",
        "leave", "left", "less", "let", "letter", "life", "light", "like", "likely",
        "line", "listen", "little", "live", "living", "long", "look", "looking", "lose",
        "lost", "lot", "love", "low", "luck", "made", "magic", "main", "make", "making",
        "man", "many", "matter", "may", "maybe", "me", "mean", "means", "meant", "meet",
        "memory", "men", "might", "mind", "mine", "minute", "miss", "moment", "money",
        "month", "more", "morning", "most", "mother", "move", "much", "must", "my",
        "myself", "name", "near", "nearly", "necessary", "need", "needs", "neither",
        "never", "new", "next", "nice", "night", "no", "nobody", "none", "nor", "normal",
        "not", "nothing", "notice", "now", "number", "obviously", "of", "off", "often",
        "oh", "okay", "old", "on", "once", "one", "only", "open", "or", "order", "other",
        "others", "our", "ours", "ourselves", "out", "outside", "over", "own", "pain",
        "part", "pass", "past", "path", "pay", "peace", "people", "perhaps", "person",
        "place", "plan", "play", "please", "point", "poor", "possible", "power", "present",
        "pretty", "probably", "problem", "promise", "protect", "prove", "pull", "push",
        "put", "question", "quick", "quickly", "quiet", "quite", "rather", "reach", "read",
        "ready", "real", "realize", "really", "reason", "receive", "red", "remember",
        "rest", "return", "right", "road", "room", "round", "run", "running", "safe",
        "said", "same", "save", "saw", "say", "saying", "says", "scared", "sea", "search",
        "second", "secret", "see", "seem", "seems", "seen", "self", "send", "sense",
        "sent", "serious", "seriously", "set", "several", "shall", "she", "should", "show",
        "side", "sight", "sign", "silence", "silent", "simple", "simply", "since", "sir",
        "sister", "sit", "situation", "six", "sky", "sleep", "small", "smile", "so",
        "some", "somebody", "someone", "something", "sometimes", "somewhere", "son", "soon",
        "sorry", "sort", "soul", "sound", "speak", "special", "spend", "spirit", "stand",
        "start", "started", "state", "stay", "step", "still", "stop", "story", "strange",
        "street", "strong", "student", "study", "stuff", "such", "suddenly", "sure",
        "surely", "survive", "system", "take", "taken", "taking", "talk", "talking",
        "tell", "telling", "ten", "terrible", "than", "thank", "thanks", "that", "the",
        "their", "theirs", "them", "themselves", "then", "there", "these", "they", "thing",
        "things", "think", "thinking", "third", "this", "those", "though", "thought",
        "three", "through", "throw", "time", "times", "to", "today", "together", "told",
        "tomorrow", "too", "took", "top", "touch", "toward", "town", "tried", "true",
        "truly", "trust", "truth", "try", "trying", "turn", "turned", "two", "under",
        "understand", "understood", "unless", "until", "up", "upon", "us", "use", "used",
        "useful", "usual", "usually", "very", "voice", "wait", "waiting", "wake", "walk",
        "want", "wanted", "wants", "war", "warm", "was", "watch", "water", "way", "ways",
        "we", "weak", "wear", "week", "welcome", "well", "went", "were", "what",
        "whatever", "when", "whenever", "where", "wherever", "whether", "which", "while",
        "white", "who", "whoever", "whole", "whom", "whose", "why", "will", "win", "wind",
        "window", "wish", "with", "within", "without", "woman", "women", "wonder",
        "wonderful", "word", "words", "work", "working", "world", "worry", "worse",
        "worst", "worth", "would", "wrong", "year", "years", "yes", "yesterday", "yet",
        "you", "young", "your", "yours", "yourself", "yourselves",
    }
)
_EN_MAX_WORD_LEN = max(len(w) for w in _COMMON_EN_WORDS)


def _split_glued_english_token(token: str, protected_lower: set[str]) -> str:
    """Conservatively split CamelCase or glued ASCII-word runs while leaving glossary terms intact."""
    if not token:
        return token
    m_wrap = re.match(r"^([^A-Za-z0-9]*)(.*?)([^A-Za-z0-9]*)$", token)
    if not m_wrap:
        return token
    lead, core, trail = m_wrap.groups()
    if not core or core.casefold() in protected_lower:
        return token

    camel_fixed = _CAMEL_JOIN_RE.sub(" ", core)
    if " " in camel_fixed:
        parts = [_split_glued_english_token(p, protected_lower) for p in camel_fixed.split(" ")]
        return f"{lead}{' '.join(parts)}{trail}"

    if len(core) < 13 or not core.isascii() or not core.isalpha():
        return token

    low = core.lower()
    if low in _COMMON_EN_WORDS:
        return token

    # DP over known common English words only (100% coverage required -> never splits proper nouns).
    n = len(low)
    dp: list[tuple[int, int, list[int]] | None] = [None] * (n + 1)
    dp[n] = (0, 0, [])
    for i in range(n - 1, -1, -1):
        best: tuple[int, int, list[int]] | None = None
        end_lim = min(n, i + _EN_MAX_WORD_LEN)
        for j in range(end_lim, i, -1):
            piece = low[i:j]
            if len(piece) == 1 and piece not in ("a", "i"):
                continue
            if piece not in _COMMON_EN_WORDS:
                continue
            nxt = dp[j]
            if nxt is None:
                continue
            cand = (nxt[0] + 1, nxt[1] - (j - i) * (j - i), [j] + nxt[2])
            if best is None or cand[:2] < best[:2]:
                best = cand
        dp[i] = best

    chosen = dp[0]
    if chosen is None or chosen[0] < 2:
        return token

    words: list[str] = []
    pos = 0
    for nxt_pos in chosen[2]:
        words.append(core[pos:nxt_pos])
        pos = nxt_pos
    if len(words) >= 3 and (sum(len(w) for w in words) / float(len(words))) < 2.6:
        return token
    return f"{lead}{' '.join(words)}{trail}"


def _clean_ocr_text(text: str, protected_lower: set[str] | None = None) -> str:
    """Repair punctuation spacing and conservatively separate glued English OCR tokens."""
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return clean
    prot = protected_lower or set()
    clean = _PUNCT_SPACE_RE.sub(r"\1 \2", clean)
    clean = _DOT_SPACE_RE.sub(r"\1. \2", clean)
    if prot and clean.casefold() in prot:
        return clean
    tokens = [_split_glued_english_token(tok, prot) for tok in clean.split(" ")]
    return " ".join(t for t in tokens if t)


def _has_glued_latin(text: str, protected_lower: set[str]) -> bool:
    """Return True when OCR text shows signs of missing English word spaces."""
    if not text:
        return False
    for raw_tok in text.split():
        core = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", raw_tok)
        if not core or core.casefold() in protected_lower:
            continue
        if _CAMEL_JOIN_RE.search(core):
            return True
        if _GLUED_LONG_ASCII_RE.search(core):
            return True
    return False

# Position bands measured on in-game dialogue frames (fraction of full frame height).
# Green band (character name) = 72.9%..78.5%, red band (dialogue) = 80.6%..99.8%.
# The speaker band is widened upward because long (4-5 line) dialogues push the name up.
SPEAKER_BAND_CY: tuple[float, float] = (0.66, 0.795)


_SPEAKER_CLAUSE_PUNCT_RE = re.compile(r"[,;，；、\"“”]")
_SPEAKER_END_PUNCT: tuple[str, ...] = (".", "!", "?", "…", "。", "！", "？")


def _looks_like_speaker_label(text: str) -> bool:
    """Return True when a single-line block looks like a short speaker name, not dialogue."""
    clean = " ".join((text or "").split()).strip()
    if not clean or len(clean) > 36:
        return False
    # Allow classic unknown-speaker placeholders like "???" or "...".
    if not any(ch.isalnum() for ch in clean):
        return len(clean) <= 8
    if _SPEAKER_CLAUSE_PUNCT_RE.search(clean):
        return False
    if clean.endswith(_SPEAKER_END_PUNCT):
        return False
    words = clean.split()
    if len(words) > 5:
        return False
    return True


def _is_cjk(char: str) -> bool:
    return bool(_CJK_CHAR_RE.match(char))


def _smart_join_inline(parts: Iterable[str]) -> str:
    """Join inline OCR fragments, avoiding extraneous spaces between CJK glyphs."""
    result = ""
    for raw_part in parts:
        part = raw_part.strip()
        if not part:
            continue
        if not result:
            result = part
            continue
        if _is_cjk(result[-1]) and _is_cjk(part[0]):
            result += part
        else:
            result += " " + part
    return result


@dataclass
class TextBlock:
    """Represents a detected text block in ROI or monitor physical coordinates."""

    x: int
    y: int
    w: int
    h: int
    text: str
    translated_text: str = ""
    line_height: float = 0.0
    speaker: str = ""
    dialogue: str = ""
    translated_speaker: str = ""
    role: str = "dialogue"  # "dialogue" or standalone "speaker"

    def __post_init__(self) -> None:
        if self.role == "dialogue" and not self.dialogue and not self.speaker:
            self.dialogue = self.text

    def offset(self, dx: int, dy: int) -> TextBlock:
        """Return a copy shifted by (dx, dy) into another coordinate space."""
        return replace(self, x=self.x + dx, y=self.y + dy)


def _is_rect_excluded(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    x_offset: int,
    y_offset: int,
    exclude_rois: list[tuple[int, int, int, int]],
) -> bool:
    """Return True when a detected rectangle falls inside any exclusion zone."""
    if not exclude_rois:
        return False
    bx1 = x_offset + x1
    by1 = y_offset + y1
    bx2 = x_offset + x2
    by2 = y_offset + y2
    cx = (bx1 + bx2) / 2.0
    cy = (by1 + by2) / 2.0
    b_area = max(1.0, float((bx2 - bx1) * (by2 - by1)))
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


def _split_wide_crop(
    sub_bgr: np.ndarray,
    max_ratio: float = 9.0,
) -> list[np.ndarray]:
    """Split wide single-line crops at genuine whitespace valleys so PP-OCRv4_rec keeps spaces."""
    if sub_bgr is None or sub_bgr.size == 0:
        return []
    sh, sw = sub_bgr.shape[:2]
    if sh <= 0 or (float(sw) / float(sh)) <= max_ratio:
        return [sub_bgr]

    gray = cv2.cvtColor(sub_bgr, cv2.COLOR_BGR2GRAY)
    y_lo = max(0, int(round(sh * 0.18)))
    y_hi = max(y_lo + 1, int(round(sh * 0.82)))
    inner = gray[y_lo:y_hi, :]
    col_energy = np.std(inner.astype(np.float32), axis=0)
    col_smooth = np.convolve(col_energy, np.ones(3, dtype=np.float32) / 3.0, mode="same")
    quiet_thresh = max(8.0, 0.45 * float(np.percentile(col_smooth, 80)))

    n_chunks = int(np.ceil((float(sw) / float(sh)) / max_ratio))
    cuts = [0]
    min_seg = max(8, int(sh * 2))
    win = max(12, int(round(sh * 2.5)))
    for k in range(1, n_chunks):
        target = int(round(sw * k / float(n_chunks)))
        lo = max(cuts[-1] + min_seg, target - win)
        hi = min(sw - min_seg, target + win)
        if lo >= hi:
            continue
        best_x = lo + int(np.argmin(col_smooth[lo:hi]))
        if float(col_smooth[best_x]) <= quiet_thresh:
            cuts.append(best_x)
    cuts.append(sw)

    if len(cuts) <= 2:
        return [sub_bgr]

    chunks: list[np.ndarray] = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        if b - a < 4:
            continue
        pa = max(0, a - 2)
        pb = min(sw, b + 2)
        chunks.append(sub_bgr[:, pa:pb])
    return chunks or [sub_bgr]


class OCREngine:
    """Encapsulates RapidOCR inference and smart dialogue-block grouping.

    Keeping OCR isolated behind detect_and_group() lets us swap or upgrade
    the underlying OCR backend/models later without touching UI or translation.
    """

    def __init__(
        self,
        min_confidence: float = 0.35,
        max_ocr_width: int = 960,
        refine_max_width: int = 1920,
        det_unclip_ratio: float = 1.6,
        max_chunk_aspect: float = 9.0,
        intra_op_num_threads: int | None = None,
        inter_op_num_threads: int = 1,
        use_cls: bool = False,
    ) -> None:
        self._min_confidence = min_confidence
        self._max_ocr_width = max(100, int(max_ocr_width))
        self._refine_max_width = max(self._max_ocr_width, int(refine_max_width))
        self._det_unclip_ratio = float(det_unclip_ratio)
        self._max_chunk_aspect = max(4.0, float(max_chunk_aspect))
        if intra_op_num_threads is None:
            auto_threads = min(4, max(2, (os.cpu_count() or 4) // 2))
            self._intra_op_num_threads = auto_threads
        else:
            self._intra_op_num_threads = max(1, int(intra_op_num_threads))
        self._inter_op_num_threads = max(1, int(inter_op_num_threads))
        self._use_cls = bool(use_cls)
        self._ocr: RapidOCR | None = None
        self._init_lock = threading.Lock()
        self._protected_terms_lower: set[str] = set()

    def set_protected_terms(self, terms: Iterable[str] | object) -> None:
        """Register lowercased glossary terms that should never be treated as glued words."""
        if hasattr(terms, "all_terms"):
            terms = terms.all_terms()  # type: ignore[assignment]
        self._protected_terms_lower = {
            str(t).strip().casefold() for t in (terms or []) if str(t).strip()
        }

    def set_glossary(self, glossary: object) -> None:
        """Sync protected English terms directly from the active GlossaryManager."""
        self.set_protected_terms(glossary)

    def initialize(self) -> None:
        """Lazily load the ONNX RapidOCR model once with bounded CPU threads."""
        if self._ocr is None:
            with self._init_lock:
                if self._ocr is None:
                    self._ocr = RapidOCR(
                        intra_op_num_threads=self._intra_op_num_threads,
                        inter_op_num_threads=self._inter_op_num_threads,
                        use_cls=self._use_cls,
                        det_limit_type="max",
                        det_limit_side_len=self._refine_max_width,
                        det_unclip_ratio=self._det_unclip_ratio,
                    )

    def detect_raw(
        self,
        image_bgr: np.ndarray,
        exclude_rois: list[tuple[int, int, int, int]] | None = None,
        x_offset: int = 0,
        y_offset: int = 0,
    ) -> list[TextBlock]:
        """Run 1-pass decoupled DET -> full-res split-chunk batched REC on a BGR image."""
        if image_bgr is None or image_bgr.size == 0:
            return []

        self.initialize()
        assert self._ocr is not None

        orig_h, orig_w = image_bgr.shape[:2]
        if orig_w > self._max_ocr_width:
            new_w = self._max_ocr_width
            new_h = max(1, int(round(orig_h * (new_w / float(orig_w)))))
            det_img = cv2.resize(
                image_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA
            )
            scale_x = float(orig_w) / float(new_w)
            scale_y = float(orig_h) / float(new_h)
        else:
            det_img = image_bgr
            scale_x = 1.0
            scale_y = 1.0

        det_boxes, _ = self._ocr(det_img, use_det=True, use_cls=False, use_rec=False)
        if not det_boxes:
            return []

        det_was_downscaled = scale_y > 1.2
        box_rects: list[tuple[int, int, int, int]] = []
        batch_imgs: list[np.ndarray] = []
        chunk_slices: list[tuple[int, int]] = []

        for pts in det_boxes:
            xs = [float(p[0]) * scale_x for p in pts]
            ys = [float(p[1]) * scale_y for p in pts]
            x1 = max(0, min(orig_w, int(round(min(xs)))))
            y1 = max(0, min(orig_h, int(round(min(ys)))))
            x2 = max(0, min(orig_w, int(round(max(xs)))))
            y2 = max(0, min(orig_h, int(round(max(ys)))))
            bw = x2 - x1
            bh = y2 - y1
            if bw < 2 or bh < 2:
                continue
            if exclude_rois and _is_rect_excluded(
                x1, y1, x2, y2, x_offset, y_offset, exclude_rois
            ):
                continue

            cx1 = max(0, x1 - 4)
            cx2 = min(orig_w, x2 + 4)
            y_inset = 2 if (det_was_downscaled and bh >= 24) else 0
            cy1 = max(0, y1 + y_inset)
            cy2 = min(orig_h, max(cy1 + 6, y2 - y_inset))
            sub = image_bgr[cy1:cy2, cx1:cx2]
            if sub.size == 0:
                continue

            parts = _split_wide_crop(sub, max_ratio=self._max_chunk_aspect)
            start_idx = len(batch_imgs)
            for part in parts:
                ph, pw = part.shape[:2]
                if ph < 48 and ph > 0 and pw > 0:
                    up_w = max(1, int(round(pw * 1.5)))
                    up_h = max(1, int(round(ph * 1.5)))
                    part_in = cv2.resize(
                        part, (up_w, up_h), interpolation=cv2.INTER_CUBIC
                    )
                else:
                    part_in = part
                batch_imgs.append(part_in)
            end_idx = len(batch_imgs)
            if end_idx > start_idx:
                box_rects.append((x1, y1, bw, bh))
                chunk_slices.append((start_idx, end_idx))

        if not batch_imgs:
            return []

        rec_out, _ = self._ocr.text_rec(batch_imgs)
        if not rec_out:
            return []

        blocks: list[TextBlock] = []
        for (x1, y1, w, h), (s_idx, e_idx) in zip(box_rects, chunk_slices):
            kept_parts: list[str] = []
            for seg in rec_out[s_idx:e_idx]:
                raw_txt = str(seg[0]).strip() if seg and seg[0] is not None else ""
                if not raw_txt:
                    continue
                try:
                    score = float(seg[1])
                except (TypeError, ValueError, IndexError):
                    score = 1.0
                if score < self._min_confidence:
                    continue
                kept_parts.append(raw_txt)

            if not kept_parts:
                continue
            joined = _smart_join_inline(kept_parts)
            cleaned = _clean_ocr_text(joined, self._protected_terms_lower)
            if not cleaned:
                continue
            blocks.append(
                TextBlock(
                    x=x1,
                    y=y1,
                    w=w,
                    h=h,
                    text=cleaned,
                    line_height=float(h),
                )
            )

        return blocks

    @staticmethod
    def _merge_same_line(blocks: list[TextBlock]) -> list[TextBlock]:
        """Merge fragments belonging to the same horizontal text line."""
        if not blocks:
            return []

        sorted_blocks = sorted(blocks, key=lambda b: (b.y + b.h / 2.0, b.x))
        row_clusters: list[list[TextBlock]] = []

        for blk in sorted_blocks:
            blk_cy = blk.y + blk.h / 2.0
            placed = False
            for cluster in row_clusters:
                # Compare against running row vertical span.
                rep_y1 = min(c.y for c in cluster)
                rep_y2 = max(c.y + c.h for c in cluster)
                rep_h = max(1, rep_y2 - rep_y1)
                rep_cy = (rep_y1 + rep_y2) / 2.0

                overlap_y = max(0, min(rep_y2, blk.y + blk.h) - max(rep_y1, blk.y))
                min_h = max(1, min(rep_h, blk.h))
                if (
                    overlap_y / min_h >= 0.5
                    or abs(blk_cy - rep_cy) <= 0.45 * min_h
                ):
                    cluster.append(blk)
                    placed = True
                    break

            if not placed:
                row_clusters.append([blk])

        merged_lines: list[TextBlock] = []
        for cluster in row_clusters:
            cluster.sort(key=lambda b: b.x)
            sub_groups: list[list[TextBlock]] = [[cluster[0]]]

            for blk in cluster[1:]:
                prev = sub_groups[-1][-1]
                avg_h = max(1.0, (prev.h + blk.h) / 2.0)
                h_gap = blk.x - (prev.x + prev.w)
                # Keep distant left/right columns separated.
                if h_gap <= max(2.2 * avg_h, 40.0):
                    sub_groups[-1].append(blk)
                else:
                    sub_groups.append([blk])

            for group in sub_groups:
                x1 = min(g.x for g in group)
                y1 = min(g.y for g in group)
                x2 = max(g.x + g.w for g in group)
                y2 = max(g.y + g.h for g in group)
                avg_lh = sum(g.h for g in group) / len(group)
                merged_lines.append(
                    TextBlock(
                        x=x1,
                        y=y1,
                        w=max(1, x2 - x1),
                        h=max(1, y2 - y1),
                        text=_smart_join_inline(g.text for g in group),
                        line_height=avg_lh,
                    )
                )

        return merged_lines

    @staticmethod
    def _join_lines(lines: list[TextBlock]) -> str:
        """Join multi-line blocks cleanly without spaces across CJK boundaries."""
        result = ""
        for ln in lines:
            part = ln.text.strip()
            if not part:
                continue
            if not result:
                result = part
                continue
            sep = "" if (_is_cjk(result[-1]) and _is_cjk(part[0])) else " "
            result = f"{result}{sep}{part}"
        return result

    @staticmethod
    def _zone_role(
        grp: TextBlock,
        line_count: int,
        frame_height: int | None,
        y_offset: int,
    ) -> str:
        """Classify a paragraph as 'speaker' (green band, single short name) or 'dialogue'."""
        if not frame_height or frame_height <= 0:
            return "dialogue"
        cy = (float(y_offset) + grp.y + grp.h / 2.0) / float(frame_height)
        lo, hi = SPEAKER_BAND_CY
        if line_count == 1 and lo <= cy < hi and _looks_like_speaker_label(grp.text):
            return "speaker"
        return "dialogue"

    @classmethod
    def group_blocks(
        cls,
        raw_blocks: list[TextBlock],
        frame_height: int | None = None,
        y_offset: int = 0,
    ) -> list[TextBlock]:
        """Group dialogue lines, then classify paragraphs by green/red position bands."""
        lines = cls._merge_same_line(raw_blocks)
        if not lines:
            return []

        lines.sort(key=lambda b: (b.y, b.x))
        paragraphs: list[TextBlock] = []
        paragraph_lines: list[list[TextBlock]] = []

        for curr in lines:
            curr_lh = curr.line_height or float(curr.h)
            curr_cx = curr.x + curr.w / 2.0
            merged = False

            for idx in range(len(paragraphs) - 1, -1, -1):
                grp = paragraphs[idx]
                grp_lh = grp.line_height or float(grp.h)
                ref_h = max(1.0, max(grp_lh, curr_lh))

                # 1. Tight line-spacing check keeps speaker headers separate from dialogue boxes.
                v_gap = curr.y - (grp.y + grp.h)
                if v_gap < -0.35 * ref_h or v_gap > 0.38 * ref_h:
                    continue

                # 2. Font scale check: keep large titles/names separate from small text.
                size_ratio = min(grp_lh, curr_lh) / max(grp_lh, curr_lh)
                if size_ratio < 0.55:
                    continue

                # 3. Horizontal overlap or left/center alignment compatibility.
                x_overlap = min(grp.x + grp.w, curr.x + curr.w) - max(grp.x, curr.x)
                grp_cx = grp.x + grp.w / 2.0
                horiz_ok = (
                    x_overlap >= -0.5 * ref_h
                    or abs(grp.x - curr.x) <= 3.0 * ref_h
                    or abs(grp_cx - curr_cx) <= 3.0 * ref_h
                )
                if not horiz_ok:
                    continue

                nx1 = min(grp.x, curr.x)
                ny1 = min(grp.y, curr.y)
                nx2 = max(grp.x + grp.w, curr.x + curr.w)
                ny2 = max(grp.y + grp.h, curr.y + curr.h)
                join_sep = "" if (_is_cjk(grp.text[-1]) and _is_cjk(curr.text[0])) else " "

                paragraphs[idx] = TextBlock(
                    x=nx1,
                    y=ny1,
                    w=max(1, nx2 - nx1),
                    h=max(1, ny2 - ny1),
                    text=f"{grp.text}{join_sep}{curr.text}".strip(),
                    line_height=(grp_lh + curr_lh) / 2.0,
                )
                paragraph_lines[idx].append(curr)
                merged = True
                break

            if not merged:
                paragraphs.append(curr)
                paragraph_lines.append([curr])

        finalized: list[TextBlock] = []
        prior_speakers: list[TextBlock] = []
        for grp, p_lines in zip(paragraphs, paragraph_lines):
            text = cls._join_lines(p_lines)
            grp_with_text = replace(grp, text=text)
            role = cls._zone_role(grp_with_text, len(p_lines), frame_height, y_offset)
            if role == "speaker":
                # If another speaker label already sits directly above this block,
                # treat the lower block as dialogue so short 1-line replies are never skipped.
                for prev_spk in prior_speakers:
                    x_overlap = min(prev_spk.x + prev_spk.w, grp.x + grp.w) - max(
                        prev_spk.x, grp.x
                    )
                    if grp.y > prev_spk.y and x_overlap >= -40:
                        role = "dialogue"
                        break
            if role == "speaker":
                blk = replace(grp, text=text, role="speaker", speaker=text, dialogue="")
                prior_speakers.append(blk)
                finalized.append(blk)
            else:
                finalized.append(
                    replace(grp, text=text, role="dialogue", speaker="", dialogue=text)
                )
        return finalized

    def detect_and_group(
        self,
        image_bgr: np.ndarray,
        frame_height: int | None = None,
        y_offset: int = 0,
        exclude_rois: list[tuple[int, int, int, int]] | None = None,
        x_offset: int = 0,
    ) -> list[TextBlock]:
        """Detect text in BGR image, group lines, and classify by full-frame position bands."""
        raw_blocks = self.detect_raw(
            image_bgr,
            exclude_rois=exclude_rois,
            x_offset=x_offset,
            y_offset=y_offset,
        )
        return self.group_blocks(
            raw_blocks, frame_height=frame_height, y_offset=y_offset
        )

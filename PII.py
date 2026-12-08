"""
PII masking with Microsoft Presidio.

Each request gets its own `PIIMasker`: detected values are replaced with numbered placeholders
(`<EMAIL_1>`, `<EMAIL_2>`, ...) and the placeholder→original map lives only in memory for that
request, so originals can be restored in the response without ever being stored.
"""
import logging
import os
import re
import threading
from collections import Counter
from typing import Dict, List, Optional, Tuple

from presidio_analyzer import AnalyzerEngine

SPACY_MODEL = os.getenv("PII_SPACY_MODEL", "en_core_web_lg")

# Presidio's DEBUG logs include the context words around detected entities (i.e. the PII).
logging.getLogger("presidio-analyzer").setLevel(logging.WARNING)

# Short, readable placeholder labels; unknown entity types use their Presidio name.
LABELS = {
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "PERSON": "PERSON",
    "CREDIT_CARD": "CARD",
    "IP_ADDRESS": "IP",
    "US_SSN": "SSN",
    "IBAN_CODE": "IBAN",
    "LOCATION": "LOCATION",
    "DATE_TIME": "DATE",
    "URL": "URL",
}

PLACEHOLDER_RE = re.compile(r"<([A-Z][A-Z_]*)_(\d+)>")

# The AnalyzerEngine loads a spaCy model, so it is built once on first use and shared.
_engine: Optional[AnalyzerEngine] = None
_engine_lock = threading.Lock()


def _build_engine() -> AnalyzerEngine:
    from presidio_analyzer.nlp_engine import NlpEngineProvider

    provider = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy",
        "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
    })
    return AnalyzerEngine(nlp_engine=provider.create_engine())


def get_engine() -> AnalyzerEngine:
    """Return the shared analyzer, building it on first call."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = _build_engine()
    return _engine


def _non_overlapping(results) -> list:
    """Keep the longest (then highest-scoring) span where detections overlap."""
    ordered = sorted(results, key=lambda r: (-(r.end - r.start), -r.score, r.start))
    kept: list = []
    for r in ordered:
        if all(r.end <= k.start or r.start >= k.end for k in kept):
            kept.append(r)
    return sorted(kept, key=lambda r: r.start)


class PIIMasker:
    """Masks one request's texts consistently and restores placeholders in responses."""

    def __init__(self, entities: List[str], score_threshold: float = 0.35):
        self.entities = entities
        self.score_threshold = score_threshold
        self.placeholder_to_original: Dict[str, str] = {}
        self._original_to_placeholder: Dict[Tuple[str, str], str] = {}
        self._counters: Counter = Counter()
        self.entity_counts: Counter = Counter()

    def mask(self, text: str) -> str:
        if not text:
            return text
        results = get_engine().analyze(
            text=text, entities=self.entities, language="en", score_threshold=self.score_threshold,
        )
        out: list[str] = []
        cursor = 0
        for r in _non_overlapping(results):
            original = text[r.start:r.end]
            out.append(text[cursor:r.start])
            out.append(self._placeholder(r.entity_type, original))
            cursor = r.end
        out.append(text[cursor:])
        return "".join(out)

    def _placeholder(self, entity_type: str, original: str) -> str:
        key = (entity_type, original)
        if key not in self._original_to_placeholder:
            label = LABELS.get(entity_type, entity_type)
            self._counters[label] += 1
            placeholder = f"<{label}_{self._counters[label]}>"
            self._original_to_placeholder[key] = placeholder
            self.placeholder_to_original[placeholder] = original
            self.entity_counts[entity_type] += 1
        return self._original_to_placeholder[key]

    def restore(self, text: str) -> str:
        if not text or not self.placeholder_to_original:
            return text
        return PLACEHOLDER_RE.sub(lambda m: self.placeholder_to_original.get(m.group(0), m.group(0)), text)

    @property
    def count(self) -> int:
        return sum(self.entity_counts.values())

    def summary(self) -> str:
        """Entity types and counts only, e.g. 'EMAIL_ADDRESS:2,PHONE_NUMBER:1'. Never values."""
        return ",".join(f"{k}:{v}" for k, v in sorted(self.entity_counts.items()))


class StreamRestorer:
    """Restores placeholders in streamed text, holding back a possible partial placeholder."""

    _PARTIAL = re.compile(r"<[A-Z_]*\d*$")

    def __init__(self, masker: Optional[PIIMasker]):
        self.masker = masker
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        if not self.masker or not self.masker.placeholder_to_original:
            return chunk
        self._buffer += chunk
        hold = ""
        m = self._PARTIAL.search(self._buffer)
        if m and len(self._buffer) - m.start() <= 40:
            hold = self._buffer[m.start():]
            self._buffer = self._buffer[:m.start()]
        out = self.masker.restore(self._buffer)
        self._buffer = hold
        return out

    def flush(self) -> str:
        out = self.masker.restore(self._buffer) if self.masker else self._buffer
        self._buffer = ""
        return out

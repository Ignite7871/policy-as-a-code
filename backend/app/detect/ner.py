"""Tier 2 (CPU): spaCy named-entity recognition for person names inside free text."""
from __future__ import annotations

import logging
import os
import threading

log = logging.getLogger(__name__)

_nlp = None
_lock = threading.Lock()
_cache: dict[str, list[tuple[int, int]]] = {}
_CACHE_MAX = 500_000
# en_core_web_sm by default; en_core_web_md / en_core_web_lg trade memory for recall (see README)
MODEL = os.environ.get("SPACY_MODEL", "en_core_web_sm")


def _load():
    global _nlp
    with _lock:
        if _nlp is None:
            import spacy

            # only the entity recogniser is needed: excluded components are never loaded into memory
            exclude = ["tok2vec", "tagger", "parser", "attribute_ruler", "lemmatizer", "senter"]
            try:
                _nlp = spacy.load(MODEL, exclude=exclude)
                log.info("spaCy model %s loaded", MODEL)
            except OSError:
                log.warning("spaCy model %s is not installed; using en_core_web_sm", MODEL)
                _nlp = spacy.load("en_core_web_sm", exclude=exclude)
    return _nlp


def person_spans(values: list[str]) -> dict[str, list[tuple[int, int]]]:
    """Return {text: [(start, end), ...]} for PERSON entities. Identical texts are processed once."""
    out: dict[str, list[tuple[int, int]]] = {}
    todo: list[str] = []
    for v in dict.fromkeys(values):
        if not v:
            continue
        if v in _cache:
            out[v] = _cache[v]
        else:
            todo.append(v)
    if todo:
        nlp = _load()
        pieces = [(i, off, part) for i, text in enumerate(todo) for off, part in _split(text)]
        found: list[list[tuple[int, int]]] = [[] for _ in todo]
        for batch in _batches(pieces):
            for (i, off, _), doc in zip(batch, nlp.pipe([part for _, _, part in batch], batch_size=len(batch))):
                found[i] += [
                    (off + e.start_char, off + e.end_char)
                    for e in doc.ents
                    if e.label_ == "PERSON" and any(ch.isupper() for ch in e.text) and len(e.text) > 2 and "[" not in e.text
                ]
        for text, spans in zip(todo, found):
            out[text] = spans
            if len(_cache) < _CACHE_MAX:
                _cache[text] = spans
    return out


# spaCy's memory grows with the characters in a batch, not the number of texts: 256 essays at once took 3.3 GB.
_BATCH_CHARS = 30_000
_PIECE_CHARS = 50_000


def _split(text: str) -> list[tuple[int, str]]:
    """Cut a very long text at whitespace into pieces of about _PIECE_CHARS, each with its offset."""
    out, start = [], 0
    while len(text) - start > _PIECE_CHARS:
        cut = max(text.rfind("\n", start, start + _PIECE_CHARS), text.rfind(" ", start, start + _PIECE_CHARS))
        cut = cut + 1 if cut > start else start + _PIECE_CHARS
        out.append((start, text[start:cut]))
        start = cut
    out.append((start, text[start:]))
    return out


def _batches(pieces: list[tuple[int, int, str]]):
    batch: list[tuple[int, int, str]] = []
    size = 0
    for p in pieces:
        if batch and (size + len(p[2]) > _BATCH_CHARS or len(batch) >= 256):
            yield batch
            batch, size = [], 0
        batch.append(p)
        size += len(p[2])
    if batch:
        yield batch

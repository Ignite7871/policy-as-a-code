"""Turn a policy document (PDF, DOCX, TXT/MD, or a photo or scan read with OCR) into clean text with page markers."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass


@dataclass
class ParsedPolicy:
    text: str  # full text with "[page N]" markers
    pages: list[str]
    source_ids: list[str]  # rule-like IDs found in the document (e.g. DI-01, LK-07)
    numbered_conditions: int  # count of "01. IF ... THEN ..." lines (documents without IDs)


_RULE_ID = re.compile(r"\b([A-Z]{2,6})\s?-\s?(\d{1,4})\b")
_COND_LINE = re.compile(r"^\s*\d{1,3}[.)]\s+IF\b", re.I | re.M)
_BOILERPLATE = {"output", "input"}
_NOT_ID_PREFIXES = {"IF", "THEN", "AND", "OR", "NOT", "ELSE", "WHEN", "PAGE", "STEP", "PART"}


def _fix_text(t: str) -> str:
    # Re-join words broken across lines by narrow PDF layouts, e.g. "BLOCK ha\ns higher" or "FL\nAG".
    t = re.sub(r"\b(FL)\s*\n\s*(AG)\b", r"\1\2", t)
    t = re.sub(r"\b(THE)\s*\n\s*(N)\b", r"\1\2", t)
    t = re.sub(r"\b(APPRO)\s*\n\s*(VED)\b", r"\1\2", t)
    t = re.sub(r"\b(re)\s*\n\s*(-identif)", r"\1\2", t)
    t = re.sub(r"\b(ha)\s*\n\s*(s)\b", r"\1\2", t)
    # Rule ID wrapped inside a narrow table cell: "SC- Health data ...\n01 information" -> "SC-01 Health ..."
    t = re.sub(r"\b([A-Z]{2,6})-[ \t]+([^\n]*)\n(\d{1,4})\b[ \t]*", r"\1-\3 \2\n", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    return t


IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
_ocr_engine = None


def _ocr(img) -> str:
    """OCR one page image (PIL) on this server with RapidOCR, and rebuild text lines from the word boxes."""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr import LangDet, ModelType, OCRVersion, RapidOCR

        # The English mobile text detector is ~50x faster on CPU than the default v6 detector with the same
        # output on policy pages; the v6 recogniser is the faster reader. Pages are upright, so skip the
        # per-box orientation check.
        _ocr_engine = RapidOCR(params={
            "Global.use_cls": False, "Global.log_level": "error",
            "Det.ocr_version": OCRVersion.PPOCRV4, "Det.model_type": ModelType.MOBILE, "Det.lang_type": LangDet.EN,
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            # memory: Render's free server has 512 MB. One text line at a time and a capped detector input keep
            # the OCR peak near +200 MB with the same output (measured on the sample policies).
            "Rec.rec_batch_num": 1, "Det.limit_type": "max", "Det.limit_side_len": 1280,
        })
    import numpy as np

    res = _ocr_engine(np.asarray(img.convert("RGB")))
    if res is None or res.boxes is None or not len(res.boxes):
        return ""
    items = []
    for box, txt, score in zip(res.boxes, res.txts, res.scores):
        if score < 0.5 or not txt.strip():
            continue
        ys = [p[1] for p in box]
        items.append((min(ys), max(ys), min(p[0] for p in box), txt.strip()))
    items.sort()
    lines: list[list[tuple]] = []
    for top, bottom, x, txt in items:
        mid = (top + bottom) / 2
        if lines:
            last = lines[-1]
            l_top = min(i[0] for i in last)
            l_bottom = max(i[1] for i in last)
            if l_top <= mid <= l_bottom:  # same visual line
                last.append((top, bottom, x, txt))
                continue
        lines.append([(top, bottom, x, txt)])
    return _fix_ocr("\n".join(" ".join(i[3] for i in sorted(ln, key=lambda i: i[2])) for ln in lines))


def _fix_ocr_word(m: re.Match) -> str:
    w = m.group(0)
    # "Al" -> "AI", "PIl" -> "PII", "CPll" -> "CPII": an upper-case word whose only lower-case letters are "l"
    # (one capital is a real word such as "All" or "Bill"; "Al" is almost always "AI" in policy text)
    if w == "Al" or (w[0].isupper() and set(c for c in w if c.islower()) == {"l"} and sum(c.isupper() for c in w) >= 2):
        return w.replace("l", "I")
    # "BLocK" -> "BLOCK": starts and ends upper-case with at least 3 capitals
    if 4 <= len(w) <= 10 and w[0].isupper() and w[-1].isupper() and sum(c.isupper() for c in w) >= 3:
        return w.upper()
    return w


def _fix_ocr(text: str) -> str:
    """Undo the commonest OCR confusions in policy text (capital I read as lower-case l, mixed-case capitals)."""
    return re.sub(r"[A-Za-z]+", _fix_ocr_word, text)


def _release_ocr() -> None:
    """Drop the OCR models after a document so their memory is not held between uploads."""
    global _ocr_engine
    _ocr_engine = None
    import gc

    gc.collect()


def _image_pages(data: bytes) -> list[str]:
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(data))
    pages = []
    for i in range(getattr(img, "n_frames", 1)):  # multi-page TIFF
        img.seek(i)
        frame = ImageOps.exif_transpose(img.copy())  # phone photos carry their rotation in EXIF
        if max(frame.size) < 1600:  # small screenshots read better enlarged
            k = 1600 / max(frame.size)
            frame = frame.resize((int(frame.width * k), int(frame.height * k)))
        pages.append(_ocr(frame))
    _release_ocr()
    return pages


def _pdf_pages(data: bytes) -> list[str]:
    import pdfplumber

    pages: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for p in pdf.pages:
            pages.append(p.extract_text(layout=False) or "")
    if sum(len(p.strip()) for p in pages) < 20 * max(1, len(pages)):
        # scanned PDF: pages are pictures with no text layer, so read them with OCR
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(data)
        pages = [_ocr(doc[i].render(scale=2).to_pil()) for i in range(len(doc))]
        _release_ocr()
    return pages


def _docx_pages(data: bytes) -> list[str]:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts: list[str] = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return ["\n".join(parts)]


def parse_policy(filename: str, data: bytes) -> ParsedPolicy:
    name = filename.lower()
    if name.endswith(".pdf"):
        pages = _pdf_pages(data)
    elif name.endswith(".docx"):
        pages = _docx_pages(data)
    elif name.endswith((".txt", ".md")):
        pages = [data.decode("utf-8", errors="replace")]
    elif name.endswith(IMAGE_SUFFIXES):
        pages = _image_pages(data)
    else:
        raise ValueError("Unsupported policy format. Use PDF, DOCX, TXT, MD or an image (PNG, JPG, WEBP, TIFF).")

    # Footers/headers repeated on most pages and bare page numbers only cost LLM tokens.
    from collections import Counter

    freq = Counter(ln.strip() for p in pages for ln in set(p.splitlines()) if ln.strip())
    repeated = {ln for ln, n in freq.items() if len(pages) >= 3 and n >= max(3, len(pages) // 2) and len(ln) < 120}
    cleaned: list[str] = []
    for p in pages:
        lines = [ln for ln in p.splitlines() if ln.strip().lower() not in _BOILERPLATE and ln.strip() not in repeated]
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and re.fullmatch(r"\s*\d{1,3}\s*", lines[-1]):
            lines.pop()  # page number (other number-only lines can be halves of wrapped rule IDs)
        cleaned.append(_fix_text("\n".join(lines)).strip())

    kept = [(i + 1, p) for i, p in enumerate(cleaned) if p]
    text = "\n\n".join(f"[page {n}]\n{p}" for n, p in kept)
    if not text.strip():
        raise ValueError("No text could be read from the document, even with OCR. Try a sharper image or the original file.")

    ids: list[str] = []
    for m in _RULE_ID.finditer(text):
        if m.start() > 0 and text[m.start() - 1] == "-":
            continue  # tail of a longer document ID such as ORG-DP-2026-001
        if m.group(1) in _NOT_ID_PREFIXES:
            continue  # "IF-01" in a screenshot of a log is a condition number, not a rule ID
        rid = f"{m.group(1)}-{m.group(2)}"
        if rid not in ids:
            ids.append(rid)
    # Rule IDs split across lines in narrow table cells, e.g. "SPII-\n01"
    for m in re.finditer(r"\b([A-Z]{2,6})-\s*\n\s*(\d{1,4})\b", text):
        if m.group(1) in _NOT_ID_PREFIXES:
            continue
        rid = f"{m.group(1)}-{m.group(2)}"
        if rid not in ids:
            ids.append(rid)

    return ParsedPolicy(
        text=text,
        pages=[p for _, p in kept],
        source_ids=ids,
        numbered_conditions=len(_COND_LINE.findall(text)),
    )

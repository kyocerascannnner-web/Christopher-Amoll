"""
extractor.py  -  Billing Meter Reading App: reading engine.

Reads Kyocera "Status Page" scans (PDF / image) completely offline and pulls out:
    Model, Serial Number, Date, Total Counter, Total Color Counter, Total Mono Counter

How it works (short version)
  1. Each page is rendered to an image and OCR'd locally (RapidOCR / ONNX, no internet).
  2. The page is accepted only if it looks like a Kyocera status page.
  3. Serial + date come from the header block (upper right). Model comes from the band
     between "MFP" and "Firmware Version".
  4. Counters are found by anchoring on the word "Counters" and its row labels, so the
     layout may move (right column, bottom of page, ...). The FIRST "Total" row under
     "Counters" is used - never the "Total" under "Scanned Pages".
  5. Colour models (Color / [SingleColor] / B & W / Total columns) and mono models
     (single column) are detected automatically.  SingleColor is read only so that it
     can be skipped; it is not exported.
  6. Every record is cross-checked (row and column sums, serial format, date, OCR
     confidence). Anything doubtful is marked REVIEW instead of being trusted blindly.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterator, List, Optional, Tuple

import numpy as np

try:  # newer PyMuPDF name
    import pymupdf as fitz
except ImportError:  # older name
    import fitz

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------------------
# Settings you may want to change
# --------------------------------------------------------------------------------------
MONO_COLOR_VALUE = 0          # "Total Color Counter" exported for mono-only machines (0 or None for blank)
LOW_CONFIDENCE = 0.80         # OCR confidence below this on an important value -> REVIEW
SERIAL_RE = re.compile(r"[A-Z0-9]{10}")
DATE_RE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
DATE_SEARCH = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")

# Starter list used to correct OCR slips in the model name. Add your own models to
# known_models.txt (one per line, e.g. "TASKalfa 3554ci") - no code change needed.
BUILTIN_MODELS = """
ECOSYS M2040dn, ECOSYS M2135dn, ECOSYS M2540dn, ECOSYS M2635dn, ECOSYS M2640idw, ECOSYS M2735dw,
ECOSYS M3040idn, ECOSYS M3145idn, ECOSYS M3540idn, ECOSYS M3645idn, ECOSYS M3655idn, ECOSYS M3660idn,
ECOSYS M3860idn, ECOSYS M3860idnf, ECOSYS M5521cdn, ECOSYS M5526cdw, ECOSYS M6230cidn, ECOSYS M6235cidn,
ECOSYS M6526cdn, ECOSYS M6630cidn, ECOSYS M6635cidn, ECOSYS MA2000w, ECOSYS MA2100cwfx, ECOSYS MA3500ix,
ECOSYS MA4000ix, ECOSYS MA4500ix, ECOSYS MA5500ifx, ECOSYS MA4000cix, ECOSYS MA4000cifx, ECOSYS MA2600cwfx, ECOSYS MA3500cix, ECOSYS MA3500cifx, ECOSYS MA2100cfx, ECOSYS MA6000ifx,
ECOSYS P2040dn, ECOSYS P3060dn, ECOSYS P3155dn, ECOSYS PA4000x, ECOSYS PA4500x, ECOSYS PA5000x, ECOSYS PA5500x, ECOSYS PA6000x, ECOSYS P2235dn, ECOSYS P3045dn, ECOSYS P3145dn, ECOSYS P3150dn, ECOSYS P3260dn,
ECOSYS P5021cdn, ECOSYS P6230cdn, ECOSYS P6235cdn, ECOSYS P7240cdn,
TASKalfa 1800, TASKalfa 1801, TASKalfa 2200, TASKalfa 2201, TASKalfa 2552ci, TASKalfa 2553ci,
TASKalfa 2554ci, TASKalfa 3010i, TASKalfa 3011i, TASKalfa 3212i, TASKalfa 3213i, TASKalfa 3252ci,
TASKalfa 3253ci, TASKalfa 3501i, TASKalfa 3510i, TASKalfa 3511i, TASKalfa 3552ci, TASKalfa 3553ci,
TASKalfa 3554ci, TASKalfa 4002i, TASKalfa 4003i, TASKalfa 4012i, TASKalfa 4052ci, TASKalfa 4053ci,
TASKalfa 4054ci, TASKalfa 5002i, TASKalfa 5003i, TASKalfa 5052ci, TASKalfa 5053ci, TASKalfa 5054ci,
TASKalfa 6002i, TASKalfa 6003i, TASKalfa 6052ci, TASKalfa 6053ci, TASKalfa 6054ci,
TASKalfa 7002i, TASKalfa 7003i, TASKalfa 8002i, TASKalfa 8003i,
TASKalfa MZ2501ci, TASKalfa MZ4000i, TASKalfa MZ3200i, TASKalfa 308ci, TASKalfa 358ci, TASKalfa 408ci, TASKalfa 508ci
"""


def load_known_models() -> List[str]:
    models = [m.strip() for m in BUILTIN_MODELS.replace("\n", " ").split(",") if m.strip()]
    path = os.path.join(APP_DIR, "known_models.txt")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and line not in models:
                    models.append(line)
    return models


# --------------------------------------------------------------------------------------
# Data classes
# --------------------------------------------------------------------------------------
@dataclass
class Tok:
    x0: float
    x1: float
    y0: float
    y1: float
    text: str
    score: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return self.y1 - self.y0


@dataclass
class Reading:
    source: str
    page: int
    model: str = ""
    serial: str = ""
    date: Optional[dt.date] = None
    total: Optional[int] = None
    color: Optional[int] = None
    mono: Optional[int] = None
    layout: str = ""                      # "mono" | "color" | ""
    flags: List[str] = field(default_factory=list)
    dup_note: str = ""
    edited: bool = False
    confidence: float = 1.0
    # --- performance / bookkeeping (not exported)
    method: str = ""                      # text | fast | full | verified | cache
    seconds: float = 0.0
    reprocessed: bool = False
    seq: int = 0                          # position in the batch (keeps original order)
    geom: Optional[tuple] = None          # Counters block position (fractions of the page)
    # --- Machines base (register) matching - filled in by machines.MachineBase.apply()
    client: str = ""
    base_state: str = ""                  # "" (no register) | ok | corrected | near | missing | model
    base_note: str = ""
    base_serial: str = ""                 # the register serial this reading was matched to

    @property
    def status(self) -> str:
        if self.flags:
            return "REVIEW"
        if self.base_state in ("missing", "near"):
            return "NOT IN BASE"
        if self.base_state == "corrected":
            return "CHECK SERIAL"
        if self.base_state == "model":
            return "MODEL DIFFERS"
        if self.dup_note:
            return "DUPLICATE"
        return "OK (edited)" if self.edited else "OK"

    @property
    def notes(self) -> str:
        parts = list(self.flags)
        if self.base_note:
            parts.append(self.base_note)
        if self.dup_note:
            parts.append(self.dup_note)
        return "; ".join(parts)


@dataclass
class Skipped:
    source: str
    page: int
    reason: str


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9&]", "", s.lower())


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


_DIGITMAP = str.maketrans({"O": "0", "o": "0", "Q": "0", "D": "0", "l": "1", "I": "1", "|": "1"})
_NUMLIKE = re.compile(r"^(?:[\dOoQDlI|,.]+|[-\u2013\u2014_]+)$")


def is_numlike(text: str) -> bool:
    return bool(_NUMLIKE.match(text.strip()))


def has_digits(text: str) -> bool:
    return bool(re.search(r"\d", text.translate(_DIGITMAP)))


def parse_int(text: str) -> Optional[int]:
    s = text.strip()
    if re.fullmatch(r"[-\u2013\u2014_]+", s):
        return 0                                   # "-" in a counter cell means nothing counted
    s = s.replace(",", "").replace(".", "").replace(" ", "").translate(_DIGITMAP)
    return int(s) if s.isdigit() else None


def fix_digits(text: str) -> str:
    return text.translate(_DIGITMAP)


def _estimate_skew(result) -> float:
    """Median slope (dy/dx) of the text lines - a scan that is slightly tilted gives a non-zero value."""
    slopes = []
    for item in result or []:
        box = item[0]
        dx = box[1][0] - box[0][0]
        if dx > 60:
            slopes.append((box[1][1] - box[0][1]) / dx)
    if len(slopes) < 8:
        return 0.0
    m = statistics.median(slopes)
    return m if 0.002 <= abs(m) <= 0.1 else 0.0


def tokens_from_ocr(result) -> List[Tok]:
    """RapidOCR result -> word-level tokens (merged boxes are split proportionally).
    Heights are corrected for page tilt, so that a row of numbers stays level with its label."""
    result = list(result or [])
    slope = _estimate_skew(result)
    toks: List[Tok] = []
    for item in result:
        box, text, score = item[0], str(item[1]).strip(), float(item[2])
        if not text:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        parts = text.split()
        if len(parts) <= 1:
            pieces = [(x0, x1, text)]
        else:
            n, pos = len(text), 0
            pieces = []
            for p in parts:
                i = text.index(p, pos)
                pos = i + len(p)
                pieces.append((x0 + (x1 - x0) * i / n, x0 + (x1 - x0) * pos / n, p))
        for a, b, p in pieces:
            shift = slope * (a + b) / 2
            toks.append(Tok(a, b, y0 - shift, y1 - shift, p, score))
    return toks


# --------------------------------------------------------------------------------------
# Page parsing
# --------------------------------------------------------------------------------------
def status_heading_y(toks: List[Tok]) -> Optional[float]:
    ys = [t.yc for t in toks if similar(norm(t.text), "status") >= 0.85]
    return min(ys) if ys else None


def looks_like_status_page(toks: List[Tok], H: float) -> bool:
    """True if enough Kyocera status-page landmarks are present (anywhere on the page)."""
    all_norm = [norm(t.text) for t in toks]
    ind = 0
    if status_heading_y(toks) is not None and any(similar(n, "page") >= 0.85 for n in all_norm):
        ind += 1
    if any(n.startswith("firmware") for n in all_norm):
        ind += 1
    if any(similar(n, "kyocera") >= 0.8 for n in all_norm):
        ind += 1
    if any(n.startswith("counter") for n in all_norm):
        ind += 1
    if any(n.startswith("toner") for n in all_norm):
        ind += 1
    return ind >= 3


def parse_header(toks: List[Tok], W: float, H: float, r: Reading, used: List[Tok]):
    firmware = [t for t in toks if norm(t.text).startswith("firmware") and t.yc < 0.3 * H]
    fw = min(firmware, key=lambda t: t.yc) if firmware else None
    bottom = (fw.yc + fw.h) if fw else 0.2 * H

    # ---- serial number + date (upper-right block)
    right = sorted([t for t in toks if t.xc > 0.5 * W and t.yc < bottom], key=lambda t: t.yc)
    for t in right:
        cand = re.sub(r"[^A-Za-z0-9]", "", t.text).upper()
        if SERIAL_RE.fullmatch(cand) and re.search(r"\d", cand) and re.search(r"[A-Z]", cand):
            r.serial = cand
            used.append(t)
            break
    for t in right:
        m = DATE_SEARCH.search(fix_digits(t.text.strip()))      # also copes with "01/12/202614:34"
        if m:
            d, mth, y = (int(g) for g in m.groups())
            try:
                r.date = dt.date(y, mth, d)
            except ValueError:
                r.flags.append(f"Date '{t.text}' is not a valid DD/MM/YYYY date")
            used.append(t)
            break
    if not r.serial:
        r.flags.append("Serial number not read")
    if r.date is None and not any("Date" in f for f in r.flags):
        r.flags.append("Date not read")


def model_band(toks: List[Tok], W: float, H: float) -> Tuple[float, float]:
    """y-range (top, bottom) of the line that holds the model name."""
    mfp = [t for t in toks if norm(t.text) in ("mfp", "printer", "fax") and t.yc < 0.2 * H and t.xc < 0.5 * W]
    fw = [t for t in toks if norm(t.text).startswith("firmware") and t.yc < 0.3 * H]
    top = (min(mfp, key=lambda t: t.yc).y1) if mfp else 0.07 * H
    bottom = (min(fw, key=lambda t: t.yc).y0) if fw else 0.15 * H
    return top, bottom


_CONFUSE = str.maketrans({"l": "1", "i": "1", "|": "1", "o": "0", "c": "0", "s": "5", "b": "8", "z": "2"})


def match_model(raw: str, known: List[str]) -> Tuple[str, bool, float]:
    """raw OCR text of the model line -> (model, in_known_list, score).

    A model is only "corrected" to a known one when the text is identical, or differs only by
    look-alike characters (l/1/I, O/0, S/5, B/8, Z/2). Near misses such as PA4500x vs MA4500ix
    are NOT silently changed - they are kept as read and flagged for review.
    """
    s = norm(raw)
    if not s:
        return "", False, 0.0
    for m in known:
        if norm(m) == s:
            return m, True, 1.0
    sc = s.translate(_CONFUSE)
    for m in known:
        if norm(m).translate(_CONFUSE) == sc:
            return m, True, 0.95
    rest = s
    for fam_word in ("ecosys", "taskalfa"):               # model part only, e.g. "pa4500x"
        if s.startswith(fam_word):
            rest = s[len(fam_word):]
    # Garbled family name ("fa3212i" for "TASKalfa 3212i"): accept only if the model NUMBER and suffix
    # match exactly one known model and the leftover letters fit that model's family/prefix.
    pat = re.compile(r"([a-z]{0,2})(\d{3,5})([a-z]{0,5})$")
    mo = pat.search(rest)
    if mo:
        lead, num, tail = (g.translate(_CONFUSE) for g in mo.groups())
        cands = []
        for km in known:
            kn = norm(km)
            kmo = pat.search(kn[6:] if kn.startswith("ecosys") else kn[8:] if kn.startswith("taskalfa") else kn)
            if not kmo:
                continue
            klead, knum, ktail = (g.translate(_CONFUSE) for g in kmo.groups())
            fam = "taskalfa" if kn.startswith("tas") else "ecosys"
            if (s.startswith("eco") and fam != "ecosys") or (s.startswith("tas") and fam != "taskalfa"):
                continue
            lead_ok = (lead == klead) or (klead == "" and lead != "" and fam.translate(_CONFUSE).endswith(lead))
            if knum == num and ktail == tail and lead_ok:
                cands.append(km)
        if len(cands) == 1:
            return cands[0], True, 0.9
    m = re.search(r"([a-z]{0,2}\d{3,5}[a-z]{0,5})$", rest)
    if m:
        family = "ECOSYS" if s.startswith("eco") else "TASKalfa" if s.startswith("tas") else ""
        body = m.group(1)
        mm = re.match(r"([a-z]*)(\d+)([a-z]*)$", body)
        if mm:
            body = mm.group(1).upper() + mm.group(2) + mm.group(3)
        return f"{family} {body}".strip(), False, 0.0
    return "", False, 0.0


def parse_counters(toks: List[Tok], W: float, H: float, r: Reading, used: List[Tok]):
    anchors = [t for t in toks if norm(t.text).startswith("counter") and t.yc > 0.12 * H]
    if not anchors:
        r.flags.append("Counters section not found on this page")
        return
    anchor = min(anchors, key=lambda t: t.yc)
    heights = [t.h for t in toks if t.h > 0]
    tol = max(2.0, 0.5 * (statistics.median(heights) if heights else 20.0))

    # ---- column headers on the same row as "Counters"
    headers: List[Tuple[str, float]] = []
    for t in toks:
        if abs(t.yc - anchor.yc) <= tol and t.x0 > anchor.x1:
            n = norm(t.text)
            if n.startswith("single") or n == "singlecolor":
                headers.append(("single", t.xc))
            elif "color" in n or "colour" in n:
                headers.append(("color", t.xc))
            elif "&" in n or n in ("bw", "b"):
                headers.append(("bw", t.xc))
            elif n == "total" or similar(n, "total") >= 0.8:
                headers.append(("total", t.xc))
    # "B & W" is often split into "B", "&", "W": keep one header for it
    seen, merged = set(), []
    for k, x in sorted(headers, key=lambda h: h[1]):
        if k == "bw" and "bw" in seen:
            continue
        seen.add(k)
        merged.append((k, x))
    headers = merged
    is_color = any(k in ("color", "bw") for k, _ in headers)
    r.layout = "color" if is_color else "mono"

    # ---- row labels (Copy / Printer / FAX / Total / Paper Size) under the anchor
    lx0, lx1 = anchor.x0 - 0.015 * W, anchor.x0 + 0.07 * W
    cands = sorted([t for t in toks if lx0 <= t.x0 <= lx1 and t.yc > anchor.yc + tol], key=lambda t: t.yc)
    targets = {"copy": 0.75, "printer": 0.8, "fax": 0.65, "total": 0.8, "printed": 0.85, "paper": 0.8}
    labels = {}
    for t in cands:
        n = norm(t.text)
        best, bs = None, 0.0
        for name, thr in targets.items():
            sc = 1.0 if n == name else (0.95 if (name == "paper" and n.startswith("paper")) else similar(n, name))
            if sc >= thr and sc > bs:
                best, bs = name, sc
        if best and best not in labels and not (best in ("total", "printed") and "paper" in labels):
            labels[best] = t
        if "paper" in labels:
            break
    # Printer-only machines have no Total row: their machine counter is "Printed Pages".
    total_key = "total" if "total" in labels else ("printed" if "printed" in labels else None)
    if total_key is None:
        r.flags.append("Counters 'Total' row not found")
        return
    if "paper" in labels and labels[total_key].yc > labels["paper"].yc:
        r.flags.append("Counters 'Total' row not found above 'Paper Size'")
        return

    # ---- read the numbers on each row
    # Scans are often slightly skewed, so a number is given to the NEAREST label row
    # (by height) instead of using a fixed tolerance.
    row_labels = [(n, labels[n]) for n in ("copy", "printer", "fax", "total", "printed", "paper") if n in labels]
    ys = sorted(t.yc for _, t in row_labels)
    pitch = statistics.median([b - a for a, b in zip(ys, ys[1:])]) if len(ys) > 1 else 3 * tol
    ymax = (labels["paper"].yc if "paper" in labels else labels[total_key].yc + pitch) + pitch / 2
    numeric = [t for t in toks if is_numlike(t.text) and anchor.yc < t.yc < ymax and t.x0 > anchor.x1 - 0.02 * W]
    edges = counter_column_edges(toks, labels, anchor, W, pitch)
    if edges:                                   # stamps / handwriting are not lined up with the real columns
        numeric = [t for t in numeric if min(abs(t.x1 - e) for e in edges) <= 0.035 * W]
    assigned = {n: [] for n, _ in row_labels}
    for t in numeric:
        n, lab = min(row_labels, key=lambda nl: abs(nl[1].yc - t.yc))
        if t.x0 > lab.x1 + 4 and abs(lab.yc - t.yc) <= 0.8 * pitch:
            assigned[n].append(t)

    rows = {}
    for name in ("copy", "printer", "fax", "total", "printed"):
        lab = labels.get(name)
        if lab is None:
            continue
        nums = sorted(assigned[name], key=lambda t: t.xc)
        cells = {}
        if is_color and headers:
            for t in nums:
                kind = min(headers, key=lambda h: abs(h[1] - t.xc))[0]
                if kind in cells:
                    # keep the token that really has digits; two real numbers = conflict
                    old = cells[kind][1]
                    if has_digits(old.text) and has_digits(t.text):
                        r.flags.append(f"Two numbers found in one cell ({name}/{kind})")
                    elif has_digits(t.text):
                        cells[kind] = (parse_int(t.text), t)
                else:
                    cells[kind] = (parse_int(t.text), t)
        else:
            real = [t for t in nums if has_digits(t.text)]
            if real:
                if len(real) > 1:
                    r.flags.append(f"Unexpected extra numbers on '{name}' row")
                t = real[-1]
                cells["total"] = (parse_int(t.text), t)
        rows[name] = cells
        for v, t in cells.values():
            if has_digits(t.text):
                used.append(t)

    block = [anchor] + [t for _, t in row_labels] + [t for lst in assigned.values() for t in lst]
    bx1 = max(t.x1 for t in block)
    by1 = (labels["paper"].y1 if "paper" in labels else labels[total_key].y1 + pitch)
    dup = [t for t in toks if norm(t.text).startswith("duplex") and "paper" in labels and t.yc > labels["paper"].yc
           and t.x0 < anchor.x0 + 0.12 * W]
    if total_key == "printed" and dup:
        by1 = max(by1, min(t.y1 for t in dup) + 2 * pitch)     # keep the paper-size rows in the fast-read area
    r.geom = (max(0.0, (anchor.x0 - 0.04 * W) / W), max(0.0, (anchor.y0 - 0.05 * H) / H),
              min(1.0, (bx1 + 0.04 * W) / W), min(1.0, (by1 + 0.05 * H) / H))

    tot = rows.get(total_key, {})
    if "total" not in tot or tot["total"][0] is None:
        r.flags.append("Total counter not read")
        return
    r.total = tot["total"][0]
    if is_color:
        if "color" not in tot or tot["color"][0] is None:
            r.flags.append("Total Color counter not read")
        else:
            r.color = tot["color"][0]
        if "bw" not in tot or tot["bw"][0] is None:
            r.flags.append("Total B&W counter not read")
        else:
            r.mono = tot["bw"][0]
        if not ({"color", "bw", "total"} <= {k for k, _ in headers}):
            r.flags.append("Counter column headings only partly recognised")
    else:
        r.color = MONO_COLOR_VALUE
        r.mono = r.total

    # ---- cross-checks (catch OCR slips instead of exporting wrong billing numbers)
    if total_key == "printed":
        ps = paper_size_sum(toks, anchor, labels, W, tol)
        if ps is not None and ps != r.total:
            r.flags.append(f"Paper-size counters add up to {ps}, not Printed Pages ({r.total})")
    if is_color and r.color is not None and r.mono is not None:
        if r.color + r.mono != r.total:
            r.flags.append(f"Color + B&W ({r.color + r.mono}) does not equal Total ({r.total})")
    for kind in (("color", "bw", "total") if is_color else ("total",)):
        if kind in tot and tot[kind][0] is not None and "copy" in rows and "printer" in rows:
            s = sum((rows[n].get(kind, (0, None))[0] or 0) for n in ("copy", "printer", "fax") if n in rows)
            if s != tot[kind][0]:
                r.flags.append(f"{kind.upper()} column: Copy+Printer+FAX ({s}) does not equal Total row ({tot[kind][0]})")


def counter_column_edges(toks: List[Tok], labels: dict, anchor: Tok, W: float, pitch: float) -> List[float]:
    """Right-hand edges of the real number columns, learned from the many Paper Size / Scanned Pages
    rows (12+ values per column). Anything not lined up with them (stamp dates, handwriting) is ignored."""
    paper = labels.get("paper")
    if paper is None:
        return []
    dups = [t for t in toks if norm(t.text).startswith("duplex") and t.yc > paper.yc and t.x0 < anchor.x0 + 0.12 * W]
    ymax = min(t.yc for t in dups) if dups else paper.yc + 16 * pitch
    xs = sorted(t.x1 for t in toks if is_numlike(t.text) and has_digits(t.text)
                and paper.yc < t.yc < ymax and t.x0 > anchor.x0 + 0.1 * W)
    clusters, cur = [], []
    for x in xs:
        if cur and x - cur[-1] > 0.02 * W:
            clusters.append(cur)
            cur = []
        cur.append(x)
    if cur:
        clusters.append(cur)
    return [sum(c) / len(c) for c in clusters if len(c) >= 4]


def paper_size_sum(toks: List[Tok], anchor: Tok, labels: dict, W: float, tol: float) -> Optional[int]:
    """Sum of the Paper Size counters (A4, B5, ... Other2). Should equal the machine total."""
    paper = labels.get("paper")
    if paper is None:
        return None
    dups = [t for t in toks if norm(t.text).startswith("duplex") and t.yc > paper.yc and t.x0 < anchor.x0 + 0.12 * W]
    if not dups:
        return None
    ymax = min(t.yc for t in dups) - tol
    rows = sorted([t for t in toks if anchor.x0 + 0.01 * W <= t.x0 <= anchor.x0 + 0.10 * W
                   and paper.yc + tol < t.yc < ymax and not is_numlike(t.text)], key=lambda t: t.yc)
    if len(rows) < 5:
        return None
    ys = [t.yc for t in rows]
    pitch = statistics.median([b - a for a, b in zip(ys, ys[1:])]) or 3 * tol
    best = {}
    for t in toks:
        if is_numlike(t.text) and has_digits(t.text) and paper.yc < t.yc < ymax + tol:
            i = min(range(len(rows)), key=lambda k: abs(rows[k].yc - t.yc))
            if t.x0 > rows[i].x1 + 4 and abs(rows[i].yc - t.yc) <= 0.8 * pitch:
                if i not in best or t.xc > best[i].xc:
                    best[i] = t
    vals = [parse_int(t.text) for t in best.values()]
    if len(vals) < 3 or any(v is None for v in vals):
        return None
    return sum(vals)


def parse_tokens(toks: List[Tok], W: float, H: float, source: str, page: int,
                 known: List[str], model_text_override: Optional[str] = None) -> Reading:
    r = Reading(source=source, page=page)
    used: List[Tok] = []
    parse_header(toks, W, H, r, used)

    top, bottom = model_band(toks, W, H)
    raw = model_text_override
    if raw is None:
        band = sorted([t for t in toks if top - 2 <= t.yc <= bottom + 2 and t.xc < 0.72 * W], key=lambda t: t.x0)
        raw = " ".join(t.text for t in band)
    r.model, in_list, _ = match_model(raw, known)
    if model_text_override is None and not in_list:
        used.extend(band)          # faint outline font scores low; only count it when the model is unverified
    if not r.model:
        r.flags.append("Model not read")
    elif not in_list:
        r.flags.append(f"Model '{r.model}' not in known list - check (add it to known_models.txt)")

    parse_counters(toks, W, H, r, used)

    if used:
        r.confidence = min(t.score for t in used)
        if r.confidence < LOW_CONFIDENCE:
            r.flags.append(f"Low OCR confidence ({r.confidence:.0%})")
    return r


def light_validate(r: Reading) -> List[str]:
    """Re-check a record after manual correction."""
    f = []
    if not r.model:
        f.append("Model missing")
    if not SERIAL_RE.fullmatch(r.serial or ""):
        f.append("Serial number is not 10 letters/digits")
    if r.date is None:
        f.append("Date missing")
    if None in (r.total, r.color, r.mono):
        f.append("A counter is missing")
    elif (r.color or 0) + (r.mono or 0) != r.total:
        f.append("Color + Mono does not equal Total")
    return f


def mark_duplicates(readings: List[Reading]) -> None:
    by_serial = {}
    for r in readings:
        r.dup_note = ""
        if r.serial:
            by_serial.setdefault(r.serial, []).append(r)
    for serial, group in by_serial.items():
        if len(group) < 2:
            continue
        newest = max(group, key=lambda g: (g.date or dt.date.min))
        for g in group:
            others = ", ".join(
                f"{os.path.basename(o.source)} p.{o.page}" for o in group if o is not g)
            tag = "newest" if g is newest else "older"
            g.dup_note = f"Duplicate serial ({tag}); also in {others}"


# --------------------------------------------------------------------------------------
# Persistence: result cache + learned page layouts
# --------------------------------------------------------------------------------------
ENGINE_VERSION = "7"


def user_data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "BillingMeterReading")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return APP_DIR


class JsonStore:
    """Tiny JSON-file key/value store (used for the result cache and the layout memory)."""

    def __init__(self, name: str):
        self.path = os.path.join(user_data_dir(), name)
        self.dirty = 0
        try:
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except Exception:
            self.data = {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, value):
        self.data[key] = value
        self.dirty += 1

    def save(self):
        if not self.dirty:
            return
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh)
            os.replace(tmp, self.path)
            self.dirty = 0
        except OSError:
            pass

    def clear(self):
        self.data = {}
        self.dirty = 1
        self.save()


def file_hash(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def reading_to_dict(r: Reading) -> dict:
    d = asdict(r)
    d["date"] = r.date.isoformat() if r.date else None
    return d


def reading_from_dict(d: dict, source: str) -> Reading:
    d = dict(d)
    d["date"] = dt.date.fromisoformat(d["date"]) if d.get("date") else None
    d["geom"] = tuple(d["geom"]) if d.get("geom") else None
    d["source"] = source
    return Reading(**d)


def looks_upright_text(toks: List[Tok]) -> bool:
    """Real, readable words (not digits that survive being upside-down) -> page is upright."""
    if len(toks) < 8:
        return False
    words = sum(1 for t in toks if re.fullmatch(r"[A-Za-z]{4,}", t.text) and t.score >= 0.9)
    return words >= 5 and sum(t.score for t in toks) / len(toks) >= 0.85


def _good(r: Reading) -> bool:
    """Enough was read to trust this page's identity (rotation retries only happen if not)."""
    return bool(r.serial and r.total is not None and r.model)


def _clean(r: Reading) -> bool:
    return _good(r) and not r.flags


def _needs_verification(r: Reading) -> bool:
    """An OCR-quality problem -> worth a second, sharper read. (Layout problems such as 'Counters
    section not found' or an unlisted model are not fixed by re-reading, so they are skipped.)"""
    return any(not (f.startswith("Model '") or f.startswith("Counters")) for f in r.flags)


def _upright(r: Reading) -> bool:
    """Header (serial + model) was read, so the page is the right way up - no need to try rotations."""
    return bool(r.serial and r.model)


def gpu_available() -> bool:
    try:
        import onnxruntime as ort
        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def default_workers() -> int:
    c = os.cpu_count() or 1
    return max(1, min(4, c // 2)) if c >= 4 else 1


# --------------------------------------------------------------------------------------
# OCR engine wrapper
# --------------------------------------------------------------------------------------
class MeterReader:
    """
    Reading strategy for every page (cheapest first):
      1. text      - the PDF already has a text layer: read it directly, no OCR at all.
      2. fast      - a scan of a model whose page layout is already known: find the text lines
                     (cheap), then recognise ONLY the header and the Counters block.
      3. full      - recognise every line (first page of a model, or if the fast read fails).
      4. verified  - if the result is doubtful, re-read once at higher resolution (+ contrast
                     fix only if the scan background is grey). Turned/upside-down pages are
                     tried at 180/90/270 degrees.
    """

    def __init__(self, quality: str = "standard", use_gpu: bool = False, threads: int = -1,
                 layouts: Optional[dict] = None, verify: bool = True):
        self.quality = quality
        self.long_px = 2000 if quality == "high" else 1700   # longest page side, in pixels
        self.use_gpu = use_gpu
        self.threads = threads
        self.verify = verify
        self.known = load_known_models()
        self.layouts = layouts if layouts is not None else {}
        self._engine = None
        self._engine_hi = None
        self._fast_ok = None          # None = not checked yet, False = this RapidOCR lacks the fast-read steps
        self._doc = None
        self._doc_path = None

    # ---- engines
    def _make_engine(self, **extra):
        """Create RapidOCR. Older/newer versions accept different options, so fall back step by step."""
        from rapidocr_onnxruntime import RapidOCR
        kw = {"intra_op_num_threads": self.threads, "inter_op_num_threads": 1 if self.threads > 0 else -1}
        if self.use_gpu:
            kw.update(det_use_cuda=True, cls_use_cuda=True, rec_use_cuda=True)
        kw.update(extra)
        for attempt in (kw, {k: v for k, v in kw.items() if "cuda" in k or k == "max_side_len"}, {}):
            try:
                return RapidOCR(**attempt)
            except Exception:
                continue
        return RapidOCR()

    @staticmethod
    def _internals_ok(eng) -> bool:
        """The fast 'recognise only part of the page' mode uses RapidOCR's internal steps, which differ
        between package versions. If any is missing the app silently uses the normal full-page read."""
        names = ("load_img", "preprocess", "maybe_add_letterbox", "auto_text_det",
                 "get_crop_img_list", "_get_origin_points", "text_rec", "text_score")
        return all(hasattr(eng, n) for n in names)

    @property
    def engine(self):
        if self._engine is None:
            self._engine = self._make_engine()
        return self._engine

    @property
    def engine_hi(self):
        if self._engine_hi is None:
            self._engine_hi = self._make_engine(max_side_len=3400)
        return self._engine_hi

    # ---- rendering
    def smart_dpi(self, page, long_px: Optional[int] = None) -> float:
        """Resolution that gives ~long_px pixels on the long side, but never more than the scan
        really contains (enlarging a low-resolution scan only costs time)."""
        long_px = long_px or self.long_px
        rect = page.rect
        dpi = long_px / (max(rect.width, rect.height) / 72.0)
        try:
            native = 0.0
            for im in page.get_images(full=True):
                for rc in page.get_image_rects(im[0]):
                    if rc.width > 0.5 * rect.width:
                        native = max(native, im[2] / (rc.width / 72.0))
            if native:
                dpi = min(dpi, native)
        except Exception:
            pass
        return max(72.0, min(dpi, 400.0))

    @staticmethod
    def _render(page, dpi: float) -> np.ndarray:
        pix = page.get_pixmap(dpi=int(round(dpi)), colorspace=fitz.csRGB, alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()

    @staticmethod
    def _enhance(img: np.ndarray) -> np.ndarray:
        """Contrast fix ONLY when the scan background is grey/dirty (never on clean scans)."""
        try:
            import cv2
            gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            if float(np.median(gray)) >= 215:
                return img
            out = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
            return np.stack([out] * 3, axis=-1)
        except Exception:
            return img

    # ---- OCR primitives
    def _ocr(self, img: np.ndarray, eng=None) -> List[Tok]:
        eng = eng or self.engine
        try:
            res, _ = eng(img, use_cls=False)
        except TypeError:                      # very old versions have no use_cls option
            res, _ = eng(img)
        return tokens_from_ocr(res)

    @staticmethod
    def _detect(eng, img: np.ndarray):
        """Find all text lines (fast). Returns (boxes Nx4x2 in image pixels, line crops)."""
        raw_h, raw_w = img.shape[:2]
        im = eng.load_img(img)
        im, ratio_h, ratio_w = eng.preprocess(im)
        rec = {"preprocess": {"ratio_h": ratio_h, "ratio_w": ratio_w}}
        im, rec = eng.maybe_add_letterbox(im, rec)
        dt_boxes, _ = eng.auto_text_det(im)
        if dt_boxes is None or len(dt_boxes) == 0:
            return np.zeros((0, 4, 2)), []
        crops = eng.get_crop_img_list(im, dt_boxes)
        boxes = eng._get_origin_points(dt_boxes, rec, raw_h, raw_w)
        return np.asarray(boxes, dtype=float), crops

    @staticmethod
    def _recognize(eng, boxes, crops, idxs, out: dict):
        idxs = [i for i in idxs if i not in out]
        if not idxs:
            return
        res, _ = eng.text_rec([crops[i] for i in idxs], False)
        for i, item in zip(idxs, res):
            text, score = item[0], float(item[1])
            if text and score >= eng.text_score:
                out[i] = [boxes[i].tolist(), text, score]

    def _refine_model(self, img: np.ndarray, toks: List[Tok], eng) -> Optional[str]:
        """The model name is printed in a faint outline font; re-read that strip enlarged."""
        from PIL import Image, ImageOps
        H, W = img.shape[:2]
        top, bottom = model_band(toks, W, H)
        y0, y1 = max(0, int(top - 6)), min(H, int(bottom + 6))
        if y1 - y0 < 10:
            return None
        crop = Image.fromarray(img[y0:y1, : int(0.75 * W)]).convert("L")
        crop = ImageOps.autocontrast(crop, cutoff=2)
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
        t2 = self._ocr(np.stack([np.array(crop)] * 3, axis=-1), eng)
        t2.sort(key=lambda t: t.x0)
        return " ".join(t.text for t in t2) if t2 else None

    def _refine_if_needed(self, r: Reading, im, toks, eng, source, page) -> Reading:
        if r.model and not any(f.startswith("Model '") for f in r.flags):
            return r
        H, W = im.shape[:2]
        alt = self._refine_model(im, toks, eng)
        if alt:
            m2, in_list2, _ = match_model(alt, self.known)
            if m2 and (in_list2 or not r.model):
                r2 = parse_tokens(toks, W, H, source, page, self.known, model_text_override=alt)
                r2.method = r.method
                return r2
        return r

    # ---- staged reading of an upright scan
    def _staged(self, img: np.ndarray, source: str, page: int, eng) -> dict:
        H, W = img.shape[:2]
        try:
            boxes, crops = self._detect(eng, img)
        except Exception:                          # internals differ in this RapidOCR version
            self._fast_ok = False
            return {"kind": "unsure"}
        n = len(boxes)
        if n < 6:
            return {"kind": "blank"}
        cx = boxes[:, :, 0].mean(axis=1)
        cy = boxes[:, :, 1].mean(axis=1)
        done: dict = {}
        self._recognize(eng, boxes, crops, [i for i in range(n) if cy[i] < 0.22 * H], done)
        htoks = tokens_from_ocr(list(done.values()))
        hn = [norm(t.text) for t in htoks]
        ind = sum([any(similar(x, "status") >= 0.85 for x in hn),
                   any(x.startswith("firmware") for x in hn),
                   any(similar(x, "kyocera") >= 0.8 for x in hn)])
        if ind < 2:
            if ind == 0 and looks_upright_text(htoks):
                return {"kind": "notstatus"}
            return {"kind": "unsure"}               # maybe turned: use the full rotation search

        # layout memory: same model => Counters block is (nearly) in the same place
        top, bottom = model_band(htoks, W, H)
        band = sorted([t for t in htoks if top - 2 <= t.yc <= bottom + 2 and t.xc < 0.72 * W], key=lambda t: t.x0)
        model, in_list, _ = match_model(" ".join(t.text for t in band), self.known)
        override = None
        if not in_list:                              # faint model name: re-read just that strip, enlarged
            alt = self._refine_model(img, htoks, eng)
            if alt:
                m2, in2, _ = match_model(alt, self.known)
                if in2:
                    model, in_list, override = m2, True, alt
        lay = self.layouts.get(norm(model)) if (model and in_list) else None
        if lay:
            x0, y0, x1, y1 = lay
            idxs = [i for i in range(n) if x0 * W <= cx[i] <= x1 * W and y0 * H <= cy[i] <= y1 * H]
            self._recognize(eng, boxes, crops, idxs, done)
            toks = tokens_from_ocr(list(done.values()))
            r = parse_tokens(toks, W, H, source, page, self.known, model_text_override=override)
            if _clean(r):
                r.method = "fast"
                return {"kind": "reading", "reading": r, "toks": toks}
        self._recognize(eng, boxes, crops, range(n), done)
        toks = tokens_from_ocr(list(done.values()))
        r = parse_tokens(toks, W, H, source, page, self.known, model_text_override=override)
        r.method = "full"
        return {"kind": "reading", "reading": r, "toks": toks}

    def read_image(self, img: np.ndarray, source: str, page: int, eng=None, staged: bool = True):
        """-> (Reading | None, skip_reason | None).  Tries 0/180/90/270 deg if the page is turned."""
        eng = eng or self.engine
        best: Optional[Reading] = None
        ks = (0, 2, 1, 3)
        if staged and self._fast_ok is None:
            self._fast_ok = self._internals_ok(eng)
        if staged and self._fast_ok:
            try:
                res = self._staged(img, source, page, eng)
            except Exception:                      # any problem in the fast path -> normal full-page read
                self._fast_ok = False
                res = {"kind": "unsure"}
            kind = res["kind"]
            if kind == "blank":
                return None, "Blank page"
            if kind == "notstatus":
                return None, "Not a Kyocera status page"
            if kind == "reading":
                r = self._refine_if_needed(res["reading"], img, res["toks"], eng, source, page)
                if _upright(r):
                    return r, None
                best, ks = r, (2, 1, 3)
        for k in ks:
            im = img if k == 0 else np.ascontiguousarray(np.rot90(img, k))
            H, W = im.shape[:2]
            toks = self._ocr(im, eng)
            if k == 0 and len(toks) < 6:
                return None, "Blank page"
            if looks_like_status_page(toks, H):
                r = parse_tokens(toks, W, H, source, page, self.known)
                r.method = "full"
                r = self._refine_if_needed(r, im, toks, eng, source, page)
                if _upright(r):
                    return r, None
                if best is None or len(r.flags) < len(best.flags):
                    best = r
                continue
            if k == 0 and looks_upright_text(toks):
                return None, "Not a Kyocera status page"
        if best is not None:
            return best, None
        return None, "Not a Kyocera status page"

    # ---- one page
    def _read_text_layer(self, page, source: str, pageno: int) -> Optional[Reading]:
        """Searchable PDF: take the words straight from the PDF (no OCR, no rendering)."""
        if page.rotation:
            return None
        words = page.get_text("words")
        if len(words) < 40:
            return None
        toks = [Tok(w[0], w[2], w[1], w[3], str(w[4]), 1.0) for w in words if str(w[4]).strip()]
        W, H = page.rect.width, page.rect.height
        if not looks_like_status_page(toks, H):
            return None
        r = parse_tokens(toks, W, H, source, pageno, self.known)
        return r if _clean(r) else None

    @staticmethod
    def _better(a: Reading, b: Reading) -> bool:
        return (len(a.flags), -a.confidence) < (len(b.flags), -b.confidence)

    def read_page(self, page, source: str, pageno: int):
        t0 = time.time()
        r = self._read_text_layer(page, source, pageno)
        if r is not None:
            r.method, r.seconds = "text", time.time() - t0
            return r, None
        img = self._render(page, self.smart_dpi(page))
        r, why = self.read_image(img, source, pageno)
        if r is not None and self.verify and _needs_verification(r):
            hi = self._enhance(self._render(page, self.smart_dpi(page, 3000)))
            r2, _ = self.read_image(hi, source, pageno, eng=self.engine_hi, staged=False)
            if r2 is not None and self._better(r2, r):
                r2.method = "verified"
                r = r2
            r.reprocessed = True
        if r is not None:
            r.seconds = time.time() - t0
        return r, why

    def _open(self, path: str):
        if self._doc_path != path:
            if self._doc is not None:
                self._doc.close()
            self._doc, self._doc_path = fitz.open(path), path
        return self._doc

    def read_one(self, path: str, pageno: int):
        """-> (pageno, Reading | None, Skipped | None)  - never raises."""
        try:
            r, why = self.read_page(self._open(path)[pageno - 1], path, pageno)
        except Exception as exc:
            r, why = None, f"Page could not be processed ({exc})"
        if r is not None:
            if r.geom and not r.flags and r.model:           # remember where this model keeps its counters
                self.layouts[norm(r.model)] = r.geom
            return pageno, r, None
        return pageno, None, Skipped(path, pageno, why or "Skipped")

    def read_file(self, path: str, cancel: Callable[[], bool] = lambda: False
                  ) -> Iterator[Tuple[int, Optional[Reading], Optional[Skipped]]]:
        n = count_pages(path)
        if n <= 0:
            yield 0, None, Skipped(path, 0, "File could not be opened")
            return
        for p in range(1, n + 1):
            if cancel():
                return
            yield self.read_one(path, p)

    def render_preview(self, path: str, page: int, dpi: int = 110):
        doc = fitz.open(path)
        try:
            return self._render(doc[page - 1], dpi)
        finally:
            doc.close()


def diagnose() -> str:
    """Text report of the installed components - send this if something does not work."""
    import platform
    import importlib.metadata as md
    lines = [f"Python ............ {platform.python_version()} ({platform.system()} {platform.machine()})"]
    for pkg in ("rapidocr-onnxruntime", "onnxruntime", "pymupdf", "numpy", "opencv-python", "pillow", "openpyxl"):
        try:
            lines.append(f"{pkg:<22} {md.version(pkg)}")
        except Exception:
            lines.append(f"{pkg:<22} NOT INSTALLED")
    try:
        r = MeterReader()
        eng = r.engine
        lines.append(f"Fast-read steps ... {'available' if r._internals_ok(eng) else 'not in this version (normal full-page read is used)'}")
        res = r._ocr(np.full((120, 400, 3), 255, dtype=np.uint8))
        lines.append("OCR engine test ... OK (engine runs)")
    except Exception as exc:
        lines.append(f"OCR engine test ... FAILED: {exc}")
    lines.append(f"GPU (CUDA) ........ {'available' if gpu_available() else 'not available'}")
    return "\n".join(lines)


SUPPORTED = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")


def collect_files(paths) -> List[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, _, files in os.walk(p):
                for f in sorted(files):
                    if f.lower().endswith(SUPPORTED):
                        out.append(os.path.join(root, f))
        elif p.lower().endswith(SUPPORTED) and os.path.exists(p):
            out.append(p)
    return out


def count_pages(path: str) -> int:
    """Number of pages, or 0 if the file cannot be opened."""
    try:
        with fitz.open(path) as d:
            return len(d)
    except Exception:
        return 0


# --------------------------------------------------------------------------------------
# Batch runner: cache -> parallel workers -> progress statistics
# --------------------------------------------------------------------------------------
_WORKER: Optional[MeterReader] = None


def _init_worker(cfg: dict):
    global _WORKER
    _WORKER = MeterReader(quality=cfg["quality"], use_gpu=cfg["gpu"], threads=cfg["threads"],
                          layouts=dict(cfg.get("layouts", {})), verify=cfg["verify"])
    _ = _WORKER.engine                                  # load the models once per worker


def _work_page(path: str, pageno: int, layouts: dict):
    _WORKER.layouts.update(layouts)
    return _WORKER.read_one(path, pageno)


def run_batch(files: List[str], cfg: dict, emit: Callable[[tuple], None],
              cancel: Callable[[], bool] = lambda: False) -> dict:
    """
    cfg: quality ('standard'|'high'), workers (0 = auto), gpu, use_cache, verify.
    emit() receives: ('max', n) ('reading', Reading) ('skip', Skipped)
                     ('progress', stats_dict, current_name)
    Returns the final statistics dictionary.
    """
    t_start = time.time()
    use_cache = cfg.get("use_cache", True)
    cache = JsonStore("readings_cache.json") if use_cache else None
    layout_store = JsonStore("layouts.json")
    layouts = {k: tuple(v) for k, v in layout_store.data.items()}
    known_sig = hashlib.sha1("|".join(load_known_models()).encode()).hexdigest()[:8]

    # ---- plan every page of every file
    plan = []                                          # (seq, path, fhash, pageno)
    unreadable = []
    for path in files:
        n = count_pages(path)
        if n <= 0:
            unreadable.append(path)
            continue
        fh = file_hash(path) if cache else None
        for p in range(1, n + 1):
            plan.append((len(plan), path, fh, p))
    total = len(plan) + len(unreadable)
    emit(("max", total))

    stats = dict(total=total, done=0, cache_hits=0, text=0, fast=0, full=0, verified=0, reprocessed=0,
                 readings=0, skipped=0, conf_sum=0.0, conf_n=0, page_seconds=0.0, ocr_pages=0,
                 workers=1, gpu=False, elapsed=0.0, pages_per_min=0.0, eta=0.0, cancelled=False)

    def snapshot(name=""):
        el = max(1e-6, time.time() - t_start)
        stats["elapsed"] = el
        stats["pages_per_min"] = stats["done"] / el * 60.0
        remaining = stats["total"] - stats["done"]
        stats["eta"] = remaining / (stats["done"] / el) if stats["done"] else 0.0
        stats["avg_page_seconds"] = stats["page_seconds"] / max(1, stats["ocr_pages"])
        stats["avg_confidence"] = stats["conf_sum"] / stats["conf_n"] if stats["conf_n"] else 0.0
        emit(("progress", dict(stats), name))

    def keyfor(fh, p):
        return f"{ENGINE_VERSION}:{known_sig}:{fh}:{p}"

    def accept(seq, path, fh, p, res_reading, res_skip, from_cache=False):
        stats["done"] += 1
        if res_reading is not None:
            r = res_reading
            r.seq = seq
            stats["readings"] += 1
            if from_cache:
                r.method = "cache"
                stats["cache_hits"] += 1
            else:
                stats[r.method if r.method in ("text", "fast", "full", "verified") else "full"] += 1
                stats["page_seconds"] += r.seconds
                stats["ocr_pages"] += 1
                if r.reprocessed:
                    stats["reprocessed"] += 1
                if r.geom and not r.flags and r.model:
                    layouts[norm(r.model)] = r.geom
                if cache is not None:
                    cache.put(keyfor(fh, p), {"reading": reading_to_dict(r)})
            stats["conf_sum"] += r.confidence
            stats["conf_n"] += 1
            emit(("reading", r))
        else:
            sk = res_skip
            stats["skipped"] += 1
            if from_cache:
                stats["cache_hits"] += 1
            elif cache is not None and sk.reason == "Blank page":
                cache.put(keyfor(fh, p), {"skipped": sk.reason})
            emit(("skip", sk))
        snapshot(f"{os.path.basename(path)}  page {p}")

    for path in unreadable:
        stats["done"] += 1
        stats["skipped"] += 1
        emit(("skip", Skipped(path, 0, "File could not be opened")))
    # ---- cache hits first (no OCR at all)
    pending = []
    for item in plan:
        seq, path, fh, p = item
        hit = cache.get(keyfor(fh, p)) if cache else None
        if hit and "reading" in hit:
            accept(seq, path, fh, p, reading_from_dict(hit["reading"], path), None, from_cache=True)
        elif hit and "skipped" in hit:
            accept(seq, path, fh, p, None, Skipped(path, p, hit["skipped"]), from_cache=True)
        else:
            pending.append(item)
        if cancel():
            break

    # ---- OCR the rest, in parallel
    gpu = bool(cfg.get("gpu")) and gpu_available()
    workers = int(cfg.get("workers") or 0) or default_workers()
    workers = max(1, min(workers, len(pending) or 1, 8))
    if gpu:
        workers = min(workers, 2)
    cores = os.cpu_count() or 1
    threads = max(1, cores // workers) if workers > 1 else -1
    stats["workers"], stats["gpu"] = workers, gpu
    wcfg = dict(quality=cfg.get("quality", "standard"), gpu=gpu, threads=threads,
                verify=cfg.get("verify", True), layouts=layouts)

    if pending and not cancel():
        if workers == 1:
            reader = MeterReader(quality=wcfg["quality"], use_gpu=gpu, threads=threads,
                                 layouts=layouts, verify=wcfg["verify"])
            for seq, path, fh, p in pending:
                if cancel():
                    stats["cancelled"] = True
                    break
                _, r, sk = reader.read_one(path, p)
                accept(seq, path, fh, p, r, sk)
        else:
            from concurrent.futures import ProcessPoolExecutor, as_completed
            pool = ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(wcfg,))
            try:
                futs = {pool.submit(_work_page, path, p, dict(layouts)): (seq, path, fh, p)
                        for seq, path, fh, p in pending}
                for fut in as_completed(futs):
                    seq, path, fh, p = futs[fut]
                    try:
                        _, r, sk = fut.result()
                    except Exception as exc:
                        r, sk = None, Skipped(path, p, f"Page could not be processed ({exc})")
                    accept(seq, path, fh, p, r, sk)
                    if cancel():
                        stats["cancelled"] = True
                        for f in futs:
                            f.cancel()
                        break
            finally:
                pool.shutdown(wait=True, cancel_futures=True)

    stats["cancelled"] = stats["cancelled"] or cancel()
    if cache is not None:
        cache.save()
    for k, v in layouts.items():
        layout_store.data[k] = list(v)
    layout_store.dirty = 1
    layout_store.save()
    snapshot("")
    return stats


if __name__ == "__main__":      # quick command-line test:  python extractor.py file1.pdf file2.pdf
    import multiprocessing
    multiprocessing.freeze_support()
    results: List[Reading] = []

    def _emit(ev):
        if ev[0] == "reading":
            rd = ev[1]
            results.append(rd)
            print(f"{os.path.basename(rd.source)} p{rd.page}: {rd.model} | {rd.serial} | {rd.date} | "
                  f"total={rd.total} color={rd.color} mono={rd.mono} | {rd.layout} | {rd.status} "
                  f"{rd.notes} [{rd.method} {rd.seconds:.1f}s]")
        elif ev[0] == "skip":
            print(f"{os.path.basename(ev[1].source)} p{ev[1].page}: SKIPPED - {ev[1].reason}")

    st = run_batch(collect_files(sys.argv[1:]), dict(use_cache=False), _emit)
    print({k: (round(v, 2) if isinstance(v, float) else v) for k, v in st.items()})

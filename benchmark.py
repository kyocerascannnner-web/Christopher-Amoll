"""
benchmark.py - measure speed AND accuracy of the reading engine against verified answers.

Usage:
    python benchmark.py ground_truth.csv folder_or_files... [--quality standard|high] [--workers N] [--gpu]

ground_truth.csv columns (one row per verified page):
    file,page,model,serial,date,total,color,mono          (date = DD/MM/YYYY)

Reports
  * exact-match rate per field,
  * CER  (character error rate)  for model + serial (edit distance / true length),
  * WER-style "field error rate" over the 6 fields (a wrong or missing field = 1 word error),
  * pages per minute, average seconds per page, average confidence, pages re-read, route counts.
Pages are always read fresh (memory/cache is not used) so the timings are honest.
"""
import argparse
import csv
import multiprocessing
import os
import sys

import extractor as ex


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("truth")
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--quality", default="standard")
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--gpu", action="store_true")
    a = ap.parse_args()

    truth = {}
    with open(a.truth, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            truth[(row["file"].strip().lower(), int(row["page"]))] = row

    readings = {}
    def emit(ev):
        if ev[0] == "reading":
            r = ev[1]
            readings[(os.path.basename(r.source).lower(), r.page)] = r

    st = ex.run_batch(ex.collect_files(a.inputs),
                      dict(quality=a.quality, workers=a.workers, gpu=a.gpu, use_cache=False), emit)

    fields = ["model", "serial", "date", "total", "color", "mono"]
    hits = {f: 0 for f in fields}
    n = cer_chars = cer_err = word_err = 0
    for key, t in truth.items():
        r = readings.get(key)
        got = {"model": r.model if r else "", "serial": r.serial if r else "",
               "date": r.date.strftime("%d/%m/%Y") if (r and r.date) else "",
               "total": str(r.total) if (r and r.total is not None) else "",
               "color": str(r.color) if (r and r.color is not None) else "",
               "mono": str(r.mono) if (r and r.mono is not None) else ""}
        n += 1
        for f in fields:
            want = t[f].strip()
            ok = got[f] == want
            hits[f] += ok
            word_err += (not ok)
        for f in ("model", "serial"):
            want = t[f].strip()
            cer_chars += len(want)
            cer_err += edit_distance(got[f], want)

    print(f"\nPages with verified answers: {n}   (found {sum(1 for k in truth if k in readings)})")
    for f in fields:
        print(f"  {f:<8} exact match: {hits[f]}/{n}  ({hits[f] / max(1, n):.1%})")
    print(f"  CER (model+serial): {cer_err / max(1, cer_chars):.2%}")
    print(f"  Field error rate (WER-style, 6 fields/page): {word_err / max(1, n * len(fields)):.2%}")
    print("\nSpeed")
    print(f"  total time {st['elapsed']:.1f} s | {st['pages_per_min']:.1f} pages/min | "
          f"avg {st.get('avg_page_seconds', 0):.1f} s/page | avg confidence {st.get('avg_confidence', 0):.0%}")
    print(f"  routes: text {st['text']}, fast {st['fast']}, full {st['full']}, re-read {st['reprocessed']} | "
          f"workers {st['workers']} | GPU {st['gpu']}")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()

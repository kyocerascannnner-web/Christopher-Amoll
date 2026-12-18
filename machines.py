"""
machines.py - the "Machines base": register of Client Name / Model / Serial Number.

Every reading is matched to the register by SERIAL NUMBER and the client name is filled in
before the report is produced.
  * exact serial                      -> client filled in
  * serial differs only by look-alike  -> client filled in, status CHECK SERIAL (the scanned serial is
    characters (O/0, I/1, S/5, B/8 ...)    kept - either the scan or the register may have the slip)
  * one character different           -> NOT matched, closest register serial suggested
  * not in register                   -> status NOT IN BASE
  * model on the page differs         -> status MODEL DIFFERS
The register is kept on this computer (offline) and can be imported from Excel / CSV.
"""
from __future__ import annotations

import csv
import json
import os
import re
from typing import Dict, List, Optional, Tuple

import extractor as ex

_SER_CONF = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"})
_CLIENT_KEYS = ("client", "customer", "company", "account", "organisation", "organization", "name")
_MODEL_KEYS = ("model", "machine", "printer", "device", "equipment")
_SERIAL_KEYS = ("serial", "s/n", "sn", "serialno")


def norm_serial(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", s or "").upper()


def _model_key(m: str) -> str:
    s = ex.norm(m)
    for fam in ("ecosys", "taskalfa"):
        if s.startswith(fam):
            s = s[len(fam):]
    return s.translate(ex._CONFUSE)


class MachineBase:
    FILE = "machines_base.json"

    def __init__(self, path: Optional[str] = None):
        self.path = path or os.path.join(ex.user_data_dir(), self.FILE)
        self.items: Dict[str, Dict[str, str]] = {}
        self.load()

    # ---------------------------------------------------------------- storage
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                self.items = json.load(fh)
        except Exception:
            self.items = {}

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.items, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def __len__(self):
        return len(self.items)

    def rows(self) -> List[Tuple[str, str, str]]:
        """[(client, model, serial)] sorted by client then serial."""
        return sorted(((v.get("client", ""), v.get("model", ""), k) for k, v in self.items.items()),
                      key=lambda x: (x[0].lower(), x[2]))

    # ---------------------------------------------------------------- editing
    def add(self, client: str, model: str, serial: str, save: bool = True) -> str:
        key = norm_serial(serial)
        if not key:
            raise ValueError("Serial number is required")
        if not client.strip():
            raise ValueError("Client name is required")
        status = "updated" if key in self.items else "added"
        self.items[key] = {"client": client.strip(), "model": model.strip()}
        if save:
            self.save()
        return status

    def replace(self, old_serial: str, client: str, model: str, serial: str):
        old = norm_serial(old_serial)
        new = norm_serial(serial)
        if new != old and new in self.items:
            raise ValueError(f"Serial {new} already exists in the machines base")
        self.items.pop(old, None)
        self.add(client, model, serial)

    def delete(self, serial: str):
        self.items.pop(norm_serial(serial), None)
        self.save()

    def clear(self):
        self.items = {}
        self.save()

    # ---------------------------------------------------------------- import / export
    @staticmethod
    def _read_table(path: str) -> List[List[str]]:
        ext = os.path.splitext(path)[1].lower()
        if ext in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            ws = wb.worksheets[0]
            return [["" if c is None else str(c).strip() for c in row] for row in ws.iter_rows(values_only=True)]
        if ext in (".csv", ".txt"):
            with open(path, newline="", encoding="utf-8-sig") as fh:
                sample = fh.read(4096)
                fh.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                return [[c.strip() for c in row] for row in csv.reader(fh, dialect)]
        raise ValueError("Use an Excel (.xlsx) or CSV file. Old .xls files: open in Excel and 'Save as' .xlsx.")

    def import_file(self, path: str) -> dict:
        table = [r for r in self._read_table(path) if any(c for c in r)]
        if not table:
            raise ValueError("The file is empty.")
        # find the header row (first 10 rows) by keywords; default column order Client, Model, Serial
        ci = mi = si = None
        start = 0
        for n, row in enumerate(table[:10]):
            low = [c.lower() for c in row]
            def find(keys):
                for i, c in enumerate(low):
                    if any(k in c for k in keys):
                        return i
                return None
            s_i = find(_SERIAL_KEYS)
            if s_i is not None:
                low2 = list(low)
                low2[s_i] = ""
                c_i = next((i for i, c in enumerate(low2) if any(k in c for k in _CLIENT_KEYS)), None)
                m_i = next((i for i, c in enumerate(low2) if any(k in c for k in _MODEL_KEYS) and i != c_i), None)
                if c_i is not None:
                    ci, mi, si, start = c_i, m_i, s_i, n + 1
                    break
        if si is None:
            ci, mi, si, start = 0, 1, 2, 0
        added = updated = skipped = 0
        problems: List[str] = []
        for n, row in enumerate(table[start:], start + 1):
            get = lambda i: row[i].strip() if (i is not None and i < len(row)) else ""
            client, model, serial = get(ci), get(mi), get(si)
            if not serial and not client:
                continue
            try:
                res = self.add(client, model, serial, save=False)
                added += res == "added"
                updated += res == "updated"
            except ValueError as exc:
                skipped += 1
                if len(problems) < 8:
                    problems.append(f"row {n}: {exc}")
        self.save()
        return dict(added=added, updated=updated, skipped=skipped, problems=problems)

    def export_xlsx(self, path: str):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Machines base"
        ws.append(["Client Name", "Model", "Serial Number"])
        for row in self.rows():
            ws.append(list(row))
        _style_sheet(ws, [34, 24, 18])
        wb.save(path)

    @staticmethod
    def save_template(path: str):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Machines base"
        ws.append(["Client Name", "Model", "Serial Number"])
        ws.append(["Example Client Ltd", "ECOSYS P3145dn", "R4J2439685"])
        _style_sheet(ws, [34, 24, 18])
        wb.save(path)

    # ---------------------------------------------------------------- matching
    def lookup(self, serial: str):
        """-> (register_serial | None, how, note)   how in exact|corrected|near|missing"""
        s = norm_serial(serial)
        if not s:
            return None, "missing", "No serial number to match against the machines base"
        if s in self.items:
            return s, "exact", ""
        cs = s.translate(_SER_CONF)
        cands = [k for k in self.items if len(k) == len(s) and k.translate(_SER_CONF) == cs]
        if len(cands) == 1:
            return cands[0], "corrected", (f"Serial read as {s}; the machines base has {cands[0]} (differs only by look-alike "
                                           f"characters such as O/0, I/1) - confirm which is right")
        near = [k for k in self.items if len(k) == len(s) and sum(a != b for a, b in zip(k, s)) == 1]
        if len(near) == 1:
            v = self.items[near[0]]
            return None, "near", (f"Serial {s} is not in the machines base; closest is {near[0]} "
                                  f"({v.get('client', '')}) - check the scan")
        return None, "missing", f"Serial {s} is not in the machines base"

    def apply(self, r) -> None:
        """Fill client name (and fix OCR-slipped serial) on one reading. No-op if the base is empty."""
        r.client, r.base_state, r.base_note, r.base_serial = "", "", "", ""
        if not self.items:
            return
        key, how, note = self.lookup(r.serial)
        if key is None:
            r.base_state, r.base_note = how, note
            return
        m = self.items[key]
        r.client = m.get("client", "")
        r.base_serial = key
        r.base_state, r.base_note = "ok", ""
        if how == "corrected":                      # never overwrite the scanned serial silently
            r.base_state, r.base_note = "corrected", note
        bm = m.get("model", "")
        if bm and r.model and _model_key(bm) != _model_key(r.model):
            r.base_state = "model"
            r.base_note = (r.base_note + "; " if r.base_note else "") + \
                f"Model differs from machines base (scan: {r.model}, base: {bm})"

    def apply_all(self, readings) -> None:
        for r in readings:
            self.apply(r)

    def not_read(self, readings) -> List[Tuple[str, str, str]]:
        """Register machines that have no reading in this batch."""
        seen = {r.base_serial or norm_serial(r.serial) for r in readings}
        return [row for row in self.rows() if row[2] not in seen]


def _style_sheet(ws, widths):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
        c.alignment = Alignment(horizontal="center", vertical="center")
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

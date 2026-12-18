"""
Billing Meter Reading App  -  offline desktop program (Windows / macOS / Linux).
Designed by Christopher Amoll with the Help of Ann Nyambu.

1. Keep your MACHINES BASE (Client Name, Model, Serial Number) up to date - import it from Excel/CSV
   or add machines by hand.
2. Add scanned Kyocera Status Pages (PDF or image, many files, many pages per PDF) and press Start.
3. Every reading is matched to the machines base by serial number and the client name is filled in.
4. Check anything marked REVIEW / NOT IN BASE / MODEL DIFFERS / CHECK SERIAL / DUPLICATE, then export the Excel report.
Nothing is uploaded anywhere: all reading happens on this computer.
"""
import datetime as dt
import multiprocessing
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import extractor as ex
import machines as mc

try:                                   # optional drag-and-drop support (pip install tkinterdnd2)
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAVE_DND = True
except Exception:
    HAVE_DND = False

APP_TITLE = "Billing Meter Reading App"
CREDIT = "Designed by Christopher Amoll with the Help of Ann Nyambu"

# ----------------------------------------------------------------------------- colours
BG, NAVY, BLUE, GREEN = "#EEF3FA", "#16365C", "#2E86DE", "#27AE60"
RED, ORANGE, PURPLE, TEAL = "#E74C3C", "#F39C12", "#8E44AD", "#16A085"
TEXT, MUTED = "#1B2A3A", "#5D6D7E"
ROW_COLOURS = {                      # status -> row background
    "OK (edited)": "#DDF3E4",
    "REVIEW": "#FFF3B0",
    "DUPLICATE": "#FFDDB8",
    "NOT IN BASE": "#FAD4D4",
    "MODEL DIFFERS": "#E8DAF5",
    "CHECK SERIAL": "#CFEFF5",
}

COLUMNS = [  # key, heading, width, editable
    ("status", "Status", 128, False),
    ("client", "Client name", 190, False),
    ("source", "Source file", 160, False),
    ("page", "Page", 45, False),
    ("model", "Model", 150, True),
    ("serial", "Serial number", 110, True),
    ("date", "Date", 90, True),
    ("total", "Total counter", 105, True),
    ("color", "Total color", 95, True),
    ("mono", "Total mono", 95, True),
    ("notes", "Notes", 420, False),
]
EDITABLE = {k for k, _, _, e in COLUMNS if e}


def fmt_int(v):
    return "" if v is None else f"{v:,}"


def shade(hex_colour, factor):
    """Lighter (factor > 1) or darker (< 1) version of a colour."""
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    if factor > 1:
        r, g, b = (min(255, int(c + (255 - c) * (factor - 1))) for c in (r, g, b))
    else:
        r, g, b = (int(c * factor) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def setup_style(root):
    st = ttk.Style()
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=BG)
    st.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 10))
    st.configure("Sub.TLabel", foreground=MUTED, background=BG)
    for name, col in (("Blue", BLUE), ("Green", GREEN), ("Purple", PURPLE), ("Orange", ORANGE)):
        st.configure(f"{name}.TLabelframe", background=BG, bordercolor=col, borderwidth=2, relief="solid")
        st.configure(f"{name}.TLabelframe.Label", background=BG, foreground=col, font=("Segoe UI", 11, "bold"))
    for name, col in (("Blue", BLUE), ("Green", GREEN), ("Red", RED), ("Orange", ORANGE),
                      ("Purple", PURPLE), ("Teal", TEAL), ("Navy", NAVY)):
        st.configure(f"{name}.TButton", background=col, foreground="white", padding=(12, 6),
                     font=("Segoe UI", 10, "bold"), borderwidth=0, focusthickness=0)
        st.map(f"{name}.TButton", background=[("disabled", "#B8C2CC"), ("active", shade(col, 1.25))],
               foreground=[("disabled", "#F2F2F2")])
    st.configure("TNotebook", background=BG, borderwidth=0)
    st.configure("TNotebook.Tab", padding=(16, 8), background="#D3E2F4", foreground=NAVY, font=("Segoe UI", 10, "bold"))
    st.map("TNotebook.Tab", background=[("selected", BLUE), ("active", "#B5D0F0")],
           foreground=[("selected", "white")])
    st.configure("Treeview", rowheight=26, background="white", fieldbackground="white", foreground=TEXT)
    st.configure("Treeview.Heading", background=NAVY, foreground="white", font=("Segoe UI", 10, "bold"), relief="flat")
    st.map("Treeview.Heading", background=[("active", BLUE)])
    st.map("Treeview", background=[("selected", BLUE)], foreground=[("selected", "white")])
    st.configure("Green.Horizontal.TProgressbar", troughcolor="#D5DDE6", background=GREEN, thickness=18, borderwidth=0)
    st.configure("TCheckbutton", background=BG)
    st.configure("TEntry", fieldbackground="white")


class MachineDialog(tk.Toplevel):
    """Add / edit one machine of the base."""

    def __init__(self, parent, title, client="", model="", serial=""):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        head = tk.Label(self, text=title, bg=PURPLE, fg="white", font=("Segoe UI", 12, "bold"), padx=14, pady=8)
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.vars = {}
        for i, (key, label, val) in enumerate((("client", "Client name", client), ("model", "Model", model),
                                               ("serial", "Serial number", serial)), 1):
            ttk.Label(self, text=label + ":").grid(row=i, column=0, sticky="e", padx=(14, 6), pady=7)
            v = tk.StringVar(value=val)
            e = ttk.Entry(self, textvariable=v, width=38)
            e.grid(row=i, column=1, padx=(0, 14), pady=7)
            self.vars[key] = v
            if i == 1:
                e.focus_set()
        bar = ttk.Frame(self)
        bar.grid(row=4, column=0, columnspan=2, pady=(6, 12))
        ttk.Button(bar, text="Save", style="Green.TButton", command=self._ok).pack(side="left", padx=6)
        ttk.Button(bar, text="Cancel", style="Red.TButton", command=self.destroy).pack(side="left", padx=6)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window(self)

    def _ok(self):
        c, m, s = (self.vars[k].get().strip() for k in ("client", "model", "serial"))
        if not c or not s:
            messagebox.showwarning(APP_TITLE, "Client name and serial number are required.", parent=self)
            return
        self.result = (c, m, s)
        self.destroy()


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("1360x860")
        root.minsize(1020, 640)
        setup_style(root)
        self.files = []
        self.readings = []            # list[ex.Reading], same order as tree rows
        self.skipped = []
        self.q = queue.Queue()
        self.worker = None
        self.cancel_flag = False
        self.reader = None
        self.gpu_ok = ex.gpu_available()
        self.base = mc.MachineBase()
        self._build()
        self._refresh_base_tree()
        self.root.after(150, self._poll)

    # ------------------------------------------------------------------ UI
    def _build(self):
        r = self.root

        # ---- banner
        banner = tk.Frame(r, bg=NAVY)
        banner.pack(fill="x")
        tk.Label(banner, text="  Billing Meter Reading App", bg=NAVY, fg="white",
                 font=("Segoe UI", 20, "bold")).pack(side="left", pady=10)
        tk.Label(banner, text="offline - nothing leaves this computer", bg=NAVY, fg="#9CC3EC",
                 font=("Segoe UI", 10)).pack(side="left", padx=14, pady=(14, 0))
        right = tk.Frame(banner, bg=NAVY)
        right.pack(side="right", padx=16)
        self.base_badge = tk.Label(right, text="", bg=PURPLE, fg="white", font=("Segoe UI", 10, "bold"), padx=12, pady=5)
        self.base_badge.pack(anchor="e", pady=(8, 2))
        tk.Label(right, text=CREDIT, bg=NAVY, fg="#9CC3EC", font=("Segoe UI", 9, "italic")).pack(anchor="e", pady=(0, 6))
        stripe = tk.Frame(r, height=5)
        stripe.pack(fill="x")
        for col in (BLUE, GREEN, ORANGE, RED, PURPLE, TEAL):
            tk.Frame(stripe, bg=col, height=5).pack(side="left", fill="x", expand=True)

        # ---- bottom bar
        bar = ttk.Frame(r, padding=(14, 0, 14, 10))
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="🔍 Preview page", style="Blue.TButton", command=self.preview).pack(side="left")
        ttk.Button(bar, text="Add to machines base...", style="Green.TButton", command=self.add_selected_to_base).pack(side="left", padx=6)
        ttk.Button(bar, text="↻ Re-match", style="Teal.TButton", command=self.rematch).pack(side="left")
        ttk.Button(bar, text="Remove rows", style="Orange.TButton", command=self.remove_rows).pack(side="left", padx=6)
        ttk.Button(bar, text="Keep newest per serial", style="Navy.TButton", command=self.keep_newest).pack(side="left")
        ttk.Button(bar, text="⇪  Export report to Excel...", style="Purple.TButton", command=self.export).pack(side="right")
        ttk.Label(bar, text="Tip: double-click a cell to correct it", style="Sub.TLabel").pack(side="right", padx=14)

        # ---- 1. upload box
        box = ttk.LabelFrame(r, text=" 1. Upload scanned status pages ", padding=8, style="Blue.TLabelframe")
        box.pack(fill="x", padx=14, pady=(10, 4))
        left = ttk.Frame(box)
        left.pack(side="left", fill="both", expand=True)
        self.drop = tk.Label(left, text="", bg="#DCEBFB", fg=NAVY, relief="groove", bd=2, height=2,
                             font=("Segoe UI", 10, "bold"))
        self.drop.pack(fill="x", pady=(0, 6))
        lf = ttk.Frame(left)
        lf.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(lf, height=2, selectmode="extended", activestyle="none",
                                  selectbackground=BLUE, bg="white", relief="solid", bd=1)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        btns = ttk.Frame(box)
        btns.pack(side="left", padx=(10, 0), fill="y")
        ttk.Button(btns, text="＋ Add files...", style="Blue.TButton", command=self.add_files).pack(fill="x", pady=2)
        ttk.Button(btns, text="＋ Add folder...", style="Teal.TButton", command=self.add_folder).pack(fill="x", pady=2)
        ttk.Button(btns, text="Remove selected", style="Orange.TButton", command=self.remove_files).pack(fill="x", pady=2)
        ttk.Button(btns, text="Clear list", style="Red.TButton", command=self.clear_files).pack(fill="x", pady=2)

        # ---- 2. run
        run = ttk.LabelFrame(r, text=" 2. Read the meters ", padding=8, style="Green.TLabelframe")
        run.pack(fill="x", padx=14, pady=4)
        row1 = ttk.Frame(run)
        row1.pack(fill="x")
        self.start_btn = ttk.Button(row1, text="▶  Start reading", style="Green.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(row1, text="■  Stop", style="Red.TButton", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(row1, length=340, mode="determinate", style="Green.Horizontal.TProgressbar")
        self.progress.pack(side="left", padx=14)
        self.status_var = tk.StringVar(value="Ready. Add files, then press Start reading.")
        ttk.Label(row1, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        self.rate_var = tk.StringVar(value="")
        ttk.Label(run, textvariable=self.rate_var, style="Sub.TLabel").pack(fill="x", pady=(4, 0))
        row2 = ttk.Frame(run)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, text="Quality:").pack(side="left")
        self.quality = ttk.Combobox(row2, width=16, state="readonly", values=["Standard (faster)", "High (slower)"])
        self.quality.current(0)
        self.quality.pack(side="left", padx=(4, 14))
        ttk.Label(row2, text="Parallel workers:").pack(side="left")
        self.workers_var = tk.StringVar(value="0")
        ttk.Spinbox(row2, from_=0, to=8, width=3, textvariable=self.workers_var).pack(side="left", padx=(4, 2))
        ttk.Label(row2, text=f"(0 = auto, suggests {ex.default_workers()})", style="Sub.TLabel").pack(side="left", padx=(0, 14))
        self.gpu_var = tk.BooleanVar(value=False)
        gcb = ttk.Checkbutton(row2, text="Use NVIDIA GPU" if self.gpu_ok else "NVIDIA GPU (not available)",
                              variable=self.gpu_var)
        gcb.pack(side="left", padx=(0, 14))
        if not self.gpu_ok:
            gcb.state(["disabled"])
        self.cache_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="Skip pages already read", variable=self.cache_var).pack(side="left")
        ttk.Button(row2, text="Clear memory", style="Navy.TButton", command=self.clear_cache).pack(side="left", padx=8)

        # ---- 3. results
        res = ttk.LabelFrame(r, text=" 3. Check results, machines base, export ", padding=8, style="Purple.TLabelframe")
        res.pack(fill="both", expand=True, padx=14, pady=(4, 4))
        cards = ttk.Frame(res)
        cards.pack(fill="x", pady=(0, 6))
        self.cards = {}
        for key, label, col in (("read", "Machines read", BLUE), ("matched", "Matched to client", GREEN),
                                ("nobase", "Not in base", RED), ("review", "To review", ORANGE),
                                ("dup", "Duplicates", "#B9770E"), ("notread", "Base machines not read", PURPLE),
                                ("skipped", "Pages skipped", MUTED)):
            f = tk.Frame(cards, bg=col, padx=10, pady=4)
            f.pack(side="left", padx=(0, 8))
            v = tk.Label(f, text="0", bg=col, fg="white", font=("Segoe UI", 15, "bold"))
            v.pack()
            tk.Label(f, text=label, bg=col, fg="white", font=("Segoe UI", 8)).pack()
            self.cards[key] = v

        nb = ttk.Notebook(res)
        nb.pack(fill="both", expand=True)
        self.nb = nb

        # --- tab: readings
        tab1 = ttk.Frame(nb)
        nb.add(tab1, text="  Meter readings  ")
        self.tree = ttk.Treeview(tab1, columns=[c[0] for c in COLUMNS], show="headings", selectmode="extended")
        for key, head_, w, _ in COLUMNS:
            self.tree.heading(key, text=head_)
            self.tree.column(key, width=w, anchor="e" if key in ("total", "color", "mono", "page") else "w")
        vs = ttk.Scrollbar(tab1, orient="vertical", command=self.tree.yview)
        hs = ttk.Scrollbar(tab1, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        tab1.rowconfigure(0, weight=1)
        tab1.columnconfigure(0, weight=1)
        for status, col in ROW_COLOURS.items():
            self.tree.tag_configure(status, background=col)
        self.tree.bind("<Double-1>", self.on_double_click)
        self.tree.bind("<Delete>", lambda e: self.remove_rows())

        # --- tab: machines base
        tab_b = ttk.Frame(nb)
        nb.add(tab_b, text="  Machines base  ")
        top = ttk.Frame(tab_b, padding=(0, 6))
        top.pack(fill="x")
        ttk.Button(top, text="⇩ Import Excel / CSV...", style="Blue.TButton", command=self.base_import).pack(side="left")
        ttk.Button(top, text="＋ Add machine...", style="Green.TButton", command=self.base_add).pack(side="left", padx=6)
        ttk.Button(top, text="✎ Edit", style="Orange.TButton", command=self.base_edit).pack(side="left")
        ttk.Button(top, text="✖ Delete", style="Red.TButton", command=self.base_delete).pack(side="left", padx=6)
        ttk.Button(top, text="Export base...", style="Teal.TButton", command=self.base_export).pack(side="left")
        ttk.Button(top, text="Blank template...", style="Navy.TButton", command=self.base_template).pack(side="left", padx=6)
        ttk.Label(top, text="Search:").pack(side="left", padx=(18, 4))
        self.base_filter = tk.StringVar()
        self.base_filter.trace_add("write", lambda *a: self._refresh_base_tree())
        ttk.Entry(top, textvariable=self.base_filter, width=26).pack(side="left")
        self.base_count = tk.StringVar()
        ttk.Label(top, textvariable=self.base_count, style="Sub.TLabel").pack(side="left", padx=14)
        bt = ttk.Frame(tab_b)
        bt.pack(fill="both", expand=True)
        self.base_tree = ttk.Treeview(bt, columns=("client", "model", "serial"), show="headings", selectmode="extended")
        for key, head_, w in (("client", "Client name", 380), ("model", "Model", 240), ("serial", "Serial number", 190)):
            self.base_tree.heading(key, text=head_)
            self.base_tree.column(key, width=w, anchor="w")
        bvs = ttk.Scrollbar(bt, orient="vertical", command=self.base_tree.yview)
        self.base_tree.configure(yscrollcommand=bvs.set)
        self.base_tree.pack(side="left", fill="both", expand=True)
        bvs.pack(side="left", fill="y")
        self.base_tree.bind("<Double-1>", lambda e: self.base_edit())
        ttk.Label(tab_b, text="Excel/CSV columns: Client Name, Model, Serial Number (any order if the first row has "
                              "headings). Every reading is matched to this list by serial number.",
                  style="Sub.TLabel").pack(fill="x", pady=(4, 0))

        # --- tab: not read
        tab_n = ttk.Frame(nb)
        nb.add(tab_n, text="  Base machines not read  ")
        self.notread_tree = ttk.Treeview(tab_n, columns=("client", "model", "serial"), show="headings")
        for key, head_, w in (("client", "Client name", 380), ("model", "Model", 240), ("serial", "Serial number", 190)):
            self.notread_tree.heading(key, text=head_)
            self.notread_tree.column(key, width=w, anchor="w")
        self.notread_tree.pack(fill="both", expand=True)

        # --- tab: skipped
        tab2 = ttk.Frame(nb)
        nb.add(tab2, text="  Skipped pages  ")
        self.skip_tree = ttk.Treeview(tab2, columns=("source", "page", "reason"), show="headings")
        for key, head_, w in (("source", "Source file", 420), ("page", "Page", 60), ("reason", "Reason", 380)):
            self.skip_tree.heading(key, text=head_)
            self.skip_tree.column(key, width=w, anchor="w")
        self.skip_tree.pack(fill="both", expand=True)

        # --- tab: performance
        tab3 = ttk.Frame(nb)
        nb.add(tab3, text="  Performance  ")
        self.perf = tk.Text(tab3, height=10, wrap="word", font=("Consolas", 10), state="disabled", bg="#FAFCFF",
                            relief="flat")
        self.perf.pack(fill="both", expand=True)

        dnd_active = False
        if HAVE_DND:
            try:
                for w in (self.drop, self.listbox, self.root):
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind("<<Drop>>", self.on_drop)
                dnd_active = True
            except Exception:              # drag & drop is a bonus - never stop the app for it
                dnd_active = False
        self.drop.configure(text="⇩  Drag & drop PDF / image files here, or use the buttons" if dnd_active else
                            "Use the buttons to add PDF / image files   (drag & drop: pip install tkinterdnd2)")
        self._update_summary()

    # ------------------------------------------------------------------ file queue
    def _add_paths(self, paths):
        new = ex.collect_files(paths)
        added = 0
        for p in new:
            if p not in self.files:
                self.files.append(p)
                self.listbox.insert("end", p)
                added += 1
        self.status_var.set(f"{len(self.files)} file(s) queued" + (f" ({added} added)" if added else ""))

    def on_drop(self, event):
        self._add_paths(self.root.tk.splitlist(event.data))

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select scanned status pages",
            filetypes=[("Scans", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp"), ("All files", "*.*")])
        self._add_paths(paths)

    def add_folder(self):
        d = filedialog.askdirectory(title="Select a folder of scans")
        if d:
            self._add_paths([d])

    def remove_files(self):
        for i in reversed(self.listbox.curselection()):
            self.listbox.delete(i)
            del self.files[i]

    def clear_files(self):
        self.listbox.delete(0, "end")
        self.files.clear()

    # ------------------------------------------------------------------ machines base
    def _refresh_base_tree(self):
        self.base_tree.delete(*self.base_tree.get_children())
        flt = self.base_filter.get().strip().lower()
        shown = 0
        for client, model, serial in self.base.rows():
            if flt and flt not in f"{client} {model} {serial}".lower():
                continue
            self.base_tree.insert("", "end", values=(client, model, serial))
            shown += 1
        n = len(self.base)
        self.base_count.set(f"{n} machine(s)" + (f"  -  showing {shown}" if flt else ""))
        self.base_badge.configure(text=f"Machines base: {n} machine(s)" if n else
                                  "Machines base: empty - import one in the 'Machines base' tab",
                                  bg=PURPLE if n else RED)

    def _base_changed(self):
        self._refresh_base_tree()
        self.rematch()

    def _selected_base_serial(self):
        sel = self.base_tree.selection()
        return self.base_tree.item(sel[0], "values") if sel else None

    def base_import(self):
        path = filedialog.askopenfilename(title="Import machines (Excel or CSV)",
                                          filetypes=[("Excel / CSV", "*.xlsx *.xlsm *.csv *.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            res = self.base.import_file(path)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Could not import:\n{exc}")
            return
        msg = f"Added {res['added']}, updated {res['updated']}, skipped {res['skipped']}."
        if res["problems"]:
            msg += "\n\n" + "\n".join(res["problems"])
        messagebox.showinfo(APP_TITLE, msg)
        self._base_changed()

    def base_add(self):
        d = MachineDialog(self.root, "Add machine")
        if d.result:
            try:
                self.base.add(d.result[0], d.result[1], d.result[2])
            except ValueError as exc:
                messagebox.showwarning(APP_TITLE, str(exc))
                return
            self._base_changed()

    def base_edit(self):
        cur = self._selected_base_serial()
        if not cur:
            messagebox.showinfo(APP_TITLE, "Select a machine in the list first.")
            return
        client, model, serial = cur
        d = MachineDialog(self.root, "Edit machine", client, model, str(serial))
        if d.result:
            try:
                self.base.replace(str(serial), d.result[0], d.result[1], d.result[2])
            except ValueError as exc:
                messagebox.showwarning(APP_TITLE, str(exc))
                return
            self._base_changed()

    def base_delete(self):
        sel = self.base_tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select one or more machines first.")
            return
        if messagebox.askyesno(APP_TITLE, f"Delete {len(sel)} machine(s) from the machines base?"):
            for i in sel:
                self.base.items.pop(mc.norm_serial(str(self.base_tree.item(i, "values")[2])), None)
            self.base.save()
            self._base_changed()

    def base_export(self):
        if not len(self.base):
            messagebox.showinfo(APP_TITLE, "The machines base is empty.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Machines_base.xlsx",
                                            filetypes=[("Excel workbook", "*.xlsx")])
        if path:
            try:
                self.base.export_xlsx(path)
                messagebox.showinfo(APP_TITLE, f"Saved to:\n{path}")
            except Exception as exc:
                messagebox.showerror(APP_TITLE, f"Export failed:\n{exc}")

    def base_template(self):
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Machines_base_template.xlsx",
                                            filetypes=[("Excel workbook", "*.xlsx")])
        if path:
            try:
                self.base.save_template(path)
                messagebox.showinfo(APP_TITLE, f"Template saved to:\n{path}\n\nFill in Client Name, Model and "
                                               f"Serial Number, then use 'Import Excel / CSV...'.")
            except Exception as exc:
                messagebox.showerror(APP_TITLE, f"Could not save:\n{exc}")

    def add_selected_to_base(self):
        idx = self._selected_indexes()
        if not idx:
            messagebox.showinfo(APP_TITLE, "Select one or more readings (e.g. rows marked NOT IN BASE) first.")
            return
        added = 0
        for i in idx:
            r = self.readings[i]
            if r.client:
                continue
            client = simpledialog.askstring(APP_TITLE, f"Client name for  {r.model}\nserial {r.serial}:", parent=self.root)
            if client is None:
                break
            if client.strip() and r.serial:
                self.base.add(client, r.model, r.serial)
                added += 1
        if added:
            self._base_changed()

    def rematch(self):
        """Match every reading to the machines base (client name, serial correction, model check)."""
        self.base.apply_all(self.readings)
        ex.mark_duplicates(self.readings)
        self.refresh_all()

    def _refresh_notread(self):
        self.notread_tree.delete(*self.notread_tree.get_children())
        rows = self.base.not_read(self.readings) if (self.readings and len(self.base)) else []
        for row in rows:
            self.notread_tree.insert("", "end", values=row)
        return len(rows)

    # ------------------------------------------------------------------ processing
    def start(self):
        if not self.files:
            messagebox.showinfo(APP_TITLE, "Add at least one PDF or image file first.")
            return
        if self.worker and self.worker.is_alive():
            return
        if self.readings and not messagebox.askyesno(
                APP_TITLE, "Results from a previous run are still listed.\nAdd to them? (No = start fresh)"):
            self._clear_results()
        try:
            workers = max(0, min(8, int(self.workers_var.get())))
        except ValueError:
            workers = 0
        cfg = dict(quality="high" if self.quality.current() == 1 else "standard", workers=workers,
                   gpu=bool(self.gpu_var.get()), use_cache=bool(self.cache_var.get()), verify=True)
        files = list(self.files)
        self.cancel_flag = False
        self.start_btn.state(["disabled"])
        self.stop_btn.state(["!disabled"])
        self.progress.configure(value=0, maximum=1)
        self.status_var.set("Preparing... (the first page of each new model takes longest)")
        self.rate_var.set("")
        self.worker = threading.Thread(target=self._work, args=(files, cfg), daemon=True)
        self.worker.start()

    def stop(self):
        self.cancel_flag = True
        self.status_var.set("Stopping after the pages in progress...")

    def clear_cache(self):
        if messagebox.askyesno(APP_TITLE, "Forget all pages read before and the learned page layouts?\n"
                                          "(Everything will be read again from scratch next time.)"):
            ex.JsonStore("readings_cache.json").clear()
            ex.JsonStore("layouts.json").clear()
            self.status_var.set("Memory cleared.")

    def _work(self, files, cfg):
        try:
            stats = ex.run_batch(files, cfg, self.q.put, lambda: self.cancel_flag)
            self.q.put(("done", stats))
        except Exception as exc:                    # keep the UI alive whatever happens
            self.q.put(("error", str(exc)))

    @staticmethod
    def _fmt_time(sec):
        sec = int(max(0, sec))
        return f"{sec // 3600}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "max":
                    self.progress.configure(maximum=max(1, msg[1]))
                elif kind == "progress":
                    st, name = msg[1], msg[2]
                    self.progress.configure(value=st["done"])
                    remaining = st["total"] - st["done"]
                    self.status_var.set(f"{name}" if name else "")
                    self.rate_var.set(
                        f"Completed {st['done']} of {st['total']} pages   |   {remaining} remaining   |   "
                        f"{('from memory' if st['cache_hits'] >= st['done'] else format(st['pages_per_min'], '.1f') + ' pages/min')}   |   time left about {self._fmt_time(st['eta'])}   |   "
                        f"{st['cache_hits']} pages skipped (already read)")
                elif kind == "reading":
                    r = msg[1]
                    self.base.apply(r)              # client name filled in as soon as a page is read
                    self.readings.append(r)
                    self._insert_row(r)
                elif kind == "skip":
                    self.skipped.append(msg[1])
                    self.skip_tree.insert("", "end", values=(msg[1].source, msg[1].page or "", msg[1].reason))
                    self._update_summary()
                elif kind == "done":
                    self.readings.sort(key=lambda r: r.seq)
                    self.base.apply_all(self.readings)
                    ex.mark_duplicates(self.readings)
                    self.refresh_all()
                    self.start_btn.state(["!disabled"])
                    self.stop_btn.state(["disabled"])
                    self.status_var.set("Stopped." if msg[1]["cancelled"] else "Finished - matched to the machines base.")
                    self._show_performance(msg[1])
                elif kind == "error":
                    self.start_btn.state(["!disabled"])
                    self.stop_btn.state(["disabled"])
                    self.status_var.set("Error")
                    messagebox.showerror(APP_TITLE, f"Something went wrong:\n{msg[1]}")
        except queue.Empty:
            pass
        self.root.after(150, self._poll)

    def _show_performance(self, st):
        review = sum(1 for r in self.readings if r.status == "REVIEW")
        lines = [
            f"Pages processed ........... {st['done']} of {st['total']}   (read from memory: {st['cache_hits']})",
            f"Total time ................ {self._fmt_time(st['elapsed'])}",
            f"Speed ..................... {st['pages_per_min']:.1f} pages per minute",
            f"Average time per page ..... {st.get('avg_page_seconds', 0):.1f} s  (pages that were actually read)",
            f"Average OCR confidence .... {st.get('avg_confidence', 0):.0%}",
            f"How pages were read ....... text layer {st['text']}  |  fast (known layout) {st['fast']}  |  "
            f"full {st['full']}  |  re-read at higher quality {st['reprocessed']}",
            f"Machines read ............. {st['readings']}   (to review: {review})",
            f"Pages skipped ............. {st['skipped']}",
            f"Parallel workers .......... {st['workers']}     GPU: {'yes' if st['gpu'] else 'no'}",
        ]
        self.perf.configure(state="normal")
        self.perf.delete("1.0", "end")
        self.perf.insert("1.0", "\n".join(lines))
        self.perf.configure(state="disabled")

    # ------------------------------------------------------------------ results table
    def _row_values(self, r):
        return (r.status, r.client, os.path.basename(r.source), r.page, r.model, r.serial,
                r.date.strftime("%d/%m/%Y") if r.date else "",
                fmt_int(r.total), fmt_int(r.color), fmt_int(r.mono), r.notes)

    def _insert_row(self, r):
        self.tree.insert("", "end", values=self._row_values(r), tags=(r.status,))
        self._update_summary()

    def refresh_all(self):
        self.tree.delete(*self.tree.get_children())
        for r in self.readings:
            self.tree.insert("", "end", values=self._row_values(r), tags=(r.status,))
        self._update_summary()

    def _clear_results(self):
        self.readings.clear()
        self.skipped.clear()
        self.tree.delete(*self.tree.get_children())
        self.skip_tree.delete(*self.skip_tree.get_children())
        self._update_summary()

    def _update_summary(self):
        rs = self.readings
        self.cards["read"].configure(text=str(len(rs)))
        self.cards["matched"].configure(text=str(sum(1 for r in rs if r.client)))
        self.cards["nobase"].configure(text=str(sum(1 for r in rs if r.status == "NOT IN BASE")))
        self.cards["review"].configure(text=str(sum(1 for r in rs if r.status in ("REVIEW", "CHECK SERIAL"))))
        self.cards["dup"].configure(text=str(sum(1 for r in rs if r.status == "DUPLICATE")))
        self.cards["skipped"].configure(text=str(len(self.skipped)))
        self.cards["notread"].configure(text=str(self._refresh_notread()))

    def _selected_indexes(self):
        kids = self.tree.get_children()
        return [kids.index(i) for i in self.tree.selection()]

    def remove_rows(self):
        idx = sorted(self._selected_indexes(), reverse=True)
        if not idx:
            return
        for i in idx:
            del self.readings[i]
        ex.mark_duplicates(self.readings)
        self.refresh_all()

    def keep_newest(self):
        ex.mark_duplicates(self.readings)
        drop = [r for r in self.readings if r.dup_note.startswith("Duplicate serial (older)")]
        if not drop:
            messagebox.showinfo(APP_TITLE, "No older duplicates found.")
            return
        if messagebox.askyesno(APP_TITLE, f"Remove {len(drop)} older duplicate reading(s) and keep the newest per serial?"):
            ids = {id(r) for r in drop}
            self.readings = [r for r in self.readings if id(r) not in ids]
            ex.mark_duplicates(self.readings)
            self.refresh_all()

    # ------------------------------------------------------------------ manual correction
    def on_double_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        row = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        key = COLUMNS[int(col[1:]) - 1][0]
        if key not in EDITABLE:
            return
        x, y, w, h = self.tree.bbox(row, col)
        idx = self.tree.get_children().index(row)
        entry = ttk.Entry(self.tree)
        entry.place(x=x, y=y, width=max(w, 90), height=h)
        entry.insert(0, self.tree.set(row, key).replace(",", ""))
        entry.focus_set()
        entry.select_range(0, "end")

        def commit(_=None):
            val = entry.get().strip()
            entry.destroy()
            self._apply_edit(idx, key, val)

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Escape>", lambda e: entry.destroy())

    def _apply_edit(self, idx, key, val):
        r = self.readings[idx]
        try:
            if key in ("total", "color", "mono"):
                setattr(r, key, int(val.replace(",", "").replace(" ", "")) if val else None)
            elif key == "date":
                r.date = dt.datetime.strptime(val, "%d/%m/%Y").date() if val else None
            elif key == "serial":
                r.serial = val.replace(" ", "").upper()
            else:
                r.model = val
        except ValueError:
            messagebox.showwarning(APP_TITLE, "That value is not valid (dates use DD/MM/YYYY, counters are whole numbers).")
            return
        r.edited = True
        r.flags = ex.light_validate(r)
        self.base.apply(r)                      # a corrected serial/model is matched again
        ex.mark_duplicates(self.readings)
        self.refresh_all()

    # ------------------------------------------------------------------ preview
    def preview(self):
        idx = self._selected_indexes()
        if not idx:
            messagebox.showinfo(APP_TITLE, "Select a row first.")
            return
        r = self.readings[idx[0]]
        try:
            from PIL import Image, ImageTk
            if self.reader is None:
                self.reader = ex.MeterReader()
            arr = self.reader.render_preview(r.source, r.page, dpi=110)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Cannot show the page:\n{exc}")
            return
        top = tk.Toplevel(self.root)
        top.title(f"{os.path.basename(r.source)} - page {r.page}")
        top.geometry("900x820")
        info = (f"{r.client or '(no client)'}  |  {r.model}  |  {r.serial}  |  total {fmt_int(r.total)}  "
                f"color {fmt_int(r.color)}  mono {fmt_int(r.mono)}")
        tk.Label(top, text=info, bg=NAVY, fg="white", font=("Segoe UI", 10, "bold"), pady=6).pack(fill="x")
        frame = ttk.Frame(top)
        frame.pack(fill="both", expand=True)
        cv = tk.Canvas(frame, bg="#888888")
        vs = ttk.Scrollbar(frame, orient="vertical", command=cv.yview)
        hs = ttk.Scrollbar(frame, orient="horizontal", command=cv.xview)
        cv.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        cv.pack(side="left", fill="both", expand=True)
        photo = ImageTk.PhotoImage(Image.fromarray(arr))
        cv.create_image(0, 0, image=photo, anchor="nw")
        cv.image = photo
        cv.configure(scrollregion=(0, 0, arr.shape[1], arr.shape[0]))
        cv.bind_all("<MouseWheel>", lambda e: cv.yview_scroll(-1 * (e.delta // 120), "units"))

    # ------------------------------------------------------------------ Excel export
    def export(self):
        if not self.readings:
            messagebox.showinfo(APP_TITLE, "There is nothing to export yet.")
            return
        self.base.apply_all(self.readings)          # make sure the report uses the latest machines base
        ex.mark_duplicates(self.readings)
        self.refresh_all()
        n_review = sum(1 for r in self.readings if r.status == "REVIEW")
        n_nobase = sum(1 for r in self.readings if r.status == "NOT IN BASE")
        n_model = sum(1 for r in self.readings if r.status == "MODEL DIFFERS")
        n_check = sum(1 for r in self.readings if r.status == "CHECK SERIAL")
        problems = []
        if n_check:
            problems.append(f"{n_check} reading(s) where the serial only matches the machines base apart from look-alike characters (CHECK SERIAL)")
        if n_review:
            problems.append(f"{n_review} reading(s) marked REVIEW")
        if n_nobase:
            problems.append(f"{n_nobase} reading(s) NOT IN BASE (no client name)")
        if n_model:
            problems.append(f"{n_model} reading(s) where the MODEL DIFFERS from the machines base")
        if problems and not messagebox.askyesno(
                APP_TITLE, "Before exporting:\n\n  - " + "\n  - ".join(problems) +
                "\n\nExport anyway? (They will be highlighted in the report.)"):
            return
        default = f"Billing_Meter_Readings_{dt.date.today():%Y-%m-%d}.xlsx"
        path = filedialog.asksaveasfilename(title="Save Excel report", defaultextension=".xlsx",
                                            initialfile=default, filetypes=[("Excel workbook", "*.xlsx")])
        if not path:
            return
        try:
            self._write_report(path)
        except PermissionError:
            messagebox.showerror(APP_TITLE, "Cannot save - is the Excel file open? Close it and try again.")
            return
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Export failed:\n{exc}")
            return
        messagebox.showinfo(APP_TITLE, f"Saved {len(self.readings)} machine(s) to:\n{path}")

    def _write_report(self, path):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        def header(ws, widths, colour="1F4E79"):
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor=colour)
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w
            ws.freeze_panes = "A2"

        fills = {"REVIEW": "FFF3B0", "DUPLICATE": "FFD9B3", "NOT IN BASE": "FAD4D4", "MODEL DIFFERS": "E8DAF5",
                 "CHECK SERIAL": "CFEFF5"}
        rows = sorted(self.readings, key=lambda r: ((r.client or "\uffff").lower(), r.model, r.serial))

        wb = Workbook()
        ws = wb.active
        ws.title = "Meter Readings"
        ws.append(["No.", "Client Name", "Source File", "Page", "Model", "Serial Number", "Reading Date",
                   "Total Counter", "Total Color Counter", "Total Mono Counter", "Status", "Notes"])
        for i, r in enumerate(rows, 1):
            ws.append([i, r.client, os.path.basename(r.source), r.page, r.model, r.serial, r.date,
                       r.total, r.color, r.mono, r.status, r.notes])
            row = ws.max_row
            ws.cell(row, 7).number_format = "dd/mm/yyyy"
            for col in (8, 9, 10):
                ws.cell(row, col).number_format = "#,##0"
            if r.status in fills:
                for c in ws[row]:
                    c.fill = PatternFill("solid", fgColor=fills[r.status])
        header(ws, [6, 32, 28, 7, 22, 16, 14, 16, 20, 20, 15, 80])
        ws.auto_filter.ref = ws.dimensions

        # ---- totals per client
        ws3 = wb.create_sheet("By Client")
        ws3.append(["Client Name", "Machines", "Total Counter", "Total Color Counter", "Total Mono Counter"])
        agg = {}
        for r in self.readings:
            a = agg.setdefault(r.client or "(not in machines base)", [0, 0, 0, 0])
            a[0] += 1
            a[1] += r.total or 0
            a[2] += r.color or 0
            a[3] += r.mono or 0
        for name in sorted(agg, key=lambda n: (n.startswith("("), n.lower())):
            ws3.append([name] + agg[name])
            for col in (3, 4, 5):
                ws3.cell(ws3.max_row, col).number_format = "#,##0"
        header(ws3, [38, 11, 18, 22, 22], "16A085")
        ws3.append([])
        ws3.append([f"Billing Meter Reading App - {CREDIT}"])
        ws3.cell(ws3.max_row, 1).font = Font(italic=True, color="7F8C8D")

        # ---- readings that could not be matched
        ws4 = wb.create_sheet("Not In Machines Base")
        ws4.append(["Source File", "Page", "Model", "Serial Number", "Note"])
        for r in self.readings:
            if r.status == "NOT IN BASE":
                ws4.append([os.path.basename(r.source), r.page, r.model, r.serial, r.base_note])
        header(ws4, [30, 7, 22, 16, 90], "E74C3C")

        # ---- register machines with no reading in this batch
        ws5 = wb.create_sheet("Base Machines Not Read")
        ws5.append(["Client Name", "Model", "Serial Number"])
        if len(self.base):
            for row in self.base.not_read(self.readings):
                ws5.append(list(row))
        header(ws5, [38, 24, 18], "8E44AD")

        ws2 = wb.create_sheet("Skipped Pages")
        ws2.append(["Source File", "Page", "Reason"])
        for s in self.skipped:
            ws2.append([os.path.basename(s.source), s.page or "", s.reason])
        header(ws2, [40, 8, 50], "7F8C8D")
        wb.properties.creator = f"{APP_TITLE} - {CREDIT}"
        wb.save(path)


def selftest(path):
    """Console check that the reading engine works:  app.py --selftest file.pdf"""
    def emit(ev):
        if ev[0] == "reading":
            rd = ev[1]
            print(f"page {rd.page}: {rd.model} | {rd.serial} | {rd.date} | total={rd.total} color={rd.color} "
                  f"mono={rd.mono} | {rd.status} [{rd.method}]")
        elif ev[0] == "skip":
            print(f"page {ev[1].page}: skipped - {ev[1].reason}")
    ex.run_batch(ex.collect_files([path]), dict(use_cache=False, workers=1), emit)


def main():
    import sys
    multiprocessing.freeze_support()          # needed for the packaged .exe on Windows
    if len(sys.argv) > 1 and sys.argv[1] == "--diagnose":
        print(ex.diagnose())
        return
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
        return
    root = None
    if HAVE_DND:
        try:
            root = TkinterDnD.Tk()
        except Exception:
            root = None
    if root is None:
        root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

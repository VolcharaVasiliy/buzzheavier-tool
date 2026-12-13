#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
import tkinter as tk
from datetime import datetime, timezone
from tkinter import ttk, filedialog, messagebox

try:
    import winreg
except ImportError:
    winreg = None

try:
    import winsound
except ImportError:
    winsound = None

import buzzheavier_tool as bt
import buzzheavier_browser


APP_VERSION = "1.1"
CORE_CLI_VERSION = "0.2.2"
GUI_AUTHOR = "Michael A. Gates"
ORIGINAL_REPO_URL = "https://github.com/VolcharaVasiliy/buzzheavier-tool"

THEMES = {
    "dark": {
        "bg": "#0b1120",
        "surface": "#111827",
        "surface_alt": "#162033",
        "border": "#243044",
        "text": "#f1f5f9",
        "text_muted": "#94a3b8",
        "accent": "#2563eb",
        "accent_hover": "#3b82f6",
        "success": "#10b981",
        "success_bg": "#064e3b",
        "warn": "#f59e0b",
        "warn_bg": "#451a03",
        "danger": "#ef4444",
        "danger_bg": "#450a0a",
        "info": "#38bdf8",
        "select_bg": "#1e3a8a",
        "input_bg": "#0f172a",
    },
    "light": {
        "bg": "#f1f5f9",
        "surface": "#ffffff",
        "surface_alt": "#f8fafc",
        "border": "#cbd5e1",
        "text": "#0f172a",
        "text_muted": "#475569",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "success": "#059669",
        "success_bg": "#d1fae5",
        "warn": "#d97706",
        "warn_bg": "#fef3c7",
        "danger": "#dc2626",
        "danger_bg": "#fee2e2",
        "info": "#0284c7",
        "select_bg": "#dbeafe",
        "input_bg": "#ffffff",
    },
}


def detect_windows_theme():
    if os.name == "nt" and winreg is not None:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(val) == 1 else "dark"
        except Exception:
            pass
    return "dark"


def get_session_file_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "BuzzheavierTool")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "autosave_session.json")


class StdoutRedirector:
    """Captures print/stdout/stderr output from buzzheavier_tool and routes it to the GUI."""

    def __init__(self, log_callback, status_callback, progress_bytes_callback=None):
        self.log_callback = log_callback
        self.status_callback = status_callback
        self.progress_bytes_callback = progress_bytes_callback
        self._buffer = ""
        self._ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    def isatty(self):
        return False

    def write(self, text):
        if not text:
            return
        clean = self._ansi_escape.sub("", text)
        if "\r" in clean and "\n" not in clean:
            line = clean.replace("\r", "").strip()
            if line:
                self._dispatch_status(line)
            return

        self._buffer += clean
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            line = line.replace("\r", "").strip()
            if line:
                if any(tag in line for tag in ("DOWNLOAD ", "UPLOAD ", "CONNECT ", "FINALIZING ")):
                    self._dispatch_status(line)
                else:
                    self.log_callback(line)

    def _dispatch_status(self, line):
        self.status_callback(line)
        if self.progress_bytes_callback:
            m_gib = re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*GiB", line)
            if m_gib:
                done_bytes = int(float(m_gib.group(1)) * (1024 ** 3))
                self.progress_bytes_callback(done_bytes)
                return
            m_units = re.search(
                r"(\d+(?:\.\d+)?)\s*(B|KiB|MiB|GiB|TiB)\s*/\s*(\d+(?:\.\d+)?)\s*(B|KiB|MiB|GiB|TiB)",
                line,
            )
            if m_units:
                mult = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4}
                done_bytes = int(float(m_units.group(1)) * mult[m_units.group(2)])
                self.progress_bytes_callback(done_bytes)

    def flush(self):
        pass


class StdoutRouter:
    """Single stdout/stderr replacement installed once for the whole app.

    Worker threads used to swap sys.stdout themselves; when the size check and a
    download overlapped, one of them put the old stdout back while the other was
    still running, and the download's log and progress went nowhere. Workers now
    register a redirector here instead; the download/upload one wins over the
    size-check one, and anything else goes to the log.
    """

    def __init__(self, default):
        self._default = default
        self._routes = []
        self._lock = threading.Lock()

    def push(self, redirector, priority):
        with self._lock:
            self._routes.append((priority, redirector))

    def remove(self, redirector):
        with self._lock:
            self._routes = [r for r in self._routes if r[1] is not redirector]

    def _target(self):
        with self._lock:
            if not self._routes:
                return self._default
            return max(enumerate(self._routes), key=lambda item: (item[1][0], item[0]))[1][1]

    def write(self, text):
        try:
            self._target().write(text)
        except Exception:
            pass

    def flush(self):
        pass

    def isatty(self):
        return False


class BuzzheavierGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Buzzheavier Batch Transfer Tool v{APP_VERSION}")
        self.geometry("1040x760")
        self.minsize(880, 640)

        self.icon_path = os.path.join(bt.BUNDLE_DIR, "assets", "buzzheavier.ico")
        if not os.path.exists(self.icon_path):
            self.icon_path = os.path.join(bt.APP_DIR, "assets", "buzzheavier.ico")
        if os.path.exists(self.icon_path):
            try:
                self.iconbitmap(self.icon_path)
            except Exception:
                pass

        self.theme_mode = tk.StringVar(value="auto")
        self.palette = THEMES[detect_windows_theme()]

        self.is_running = False
        self.stop_requested = False
        self.active_item_id = None
        self.active_item_done_bytes = 0
        self.queue_items = {}
        self._item_counter = 0
        self._selection_anchor = None
        self._meta_scan_running = False
        self._log_expanded = False
        self._saved_session_data = None

        self.protocol("WM_DELETE_WINDOW", self._on_close_window)

        self._build_ui()
        self._apply_theme()
        self._update_telemetry()
        self._check_autosave_session()
        self._install_edit_context_menu()
        self._fit_window_to_content()

        self._stdout_router = StdoutRouter(StdoutRedirector(self._log, lambda _: None))
        sys.stdout = self._stdout_router
        sys.stderr = self._stdout_router
        self._site_host_lock = threading.Lock()
        bt.CANCEL_CHECK = lambda: self.stop_requested

    # -------------------------------------------------------------------------
    # THEME ENGINE
    # -------------------------------------------------------------------------
    def _resolve_palette(self):
        mode = self.theme_mode.get()
        if mode == "auto":
            return THEMES[detect_windows_theme()]
        return THEMES.get(mode, THEMES["dark"])

    def _on_theme_change(self, *_):
        self._apply_theme()

    def _apply_theme(self):
        p = self._resolve_palette()
        self.palette = p
        self.configure(bg=p["bg"])

        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(".", background=p["bg"], foreground=p["text"], fieldbackground=p["input_bg"], bordercolor=p["border"])
        style.configure("TFrame", background=p["bg"])
        style.configure("Card.TFrame", background=p["surface"], relief="flat")
        style.configure("TLabel", background=p["bg"], foreground=p["text"], font=("Segoe UI", 9))
        style.configure("Card.TLabel", background=p["surface"], foreground=p["text"], font=("Segoe UI", 9))
        style.configure("CardMuted.TLabel", background=p["surface"], foreground=p["text_muted"], font=("Segoe UI", 8))
        style.configure("CardBig.TLabel", background=p["surface"], foreground=p["text"], font=("Segoe UI", 13, "bold"))
        style.configure("Title.TLabel", background=p["bg"], foreground=p["text"], font=("Segoe UI", 14, "bold"))
        style.configure("Subtitle.TLabel", background=p["bg"], foreground=p["text_muted"], font=("Segoe UI", 9))

        style.configure(
            "TLabelframe",
            background=p["surface"],
            foreground=p["text"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
        )
        style.configure("TLabelframe.Label", background=p["surface"], foreground=p["text"], font=("Segoe UI", 9, "bold"))

        style.configure(
            "TButton",
            background=p["surface_alt"],
            foreground=p["text"],
            bordercolor=p["border"],
            padding=(8, 4),
            font=("Segoe UI", 9),
        )
        style.map(
            "TButton",
            background=[("active", p["border"]), ("disabled", p["bg"])],
            foreground=[("disabled", p["text_muted"])],
        )

        style.configure(
            "Primary.TButton",
            background=p["accent"],
            foreground="#ffffff",
            bordercolor=p["accent"],
            padding=(12, 5),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[("active", p["accent_hover"]), ("disabled", p["border"])],
            foreground=[("disabled", p["text_muted"])],
        )

        style.configure("TCheckbutton", background=p["surface"], foreground=p["text"])
        style.map("TCheckbutton", background=[("active", p["surface"])])
        style.configure("TRadiobutton", background=p["surface"], foreground=p["text"])
        style.map("TRadiobutton", background=[("active", p["surface"])])

        style.configure(
            "TEntry",
            fieldbackground=p["input_bg"],
            foreground=p["text"],
            insertcolor=p["text"],
            bordercolor=p["border"],
        )
        style.configure(
            "TCombobox",
            fieldbackground=p["input_bg"],
            background=p["surface_alt"],
            foreground=p["text"],
            arrowcolor=p["text"],
            bordercolor=p["border"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", p["input_bg"])],
            selectbackground=[("readonly", p["input_bg"])],
            selectforeground=[("readonly", p["text"])],
        )
        style.configure(
            "TSpinbox",
            fieldbackground=p["input_bg"],
            background=p["surface_alt"],
            foreground=p["text"],
            arrowcolor=p["text"],
            bordercolor=p["border"],
        )

        style.configure("TNotebook", background=p["bg"], bordercolor=p["border"])
        style.configure(
            "TNotebook.Tab",
            background=p["surface_alt"],
            foreground=p["text_muted"],
            padding=(14, 6),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", p["surface"])],
            foreground=[("selected", p["text"])],
        )

        style.configure(
            "Treeview",
            background=p["surface"],
            fieldbackground=p["surface"],
            foreground=p["text"],
            bordercolor=p["border"],
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=p["surface_alt"],
            foreground=p["text"],
            bordercolor=p["border"],
            font=("Segoe UI", 9, "bold"),
        )
        style.map("Treeview", background=[("selected", p["select_bg"])], foreground=[("selected", p["text"])])

        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=p["input_bg"],
            background=p["accent"],
            bordercolor=p["border"],
        )
        style.configure(
            "Total.Horizontal.TProgressbar",
            troughcolor=p["input_bg"],
            background=p["success"],
            bordercolor=p["border"],
        )

        for widget in (self.url_input, self.log_text):
            widget.configure(
                bg=p["input_bg"],
                fg=p["text"],
                insertbackground=p["text"],
                highlightbackground=p["border"],
                highlightcolor=p["accent"],
                relief="flat",
                bd=1,
            )

        self.tree.tag_configure("Pending", foreground=p["text_muted"])
        self.tree.tag_configure("Active", foreground=p["info"], font=("Segoe UI", 9, "bold"))
        self.tree.tag_configure("Completed", foreground=p["success"], font=("Segoe UI", 9, "bold"))
        self.tree.tag_configure("Failed", foreground=p["danger"], font=("Segoe UI", 9, "bold"))
        self.tree.tag_configure("Paused", foreground=p["warn"], font=("Segoe UI", 9, "bold"))

        self._refresh_disk_space_display()

    # -------------------------------------------------------------------------
    # UI LAYOUT
    # -------------------------------------------------------------------------
    def _build_ui(self):
        top_bar = ttk.Frame(self, padding=(14, 12, 14, 6))
        top_bar.pack(fill=tk.X)

        left_head = ttk.Frame(top_bar)
        left_head.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left_head, text=f"Buzzheavier Batch Transfer Tool v{APP_VERSION}", style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(
            left_head,
            text="Multi-threaded batch downloader & uploader with session recovery and .job support",
            style="Subtitle.TLabel",
        ).pack(anchor=tk.W, pady=(2, 0))

        right_head = ttk.Frame(top_bar)
        right_head.pack(side=tk.RIGHT)

        count_card = ttk.Frame(right_head, style="Card.TFrame", padding=(12, 6))
        count_card.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(count_card, text="BATCH PROGRESS", style="CardMuted.TLabel").pack(anchor=tk.W)
        self.completed_count_var = tk.StringVar(value="0 of 0 Completed")
        ttk.Label(count_card, textvariable=self.completed_count_var, style="CardBig.TLabel").pack(anchor=tk.W)
        self.sub_count_var = tk.StringVar(value="0 pending · 0 failed")
        ttk.Label(count_card, textvariable=self.sub_count_var, style="CardMuted.TLabel").pack(anchor=tk.W)

        bytes_card = ttk.Frame(right_head, style="Card.TFrame", padding=(12, 6))
        bytes_card.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(bytes_card, text="DATA TRANSFERRED / REMAINING", style="CardMuted.TLabel").pack(anchor=tk.W)
        self.bytes_summary_var = tk.StringVar(value="0.00 GiB of 0.00 GiB")
        ttk.Label(bytes_card, textvariable=self.bytes_summary_var, style="CardBig.TLabel").pack(anchor=tk.W)
        self.bytes_remaining_var = tk.StringVar(value="0.00 GiB remaining")
        ttk.Label(bytes_card, textvariable=self.bytes_remaining_var, style="CardMuted.TLabel").pack(anchor=tk.W)

        theme_card = ttk.Frame(right_head, style="Card.TFrame", padding=(10, 6))
        theme_card.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(theme_card, text="THEME", style="CardMuted.TLabel").pack(anchor=tk.W, pady=(0, 2))
        theme_row = ttk.Frame(theme_card, style="Card.TFrame")
        theme_row.pack(anchor=tk.W)
        for val, lbl in (("auto", "Auto"), ("dark", "Dark"), ("light", "Light")):
            ttk.Radiobutton(
                theme_row,
                text=lbl,
                value=val,
                variable=self.theme_mode,
                command=self._on_theme_change,
            ).pack(side=tk.LEFT, padx=(0, 4))

        # Auto-Resume Session Banner
        self.resume_banner = tk.Frame(self, padx=12, pady=8)
        self.resume_banner_label = tk.Label(self.resume_banner, font=("Segoe UI", 9, "bold"), anchor=tk.W)
        self.resume_banner_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(self.resume_banner, text="Dismiss", command=self._dismiss_resume_banner).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(
            self.resume_banner,
            text="Resume Previous Session",
            style="Primary.TButton",
            command=self._restore_autosave_session,
        ).pack(side=tk.RIGHT)

        # Disk Space Warning Banner
        self.disk_warn_banner = tk.Frame(self, padx=12, pady=7)
        self.disk_warn_label = tk.Label(self.disk_warn_banner, font=("Segoe UI", 9, "bold"), anchor=tk.W)
        self.disk_warn_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(self.disk_warn_banner, text="Change Folder...", command=self._browse_dl_dir).pack(side=tk.RIGHT)

        # Global Connection, Job & About Toolbar
        net_frame = ttk.Frame(self, style="Card.TFrame", padding=(12, 7))
        net_frame.pack(fill=tk.X, padx=14, pady=(4, 6))

        ttk.Label(net_frame, text="Mirror Host:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.site_host_var = tk.StringVar(value="auto")
        ttk.Combobox(
            net_frame,
            textvariable=self.site_host_var,
            values=["auto", "buzzheavier.com", "bzzhr.co", "fuckingfast.net"],
            state="readonly",
            width=17,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.use_proxy_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(net_frame, text="Use System Proxy", variable=self.use_proxy_var).pack(side=tk.LEFT, padx=(0, 16))

        self.disk_space_var = tk.StringVar(value="Drive Free: --")
        self.disk_space_label = tk.Label(net_frame, textvariable=self.disk_space_var, font=("Segoe UI", 9, "bold"))
        self.disk_space_label.pack(side=tk.LEFT, padx=(4, 12))

        ttk.Button(net_frame, text="About", command=self._show_about_dialog).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(net_frame, text="Save .job...", command=self._save_job_file).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(net_frame, text="Open .job...", command=self._load_job_file).pack(side=tk.RIGHT)

        # Main Notebook
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=14, pady=4)

        self.download_tab = ttk.Frame(self.notebook, padding=10)
        self.upload_tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.download_tab, text="  Batch Download  ")
        self.notebook.add(self.upload_tab, text="  Upload Files  ")

        self._build_download_tab()
        self._build_upload_tab()

        # Footer: Active File Progress + Total Progress + Collapsible Log
        footer_frame = ttk.Frame(self, style="Card.TFrame", padding=(12, 8))
        # Packed at the bottom ahead of the notebook so the footer (and the log,
        # when shown) keeps its space even when the window is maximized.
        footer_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=14, pady=(4, 12), before=self.notebook)

        status_row = ttk.Frame(footer_frame, style="Card.TFrame")
        status_row.pack(fill=tk.X, pady=(0, 4))

        self.live_status_var = tk.StringVar(value="Idle — Ready")
        ttk.Label(status_row, textvariable=self.live_status_var, style="Card.TLabel", font=("Consolas", 9, "bold")).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )

        self.toggle_log_btn = ttk.Button(status_row, text="Show Log ▼", command=self._toggle_log)
        self.toggle_log_btn.pack(side=tk.RIGHT)
        ttk.Button(status_row, text="Copy Log", command=self._copy_log).pack(side=tk.RIGHT, padx=(0, 6))

        bars_frame = ttk.Frame(footer_frame, style="Card.TFrame")
        bars_frame.pack(fill=tk.X, pady=(2, 2))

        ttk.Label(bars_frame, text="Current File:", style="CardMuted.TLabel", width=11).grid(row=0, column=0, sticky=tk.W)
        self.progress_var = tk.DoubleVar(value=0.0)
        ttk.Progressbar(bars_frame, variable=self.progress_var, maximum=100.0).grid(
            row=0, column=1, sticky=tk.EW, padx=(4, 0), pady=2
        )

        ttk.Label(bars_frame, text="Total Batch:", style="CardMuted.TLabel", width=11).grid(row=1, column=0, sticky=tk.W)
        self.total_progress_var = tk.DoubleVar(value=0.0)
        ttk.Progressbar(
            bars_frame,
            variable=self.total_progress_var,
            maximum=100.0,
            style="Total.Horizontal.TProgressbar",
        ).grid(row=1, column=1, sticky=tk.EW, padx=(4, 0), pady=2)
        bars_frame.columnconfigure(1, weight=1)

        self.log_container = ttk.Frame(footer_frame, style="Card.TFrame")
        self.log_text = tk.Text(self.log_container, height=6, font=("Consolas", 9), state=tk.DISABLED, wrap=tk.WORD)
        log_scroll = ttk.Scrollbar(self.log_container, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, pady=(6, 0))
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y, pady=(6, 0))

    # -------------------------------------------------------------------------
    # ABOUT & CREDITS DIALOG
    # -------------------------------------------------------------------------
    def _show_about_dialog(self):
        p = self.palette
        dlg = tk.Toplevel(self)
        dlg.title(f"About Buzzheavier Batch Transfer Tool v{APP_VERSION}")
        dlg.geometry("500x390")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        dlg.configure(bg=p["bg"])

        if os.path.exists(self.icon_path):
            try:
                dlg.iconbitmap(self.icon_path)
            except Exception:
                pass

        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() // 2) - 250
        y = self.winfo_y() + (self.winfo_height() // 2) - 195
        dlg.geometry(f"+{max(0, x)}+{max(0, y)}")

        container = tk.Frame(dlg, bg=p["bg"], padx=20, pady=18)
        container.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            container,
            text=f"Buzzheavier Batch Transfer Tool — Version {APP_VERSION}",
            bg=p["bg"],
            fg=p["text"],
            font=("Segoe UI", 13, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X)

        tk.Label(
            container,
            text="Multi-threaded batch download manager & uploader for Buzzheavier",
            bg=p["bg"],
            fg=p["text_muted"],
            font=("Segoe UI", 9),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 14))

        card = tk.Frame(container, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1, padx=14, pady=12)
        card.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            card,
            text="ORIGINAL CLI ENGINE & PROTOCOL",
            bg=p["surface"],
            fg=p["text_muted"],
            font=("Segoe UI", 8, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X)

        tk.Label(
            card,
            text=f"Created by VolcharaVasiliy (Core CLI v{CORE_CLI_VERSION})",
            bg=p["surface"],
            fg=p["text"],
            font=("Segoe UI", 10, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 1))

        link_lbl = tk.Label(
            card,
            text=ORIGINAL_REPO_URL,
            bg=p["surface"],
            fg=p["info"],
            font=("Segoe UI", 9, "underline"),
            cursor="hand2",
            anchor=tk.W,
        )
        link_lbl.pack(fill=tk.X, pady=(0, 12))
        link_lbl.bind("<Button-1>", lambda e: webbrowser.open(ORIGINAL_REPO_URL))

        tk.Frame(card, bg=p["border"], height=1).pack(fill=tk.X, pady=(0, 12))

        tk.Label(
            card,
            text="DESKTOP GUI, BATCH QUEUE & .JOB WORKFLOW",
            bg=p["surface"],
            fg=p["text_muted"],
            font=("Segoe UI", 8, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X)

        tk.Label(
            card,
            text=f"GUI Author: {GUI_AUTHOR} (v{APP_VERSION})",
            bg=p["surface"],
            fg=p["text"],
            font=("Segoe UI", 10, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 2))

        tk.Label(
            card,
            text="Built with code generation assistance from Google Gemini.",
            bg=p["surface"],
            fg=p["text_muted"],
            font=("Segoe UI", 9),
            anchor=tk.W,
            wraplength=420,
            justify=tk.LEFT,
        ).pack(fill=tk.X)

        btn_bar = tk.Frame(container, bg=p["bg"])
        btn_bar.pack(fill=tk.X, pady=(14, 0))

        ttk.Button(
            btn_bar,
            text="Open Original GitHub Repo",
            command=lambda: webbrowser.open(ORIGINAL_REPO_URL),
        ).pack(side=tk.LEFT)

        ttk.Button(
            btn_bar,
            text="Close",
            style="Primary.TButton",
            command=dlg.destroy,
        ).pack(side=tk.RIGHT)

    # -------------------------------------------------------------------------
    # DOWNLOAD TAB
    # -------------------------------------------------------------------------
    def _build_download_tab(self):
        input_frame = ttk.LabelFrame(self.download_tab, text="1. Add File URLs or IDs (one per line)", padding=8)
        input_frame.pack(fill=tk.X, pady=(0, 8))

        text_row = ttk.Frame(input_frame, style="Card.TFrame")
        text_row.pack(fill=tk.X)

        self.url_input = tk.Text(text_row, height=3, font=("Consolas", 9))
        url_scroll = ttk.Scrollbar(text_row, orient=tk.VERTICAL, command=self.url_input.yview)
        self.url_input.configure(yscrollcommand=url_scroll.set)
        self.url_input.pack(side=tk.LEFT, fill=tk.X, expand=True)
        url_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        btn_row = ttk.Frame(input_frame, style="Card.TFrame")
        btn_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(btn_row, text="+ Add to Queue", command=self._add_urls_from_box).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_row, text="Import from .txt...", command=self._import_txt_list).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_row, text="Paste from Clipboard", command=self._paste_urls).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_row, text="Scan Sizes Now", command=self._trigger_metadata_scan).pack(side=tk.RIGHT)
        ttk.Button(btn_row, text="Verify Now (Human Check)", command=self._verify_now).pack(side=tk.RIGHT, padx=(0, 6))

        opt_frame = ttk.Frame(self.download_tab)
        opt_frame.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(opt_frame, text="Output Folder:").pack(side=tk.LEFT, padx=(0, 4))
        self.dl_dir_var = tk.StringVar(value=bt.DEFAULT_DOWNLOAD_DIR)
        self.dl_dir_var.trace_add("write", lambda *_: self._refresh_disk_space_display())
        ttk.Entry(opt_frame, textvariable=self.dl_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(opt_frame, text="Browse...", command=self._browse_dl_dir).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(opt_frame, text="Threads/File:").pack(side=tk.LEFT, padx=(0, 4))
        self.dl_threads_var = tk.IntVar(value=bt.DEFAULT_DOWNLOAD_THREADS)
        ttk.Spinbox(opt_frame, from_=1, to=32, textvariable=self.dl_threads_var, width=5).pack(side=tk.LEFT)

        queue_frame = ttk.LabelFrame(self.download_tab, text="2. Download Queue & Status", padding=8)
        queue_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        columns = ("status", "target", "filename", "size", "details")
        self.tree = ttk.Treeview(queue_frame, columns=columns, show="headings", height=8, selectmode="extended")
        self.tree.heading("status", text="Status")
        self.tree.heading("target", text="URL / File ID")
        self.tree.heading("filename", text="Resolved Filename")
        self.tree.heading("size", text="Size")
        self.tree.heading("details", text="Result / Progress Details")

        # minwidth keeps columns from being squeezed to nothing; when they don't
        # fit, the horizontal scrollbar below takes over.
        self.tree.column("status", width=105, minwidth=105, anchor=tk.CENTER, stretch=False)
        self.tree.column("target", width=260, minwidth=200, anchor=tk.W)
        self.tree.column("filename", width=320, minwidth=220, anchor=tk.W)
        self.tree.column("size", width=95, minwidth=95, anchor=tk.E, stretch=False)
        self.tree.column("details", width=520, minwidth=360, anchor=tk.W)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Shift-Down>", lambda e: self._extend_selection(1))
        self.tree.bind("<Shift-Up>", lambda e: self._extend_selection(-1))
        self.tree.bind("<Control-a>", self._select_all_rows)
        self.tree.bind("<Control-A>", self._select_all_rows)
        self.tree.bind("<Delete>", lambda e: self._remove_selected())
        self.tree.bind("<Button-3>", self._show_tree_menu)
        self.tree.bind("<Control-c>", lambda e: self._copy_tree_field("ref"))
        self.tree.bind("<Control-C>", lambda e: self._copy_tree_field("ref"))
        self.tree.bind("<Double-1>", lambda e: self._copy_tree_field("ref"))

        tree_scroll = ttk.Scrollbar(queue_frame, orient=tk.VERTICAL, command=self.tree.yview)
        tree_hscroll = ttk.Scrollbar(queue_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=tree_scroll.set, xscrollcommand=tree_hscroll.set)
        self.tree.grid(row=0, column=0, sticky=tk.NSEW)
        tree_scroll.grid(row=0, column=1, sticky=tk.NS)
        tree_hscroll.grid(row=1, column=0, sticky=tk.EW)
        queue_frame.rowconfigure(0, weight=1)
        queue_frame.columnconfigure(0, weight=1)

        ctrl_frame = ttk.Frame(self.download_tab)
        # Bottom-packed ahead of the queue so the buttons stay visible and the
        # queue list is what shrinks when the window is short.
        ctrl_frame.pack(side=tk.BOTTOM, fill=tk.X, before=queue_frame)

        self.start_dl_btn = ttk.Button(
            ctrl_frame, text="Start Batch Download", style="Primary.TButton", command=self._start_batch_download
        )
        self.start_dl_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.stop_dl_btn = ttk.Button(
            ctrl_frame, text="Pause / Stop", command=self._request_stop, state=tk.DISABLED
        )
        self.stop_dl_btn.pack(side=tk.LEFT, padx=(0, 10))

        ttk.Button(ctrl_frame, text="↑ Up", width=6, command=lambda: self._move_selected(-1)).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ctrl_frame, text="↓ Down", width=7, command=lambda: self._move_selected(1)).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(ctrl_frame, text="Retry Failed", command=self._retry_failed).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ctrl_frame, text="Remove", command=self._remove_selected).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ctrl_frame, text="Clear Done", command=self._clear_completed).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ctrl_frame, text="Clear Failed", command=self._clear_failed).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ctrl_frame, text="Clear All", command=self._clear_all).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Button(ctrl_frame, text="Open Folder", command=self._open_dl_folder).pack(side=tk.RIGHT)

        self.post_action_var = tk.StringVar(value="Do nothing")
        ttk.Combobox(
            ctrl_frame,
            textvariable=self.post_action_var,
            values=["Do nothing", "Open output folder", "Play notification sound", "Shut down PC"],
            state="readonly",
            width=20,
        ).pack(side=tk.RIGHT, padx=(4, 8))
        ttk.Label(ctrl_frame, text="When done:").pack(side=tk.RIGHT)

    # -------------------------------------------------------------------------
    # UPLOAD TAB
    # -------------------------------------------------------------------------
    def _build_upload_tab(self):
        file_frame = ttk.LabelFrame(self.upload_tab, text="Local File to Upload", padding=10)
        file_frame.pack(fill=tk.X, pady=(0, 10))

        row1 = ttk.Frame(file_frame, style="Card.TFrame")
        row1.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(row1, text="File Path:", style="Card.TLabel", width=14).pack(side=tk.LEFT)
        self.ul_path_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.ul_path_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row1, text="Select File...", command=self._browse_ul_file).pack(side=tk.LEFT)

        row2 = ttk.Frame(file_frame, style="Card.TFrame")
        row2.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(row2, text="Remote Name:", style="Card.TLabel", width=14).pack(side=tk.LEFT)
        self.ul_name_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.ul_name_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(row2, text="(Optional override)", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(6, 0))

        row3 = ttk.Frame(file_frame, style="Card.TFrame")
        row3.pack(fill=tk.X)
        ttk.Label(row3, text="Note:", style="Card.TLabel", width=14).pack(side=tk.LEFT)
        self.ul_note_var = tk.StringVar()
        ttk.Entry(row3, textvariable=self.ul_note_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(row3, text="(Optional, max 500 chars)", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(6, 0))

        settings_frame = ttk.LabelFrame(self.upload_tab, text="Upload Options", padding=10)
        settings_frame.pack(fill=tk.X, pady=(0, 10))

        s_row1 = ttk.Frame(settings_frame, style="Card.TFrame")
        s_row1.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(s_row1, text="Location:", style="Card.TLabel", width=14).pack(side=tk.LEFT)
        self.ul_loc_var = tk.StringVar(value="eastern_europe")
        ttk.Combobox(
            s_row1,
            textvariable=self.ul_loc_var,
            values=["eastern_europe", "central_europe", "western_europe", "us_east", "us_west", "apac"],
            width=18,
        ).pack(side=tk.LEFT, padx=(0, 18))

        ttk.Label(s_row1, text="Workers:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.ul_workers_var = tk.IntVar(value=bt.DEFAULT_UPLOAD_WORKERS)
        ttk.Spinbox(s_row1, from_=1, to=16, textvariable=self.ul_workers_var, width=5).pack(side=tk.LEFT, padx=(0, 18))

        ttk.Label(s_row1, text="Part Size:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.ul_part_var = tk.StringVar(value="50MiB")
        ttk.Combobox(
            s_row1,
            textvariable=self.ul_part_var,
            values=["Auto", "25MiB", "50MiB", "100MiB"],
            width=10,
        ).pack(side=tk.LEFT)

        s_row2 = ttk.Frame(settings_frame, style="Card.TFrame")
        s_row2.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(s_row2, text="Login ID:", style="Card.TLabel", width=14).pack(side=tk.LEFT)
        self.ul_login_var = tk.StringVar()
        ttk.Entry(s_row2, textvariable=self.ul_login_var, show="*", width=28).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(s_row2, text="Parent Folder ID:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.ul_parent_var = tk.StringVar()
        ttk.Entry(s_row2, textvariable=self.ul_parent_var, width=22).pack(side=tk.LEFT)

        self.ul_staged_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            settings_frame,
            text="Staged upload (upload as .uploading first and rename upon completion; requires Login ID)",
            variable=self.ul_staged_var,
        ).pack(anchor=tk.W)

        res_frame = ttk.LabelFrame(self.upload_tab, text="Last Uploaded Link", padding=10)
        res_frame.pack(fill=tk.X, pady=(0, 10))
        self.ul_result_url_var = tk.StringVar()
        ttk.Entry(res_frame, textvariable=self.ul_result_url_var, state="readonly").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6)
        )
        ttk.Button(res_frame, text="Copy Link", command=self._copy_upload_link).pack(side=tk.LEFT)

        self.start_ul_btn = ttk.Button(
            self.upload_tab, text="Start Upload", style="Primary.TButton", command=self._start_upload
        )
        self.start_ul_btn.pack(anchor=tk.W)

    # -------------------------------------------------------------------------
    # SELECTION & REORDERING
    # -------------------------------------------------------------------------
    def _show_tree_menu(self, event):
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id not in self.tree.selection():
            self.tree.selection_set(row_id)
            self.tree.focus(row_id)
        if not self.tree.selection():
            return "break"
        count = len(self.tree.selection())
        plural = "s" if count > 1 else ""
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label=f"Copy URL{plural}  (Ctrl+C)", command=lambda: self._copy_tree_field("ref"))
        menu.add_command(label=f"Copy Filename{plural}", command=lambda: self._copy_tree_field("filename"))
        menu.add_command(label=f"Copy Details", command=lambda: self._copy_tree_field("detail"))
        menu.add_command(label=f"Copy Whole Row{plural}", command=lambda: self._copy_tree_field("row"))
        menu.add_separator()
        menu.add_command(label="Select All", command=lambda: self._select_all_rows(None))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _copy_tree_field(self, field):
        """Copy a field from the selected queue rows, one row per line."""
        lines = []
        for iid in self.tree.selection():
            entry = self.queue_items.get(iid)
            if not entry:
                continue
            if field == "row":
                size = bt.fmt_bytes(entry["size_bytes"]) if entry.get("size_bytes") else "--"
                lines.append("\t".join([entry["status"], entry["ref"], entry["filename"], size, entry["detail"]]))
            else:
                value = entry.get(field)
                if value and value != "-":
                    lines.append(str(value))
        if not lines:
            return "break"
        text = "\n".join(lines)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self._set_live_status(f"Copied {len(lines)} item(s) to the clipboard.")
        return "break"

    def _on_tree_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if row_id and not (event.state & 0x0001):
            self._selection_anchor = row_id

    def _extend_selection(self, delta):
        children = list(self.tree.get_children())
        if not children:
            return "break"

        focused = self.tree.focus()
        if not focused or focused not in children:
            sel = self.tree.selection()
            focused = sel[-1] if sel else children[0]

        if not self._selection_anchor or self._selection_anchor not in children:
            self._selection_anchor = focused

        anchor_idx = children.index(self._selection_anchor)
        curr_idx = children.index(focused)
        new_idx = max(0, min(len(children) - 1, curr_idx + delta))

        start_idx = min(anchor_idx, new_idx)
        end_idx = max(anchor_idx, new_idx)
        self.tree.selection_set(children[start_idx : end_idx + 1])
        self.tree.focus(children[new_idx])
        self.tree.see(children[new_idx])
        return "break"

    def _select_all_rows(self, event=None):
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children)
        return "break"

    def _move_selected(self, direction):
        selected = list(self.tree.selection())
        if not selected:
            return
        children = list(self.tree.get_children())
        indices = sorted([children.index(iid) for iid in selected], reverse=(direction > 0))
        for idx in indices:
            new_idx = idx + direction
            if 0 <= new_idx < len(children) and children[new_idx] not in selected:
                iid = children[idx]
                self.tree.move(iid, "", new_idx)
                children.pop(idx)
                children.insert(new_idx, iid)
        self._save_autosave_session()

    # -------------------------------------------------------------------------
    # TELEMETRY & DISK SPACE MONITOR
    # -------------------------------------------------------------------------
    def _compute_batch_stats(self):
        children = self.tree.get_children()
        total_count = len(children)
        completed_count = 0
        pending_count = 0
        failed_count = 0

        total_bytes = 0
        downloaded_bytes = 0
        remaining_bytes = 0

        for iid in children:
            entry = self.queue_items.get(iid)
            if not entry:
                continue
            status = entry["status"]
            sz = entry.get("size_bytes") or 0
            total_bytes += sz

            if status == "Completed":
                completed_count += 1
                downloaded_bytes += sz
            else:
                if status in ("Failed", "Paused"):
                    failed_count += 1
                else:
                    pending_count += 1

                if iid == self.active_item_id and self.active_item_done_bytes > 0:
                    active_done = min(sz, self.active_item_done_bytes) if sz > 0 else self.active_item_done_bytes
                    downloaded_bytes += active_done
                    remaining_bytes += max(0, sz - active_done)
                else:
                    part_done = 0
                    if entry.get("filename") and entry["filename"] != "-":
                        out_dir = self.dl_dir_var.get().strip() or bt.DEFAULT_DOWNLOAD_DIR
                        part_path = bt.temp_download_path(os.path.join(out_dir, entry["filename"]))
                        if os.path.exists(part_path):
                            try:
                                part_done = os.path.getsize(part_path)
                            except OSError:
                                part_done = 0
                    part_done = min(sz, part_done) if sz > 0 else part_done
                    downloaded_bytes += part_done
                    remaining_bytes += max(0, sz - part_done)

        return {
            "total_count": total_count,
            "completed_count": completed_count,
            "pending_count": pending_count,
            "failed_count": failed_count,
            "total_bytes": total_bytes,
            "downloaded_bytes": downloaded_bytes,
            "remaining_bytes": remaining_bytes,
        }

    def _get_target_drive_free_bytes(self):
        folder = self.dl_dir_var.get().strip() or bt.DEFAULT_DOWNLOAD_DIR
        probe = folder
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        if not probe or not os.path.exists(probe):
            probe = os.path.expanduser("~")
        try:
            usage = shutil.disk_usage(probe)
            drive_label = os.path.splitdrive(os.path.abspath(probe))[0] or probe
            return usage.free, drive_label
        except Exception:
            return None, ""

    def _update_telemetry(self):
        def _refresh():
            stats = self._compute_batch_stats()
            self.completed_count_var.set(f"{stats['completed_count']} of {stats['total_count']} Completed")
            self.sub_count_var.set(f"{stats['pending_count']} pending · {stats['failed_count']} failed/paused")

            gib = 1024.0 ** 3
            dl_gib = stats["downloaded_bytes"] / gib
            tot_gib = stats["total_bytes"] / gib
            rem_gib = stats["remaining_bytes"] / gib

            self.bytes_summary_var.set(f"{dl_gib:.2f} GiB of {tot_gib:.2f} GiB")
            self.bytes_remaining_var.set(f"{rem_gib:.2f} GiB remaining")

            if stats["total_bytes"] > 0:
                pct = min(100.0, (stats["downloaded_bytes"] / stats["total_bytes"]) * 100.0)
            elif stats["total_count"] > 0:
                pct = (stats["completed_count"] / stats["total_count"]) * 100.0
            else:
                pct = 0.0
            self.total_progress_var.set(pct)

            self._refresh_disk_space_display(stats["remaining_bytes"])

        self.after(0, _refresh)

    def _refresh_disk_space_display(self, remaining_bytes=None):
        if remaining_bytes is None:
            remaining_bytes = self._compute_batch_stats()["remaining_bytes"]

        free_bytes, drive_label = self._get_target_drive_free_bytes()
        p = self.palette

        if free_bytes is None:
            self.disk_space_var.set("Drive Free: Unknown")
            self.disk_space_label.configure(bg=p["surface"], fg=p["text_muted"])
            self.disk_warn_banner.pack_forget()
            return

        free_str = bt.fmt_bytes(free_bytes)
        prefix = f"Drive {drive_label} Free: {free_str}" if drive_label else f"Drive Free: {free_str}"

        if remaining_bytes > 0 and free_bytes < remaining_bytes:
            deficit_str = bt.fmt_bytes(remaining_bytes - free_bytes)
            needed_str = bt.fmt_bytes(remaining_bytes)
            self.disk_space_var.set(f"⚠ {prefix} (Short {deficit_str})")
            self.disk_space_label.configure(bg=p["surface"], fg=p["danger"])
            self.disk_warn_banner.configure(bg=p["danger_bg"])
            self.disk_warn_label.configure(
                bg=p["danger_bg"],
                fg="#fecaca" if p == THEMES["dark"] else p["danger"],
                text=(
                    f"⚠ Insufficient Disk Space on {drive_label or 'Target Drive'}: "
                    f"Batch requires {needed_str} remaining, but only {free_str} is available ({deficit_str} short)."
                ),
            )
            if not self.disk_warn_banner.winfo_ismapped():
                self.disk_warn_banner.pack(fill=tk.X, padx=14, pady=(2, 4), before=self.notebook)
        else:
            self.disk_space_var.set(f"✓ {prefix}")
            self.disk_space_label.configure(bg=p["surface"], fg=p["success"])
            if self.disk_warn_banner.winfo_ismapped():
                self.disk_warn_banner.pack_forget()

    # -------------------------------------------------------------------------
    # QUEUE ITEMS & PRE-FLIGHT METADATA SCANNER
    # -------------------------------------------------------------------------
    def _enqueue_ref(self, raw_ref, status="Pending", filename="-", size_bytes=0, detail="Waiting in queue"):
        ref = bt.unwrap_drag_drop_value(raw_ref)
        if not ref:
            return None
        self._item_counter += 1
        iid = f"item_{self._item_counter}"
        size_str = bt.fmt_bytes(size_bytes) if size_bytes else "--"
        self.queue_items[iid] = {
            "ref": ref,
            "status": status,
            "filename": filename,
            "size_bytes": int(size_bytes or 0),
            "detail": detail,
        }
        self.tree.insert(
            "",
            tk.END,
            iid=iid,
            values=(status, ref, filename, size_str, detail),
            tags=(status,),
        )
        return iid

    def _add_urls_from_box(self):
        raw_text = self.url_input.get("1.0", tk.END)
        lines = [line.strip() for line in raw_text.splitlines() if line.strip() and not line.strip().startswith("#")]
        if not lines:
            return
        for line in lines:
            self._enqueue_ref(line)
        self.url_input.delete("1.0", tk.END)
        self._log(f"Added {len(lines)} item(s) to the download queue.")
        self._update_telemetry()
        self._save_autosave_session()
        self._trigger_metadata_scan()

    def _paste_urls(self):
        try:
            clip = self.clipboard_get()
            lines = [line.strip() for line in clip.splitlines() if line.strip() and not line.strip().startswith("#")]
            for line in lines:
                self._enqueue_ref(line)
            if lines:
                self._log(f"Pasted {len(lines)} item(s) from clipboard.")
                self._update_telemetry()
                self._save_autosave_session()
                self._trigger_metadata_scan()
        except tk.TclError:
            messagebox.showinfo("Clipboard Empty", "No text found on the clipboard.")

    def _import_txt_list(self):
        path = filedialog.askopenfilename(
            title="Select Tasklist Text File",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not path:
            return
        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
            lines = [line.strip() for line in fp if line.strip() and not line.strip().startswith("#")]
        for line in lines:
            self._enqueue_ref(line)
        self._log(f"Imported {len(lines)} item(s) from {os.path.basename(path)}.")
        self._update_telemetry()
        self._save_autosave_session()
        self._trigger_metadata_scan()

    def _get_site_host(self, site_host, use_proxy):
        """Pick the mirror once and reuse it for 10 minutes, so adding links and
        starting a batch don't each re-measure every mirror."""
        key = (site_host, bool(use_proxy))
        with self._site_host_lock:
            cached = getattr(self, "_site_host_cache", None)
            if cached and cached[0] == key and time.time() - cached[2] < 600:
                return cached[1]
            host = bt.resolve_site_host(site_host, use_proxy=use_proxy)
            self._site_host_cache = (key, host, time.time())
            return host

    def _verify_now(self):
        """Open the human-check window right away for the first unfinished link,
        then re-run the size check with the verified session."""
        if getattr(self, "_verify_running", False):
            return
        refs = [
            self.queue_items[iid]["ref"]
            for iid in self.tree.get_children()
            if self.queue_items.get(iid, {}).get("status") in ("Pending", "Paused", "Failed")
        ]
        if not refs:
            messagebox.showinfo("Nothing to Verify", "Add a Buzzheavier link to the queue first.")
            return
        self._verify_running = True
        use_proxy = self.use_proxy_var.get()
        site_host = self.site_host_var.get()

        def worker():
            try:
                file_id = bt.parse_url_or_id(refs[0])
                host = self._get_site_host(site_host, use_proxy)
                self._log(f"Opening the human check for {file_id}...")
                result = buzzheavier_browser.resolve_in_browser(file_id, host)
                bt.apply_browser_session(result.get("user_agent"), result.get("cookies"))
                self._log("Human check passed. Checking sizes again...")
                self.after(0, self._trigger_metadata_scan)
            except Exception as exc:
                self._log(f"Human check did not finish: {exc}")
            finally:
                self._verify_running = False

        threading.Thread(target=worker, daemon=True).start()

    def _trigger_metadata_scan(self):
        if self._meta_scan_running or self.is_running:
            return
        to_scan = [
            iid
            for iid in self.tree.get_children()
            if self.queue_items.get(iid, {}).get("size_bytes", 0) == 0
            and self.queue_items.get(iid, {}).get("status") in ("Pending", "Paused")
        ]
        if not to_scan:
            return
        self._meta_scan_running = True
        use_proxy = self.use_proxy_var.get()
        site_host = self.site_host_var.get()
        threading.Thread(
            target=self._run_metadata_scan,
            args=(to_scan, use_proxy, site_host),
            daemon=True,
        ).start()

    def _run_metadata_scan(self, item_ids, use_proxy, site_host):
        redirector = StdoutRedirector(self._log, lambda _: None)
        self._stdout_router.push(redirector, 1)
        try:
            resolved_host = self._get_site_host(site_host, use_proxy)
            for iid in item_ids:
                if self.is_running or iid not in self.queue_items:
                    break
                entry = self.queue_items[iid]
                if entry.get("size_bytes", 0) > 0:
                    continue
                ref = entry["ref"]
                self._update_row(iid, detail="Checking size...")
                try:
                    if ref.startswith("http://") or ref.startswith("https://"):
                        try:
                            redirect = bt.resolve_direct_download_url(ref, use_proxy=use_proxy)
                        except Exception:
                            file_id = bt.parse_url_or_id(ref)
                            redirect = bt.resolve_download_target(file_id, use_proxy=use_proxy, site_host=resolved_host, allow_browser=False)
                    else:
                        file_id = bt.parse_url_or_id(ref)
                        redirect = bt.resolve_download_target(file_id, use_proxy=use_proxy, site_host=resolved_host, allow_browser=False)

                    _, filename, total = bt.direct_url_metadata(redirect, use_proxy=use_proxy)
                    self._update_row(
                        iid,
                        filename=filename,
                        size_bytes=total or 0,
                        detail="Ready" if total else "Ready (size unknown)",
                    )
                    self._update_telemetry()
                except bt.CloudflareChallenge:
                    # Don't pop up the verification window just for a size check.
                    self._update_row(iid, detail="Size unknown: needs the human check (Verify Now or Start).")
                    self._log("Size check skipped: Buzzheavier is showing a 'verify you are human' check. Click Verify Now or Start Batch Download to open it.")
                    break
                except Exception as exc:
                    self._update_row(iid, detail=f"Metadata check failed: {exc}")
        except Exception as exc:
            self._log(f"Size check stopped: {exc}")
        finally:
            self._stdout_router.remove(redirector)
            self._meta_scan_running = False
            self._save_autosave_session()

    def _update_row(self, iid, status=None, filename=None, size_bytes=None, detail=None, tag=None):
        def _apply():
            if iid not in self.queue_items:
                return
            entry = self.queue_items[iid]
            if status is not None:
                entry["status"] = status
            if filename is not None:
                entry["filename"] = filename
            if size_bytes is not None:
                entry["size_bytes"] = int(size_bytes or 0)
            if detail is not None:
                entry["detail"] = detail
            row_tag = tag or entry["status"]
            size_str = bt.fmt_bytes(entry["size_bytes"]) if entry["size_bytes"] > 0 else "--"
            self.tree.item(
                iid,
                values=(entry["status"], entry["ref"], entry["filename"], size_str, entry["detail"]),
                tags=(row_tag,),
            )

        self.after(0, _apply)

    def _retry_failed(self):
        count = 0
        for iid, entry in self.queue_items.items():
            if entry["status"] in ("Failed", "Paused"):
                self._update_row(iid, status="Pending", detail="Queued for retry", tag="Pending")
                count += 1
        if count:
            self._log(f"Reset {count} item(s) to Pending.")
            self._update_telemetry()
            self._save_autosave_session()

    def _remove_selected(self):
        if self.is_running:
            messagebox.showwarning("Busy", "Pause or stop the active transfer before removing items.")
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.queue_items.pop(iid, None)
        self._selection_anchor = None
        self._update_telemetry()
        self._save_autosave_session()

    def _clear_completed(self):
        self._clear_where(lambda entry: entry["status"] == "Completed")

    def _clear_failed(self):
        self._clear_where(lambda entry: entry["status"] == "Failed")

    def _clear_all(self):
        if self.is_running:
            messagebox.showwarning("Busy", "Pause or stop the active transfer before clearing the queue.")
            return
        if not self.queue_items:
            return
        if not messagebox.askyesno(
            "Clear All",
            f"Remove all {len(self.queue_items)} item(s) from the queue?\n\n"
            "Files already downloaded and partial .part files are not deleted.",
        ):
            return
        self._clear_where(lambda entry: True)

    def _clear_where(self, predicate):
        to_remove = [iid for iid, entry in self.queue_items.items() if predicate(entry)]
        for iid in to_remove:
            self.tree.delete(iid)
            self.queue_items.pop(iid, None)
        if to_remove:
            self._log(f"Removed {len(to_remove)} item(s) from the queue.")
        self._update_telemetry()
        self._save_autosave_session()

    # -------------------------------------------------------------------------
    # PORTABLE .JOB FILES & AUTO-SAVE SESSION
    # -------------------------------------------------------------------------
    def _serialize_job_payload(self):
        items_list = []
        for iid in self.tree.get_children():
            entry = self.queue_items.get(iid)
            if not entry:
                continue
            status = entry["status"]
            if status in ("Active", "Resolving...", "Downloading"):
                status = "Paused"
            items_list.append(
                {
                    "ref": entry["ref"],
                    "status": status,
                    "filename": entry["filename"],
                    "size_bytes": entry.get("size_bytes", 0),
                    "detail": "Paused — ready to resume" if status == "Paused" else entry["detail"],
                }
            )
        return {
            "format": "buzzheavier-batch-job",
            "version": 1,
            "app_version": APP_VERSION,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "settings": {
                "output_dir": self.dl_dir_var.get().strip() or bt.DEFAULT_DOWNLOAD_DIR,
                "threads": int(self.dl_threads_var.get() or bt.DEFAULT_DOWNLOAD_THREADS),
                "site_host": self.site_host_var.get(),
                "use_proxy": bool(self.use_proxy_var.get()),
            },
            "items": items_list,
        }

    def _save_job_file(self):
        if not self.tree.get_children():
            messagebox.showinfo("Nothing to Save", "Add items to the download queue before saving a .job file.")
            return
        path = filedialog.asksaveasfilename(
            title="Save Batch Job File",
            defaultextension=".job",
            filetypes=[("Buzzheavier Job File", "*.job"), ("JSON Files", "*.json")],
        )
        if not path:
            return
        payload = self._serialize_job_payload()
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, indent=2)
        self._log(f"Saved batch job ({len(payload['items'])} items) to {os.path.basename(path)}.")

    def _load_job_file(self):
        if self.is_running:
            messagebox.showwarning("Busy", "Pause or stop the active download before opening a .job file.")
            return
        path = filedialog.askopenfilename(
            title="Open Batch Job File",
            filetypes=[("Buzzheavier Job File", "*.job"), ("JSON Files", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as fp:
                payload = json.load(fp)
        except Exception as exc:
            messagebox.showerror("Invalid Job File", f"Could not read .job file:\n{exc}")
            return

        replace = True
        if self.tree.get_children():
            ans = messagebox.askyesnocancel(
                "Load Job Mode",
                "Replace the current queue with this .job file?\n\n"
                "Yes = Replace current queue & settings\n"
                "No = Append items to current queue",
            )
            if ans is None:
                return
            replace = bool(ans)

        self._apply_job_payload(payload, replace=replace)
        self._log(f"Loaded batch job from {os.path.basename(path)}.")

    def _apply_job_payload(self, payload, replace=True):
        if replace:
            for iid in self.tree.get_children():
                self.tree.delete(iid)
            self.queue_items.clear()
            settings = payload.get("settings") or {}
            if settings.get("output_dir"):
                self.dl_dir_var.set(settings["output_dir"])
            if settings.get("threads"):
                self.dl_threads_var.set(int(settings["threads"]))
            if settings.get("site_host"):
                self.site_host_var.set(settings["site_host"])
            if "use_proxy" in settings:
                self.use_proxy_var.set(bool(settings["use_proxy"]))

        for item in payload.get("items") or []:
            status = item.get("status", "Pending")
            if status in ("Active", "Resolving...", "Downloading"):
                status = "Paused"
            self._enqueue_ref(
                raw_ref=item.get("ref", ""),
                status=status,
                filename=item.get("filename", "-"),
                size_bytes=item.get("size_bytes", 0),
                detail=item.get("detail", "Loaded from job"),
            )
        self._update_telemetry()
        self._save_autosave_session()
        self._trigger_metadata_scan()

    def _save_autosave_session(self):
        try:
            session_path = get_session_file_path()
            items = self.tree.get_children()
            if not items:
                if os.path.exists(session_path):
                    os.remove(session_path)
                return
            payload = self._serialize_job_payload()
            with open(session_path, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, indent=2)
        except Exception:
            pass

    def _check_autosave_session(self):
        session_path = get_session_file_path()
        if not os.path.exists(session_path):
            return
        try:
            with open(session_path, "r", encoding="utf-8") as fp:
                payload = json.load(fp)
            items = payload.get("items") or []
            unfinished = [i for i in items if i.get("status") != "Completed"]
            if not unfinished:
                return
            self._saved_session_data = payload
            p = self.palette
            self.resume_banner.configure(bg=p["warn_bg"])
            self.resume_banner_label.configure(
                bg=p["warn_bg"],
                fg="#fde68a" if p == THEMES["dark"] else p["warn"],
                text=(
                    f"⏸ Paused Session Found: {len(unfinished)} unfinished file(s) "
                    f"({len(items)} total in saved queue). Partial .part files will resume automatically."
                ),
            )
            self.resume_banner.pack(fill=tk.X, padx=14, pady=(2, 4), before=self.notebook)
        except Exception:
            pass

    def _dismiss_resume_banner(self):
        self.resume_banner.pack_forget()
        self._saved_session_data = None
        try:
            session_path = get_session_file_path()
            if os.path.exists(session_path):
                os.remove(session_path)
        except Exception:
            pass

    def _restore_autosave_session(self):
        if not self._saved_session_data:
            return
        data = self._saved_session_data
        self.resume_banner.pack_forget()
        self._saved_session_data = None
        self._apply_job_payload(data, replace=True)
        for iid, entry in self.queue_items.items():
            if entry["status"] == "Paused":
                self._update_row(iid, status="Pending", detail="Resumed from saved session", tag="Pending")
        self._update_telemetry()
        self._log("Restored previous session. Starting batch download...")
        self._start_batch_download()

    def _on_close_window(self):
        if self.is_running:
            self.stop_requested = True
            self._log("Window closing — pausing active transfer and saving session state...")
        self._save_autosave_session()
        self.destroy()

    # -------------------------------------------------------------------------
    # UI HELPERS & LOG TOGGLE
    # -------------------------------------------------------------------------
    def _fit_window_to_content(self):
        """Open tall enough to show everything (Windows display scaling makes the
        content taller than the old fixed 760 px), without exceeding the screen."""
        self.update_idletasks()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(max(1040, self.winfo_reqwidth()), screen_w - 40)
        height = min(max(760, self.winfo_reqheight()), screen_h - 80)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - 80 - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        if self.winfo_reqheight() > screen_h - 80:
            try:
                self.state("zoomed")
            except tk.TclError:
                pass

    def _install_edit_context_menu(self):
        """Right-click Cut / Copy / Paste / Select All for every text box."""
        menu = tk.Menu(self, tearoff=0)
        self._edit_menu = menu

        def show(event):
            widget = event.widget
            try:
                state = str(widget.cget("state"))
            except tk.TclError:
                state = "normal"
            editable = state not in ("disabled", "readonly")
            try:
                has_clip = bool(self.clipboard_get())
            except tk.TclError:
                has_clip = False
            menu.delete(0, tk.END)
            menu.add_command(label="Cut", command=lambda: widget.event_generate("<<Cut>>"),
                             state=tk.NORMAL if editable else tk.DISABLED)
            menu.add_command(label="Copy", command=lambda: widget.event_generate("<<Copy>>"))
            menu.add_command(label="Paste", command=lambda: widget.event_generate("<<Paste>>"),
                             state=tk.NORMAL if editable and has_clip else tk.DISABLED)
            menu.add_separator()
            menu.add_command(label="Select All", command=lambda: self._select_all_in(widget))
            widget.focus_set()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return "break"

        for cls in ("Text", "Entry", "TEntry", "TSpinbox", "Spinbox"):
            self.bind_class(cls, "<Button-3>", show, add="+")

    def _select_all_in(self, widget):
        try:
            if isinstance(widget, tk.Text):
                widget.tag_add(tk.SEL, "1.0", tk.END)
                widget.mark_set(tk.INSERT, "1.0")
            else:
                widget.select_range(0, tk.END)
                widget.icursor(tk.END)
        except tk.TclError:
            pass

    def _copy_log(self):
        text = self.log_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showinfo("Log Empty", "There is nothing in the log yet.")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()  # keep the clipboard contents after the app loses focus
        self._set_live_status(f"Copied {len(text.splitlines())} log line(s) to the clipboard.")

    def _toggle_log(self):
        self._log_expanded = not self._log_expanded
        if self._log_expanded:
            self.log_container.pack(fill=tk.BOTH, expand=True)
            self.log_text.configure(height=12)
            self.log_text.see(tk.END)
            self.toggle_log_btn.configure(text="Hide Log ▲")
        else:
            self.log_container.pack_forget()
            self.toggle_log_btn.configure(text="Show Log ▼")

    def _browse_dl_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.dl_dir_var.get() or os.path.expanduser("~"))
        if chosen:
            self.dl_dir_var.set(chosen)
            self._save_autosave_session()

    def _open_dl_folder(self):
        folder = self.dl_dir_var.get() or bt.DEFAULT_DOWNLOAD_DIR
        os.makedirs(folder, exist_ok=True)
        if os.name == "nt":
            os.startfile(folder)
        else:
            subprocess.Popen(["xdg-open" if sys.platform.startswith("linux") else "open", folder])

    def _browse_ul_file(self):
        chosen = filedialog.askopenfilename(title="Select File to Upload")
        if chosen:
            self.ul_path_var.set(chosen)

    def _copy_upload_link(self):
        val = self.ul_result_url_var.get()
        if val:
            self.clipboard_clear()
            self.clipboard_append(val)
            self._log("Copied link to clipboard.")

    def _log(self, msg):
        def _append():
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, msg + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)

        self.after(0, _append)

    def _set_live_status(self, line):
        def _update():
            self.live_status_var.set(line)
            match = re.search(r"(\d{1,3})%", line)
            if match:
                self.progress_var.set(float(match.group(1)))

        self.after(0, _update)

    def _on_active_bytes_progress(self, done_bytes):
        self.active_item_done_bytes = done_bytes
        self._update_telemetry()

    def _set_busy_state(self, busy):
        def _toggle():
            self.is_running = busy
            state_start = tk.DISABLED if busy else tk.NORMAL
            state_stop = tk.NORMAL if busy else tk.DISABLED
            self.start_dl_btn.configure(state=state_start)
            self.start_ul_btn.configure(state=state_start)
            self.stop_dl_btn.configure(state=state_stop)
            if not busy:
                self.active_item_id = None
                self.active_item_done_bytes = 0
                self.progress_var.set(0.0)
                self.live_status_var.set("Idle — Ready")
                self._update_telemetry()

        self.after(0, _toggle)

    def _request_stop(self):
        self.stop_requested = True
        self._log("Pause/Stop requested — saving progress after current step...")

    # -------------------------------------------------------------------------
    # BATCH DOWNLOAD WORKER
    # -------------------------------------------------------------------------
    def _start_batch_download(self):
        if self.is_running:
            return

        self._add_urls_from_box()

        pending_ids = [
            iid
            for iid in self.tree.get_children()
            if self.queue_items.get(iid, {}).get("status") in ("Pending", "Paused")
        ]
        if not pending_ids:
            messagebox.showinfo("Queue Empty", "Add at least one Pending URL or file ID to start downloading.")
            return

        stats = self._compute_batch_stats()
        free_bytes, drive_label = self._get_target_drive_free_bytes()
        if free_bytes is not None and stats["remaining_bytes"] > 0 and free_bytes < stats["remaining_bytes"]:
            proceed = messagebox.askyesno(
                "Low Disk Space Warning",
                f"Target drive ({drive_label}) has {bt.fmt_bytes(free_bytes)} free, "
                f"but the remaining batch requires {bt.fmt_bytes(stats['remaining_bytes'])}.\n\n"
                f"Do you want to start downloading anyway?",
                icon="warning",
            )
            if not proceed:
                return

        self.stop_requested = False
        self._set_busy_state(True)
        self._set_live_status("Starting batch download...")
        self._log(f"Starting batch download of {len(pending_ids)} file(s)...")

        out_dir = self.dl_dir_var.get().strip() or bt.DEFAULT_DOWNLOAD_DIR
        threads = max(1, int(self.dl_threads_var.get() or bt.DEFAULT_DOWNLOAD_THREADS))
        use_proxy = self.use_proxy_var.get()
        site_host = self.site_host_var.get()

        threading.Thread(
            target=self._run_download_batch,
            args=(pending_ids, out_dir, threads, use_proxy, site_host),
            daemon=True,
        ).start()

    def _run_download_batch(self, item_ids, out_dir, threads, use_proxy, site_host):
        old_confirm = bt.confirm_download_start
        redirector = StdoutRedirector(self._log, self._set_live_status, self._on_active_bytes_progress)
        self._stdout_router.push(redirector, 2)
        bt.confirm_download_start = lambda *args, **kwargs: True

        completed_count = 0
        failed_count = 0

        try:
            if item_ids:
                self._update_row(item_ids[0], status="Resolving...", detail="Choosing mirror", tag="Active")
            resolved_host = self._get_site_host(site_host, use_proxy)
            for idx, iid in enumerate(item_ids, 1):
                if self.stop_requested:
                    self._update_row(iid, status="Paused", detail="Paused by user", tag="Paused")
                    continue

                self.active_item_id = iid
                self.active_item_done_bytes = 0
                ref = self.queue_items[iid]["ref"]
                self._log(f"--- [{idx}/{len(item_ids)}] Processing: {ref} ---")
                self._update_row(iid, status="Resolving...", detail="Fetching download link", tag="Active")

                try:
                    if ref.startswith("http://") or ref.startswith("https://"):
                        try:
                            redirect = bt.resolve_direct_download_url(ref, use_proxy=use_proxy)
                        except Exception:
                            file_id = bt.parse_url_or_id(ref)
                            redirect = bt.resolve_download_target(file_id, use_proxy=use_proxy, site_host=resolved_host)
                    else:
                        file_id = bt.parse_url_or_id(ref)
                        redirect = bt.resolve_download_target(file_id, use_proxy=use_proxy, site_host=resolved_host)

                    redirect_parts, filename, total = bt.direct_url_metadata(redirect, use_proxy=use_proxy)
                    final_path = os.path.join(out_dir, filename)
                    size_str = bt.fmt_bytes(total) if total else "Unknown size"

                    self._update_row(
                        iid,
                        status="Downloading",
                        filename=filename,
                        size_bytes=total or 0,
                        detail=f"Downloading ({size_str})",
                        tag="Active",
                    )
                    self._update_telemetry()

                    saved_path = bt.download_with_ranges(
                        redirect_parts,
                        filename,
                        total,
                        final_path,
                        threads,
                        use_proxy=use_proxy,
                        resolved_site_host=resolved_host,
                    )
                    completed_count += 1
                    self.active_item_id = None
                    self.active_item_done_bytes = 0
                    self._update_row(
                        iid,
                        status="Completed",
                        filename=os.path.basename(saved_path),
                        size_bytes=total or 0,
                        detail=f"Saved ({size_str})",
                        tag="Completed",
                    )
                    self._update_telemetry()
                    self.after(0, self._save_autosave_session)
                except bt.DownloadCancelled:
                    self.active_item_id = None
                    self.active_item_done_bytes = 0
                    self._log(f"Paused ({ref}). The partial file is kept and will resume.")
                    self._update_row(iid, status="Paused", detail="Paused by user", tag="Paused")
                    self._update_telemetry()
                    self.after(0, self._save_autosave_session)
                except Exception as exc:
                    failed_count += 1
                    self.active_item_id = None
                    self.active_item_done_bytes = 0
                    err_msg = str(exc) or type(exc).__name__
                    self._log(f"FAILED ({ref}): {err_msg}")
                    self._update_row(iid, status="Failed", detail=err_msg, tag="Failed")
                    self._update_telemetry()
                    self.after(0, self._save_autosave_session)

            self._log(f"Batch finished: {completed_count} completed, {failed_count} failed.")
            if not self.stop_requested and completed_count > 0:
                self.after(0, self._execute_post_batch_action)
        except Exception as fatal_exc:
            self._log(f"Batch worker error: {fatal_exc}\n{traceback.format_exc()}")
        finally:
            self._stdout_router.remove(redirector)
            bt.confirm_download_start = old_confirm
            self._set_busy_state(False)
            self.after(0, self._save_autosave_session)

    def _execute_post_batch_action(self):
        action = self.post_action_var.get()
        if action == "Open output folder":
            self._open_dl_folder()
        elif action == "Play notification sound":
            if winsound is not None:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            else:
                self.bell()
        elif action == "Shut down PC":
            if os.name == "nt":
                self._log("Scheduling Windows shutdown in 30 seconds...")
                subprocess.Popen(["shutdown", "/s", "/t", "30"])

    # -------------------------------------------------------------------------
    # UPLOAD WORKER
    # -------------------------------------------------------------------------
    def _start_upload(self):
        if self.is_running:
            return
        path = bt.unwrap_drag_drop_value(self.ul_path_var.get())
        if not path or not os.path.isfile(path):
            messagebox.showerror("Invalid File", "Please select a valid local file to upload.")
            return

        self.stop_requested = False
        self._set_busy_state(True)

        part_raw = self.ul_part_var.get().strip()
        part_size = None if part_raw.lower() == "auto" else part_raw

        params = {
            "path": path,
            "login_id": self.ul_login_var.get().strip() or None,
            "parent_id": self.ul_parent_var.get().strip() or None,
            "location_id": self.ul_loc_var.get().strip() or bt.DEFAULT_UPLOAD_LOCATION,
            "note": self.ul_note_var.get().strip() or None,
            "name": self.ul_name_var.get().strip() or None,
            "use_proxy": self.use_proxy_var.get(),
            "staged": self.ul_staged_var.get(),
            "workers": max(1, int(self.ul_workers_var.get() or bt.DEFAULT_UPLOAD_WORKERS)),
            "part_size": part_size,
            "site_host": self.site_host_var.get(),
        }

        threading.Thread(target=self._run_upload, args=(params,), daemon=True).start()

    def _run_upload(self, params):
        old_confirm = bt.confirm_upload_start
        redirector = StdoutRedirector(self._log, self._set_live_status)
        self._stdout_router.push(redirector, 2)
        bt.confirm_upload_start = lambda *args, **kwargs: True

        try:
            data = bt.upload_file(**params)
            if isinstance(data, dict) and data.get("id"):
                host = params["site_host"] if params["site_host"] != "auto" else bt.OFFICIAL_SITE_HOST
                public_url = f"https://{host}/{data['id']}"
                self.after(0, lambda: self.ul_result_url_var.set(public_url))
                self._log(f"Upload complete! Shareable URL: {public_url}")
        except Exception as exc:
            self._log(f"Upload error: {exc}\n{traceback.format_exc()}")
            self.after(0, lambda: messagebox.showerror("Upload Failed", str(exc)))
        finally:
            self._stdout_router.remove(redirector)
            bt.confirm_upload_start = old_confirm
            self._set_busy_state(False)


_APP = None


def _browser_resolver(file_id, site_host):
    app = _APP
    iid = getattr(app, "active_item_id", None) if app else None
    if iid:
        app._update_row(iid, status="Verifying...", detail="Tick the box in the verification window", tag="Active")
    result = buzzheavier_browser.resolve_in_browser(file_id, site_host, log=print)
    if iid:
        app._update_row(iid, status="Resolving...", detail="Verified, fetching file info", tag="Active")
    return result


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == buzzheavier_browser.HELPER_FLAG:
        # Re-launched by buzzheavier_browser to show the verification window.
        buzzheavier_browser.helper_main(sys.argv[2:])
        sys.exit(0)
    bt.BROWSER_RESOLVER = _browser_resolver
    app = BuzzheavierGUI()
    _APP = app
    app.mainloop()
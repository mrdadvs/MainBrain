"""Tkinter window for the importer. `python -m resolve_import` with no arguments opens it.

The window only arranges the steps in workflow.py. Network, copy and Resolve work runs on a worker
thread that reports through a queue, so only the main thread touches Tk widgets.
"""

from __future__ import annotations

import queue
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .config import DEFAULT_NAS_SERVER_PREFIX, DEFAULT_NAS_WINDOWS_ROOT, load_config, remembered_settings, update_config
from .plan import fetch_projects
from .workflow import PrepareError, Prepared, Progress, Status, human_size, prepare, preview_still_valid, run_import

POLL_MS = 100
DEBOUNCE_MS = 600
PREVIEW_LEFT = ("Scenes", "Assigned clips", "Unique source videos", "Videos already downloaded", "New videos to download")
PREVIEW_RIGHT = (
    "Total original media",
    "Required transfer",
    "Available disk space",
    "New clip assignments to add",
    "Resolve project",
)


def launch() -> int:
    root = tk.Tk()
    ImporterWindow(root)
    root.mainloop()
    return 0


class ImporterWindow:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        config = load_config()
        self.api_var = tk.StringVar(root, config.get("api_url", ""))
        self.dest_var = tk.StringVar(root, config.get("local_root", ""))
        self.prefix_var = tk.StringVar(root, config.get("nas_server_prefix", DEFAULT_NAS_SERVER_PREFIX))
        self.windows_var = tk.StringVar(root, config.get("nas_windows_root", DEFAULT_NAS_WINDOWS_ROOT))
        self.project_var = tk.StringVar(root, "")
        self.status_var = tk.StringVar(root, "")
        self.result_var = tk.StringVar(root, "")
        self.operation_var = tk.StringVar(root, "Idle")
        self.progress_var = tk.StringVar(root, "")
        self.preview_vars = [tk.StringVar(root, "-") for _ in range(len(PREVIEW_LEFT) + len(PREVIEW_RIGHT))]

        self._wanted_project_id = config.get("last_project_id")
        self._project_ids: dict[str, int] = {}
        self._shown: Prepared | None = None
        self._shown_settings: tuple | None = None
        self._busy = False
        self._cancel = threading.Event()
        self._cancel_allowed = False
        self._events: queue.Queue = queue.Queue()
        self._projects_gen = 0
        self._preview_gen = 0
        self._debounce_id: str | None = None
        self._debounce_projects = False
        self._after_id: str | None = None
        self._files_done = 0
        self._files_total = 0
        self._build()

        self.api_var.trace_add("write", lambda *_: self._schedule(projects=True))
        for var in (self.dest_var, self.prefix_var, self.windows_var):
            var.trace_add("write", lambda *_: self._schedule(projects=False))
        self._after_id = self.root.after(POLL_MS, self._poll)
        self._refresh_projects()

    # ----- layout -----

    def _build(self) -> None:
        root = self.root
        root.title("VRBE to DaVinci Resolve")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        frame = ttk.Frame(root, padding=10)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(12, weight=1)

        api_entry = self._entry_row(frame, 0, "VRBE API URL", self.api_var)

        ttk.Label(frame, text="Project").grid(row=1, column=0, sticky="w", pady=2)
        self.project_combo = ttk.Combobox(frame, textvariable=self.project_var, state="readonly")
        self.project_combo.grid(row=1, column=1, sticky="ew", pady=2)
        self.project_combo.bind("<<ComboboxSelected>>", self._on_project_chosen)
        refresh_btn = ttk.Button(frame, text="Refresh", command=self._refresh_projects)
        refresh_btn.grid(row=1, column=2, sticky="w", padx=(6, 0), pady=2)

        dest_entry = self._entry_row(frame, 2, "Local project folder", self.dest_var)
        browse_btn = ttk.Button(frame, text="Browse...", command=self._browse)
        browse_btn.grid(row=2, column=2, sticky="w", padx=(6, 0), pady=2)

        prefix_entry = self._entry_row(frame, 3, "NAS server prefix", self.prefix_var)
        windows_entry = self._entry_row(frame, 4, "NAS Windows root", self.windows_var)

        preview = ttk.LabelFrame(frame, text="Preview", padding=8)
        preview.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 4))
        preview.columnconfigure(1, weight=1)
        preview.columnconfigure(3, weight=1)
        for row, label in enumerate(PREVIEW_LEFT):
            ttk.Label(preview, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=1)
            ttk.Label(preview, textvariable=self.preview_vars[row]).grid(row=row, column=1, sticky="w", pady=1)
        for row, label in enumerate(PREVIEW_RIGHT):
            ttk.Label(preview, text=label).grid(row=row, column=2, sticky="w", padx=(12, 6), pady=1)
            ttk.Label(preview, textvariable=self.preview_vars[len(PREVIEW_LEFT) + row]).grid(
                row=row, column=3, sticky="w", pady=1
            )

        ttk.Label(frame, textvariable=self.status_var, wraplength=620, justify="left").grid(
            row=6, column=0, columnspan=3, sticky="ew"
        )

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky="e", pady=6)
        self.import_btn = ttk.Button(buttons, text="Import", command=self._start_import)
        self.import_btn.pack(side="left")
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=self._request_cancel)
        self.cancel_btn.pack(side="left", padx=(6, 0))

        self.progress_bar = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress_bar.grid(row=8, column=0, columnspan=3, sticky="ew")
        ttk.Label(frame, textvariable=self.progress_var).grid(row=9, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, textvariable=self.operation_var).grid(row=10, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, textvariable=self.result_var, wraplength=620, justify="left").grid(
            row=11, column=0, columnspan=3, sticky="ew", pady=(4, 0)
        )

        log_frame = ttk.Frame(frame)
        log_frame.grid(row=12, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=8, wrap="word", state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

        # Widgets that are locked while an import runs.
        self._inputs = [api_entry, self.project_combo, refresh_btn, dest_entry, browse_btn, prefix_entry, windows_entry]

    def _entry_row(self, frame: ttk.Frame, row: int, label: str, var: tk.StringVar) -> ttk.Entry:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=2)
        entry = ttk.Entry(frame, textvariable=var)
        entry.grid(row=row, column=1, sticky="ew", pady=2)
        return entry

    # ----- thread plumbing -----

    def _spawn(self, job, *args) -> None:
        def runner() -> None:
            try:
                job(*args)
            except Exception:
                self._events.put(("crash", (traceback.format_exc(),)))

        threading.Thread(target=runner, daemon=True, name="importer-worker").start()

    def _poll(self) -> None:
        batch: list[tuple[str, tuple]] = []
        try:
            while True:
                batch.append(self._events.get_nowait())
        except queue.Empty:
            pass
        try:
            # Copy progress arrives in many small chunks, so only the newest one is applied per batch.
            latest: Progress | None = None
            for kind, args in batch:
                if kind == "progress":
                    latest = args[0]
                    continue
                if latest is not None:
                    self._dispatch("progress", (latest,))
                    latest = None
                self._dispatch(kind, args)
            if latest is not None:
                self._dispatch("progress", (latest,))
        finally:
            self._after_id = self.root.after(POLL_MS, self._poll)

    def _dispatch(self, kind: str, args: tuple) -> None:
        try:
            getattr(self, f"_on_{kind}")(*args)
        except Exception:
            self._log(traceback.format_exc())

    # ----- refresh: projects and preview -----

    def _schedule(self, *, projects: bool) -> None:
        self._debounce_projects = self._debounce_projects or projects
        if self._debounce_id is not None:
            self.root.after_cancel(self._debounce_id)
        self._debounce_id = self.root.after(DEBOUNCE_MS, self._fire_debounce)

    def _fire_debounce(self) -> None:
        self._debounce_id = None
        projects, self._debounce_projects = self._debounce_projects, False
        self._save_settings()
        if projects:
            self._refresh_projects()
        else:
            self._refresh_preview()

    def _refresh_projects(self) -> None:
        if self._busy:
            return
        api = self.api_var.get().strip()
        if not api:
            self._fill_projects([])
            self._refresh_preview()
            return
        self._projects_gen += 1
        self._set_status("Loading projects from VRBE...")
        self._spawn(self._projects_job, self._projects_gen, api)

    def _projects_job(self, gen: int, api: str) -> None:
        try:
            projects = fetch_projects(api)
        except (OSError, ValueError) as exc:
            self._events.put(("projects_error", (gen, f"Could not load projects from {api}: {exc}")))
            return
        self._events.put(("projects", (gen, projects)))

    def _on_projects(self, gen: int, projects: list[dict]) -> None:
        if gen != self._projects_gen:
            return
        self._fill_projects(projects)
        self._refresh_preview()

    def _on_projects_error(self, gen: int, message: str) -> None:
        if gen != self._projects_gen:
            return
        self._fill_projects([])
        self._preview_gen += 1
        self._shown = None
        self._clear_preview()
        self._set_status(message)
        self._update_buttons()

    def _fill_projects(self, projects: list[dict]) -> None:
        self._project_ids = {f"{p['title']}  (id {p['id']})": p["id"] for p in projects}
        self.project_combo.configure(values=list(self._project_ids))
        chosen = next((label for label, pid in self._project_ids.items() if pid == self._wanted_project_id), None)
        if chosen is None:
            chosen = next(iter(self._project_ids), "")
        self.project_var.set(chosen)
        if chosen:
            self._wanted_project_id = self._project_ids[chosen]

    def _selected_project_id(self) -> int | None:
        return self._project_ids.get(self.project_var.get())

    def _on_project_chosen(self, _event=None) -> None:
        self._wanted_project_id = self._selected_project_id()
        self._save_settings()
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        if self._busy:
            return
        self._preview_gen += 1
        self._shown = None
        self._clear_preview()
        api = self.api_var.get().strip()
        dest = self.dest_var.get().strip()
        prefix = self.prefix_var.get().strip()
        windows = self.windows_var.get().strip()
        project_id = self._selected_project_id()
        problem = None
        if not api:
            problem = "Enter the VRBE API URL."
        elif project_id is None:
            problem = "No VRBE project is selected. Check the API URL and press Refresh."
        elif not dest:
            problem = "Choose a local project folder."
        elif not (prefix and windows):
            problem = "Enter the NAS server prefix and NAS Windows root."
        if problem:
            self._set_status(problem)
            self._update_buttons()
            return
        self._set_status("Checking VRBE and the local folder...")
        self._update_buttons()
        self._spawn(self._preview_job, self._preview_gen, (api, project_id, dest, prefix, windows))

    def _preview_job(self, gen: int, settings: tuple) -> None:
        api, project_id, dest, prefix, windows = settings
        try:
            prepared = prepare(api, project_id, Path(dest), nas_server_prefix=prefix, nas_windows_root=windows)
        except PrepareError as exc:
            self._events.put(("preview_error", (gen, str(exc))))
            return
        self._events.put(("preview", (gen, prepared, settings)))

    def _on_preview(self, gen: int, prepared: Prepared, settings: tuple) -> None:
        if gen != self._preview_gen:
            return
        self._shown = prepared
        self._shown_settings = settings
        self._show_preview(prepared)
        self._update_buttons()

    def _on_preview_error(self, gen: int, message: str) -> None:
        if gen != self._preview_gen:
            return
        self._shown = None
        self._clear_preview()
        self._set_status(message)
        self._update_buttons()

    def _show_preview(self, prepared: Prepared) -> None:
        pf = prepared.preflight
        resolve_state = "existing" if prepared.resolve_project_recorded else "to be created"
        values = [
            str(pf.scene_count),
            str(pf.clip_count),
            str(pf.unique_source_count),
            str(pf.already_local_count),
            str(pf.transfer_count),
            human_size(pf.total_bytes),
            human_size(pf.transfer_bytes),
            human_size(pf.free_bytes),
            str(len(prepared.pending)),
            f"{prepared.resolve_project_name} ({resolve_state})",
        ]
        for var, value in zip(self.preview_vars, values):
            var.set(value)
        notes = list(pf.warnings)
        if prepared.orphan_ids:
            notes.append(f"{len(prepared.orphan_ids)} clip(s) imported earlier are no longer in VRBE; Resolve keeps them")
        self._set_status("Warnings: " + "; ".join(notes) if notes else "Ready to import.")

    def _clear_preview(self) -> None:
        for var in self.preview_vars:
            var.set("-")

    # ----- import -----

    def _start_import(self) -> None:
        shown, settings = self._shown, self._shown_settings
        if shown is None or settings is None or self._busy:
            return
        pf = shown.preflight
        if pf.transfer_bytes > pf.free_bytes:
            messagebox.showerror(
                "Not enough space",
                f"The transfer needs {human_size(pf.transfer_bytes)} but only {human_size(pf.free_bytes)} is free at:\n"
                f"{shown.media_dir}",
                parent=self.root,
            )
            return
        if pf.transfer_count == 0 and not shown.pending:
            messagebox.showinfo("Nothing to import", "All media and clip selections are already in place.", parent=self.root)
            return
        question = (
            f"Copy {pf.transfer_count} video(s), {human_size(pf.transfer_bytes)}, to:\n{shown.media_dir}\n\n"
            f"Then add {len(shown.pending)} clip selection(s) to Resolve project:\n{shown.resolve_project_name}\n\n"
            "Continue?"
        )
        if not messagebox.askyesno("Start import", question, parent=self.root):
            return
        self._save_settings()
        self.result_var.set("")
        self._cancel.clear()
        self._cancel_allowed = True
        self._files_done = 0
        self._files_total = pf.transfer_count
        self._set_busy(True)
        self._update_progress(0, pf.transfer_bytes)
        self.operation_var.set("Starting...")
        self._log(f"Import started: {shown.resolve_project_name}")
        self._spawn(self._import_job, shown, settings)

    def _import_job(self, shown: Prepared, settings: tuple) -> None:
        api, project_id, dest, prefix, windows = settings
        try:
            fresh = prepare(api, project_id, Path(dest), nas_server_prefix=prefix, nas_windows_root=windows)
        except PrepareError as exc:
            self._events.put(("failed", (str(exc),)))
            return
        if not preview_still_valid(shown, fresh):
            self._events.put(("stale", ()))
            return
        outcome = run_import(fresh, progress=self._report, cancelled=self._cancel.is_set, confirm=lambda: True)
        self._events.put(("done", (outcome,)))

    def _report(self, event: Progress) -> None:
        self._events.put(("file_done" if event.phase == "copied" else "progress", (event,)))

    def _request_cancel(self) -> None:
        self._cancel.set()
        self._cancel_allowed = False
        self.operation_var.set("Cancelling after the current file finishes...")
        self._update_buttons()

    def _on_progress(self, event: Progress) -> None:
        if event.phase == "importing":
            self._cancel_allowed = False
            self._update_buttons()
            self.operation_var.set(f"Adding to Resolve: {event.filename}")
            self._update_progress(event.bytes_done, event.bytes_total)
            return
        if event.phase == "verifying":
            action = f"Verifying {event.filename} (SHA-256)"
        else:
            action = f"Copying {event.filename} ({human_size(event.file_copied)} of {human_size(event.file_size)})"
        self.operation_var.set(f"[{event.file_index}/{event.file_total}] {action}")
        self._update_progress(event.bytes_done, event.bytes_total)

    def _on_file_done(self, event: Progress) -> None:
        self._files_done = event.file_index
        self._log(f"Copied and verified: {event.filename}")
        self._update_progress(event.bytes_done, event.bytes_total)

    def _on_done(self, outcome) -> None:
        self._set_busy(False)
        self.operation_var.set("Idle")
        self._report_outcome(outcome)
        self._refresh_preview()

    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.operation_var.set("Idle")
        self._finish(message)
        messagebox.showerror("Import stopped", message, parent=self.root)
        self._refresh_preview()

    def _on_stale(self) -> None:
        self._set_busy(False)
        self.operation_var.set("Idle")
        self._finish("The VRBE plan or the local files changed since the preview. Review the refreshed preview, then import again.")
        self._refresh_preview()

    def _on_crash(self, text: str) -> None:
        # No preview refresh here: a crash that repeats on every refresh would otherwise loop.
        self._set_busy(False)
        self.operation_var.set("Idle")
        self._shown = None
        self._clear_preview()
        self._log(text)
        self._finish("Unexpected error. Details are in the log.")
        messagebox.showerror("Unexpected error", "Details are in the log.", parent=self.root)

    def _report_outcome(self, outcome) -> None:
        if outcome.status is Status.OK:
            if outcome.result is None:
                self._finish(outcome.message)
                return
            result = outcome.result
            self._log(f"Resolve project: {result.project_name}")
            self._log(f"Bins created: {result.bins_created}; clip selections added: {result.clips_added}")
            for warning in result.warnings:
                self._log(f"WARNING: {warning}")
            summary = f"Import finished: {result.clips_added} clip selection(s) added, {result.bins_created} bin(s) created."
            if result.warnings:
                summary += f" {len(result.warnings)} warning(s); see the log."
            self._finish(summary)
            return
        self._finish(outcome.message)
        if outcome.status is not Status.CANCELLED:
            messagebox.showerror("Import stopped", outcome.message, parent=self.root)

    # ----- helpers -----

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in self._inputs:
            widget.state(["disabled"] if busy else ["!disabled"])
        if not busy:
            self._cancel_allowed = False
        self._update_buttons()

    def _update_buttons(self) -> None:
        self._set_enabled(self.import_btn, not self._busy and self._shown is not None)
        self._set_enabled(self.cancel_btn, self._busy and self._cancel_allowed)

    @staticmethod
    def _set_enabled(widget: ttk.Button, enabled: bool) -> None:
        widget.state(["!disabled"] if enabled else ["disabled"])

    def _update_progress(self, done: int, total: int) -> None:
        percent = 100.0 if total <= 0 else min(100.0, 100.0 * done / total)
        self.progress_bar["value"] = percent
        self.progress_var.set(
            f"{self._files_done} of {self._files_total} files complete | {percent:.0f}% | "
            f"{human_size(done)} of {human_size(total)}"
        )

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _finish(self, text: str) -> None:
        """Show an import outcome in the result line and the log. The preview refresh does not clear it."""
        self.result_var.set(text)
        self._log(text)

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _save_settings(self) -> None:
        updates = remembered_settings(
            self.api_var.get().strip(),
            self.dest_var.get().strip(),
            self._wanted_project_id,
            self.prefix_var.get().strip(),
            self.windows_var.get().strip(),
        )
        try:
            update_config(updates)
        except OSError as exc:
            self._log(f"Could not save settings: {exc}")

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="Choose the local project folder",
            initialdir=self.dest_var.get() or None,
        )
        if chosen:
            self.dest_var.set(str(Path(chosen)))

    def _on_close(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Import running",
                "An import is running. Click Cancel and wait for the current file to finish before closing.",
                parent=self.root,
            )
            return
        self._save_settings()
        for after_id in (self._debounce_id, self._after_id):
            if after_id is not None:
                self.root.after_cancel(after_id)
        self.root.destroy()

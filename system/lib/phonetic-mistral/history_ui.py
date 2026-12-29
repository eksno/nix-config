"""Keyboard-first voice history for Phonetic."""

from datetime import datetime
import errno
import os
import queue
import socket
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .clipboard import copy_to_clipboard
from .history import prune, recordings
from . import costs
from .rescue import provider, recover

BG, PANEL, TEXT, MUTED, ACCENT = "#141720", "#212632", "#f1f4fa", "#abb6ca", "#88e1cd"


def duration(seconds):
    return f"{int(seconds)//60}:{int(seconds)%60:02d}"


class History:
    def __init__(self, root):
        self.root = root
        root.title("Phonetic • Voice history")
        root.geometry("940x730")
        root.minsize(800, 535)
        root.configure(bg=BG, padx=22, pady=16)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*highlightThickness", 0)
        self.player = None
        self.offset = 0.0
        self.busy = False
        self.results = queue.Queue()
        self.visible = {}
        self.current = None
        self.original = False
        self.recovered = {}
        try:
            self.help = f"Rescue sends the selected audio to {provider()}. Add note also sends your instructions."
        except ValueError as exc:
            self.help = str(exc)
        self.query = tk.StringVar()
        self.status = tk.StringVar()
        self.progress = tk.DoubleVar()
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x")
        tk.Label(header, text="Voice history", font=("Sans", 18, "bold"), bg=BG, fg=TEXT).pack(
            side="left"
        )
        profiles = tk.Button(
            header,
            text="Profiles   Ctrl+P",
            command=self.edit_profiles,
            bg=PANEL,
            fg=ACCENT,
            relief="flat",
            padx=14,
            pady=7,
            highlightcolor=ACCENT,
            highlightbackground=BG,
            highlightthickness=2,
        )
        profiles.bind("<Return>", self.edit_profiles)
        profiles.pack(side="right")
        root.bind("<Control-p>", self.edit_profiles)
        meter = tk.Frame(root, bg=BG)
        meter.pack(fill="x", pady=(10, 0))
        tk.Label(
            meter, text="Estimated spend  ·  This Phonetic instance", bg=BG, fg=MUTED, font=("Sans", 10)
        ).pack(side="left")
        self.totals = tk.StringVar()
        tk.Label(meter, textvariable=self.totals, bg=BG, fg=ACCENT, font=("Sans", 11, "bold")).pack(
            side="right"
        )
        self.charges = {}
        search = tk.Frame(root, bg=PANEL, padx=10, pady=7)
        search.pack(fill="x", pady=12)
        tk.Label(search, text="Type to search   ·   Ctrl+F", bg=PANEL, fg=MUTED).pack(side="left")
        self.entry = tk.Entry(
            search,
            textvariable=self.query,
            bg=PANEL,
            fg=TEXT,
            insertbackground=ACCENT,
            highlightthickness=2,
            highlightcolor=ACCENT,
            highlightbackground=PANEL,
            relief="flat",
            font=("Sans", 11),
        )
        self.entry.pack(fill="x", padx=10)
        self.query.trace_add("write", lambda *_: self.populate())
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=BG,
            fieldbackground=BG,
            foreground=TEXT,
            rowheight=32,
            bordercolor=BG,
            borderwidth=0,
            font=("Sans", 10),
        )
        style.map(
            "Treeview",
            background=[("selected", "focus", "#285d60"), ("selected", "#39455b")],
            foreground=[("selected", TEXT)],
        )
        style.configure(
            "Treeview.Heading",
            background=PANEL,
            foreground=MUTED,
            relief="flat",
            padding=5,
            font=("Sans", 9, "bold"),
        )
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL, borderwidth=0)
        style.configure(
            "Vertical.TScrollbar",
            troughcolor=BG,
            background=PANEL,
            arrowcolor=MUTED,
            lightcolor=PANEL,
            darkcolor=PANEL,
            bordercolor=BG,
        )
        body = tk.Frame(root, bg=BG)

        columns = {
            "Recorded": 138,
            "Profile": 135,
            "Length": 70,
            "Status": 98,
            "Est. cost": 105,
            "Preview": 285,
        }
        self.list = ttk.Treeview(
            body, columns=list(columns), show="headings", selectmode="browse", height=7
        )
        for name, width in columns.items():
            self.list.heading(name, text=name, anchor="w")
            self.list.column(name, width=width, stretch=name == "Preview", minwidth=45)
        scroll = ttk.Scrollbar(body, command=self.list.yview, takefocus=False)
        self.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<TreeviewSelect>>", self.select)
        self.list.bind("<Double-1>", self.play)
        self.versions = tk.Frame(root, bg=BG)
        self.versions.pack(fill="x", pady=(5, 0))
        self.version = tk.Label(self.versions, bg=BG, fg=ACCENT)
        self.version.pack(side="left")
        self.breakdown = tk.Label(self.versions, bg=BG, fg=MUTED)
        self.breakdown.pack(side="left", padx=10)
        self.switch = tk.Button(
            self.versions,
            relief="flat",
            bg=PANEL,
            fg=TEXT,
            padx=10,
            pady=3,
            highlightthickness=2,
            highlightbackground=BG,
            highlightcolor=TEXT,
            command=self.swap,
        )
        self.switch.bind("<Return>", self.swap)
        root.bind("<Control-t>", self.swap)
        self.preview = tk.Text(
            root,
            height=4,
            wrap="word",
            bg=PANEL,
            fg=TEXT,
            padx=12,
            pady=8,
            relief="flat",
            font=("Sans", 11),
            state="disabled",
            takefocus=False,
        )
        self.preview.pack(fill="x", pady=(10, 0))
        bar = ttk.Progressbar(root, variable=self.progress, maximum=1, takefocus=False)
        bar.pack(fill="x")
        bar.bind("<Button-1>", lambda e: self.seek(fraction=e.x / max(1, bar.winfo_width())))
        controls = tk.Frame(root, bg=BG)
        controls.pack(fill="x", pady=(12, 6))

        def button(title, command, side="left", primary=False):
            btn = tk.Button(
                controls,
                text=title,
                command=command,
                relief="flat",
                bd=0,
                highlightthickness=2,
                highlightcolor=TEXT,
                highlightbackground=BG,
                padx=11,
                pady=8,
                bg=ACCENT if primary else PANEL,
                fg=BG if primary else TEXT,
                activebackground="#adeedd",
                font=("Sans", 10, "bold"),
            )
            btn.pack(side=side, padx=(0, 6))
            btn.bind("<Return>", lambda _: self.invoke(btn))
            btn.bind("<KP_Enter>", lambda _: self.invoke(btn))
            return btn

        self.play_btn = button("Play   Space", self.play)
        self.copy_btn = button("Copy   Ctrl+C", self.copy)
        self.remove = button("Delete", self.delete)
        self.note_btn = button("Add note   Ctrl+Enter", self.add_note)
        self.rescue_btn = button("Rescue & copy   Enter", self.rescue, "right", True)
        tk.Label(
            root,
            text="↑ ↓  Browse     ← →  Skip 5s     Space  Play / pause     Enter  Rescue     Esc  Clear / close",
            bg=BG,
            fg=TEXT,
            anchor="w",
            font=("Sans", 10),
        ).pack(fill="x", pady=(0, 4))
        tk.Label(root, textvariable=self.status, bg=BG, fg=ACCENT, anchor="w").pack(fill="x")
        tk.Label(
            root,
            text="Local history   •   Last 100 takes, up to 7 days or 512 MB",
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("Sans", 9),
        ).pack(fill="x")
        body.pack(fill="both", expand=True, before=self.versions)
        root.bind("<Escape>", self.escape)
        root.bind("<Control-f>", self.search)
        for widget in (
            self.list,
            self.entry,
            self.play_btn,
            self.copy_btn,
            self.remove,
            self.note_btn,
            self.rescue_btn,
        ):
            widget.bind("<Control-Return>", self.add_note)
            widget.bind("<Control-KP_Enter>", self.add_note)
        for widget in (self.entry, self.list):
            widget.bind("<Return>", self.rescue)
            widget.bind("<KP_Enter>", self.rescue)
        self.entry.bind("<Down>", self.focus_results)
        self.entry.bind("<Up>", self.focus_results)
        self.list.bind("<KeyPress>", self.type_to_search)
        self.list.bind("<slash>", self.search)
        self.list.bind("<BackSpace>", self.backspace)
        self.list.bind("<space>", self.play)
        self.list.bind("<Left>", lambda _: self.seek(-5))
        self.list.bind("<Right>", lambda _: self.seek(5))
        self.list.bind("<Delete>", self.delete)
        self.list.bind("<Control-c>", self.copy)
        for key, delta in (
            ("Up", -1),
            ("Down", 1),
            ("Home", -100000),
            ("End", 100000),
            ("Prior", -7),
            ("Next", 7),
        ):
            self.list.bind("<" + key + ">", lambda _, step=delta: self.move(step))
        for key, delta in (("Prior", -1), ("Next", 1)):
            self.list.bind("<Shift-" + key + ">", lambda _, step=delta: self.scroll_preview(step))
        self.list.focus_set()
        prune()
        self.refresh()
        self.poll()

    def edit_profiles(self, event=None):
        from .profile_editor import Editor

        self.stop()
        try:
            editor = Editor(self.root, self.current.profile if self.current else "")
            self.root.wait_window(editor.window)
        except (ValueError, OSError):
            self.status.set("Cannot read profile settings.")
        if self.root.winfo_exists():
            self.list.focus_set()
        return "break"

    def invoke(self, button):
        button.invoke()
        return "break"

    def search(self, event):
        self.entry.focus_set()
        self.entry.select_range(0, "end")
        self.entry.icursor("end")
        return "break"

    def focus_results(self, event):
        self.list.focus_set()
        return "break"

    def type_to_search(self, event):
        if event.char and event.char.isprintable() and not event.state & (4 | 8 | 64):
            self.query.set(self.query.get() + event.char)
            return "break"

    def backspace(self, event):
        self.query.set(self.query.get()[:-1])
        return "break"

    def escape(self, event):
        if self.query.get() or self.root.focus_get() == self.entry:
            self.query.set("")
            self.list.focus_set()
        else:
            self.close()
        return "break"

    def move(self, delta):
        rows = self.list.get_children()
        if rows:
            pos = self.list.index(self.list.focus()) if self.list.focus() else 0
            iid = rows[max(0, min(pos + delta, len(rows) - 1))]
            self.list.selection_set(iid)
            self.list.focus(iid)
            self.list.see(iid)
        return "break"

    def scroll_preview(self, delta):
        self.preview.yview_scroll(delta, "pages")
        return "break"

    def update_costs(self):
        totals, charges = costs.summary()
        self.totals.set(
            "     ".join(
                f"{days}d  {costs.dollars(amount)}" for days, amount in zip(costs.WINDOWS, totals)
            )
        )
        changed = self.charges != charges
        self.charges = charges
        return changed

    def refresh(self):
        changed = self.update_costs()
        clips = recordings()
        for clip in clips:
            if not clip.managed and clip.path in self.recovered:
                clip.update("Rescued", self.recovered[clip.path])
        if changed or clips != getattr(self, "clips", None):
            self.clips = clips
            self.populate()
        self.refresh_timer = self.root.after(2500, self.refresh)

    def populate(self):
        previous = self.current.path if self.current else None
        self.list.delete(*self.list.get_children())
        self.visible.clear()
        selected = None
        for i, clip in enumerate(self.clips):
            date = datetime.fromtimestamp(clip.when).strftime("%b %d  %H:%M:%S")
            preview = " ".join(clip.latest.split()) or (clip.path.name if not clip.managed else "—")
            runs = self.charges.get(costs.identity(clip.path), {})
            cost = costs.dollars(
                sum(runs.values()) if runs else 0 if clip.status == "No speech" else None
            )
            fields = (date, clip.profile, duration(clip.seconds), clip.status, cost, preview[:120])
            if self.query.get().casefold() not in " ".join(fields + (clip.text, clip.rerun)).casefold():
                continue
            iid = str(i)
            self.visible[iid] = clip
            self.list.insert("", "end", iid, values=fields)
            if clip.path == previous:
                selected = iid
        if self.visible:
            iid = selected or next(iter(self.visible))
            self.list.selection_set(iid)
            self.list.focus(iid)
            self.list.see(iid)
        self.select()

    def swap(self, event=None):
        if self.current and self.current.text and self.current.rerun:
            self.original = not self.original
            self.select()
        return "break"

    def shown_text(self):
        return self.current.text if self.original else self.current.latest

    def select(self, event=None):
        selection = self.list.selection()
        clip = self.visible.get(selection[0]) if selection else None
        if event is not None and clip == self.current:
            return
        if clip != self.current:
            self.stop()
        if not clip or not self.current or clip.path != self.current.path:
            self.original = False
        self.current = clip
        if clip and clip.text and clip.rerun:
            self.switch.config(text=("Show latest" if self.original else "Show original") + "   Ctrl+T")
            self.switch.pack(side="right")
        else:
            self.switch.pack_forget()
        runs = self.charges.get(costs.identity(clip.path), {}) if clip else {}
        details = []
        if "original" in runs:
            details.append("Original " + costs.dollars(runs["original"]))
        repeats = [v for k, v in runs.items() if k != "original"]
        if repeats:
            details.append(f"Reruns ({len(repeats)}) {costs.dollars(sum(repeats))}")
        self.breakdown.config(text="   ·   ".join(details))
        self.version.config(
            text=(
                "Latest rerun"
                if clip and clip.rerun and not self.original
                else "Original transcript" if clip and clip.text else "Transcript"
            )
        )
        self.rescue_btn.config(
            text="Run again   Enter" if clip and clip.latest else "Rescue & copy   Enter"
        )
        self.preview.config(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert(
            "1.0",
            (
                (self.shown_text() or "Play the audio or rescue a new transcript.")
                if clip
                else (
                    "No matching recordings."
                    if self.query.get()
                    else "Your next recording will appear here."
                )
            ),
        )
        self.preview.config(state="disabled")
        for btn, enabled in (
            (self.play_btn, clip),
            (self.copy_btn, clip and clip.latest),
            (self.remove, clip and clip.managed and not self.busy),
            (self.rescue_btn, clip and not self.busy),
            (self.note_btn, clip and not self.busy),
        ):
            btn.config(state="normal" if enabled else "disabled")
        if not self.busy:
            self.status.set(self.help)

    def stop(self, reset=True):
        if self.player:
            self.player.terminate()
            try:
                self.player.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                self.player.kill()
                self.player.wait()
            self.player = None
        if reset:
            self.offset = 0.0
            self.progress.set(0)
        self.play_btn.config(text="Play   Space" if not self.offset else "Resume   Space")

    def position(self):
        return time.monotonic() - self.started if self.player else self.offset

    def seek(self, delta=0, fraction=None):
        if self.current:
            target = self.position() + delta if fraction is None else fraction * self.current.seconds
            self.stop()
            self.offset = max(0, min(target, self.current.seconds - 0.25))
            self.play()
        return "break"

    def play(self, event=None):
        if self.player:
            self.offset = self.position()
            self.stop(reset=False)
        elif self.current:
            try:
                self.player = subprocess.Popen(
                    [
                        "mpv",
                        "--no-config",
                        "--no-video",
                        "--no-terminal",
                        f"--start={self.offset:.3f}",
                        "--",
                        str(self.current.path),
                    ]
                )
                self.started = time.monotonic() - self.offset
                self.play_btn.config(text="Pause   Space")
            except OSError:
                self.status.set("Playback unavailable.")
        return "break"

    def copy(self, event=None):
        if self.current and self.shown_text():
            self.copy_text(self.shown_text())

    def copy_text(self, text):
        try:
            copy_to_clipboard(text)
            self.status.set("Copied to clipboard.")
        except Exception:
            self.status.set("Clipboard unavailable. Select the text in the preview.")

    def add_note(self, event=None):
        clip = self.current
        if not clip or self.busy:
            return "break"
        self.stop()
        dialog = tk.Toplevel(self.root)
        dialog.transient(self.root)
        dialog.title("Rescue with a note")
        dialog.configure(bg=BG, padx=18, pady=16)
        dialog.resizable(False, False)
        tk.Label(
            dialog, text=f"One-time note   •   {clip.profile}", bg=BG, fg=TEXT, font=("Sans", 13, "bold")
        ).pack(anchor="w")
        tk.Label(
            dialog,
            text="Add spelling hints, context or instructions for this rescue only.",
            bg=BG,
            fg=MUTED,
        ).pack(anchor="w", pady=(2, 10))
        note = tk.Entry(
            dialog,
            width=58,
            relief="flat",
            bg=PANEL,
            fg=TEXT,
            insertbackground=ACCENT,
            font=("Sans", 11),
            highlightthickness=2,
            highlightcolor=ACCENT,
        )
        note.pack(fill="x", ipady=9)

        def finish(submit=False):
            value = note.get().strip()
            dialog.destroy()
            self.list.focus_force()
            if submit:
                self.rescue(clip=clip, note=value)
            return "break"

        actions = tk.Frame(dialog, bg=BG)
        actions.pack(fill="x", pady=(14, 0))
        for label, submit in (("Rescue & copy   Enter", True), ("Cancel   Esc", False)):
            btn = tk.Button(
                actions,
                text=label,
                command=lambda yes=submit: finish(yes),
                relief="flat",
                bg=ACCENT if submit else PANEL,
                fg=BG if submit else TEXT,
                padx=10,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG,
                highlightcolor=TEXT,
            )
            btn.bind("<Return>", lambda _, yes=submit: finish(yes))
            btn.pack(side="right", padx=3)
        note.bind("<Return>", lambda _: finish(True))
        note.bind("<KP_Enter>", lambda _: finish(True))
        dialog.bind("<Escape>", lambda _: finish())
        dialog.protocol("WM_DELETE_WINDOW", finish)
        dialog.grab_set()
        dialog.update_idletasks()
        note.focus_force()
        return "break"

    def rescue(self, event=None, *, clip=None, note=""):
        clip = clip or self.current
        if not clip or self.busy:
            return
        self.stop()
        self.busy = True
        self.select()
        self.status.set("Recovering speech…")

        def work():
            try:
                text = recover(clip.path, clip.profile, note=note, rerun=bool(clip.text))
                clip.update("Rescued", text)
                self.results.put((clip, None))
            except Exception as exc:
                self.results.put((clip, type(exc).__name__))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if self.player:
            code = self.player.poll()
            if code is None:
                self.play_btn.config(text="Pause   " + duration(self.position()))
                self.progress.set(
                    min(1, (time.monotonic() - self.started) / max(0.01, self.current.seconds))
                )
            else:
                self.stop()
                if code:
                    self.status.set("Playback failed. Check the audio output.")
        if not self.results.empty():
            clip, error = self.results.get()
            self.busy = False
            self.update_costs()
            if not error:
                if self.current and self.current.path == clip.path:
                    self.original = False
                for row in self.clips:
                    if row.path == clip.path:
                        row.rerun, row.status = clip.rerun, clip.status
            self.populate()
            if error:
                self.status.set(f"Rescue failed ({error}). Recording retained.")
            else:
                if not clip.managed:
                    self.recovered[clip.path] = clip.rerun
                self.copy_text(clip.rerun)
        self.poll_timer = self.root.after(100, self.poll)

    def delete(self, event=None):
        if self.current and self.current.managed and not self.busy:
            if messagebox.askyesno(
                "Delete recording",
                "Delete this recording and its transcript?",
                default="no",
                parent=self.root,
            ):
                self.stop()
                self.current.delete()
                self.clips = recordings()
                self.populate()

    def close(self, event=None):
        self.root.after_cancel(self.refresh_timer)
        self.root.after_cancel(self.poll_timer)
        self.stop()
        self.root.destroy()


def claim_window(channel):
    # Linux releases abstract sockets on exit, including after a crash. Bind
    # before creating Tk so a second keypress during startup is queued.
    display = os.getenv("WAYLAND_DISPLAY") or os.getenv("DISPLAY", "")
    address = f"\0phonetic.history.{os.getuid()}.{display}"
    try:
        channel.bind(address)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        channel.sendto(b"toggle", address)
        return False
    return True


def open_history():
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        if not claim_window(channel):
            return
        threading.Thread(target=costs.backfill, daemon=True).start()
        root = tk.Tk()
        view = History(root)

        def toggle(*_):
            if channel.recv(16) != b"toggle":
                return
            # Let the editor handle unsaved prompts before closing the app.
            modal = root.grab_current()
            if modal is not None:
                modal.event_generate("<Escape>")
                if root.grab_current() is not None:
                    return
            root.quit()

        root.createfilehandler(channel, tk.READABLE, toggle)
        try:
            root.mainloop()
        finally:
            root.deletefilehandler(channel)
            if view.player:
                view.stop()

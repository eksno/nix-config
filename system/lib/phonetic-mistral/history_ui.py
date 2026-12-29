"""Keyboard-first voice history for Phonetic."""

from datetime import datetime
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .clipboard import copy_to_clipboard
from .history import prune, recordings
from .rescue import provider, recover

BG, PANEL, TEXT, MUTED, ACCENT = "#141720", "#212632", "#f1f4fa", "#abb6ca", "#88e1cd"


def duration(seconds):
    return f"{int(seconds)//60}:{int(seconds)%60:02d}"


class History:
    def __init__(self, root):
        self.root = root
        root.title("Phonetic • Voice history")
        root.geometry("860x640")
        root.minsize(720, 510)
        root.configure(bg=BG, padx=22, pady=16)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*highlightThickness", 0)
        self.player = None
        self.busy = False
        self.results = queue.Queue()
        self.visible = {}
        self.current = None
        self.recovered = {}
        try:
            self.help = f"Rescue sends only the selected audio to {provider()}."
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
        tk.Label(header, text="PHONETIC", font=("Sans", 10, "bold"), bg=BG, fg=ACCENT).pack(side="right")
        search = tk.Frame(root, bg=PANEL, padx=10, pady=7)
        search.pack(fill="x", pady=12)
        tk.Label(search, text="Search", bg=PANEL, fg=MUTED).pack(side="left")
        self.entry = tk.Entry(
            search,
            textvariable=self.query,
            bg=PANEL,
            fg=TEXT,
            insertbackground=ACCENT,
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
        style.map("Treeview", background=[("selected", "#284b50")], foreground=[("selected", TEXT)])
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

        columns = {"Recorded": 138, "Profile": 135, "Length": 70, "Status": 98, "Preview": 285}
        self.list = ttk.Treeview(
            body, columns=list(columns), show="headings", selectmode="browse", height=7
        )
        for name, width in columns.items():
            self.list.heading(name, text=name, anchor="w")
            self.list.column(name, width=width, stretch=name == "Preview", minwidth=45)
        scroll = ttk.Scrollbar(body, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<TreeviewSelect>>", self.select)
        self.list.bind("<Double-1>", self.play)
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
        )
        self.preview.pack(fill="x", pady=(10, 0))
        ttk.Progressbar(root, variable=self.progress, maximum=1).pack(fill="x")
        controls = tk.Frame(root, bg=BG)
        controls.pack(fill="x", pady=(12, 6))

        def button(title, command, side="left", primary=False):
            btn = tk.Button(
                controls,
                text=title,
                command=command,
                relief="flat",
                bd=0,
                padx=14,
                pady=8,
                bg=ACCENT if primary else PANEL,
                fg=BG if primary else TEXT,
                activebackground="#adeedd",
                font=("Sans", 10, "bold"),
            )
            btn.pack(side=side, padx=(0, 6))
            return btn

        self.play_btn = button("Play   Space", self.play)
        self.copy_btn = button("Copy text", self.copy)
        self.remove = button("Delete", self.delete)
        self.rescue_btn = button("Rescue & copy   ↵", self.rescue, "right", True)
        tk.Label(root, textvariable=self.status, bg=BG, fg=ACCENT, anchor="w").pack(fill="x")
        tk.Label(
            root,
            text="Local history   •   Last 100 takes, up to 7 days or 512 MB   •   Esc closes",
            bg=BG,
            fg=MUTED,
            anchor="w",
            font=("Sans", 9),
        ).pack(fill="x")
        body.pack(fill="both", expand=True, before=self.preview)
        root.bind("<Escape>", self.close)
        root.bind("<Return>", self.rescue)
        root.bind("<Control-f>", lambda _: self.entry.focus_set())
        self.entry.bind("<Down>", lambda _: self.list.focus_set())
        self.list.bind("<space>", self.play)
        self.list.bind("<Delete>", self.delete)
        self.list.bind("<Control-c>", self.copy)
        self.list.focus_set()
        prune()
        self.refresh()
        self.poll()

    def refresh(self):
        clips = recordings()
        for clip in clips:
            if not clip.managed and clip.path in self.recovered:
                clip.update("Rescued", self.recovered[clip.path])
        if clips != getattr(self, "clips", None):
            self.clips = clips
            self.populate()
        self.root.after(2500, self.refresh)

    def populate(self):
        previous = self.current.path if self.current else None
        self.list.delete(*self.list.get_children())
        self.visible.clear()
        selected = None
        for i, clip in enumerate(self.clips):
            date = datetime.fromtimestamp(clip.when).strftime("%b %d  %H:%M:%S")
            preview = " ".join(clip.text.split()) or (clip.path.name if not clip.managed else "—")
            fields = (date, clip.profile, duration(clip.seconds), clip.status, preview[:120])
            if self.query.get().casefold() not in " ".join(fields + (clip.text,)).casefold():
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

    def select(self, event=None):
        selection = self.list.selection()
        clip = self.visible.get(selection[0]) if selection else None
        if clip != self.current:
            self.stop()
        self.current = clip
        self.preview.config(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert(
            "1.0",
            (
                (clip.text or "Play the audio or rescue a new transcript.")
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
            (self.copy_btn, clip and clip.text),
            (self.remove, clip and clip.managed and not self.busy),
            (self.rescue_btn, clip and not self.busy),
        ):
            btn.config(state="normal" if enabled else "disabled")
        if not self.busy:
            self.status.set(self.help)

    def stop(self):
        if self.player:
            self.player.terminate()
            try:
                self.player.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                self.player.kill()
                self.player.wait()
            self.player = None
        self.progress.set(0)
        self.play_btn.config(text="Play   Space")

    def play(self, event=None):
        if self.player:
            self.stop()
        elif self.current:
            try:
                self.player = subprocess.Popen(["pw-play", str(self.current.path)])
                self.started = time.monotonic()
                self.play_btn.config(text="Stop   Space")
            except OSError:
                self.status.set("Playback unavailable.")
        return "break"

    def copy(self, event=None):
        if self.current and self.current.text:
            self.copy_text(self.current.text)

    def copy_text(self, text):
        try:
            copy_to_clipboard(text)
            self.status.set("Copied to clipboard.")
        except Exception:
            self.status.set("Clipboard unavailable. Select the text in the preview.")

    def rescue(self, event=None):
        clip = self.current
        if not clip or self.busy:
            return
        self.stop()
        self.busy = True
        self.select()
        self.status.set("Recovering speech…")

        def work():
            try:
                text = recover(clip.path, clip.profile)
                clip.update("Rescued", text)
                self.results.put((clip, None))
            except Exception as exc:
                self.results.put((clip, type(exc).__name__))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if self.player:
            code = self.player.poll()
            if code is None:
                self.play_btn.config(text="Stop   " + duration(time.monotonic() - self.started))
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
            self.populate()
            if error:
                self.status.set(f"Rescue failed ({error}). Recording retained.")
            else:
                if not clip.managed:
                    self.recovered[clip.path] = clip.text
                self.copy_text(clip.text)
        self.root.after(100, self.poll)

    def delete(self, event=None):
        if self.current and self.current.managed and not self.busy:
            if messagebox.askyesno("Delete recording", "Delete this recording and its transcript?"):
                self.stop()
                self.current.delete()
                self.clips = recordings()
                self.populate()

    def close(self, event=None):
        self.stop()
        self.root.destroy()


def open_history():
    root = tk.Tk()
    History(root)
    root.mainloop()

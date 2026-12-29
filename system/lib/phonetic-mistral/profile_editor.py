"""Keyboard-accessible editor. Drafts live only for the lifetime of this window."""

import tkinter as tk
from tkinter import messagebox, ttk

from .config import _load_profiles
from .history_ui import BG, PANEL, TEXT, ACCENT, MUTED
from .profile_settings import read, write, terms


class Editor:
    def __init__(self, parent, initial=""):
        self.profiles = _load_profiles()
        self.original = read()
        if not self.profiles:
            raise ValueError("No profiles")
        self.drafts = {}
        for p in self.profiles:
            values = self.original["profiles"].get(p.name, {})
            self.drafts[p.name] = (
                values.get("prompt", p.system_prompt),
                "\n".join(values.get("keywords", [])),
            )
        self.start = dict(self.drafts)
        self.index = None
        win = self.window = tk.Toplevel(parent)
        win.transient(parent)
        win.title("Phonetic • Profiles")
        win.configure(bg=BG, padx=22, pady=17)
        win.geometry("830x625")
        win.minsize(680, 520)
        win.protocol("WM_DELETE_WINDOW", self.close)

        def label(container, text, color=TEXT, size=10):
            w = tk.Label(container, text=text, fg=color, bg=BG, font=("Sans", size, "bold"), anchor="w")
            w.pack(fill="x", pady=(8, 4))
            return w

        def button(container, title, command, primary=False):
            b = tk.Button(
                container,
                text=title,
                command=command,
                bg=ACCENT if primary else PANEL,
                fg=BG if primary else TEXT,
                relief="flat",
                padx=12,
                pady=7,
                highlightthickness=2,
                highlightcolor=TEXT,
                highlightbackground=BG,
            )
            b.pack(side="right", padx=(8, 0))
            b.bind("<Return>", lambda e: b.invoke())
            return b

        def field(container, height):
            w = tk.Text(
                container,
                wrap="word",
                bg=PANEL,
                fg=TEXT,
                insertbackground=ACCENT,
                relief="flat",
                font=("Sans", 11),
                padx=10,
                pady=8,
                undo=True,
                width=24,
                height=height,
                highlightthickness=2,
                highlightcolor=ACCENT,
                highlightbackground=PANEL,
            )
            w.pack(fill="both", expand=True)

            def tab(event):
                (
                    event.widget.tk_focusPrev() if event.state & 1 else event.widget.tk_focusNext()
                ).focus_set()
                return "break"

            w.bind("<Tab>", tab)
            w.bind("<ISO_Left_Tab>", tab)
            return w

        label(win, "Profiles", size=17)
        self.choice = ttk.Combobox(
            win,
            state="readonly",
            font=("Sans", 12),
            values=[
                f"{i+1}    {p.name}     ·     {p.hotkey.replace('<','').replace('>','').upper()}"
                for i, p in enumerate(self.profiles)
            ],
        )
        self.choice.pack(fill="x", ipady=5)
        self.choice.bind("<<ComboboxSelected>>", lambda _: self.choose(self.choice.current()))
        self.help = label(win, "", MUTED, 9)
        footer = tk.Frame(win, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        button(footer, "Save   Ctrl+S", self.save, True)
        button(footer, "Back   Esc", self.close)
        button(footer, "Reset profile", self.reset)
        self.status = tk.StringVar(value="Ctrl+1–5 switches profiles")
        tk.Label(footer, textvariable=self.status, bg=BG, fg=ACCENT).pack(side="left")
        label(win, "Profile prompt")
        self.prompt = field(win, 7)
        label(win, "Keywords   ·   Separate names and phrases with commas or new lines", MUTED, 9)
        columns = tk.Frame(win, bg=BG)
        columns.pack(fill="both", expand=True)
        for i, title in enumerate(("This profile", "All profiles")):
            section = tk.Frame(columns, bg=BG)
            section.pack(side="left", fill="both", expand=True, padx=(0, 6) if not i else (6, 0))
            label(section, title)
            if i:
                self.shared = field(section, 4)
            else:
                self.words = field(section, 4)
        self.shared_start = "\n".join(self.original["shared"])
        self.shared.insert("1.0", self.shared_start)
        self.choose(next((i for i, p in enumerate(self.profiles) if p.name == initial), 0))
        for i in range(min(len(self.profiles), 9)):
            win.bind(f"<Control-Key-{i+1}>", lambda _, n=i: self.choose(n))
        win.bind("<Control-s>", self.save)
        win.bind("<Escape>", self.close)
        win.grab_set()
        self.prompt.focus_set()

    def stash(self):
        if self.index is not None:
            self.drafts[self.profiles[self.index].name] = (
                self.prompt.get("1.0", "end-1c"),
                self.words.get("1.0", "end-1c"),
            )

    def choose(self, index):
        self.stash()
        self.index = index
        self.choice.current(index)
        profile = self.profiles[index]
        self.help.config(
            text=(
                "Leave blank for raw speech. A prompt adds a Mistral Small rewrite."
                if profile.format_model == "raw"
                else "Changes apply to new recordings. Short dictation uses literal transcription."
            )
        )
        for field, value in zip((self.prompt, self.words), self.drafts[profile.name]):
            field.delete("1.0", "end")
            field.insert("1.0", value)
            field.edit_reset()
            field.mark_set("insert", "1.0")
            field.see("1.0")
        self.status.set("Ctrl+1–5 switches profiles")
        return "break"

    def reset(self):
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", self.profiles[self.index].system_prompt)
        self.words.delete("1.0", "end")
        self.status.set("Reset draft • Ctrl+S to save")

    def save(self, event=None):
        self.stash()
        try:
            shared = terms(self.shared.get("1.0", "end-1c"))
            data = {"shared": shared, "profiles": dict(self.original["profiles"])}
            for p in self.profiles:
                prompt, words = self.drafts[p.name]
                keywords = terms(words)
                if len(terms("\n".join(keywords + shared))) > 100:
                    raise ValueError(f"{p.name}: choose up to 100 combined keywords.")
                item = {}
                if prompt != p.system_prompt:
                    item["prompt"] = prompt
                if keywords:
                    item["keywords"] = keywords
                if item:
                    data["profiles"][p.name] = item
                else:
                    data["profiles"].pop(p.name, None)
            if read() != self.original:
                raise ValueError("Settings changed in another window. Reopen Profiles before saving.")
            write(data)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not save profiles", str(exc), parent=self.window)
            return "break"
        self.shared_start = self.shared.get("1.0", "end-1c")
        self.original = data
        self.start = dict(self.drafts)
        self.status.set("Saved • Ready for next take")
        return "break"

    def close(self, event=None):
        self.stash()
        dirty = self.drafts != self.start or self.shared.get("1.0", "end-1c") != self.shared_start
        if dirty and not messagebox.askyesno(
            "Unsaved changes", "Discard unsaved edits?", default="no", parent=self.window
        ):
            return "break"
        self.window.destroy()
        self.window.master.focus_set()
        return "break"

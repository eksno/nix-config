"""Wire one_take.py into phonetic/app.py. Works on both the 1.0.1 and 1.1.0 trees."""
from pathlib import Path
import re

path = Path("phonetic/app.py")
source = path.read_text()


def swap(pattern: str, new: str) -> None:
    global source
    source, count = re.subn(pattern, lambda _: new, source, flags=re.M)
    if count != 1:
        raise SystemExit(f"one_take: expected 1 match, found {count}: {pattern}")


swap(r"^from \.notifications import notify$",
     "from .notifications import notify\nfrom . import one_take")
swap(r"^            if self\._processing:\n                return\n",
     "            busy = self._processing\n"
     "        if one_take.handled(self, profile_id, busy):\n"
     "            return\n")
swap(r'^        self\._notify\(.*"Recording started", "low", persist=True\)$',
     '        self._notify(one_take.started(profile, locals().get("screen")), '
     '"low", persist=True, replace=True)')
swap(r'self\._notify\("Trigger points at a profile that no longer exists — "\n\s+"not recording", "critical"\)',
     'self._notify("This shortcut needs a Mistral key. Ctrl+Alt+C works without one."\n'
     '                         if not getattr(self._cfg, "mistral_api_key", "")\n'
     '                         else "This shortcut points at a deleted profile. Not recording.", "normal")')
# The old engine has one profile. Clean and Raw both use it until a key is set.
source = source.replace('"Migrated" if profile_id == "r" else',
                        '"Migrated" if profile_id in ("c", "r") else')
path.write_text(source)

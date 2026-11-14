"""Put a Betto shortcut on the Desktop, wearing the Betto icon.

    python tools/make_shortcut.py              update "Betto v2.lnk" if it is
                                               there, otherwise make "Betto.lnk"
    python tools/make_shortcut.py "My Betto"   use that name instead

A Python program has no icon of its own on disk - the file you double-click is
python.exe, or a .bat, and Explorer shows that. A shortcut is where the icon
lives. This one runs Betto with pythonw (no console window) from the project
folder, and can be re-run any time the project moves.

Run `python tools/make_icon.py` first if assets/betto.ico is missing.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "assets" / "betto.ico"


def desktop() -> Path:
    """The real Desktop, whether or not OneDrive has moved it."""
    home = Path.home()
    for candidate in (
        Path(os.environ.get("OneDrive", "")) / "Documents" / "Desktop",
        Path(os.environ.get("OneDrive", "")) / "Desktop",
        home / "OneDrive" / "Documents" / "Desktop",
        home / "Desktop",
    ):
        if candidate.parts and candidate.is_dir():
            return candidate
    return home


def interpreter() -> Path:
    """pythonw beside the Python running this, preferring the project venv."""
    for candidate in (
        ROOT / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
    ):
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def main() -> int:
    if sys.platform != "win32":
        print("Shortcuts are a Windows thing; run `python app.py` instead.")
        return 1
    if not ICON.is_file():
        print(f"{ICON} is missing. Run: python tools/make_icon.py")
        return 1

    folder = desktop()
    if len(sys.argv) > 1:
        link = folder / f"{sys.argv[1]}.lnk"
    else:
        existing = folder / "Betto v2.lnk"
        link = existing if existing.exists() else folder / "Betto.lnk"

    # Values go in through the environment rather than being pasted into the
    # script text, so a path with a quote or a dollar sign in it cannot
    # change what the script does.
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BETTO_LINK);"
        "$s.TargetPath = $env:BETTO_PY;"
        "$s.Arguments = '\"' + $env:BETTO_APP + '\"';"
        "$s.WorkingDirectory = $env:BETTO_ROOT;"
        "$s.IconLocation = $env:BETTO_ICON + ',0';"
        "$s.Description = 'Betto - local assistant';"
        "$s.WindowStyle = 1;"
        "$s.Save()"
    )
    env = dict(
        os.environ,
        BETTO_LINK=str(link),
        BETTO_PY=str(interpreter()),
        BETTO_APP=str(ROOT / "app.py"),
        BETTO_ROOT=str(ROOT),
        BETTO_ICON=str(ICON),
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("Could not write the shortcut:", result.stderr.strip())
        return 1
    print(f"Shortcut: {link}")
    print(f"  runs  {interpreter()} app.py")
    print(f"  icon  {ICON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

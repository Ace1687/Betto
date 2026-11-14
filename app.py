"""Launch Betto's desktop interface.

    python app.py        (or double-click the Betto shortcut)

The terminal version still works:  python main.py
"""

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def _say(title: str, text: str) -> None:
    """Report a failure to start, in a way that is seen.

    The shortcut runs Betto with pythonw, which has no console. Without this
    a missing package or a broken install looks like nothing happening at
    all when you double-click the icon.
    """
    print(text, file=sys.stderr)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # error icon
        except Exception:
            pass


def main() -> None:
    try:
        from ui.app import run
    except ImportError as exc:
        _say(
            "Betto could not start",
            f"A package Betto needs is missing: {exc.name or exc}\n\n"
            "Install them with:\n    pip install -r requirements.txt",
        )
        sys.exit(1)

    try:
        run()
    except SystemExit:
        raise
    except Exception:
        detail = traceback.format_exc()
        try:
            import applog

            applog.setup()
            applog.log.error("failed to start\n%s", detail)
            where = f"\n\nDetails are in {applog.log_path()}"
        except Exception:
            where = ""
        _say("Betto could not start", detail.strip().splitlines()[-1] + where)
        sys.exit(1)


if __name__ == "__main__":
    main()

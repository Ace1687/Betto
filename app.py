"""Launch Betto's desktop interface.

    python app.py

The terminal version still works:  python main.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from ui.app import run  # noqa: E402

if __name__ == "__main__":
    run()

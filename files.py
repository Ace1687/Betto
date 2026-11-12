"""Writing files Betto produces, and opening them again.

Everything a model generates lands inside a workspace it cannot escape, under
a name this module chose. Two rules shape the whole file:

1. **A path from a model is untrusted input.** It is never used directly - it
   is stripped to a bare filename, checked against Windows' reserved names,
   given an extension from an allowlist, and resolved back under the
   workspace root before a single byte is written.

2. **Opening a file must never run it.** On Windows the default action for
   .py, .js, .bat, .vbs and others is *execute*, so `os.startfile` on a file
   a model just wrote would be remote code execution with extra steps. Betto
   opens text in an editor and offers Explorer for everything else.
"""

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from config import config

# Formats Betto may write. Text and source only: nothing here is a container,
# an archive, or a Windows installer.
ALLOWED = {
    # prose and data
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".log",
    # web
    ".html", ".htm", ".css", ".scss", ".svg",
    # code
    ".py", ".js", ".mjs", ".ts", ".jsx", ".tsx", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".java", ".rs", ".go", ".rb", ".php", ".lua", ".r", ".swift",
    ".kt", ".sql", ".sh",
    # the things he actually builds with
    ".ino", ".scad", ".gcode",
}

# Refused outright, with the reason said out loud rather than silently
# rewriting the extension. A .bat sitting in a folder is a thing you
# double-click six months later having forgotten where it came from.
EXECUTABLE = {
    ".exe", ".bat", ".cmd", ".com", ".msi", ".scr", ".ps1", ".psm1", ".vbs",
    ".vbe", ".wsf", ".wsh", ".hta", ".jar", ".reg", ".lnk", ".dll", ".pif",
}

# Opened in an editor. Everything else gets "show in folder" instead, because
# handing an unknown type to the shell is the thing this module exists to
# avoid.
TEXTUAL = ALLOWED

# Fenced-code language tag -> extension.
LANGUAGES = {
    "python": ".py", "py": ".py", "python3": ".py",
    "javascript": ".js", "js": ".js", "node": ".js",
    "typescript": ".ts", "ts": ".ts",
    "html": ".html", "css": ".css", "scss": ".scss",
    "json": ".json", "yaml": ".yaml", "yml": ".yaml", "toml": ".toml",
    "markdown": ".md", "md": ".md", "text": ".txt", "txt": ".txt",
    "csv": ".csv", "sql": ".sql", "xml": ".xml", "svg": ".svg",
    "c": ".c", "cpp": ".cpp", "c++": ".cpp", "h": ".h",
    "csharp": ".cs", "cs": ".cs", "java": ".java",
    "rust": ".rs", "rs": ".rs", "go": ".go", "golang": ".go",
    "ruby": ".rb", "rb": ".rb", "php": ".php", "lua": ".lua",
    "r": ".r", "swift": ".swift", "kotlin": ".kt",
    "bash": ".sh", "sh": ".sh", "shell": ".sh",
    "arduino": ".ino", "ino": ".ino",
    "openscad": ".scad", "scad": ".scad", "gcode": ".gcode",
}

# CON, PRN, AUX, NUL, COM1-9, LPT1-9 are device names on Windows. A file
# called any of them, with or without an extension, cannot be created.
_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{stem}{n}" for stem in ("com", "lpt") for n in range(1, 10)
}
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SLUG = re.compile(r"[^a-z0-9]+")

MAX_BYTES = 1_000_000
MAX_NAME = 80


class FileRefused(Exception):
    """Betto declined to write something, with a reason worth showing."""


@dataclass
class WrittenFile:
    path: Path
    language: str = ""

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    @property
    def is_note(self) -> bool:
        return self.path.suffix.lower() in (".md", ".markdown")

    def describe(self) -> str:
        return f"{self.path.name} ({self.size:,} bytes) in {self.path.parent}"


# ── where things go ──────────────────────────────────────────────────────


def _desktop() -> Path:
    """The real Desktop, OneDrive-redirected or not."""
    for candidate in (
        Path(os.environ.get("OneDrive", "")) / "Documents" / "Desktop",
        Path(os.environ.get("OneDrive", "")) / "Desktop",
        Path.home() / "OneDrive" / "Documents" / "Desktop",
        Path.home() / "Desktop",
    ):
        try:
            if candidate.parts and candidate.is_dir():
                return candidate
        except OSError:
            continue
    return Path.home()


def workspace() -> Path:
    """Where generated files live. Created on first use, never elsewhere."""
    root = getattr(config, "files_dir", None) or (_desktop() / "Betto files")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def notes_root() -> Path:
    """Markdown goes to the vault's Inbox - its folder for unsorted ideas.

    Falls back to the workspace if the vault isn't there, so moving or
    renaming the vault degrades to "files still get written" rather than an
    error in the middle of a reply.
    """
    configured = getattr(config, "notes_dir", None)
    candidate = Path(configured) if configured else _desktop() / "BettoVault" / "Inbox"
    try:
        if candidate.parent.is_dir():
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate.resolve()
    except OSError:
        pass
    return workspace()


def root_for(suffix: str) -> Path:
    if suffix.lower() in (".md", ".markdown"):
        return notes_root()
    return workspace()


# ── naming ───────────────────────────────────────────────────────────────


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def slugify(text: str, fallback: str = "untitled") -> str:
    """Lowercase, hyphenated, safe.

    Camel case is split first, so a class called PhotoRenamer becomes
    photo-renamer rather than photorenamer.
    """
    slug = _SLUG.sub("-", _CAMEL.sub(" ", text.strip()).lower()).strip("-")
    return (slug[:MAX_NAME].rstrip("-") or fallback)


def safe_name(raw: str, default_suffix: str = ".txt") -> str:
    """Reduce anything a model emitted to one filename we are willing to use.

    Directory components are dropped rather than honoured: there is no case
    where a generated path should decide its own folder, and that removes
    traversal as a category instead of trying to detect it.
    """
    raw = (raw or "").strip().strip("\"'`")
    # Take the last component, whichever slash was used, and ignore drives.
    raw = re.split(r"[\\/]", raw)[-1]
    raw = _ILLEGAL.sub("", raw).strip().rstrip(". ")
    if not raw:
        raw = "untitled"

    stem, dot, suffix = raw.rpartition(".")
    if not dot or len(suffix) > 10 or not suffix.isalnum():
        stem, suffix = raw, default_suffix.lstrip(".")
    suffix = "." + suffix.lower()

    if suffix in EXECUTABLE:
        raise FileRefused(
            f"I won't write a {suffix} file - on Windows that is something you "
            "run by double-clicking, and I'm not putting one on your disk from "
            "a model's output. The content is in the reply; save it yourself "
            "if you want it."
        )
    if suffix not in ALLOWED:
        suffix = default_suffix if default_suffix in ALLOWED else ".txt"

    stem = slugify(stem) or "untitled"
    if stem.lower() in _RESERVED:
        stem = f"{stem}-file"
    return stem[:MAX_NAME] + suffix


def unique_path(root: Path, name: str) -> Path:
    """A path that does not exist yet.

    Betto never overwrites. It writes unattended, sometimes from a misread
    request, and silently replacing something you wrote is not a mistake you
    can undo from inside a chat window.
    """
    path = root / name
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for n in range(2, 1000):
        candidate = root / f"{stem}-{n}{suffix}"
        if not candidate.exists():
            return candidate
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return root / f"{stem}-{stamp}{suffix}"


# ── writing ──────────────────────────────────────────────────────────────


def write(name: str, content: str, language: str = "") -> WrittenFile:
    """Write `content` under a vetted name, inside a root we chose."""
    default = LANGUAGES.get(language.lower(), ".txt")
    filename = safe_name(name, default)
    data = content if content.endswith("\n") else content + "\n"
    encoded = data.encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise FileRefused(
            f"That would be {len(encoded):,} bytes; the limit is {MAX_BYTES:,}."
        )

    root = root_for(Path(filename).suffix)
    path = unique_path(root, filename)

    # Resolve and re-check. Belt and braces: safe_name already removed every
    # separator, so this can only fail if the root itself is a surprise.
    resolved = path.resolve()
    if root not in resolved.parents:
        raise FileRefused("Refusing to write outside the workspace.")

    resolved.write_text(data, encoding="utf-8", newline="\n")
    return WrittenFile(resolved, language)


# ── opening ──────────────────────────────────────────────────────────────


def _editor() -> list[str] | None:
    """The command to open text with, preferring a real editor."""
    configured = getattr(config, "editor", None)
    if configured:
        return [configured]
    for candidate in ("code", "codium", "subl", "notepad++"):
        found = shutil.which(candidate)
        if found:
            return [found]
    if sys.platform == "win32":
        return ["notepad.exe"]
    return None


def is_ours(path: Path) -> bool:
    """Whether a path is one of the places Betto writes to."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    return any(
        root == resolved or root in resolved.parents
        for root in (workspace(), notes_root())
    )


def open_file(path: Path) -> str:
    """Open a Betto-written file for reading, never for running.

    Deliberately not os.startfile: Windows' default action for .py, .js and
    .bat is to *execute*, so handing it a file a model just wrote would turn
    "show me what you made" into running it.
    """
    path = Path(path)
    if not is_ours(path):
        raise FileRefused("That file isn't in Betto's workspace.")
    if not path.is_file():
        raise FileRefused(f"{path.name} is no longer there.")
    if path.suffix.lower() not in TEXTUAL:
        return reveal(path)

    command = _editor()
    if not command:
        return reveal(path)
    subprocess.Popen(command + [str(path)], shell=False)
    return f"Opened {path.name} in {Path(command[0]).stem}."


def reveal(path: Path) -> str:
    """Show the file in Explorer, selected. Opens nothing."""
    path = Path(path)
    if not is_ours(path):
        raise FileRefused("That file isn't in Betto's workspace.")
    target = path if path.exists() else path.parent
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(target)], shell=False)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target)], shell=False)
    else:
        subprocess.Popen(["xdg-open", str(target.parent)], shell=False)
    return f"Showing {path.name} in the folder."


def recent(limit: int = 8) -> list[WrittenFile]:
    """Most recently written files, newest first, across both roots."""
    found: list[tuple[float, Path]] = []
    for root in {workspace(), notes_root()}:
        try:
            for path in root.iterdir():
                if path.is_file() and path.suffix.lower() in ALLOWED:
                    found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [WrittenFile(path) for _, path in found[:limit]]


# ── reading a file out of a model reply ──────────────────────────────────

# The model is asked to put this immediately before a fenced block. It is a
# plain line rather than an attribute on the fence because a 4B model gets a
# line right far more often than it gets ```python name="x.py" right.
_FILE_LINE = re.compile(r"^\s*(?:FILE|File|file)\s*:\s*(\S[^\n]{0,120})$", re.M)
_FENCE = re.compile(r"^[ \t]*```([^\n`]*)\n(.*?)(?:^[ \t]*```|\Z)", re.M | re.S)

_DEF = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)", re.M)
_CLASS = re.compile(r"^\s*class\s+([A-Za-z_]\w*)", re.M)
_HEADING = re.compile(r"^#\s+(.+)$", re.M)
_TITLE = re.compile(r"<title>(.*?)</title>", re.I | re.S)


@dataclass
class Candidate:
    name: str
    content: str
    language: str
    named_by_model: bool


def infer_name(content: str, language: str, request: str) -> str:
    """A filename for a block the model didn't name.

    Tries the code's own vocabulary first - a function or class name, a
    Markdown heading, an HTML title - because that is what the file will be
    recognised by later. The request is the fallback.
    """
    suffix = LANGUAGES.get(language.lower(), "")
    if suffix in (".md", ".markdown"):
        heading = _HEADING.search(content)
        if heading:
            return slugify(heading.group(1)) + suffix
    if suffix in (".html", ".htm"):
        title = _TITLE.search(content)
        if title:
            return slugify(title.group(1)) + suffix
    for pattern in (_CLASS, _DEF):
        match = pattern.search(content)
        if match:
            return slugify(match.group(1)) + (suffix or ".txt")
    words = [w for w in re.findall(r"[A-Za-z0-9]+", request)][:6]
    return slugify(" ".join(words), "betto-output") + (suffix or ".txt")


# A single line is a snippet, not a file. Without this every inline example
# in a chatty reply would land on the Desktop.
MIN_LINES = 2


def extract(reply: str, request: str = "") -> list[Candidate]:
    """Pull writable files out of a reply.

    A block becomes a file if the model named it, or if it is substantial
    enough to be worth one. Everything else stays a snippet in the transcript.
    """
    out: list[Candidate] = []
    for match in _FENCE.finditer(reply):
        info = match.group(1).strip()
        content = match.group(2).strip("\n")
        if not content.strip():
            continue

        language = info.split()[0].lower() if info else ""
        # ```python rename.py  - some models do this unprompted
        inline_name = ""
        parts = info.split()
        if len(parts) > 1 and "." in parts[-1]:
            inline_name = parts[-1]

        # FILE: <name> on one of the lines just above the fence
        before = reply[: match.start()].rstrip().split("\n")[-3:]
        declared = _FILE_LINE.search("\n".join(before))
        name = inline_name or (declared.group(1).strip() if declared else "")

        if not name and len(content.splitlines()) < MIN_LINES:
            continue

        out.append(
            Candidate(
                name=name or infer_name(content, language, request),
                content=content,
                language=language,
                named_by_model=bool(name),
            )
        )
    return out


def strip_file_lines(reply: str) -> str:
    """Remove the FILE: markers once they have been acted on."""
    return _FILE_LINE.sub("", reply).replace("\n\n\n", "\n\n").strip()

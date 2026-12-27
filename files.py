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

   The one exception is an HTML page, which `preview()` hands to the browser
   when you ask. A browser runs a page's script in a sandbox that cannot
   touch your files - that is the whole job of a browser - so looking at a
   page she built is not the same act as running a script she wrote.

Something made of several files - a website is the usual case - becomes a
*project*: one new folder under the workspace, named for what it is, holding
every file, with the page's links checked against what was actually written.
"""

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass, field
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
# A project is a handful of files. A reply claiming forty is a model looping.
MAX_PROJECT_FILES = 24
# Folders inside a project: css/style.css is fine, a/b/c/d/e.css is not.
MAX_DEPTH = 2

WEB_PAGE = (".html", ".htm")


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

    is_project = False

    @property
    def entry(self) -> Path | None:
        """The page to preview in a browser, if this is one."""
        return self.path if self.path.suffix.lower() in WEB_PAGE else None

    def describe(self) -> str:
        return f"{self.path.name} ({self.size:,} bytes) in {self.path.parent}"


@dataclass
class Project:
    """A folder Betto made, and the files she put in it.

    Shaped like a WrittenFile where it matters - name, size, path - so the
    front-ends can show either without caring which they were handed.
    """

    path: Path
    files: list[WrittenFile] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    is_project = True
    is_note = False
    language = ""

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    def relative(self, written: WrittenFile) -> str:
        try:
            return written.path.relative_to(self.path).as_posix()
        except ValueError:
            return written.name

    @property
    def listing(self) -> list[str]:
        return [self.relative(f) for f in self.files]

    @property
    def entry(self) -> Path | None:
        """The page a browser should open: index.html, or the only page."""
        pages = [f.path for f in self.files if f.path.suffix.lower() in WEB_PAGE]
        for page in pages:
            if page.name.lower() == "index.html":
                return page
        return pages[0] if pages else None

    def describe(self) -> str:
        return f"{self.name}/ ({len(self.files)} files) in {self.path.parent}"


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


def safe_relative(raw: str, default_suffix: str = ".txt") -> str:
    """A path *inside a project*, reduced to something safe to create.

    A website's files refer to each other - `css/style.css`, `js/app.js` -
    so within a project a folder is honoured where a lone file's is not.
    Each folder name goes through the same slugging as a filename, which
    leaves no way to spell `..`, a drive or an absolute path; depth is
    capped; and the caller still resolves the result and checks it landed
    inside the project before writing.
    """
    raw = (raw or "").strip().strip("\"'`*")
    parts = [part for part in re.split(r"[\\/]+", raw) if part.strip()]
    if not parts:
        return safe_name("", default_suffix)
    filename = safe_name(parts[-1], default_suffix)
    folders = []
    for part in parts[:-1]:
        cleaned = _ILLEGAL.sub("", part).strip(". ")
        if not cleaned:
            continue  # "." and ".." end up here, and so does "C:"
        slug = slugify(cleaned, "")
        if slug and slug not in _RESERVED:
            folders.append(slug[:40])
    return "/".join(folders[-MAX_DEPTH:] + [filename])


def unique_dir(root: Path, name: str) -> Path:
    """A folder that does not exist yet. Projects never merge into old ones."""
    path = root / name
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = root / f"{name}-{n}"
        if not candidate.exists():
            return candidate
    return root / f"{name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"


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


def write_project(name: str, candidates: list["Candidate"]) -> Project:
    """Create one new folder and write every candidate into it.

    All or nothing at the level that matters: if no file could be written
    the folder is removed again, so a refused request does not leave an
    empty directory behind as its only trace.
    """
    root = workspace()
    folder = unique_dir(root, slugify(name, "project")[:60])
    resolved_folder = folder.resolve()
    if root not in resolved_folder.parents:
        raise FileRefused("Refusing to make a folder outside the workspace.")

    project = Project(resolved_folder)
    if len(candidates) > MAX_PROJECT_FILES:
        project.refused.append(
            f"Only the first {MAX_PROJECT_FILES} files were written; the reply "
            f"held {len(candidates)}."
        )
        candidates = candidates[:MAX_PROJECT_FILES]

    resolved_folder.mkdir(parents=True, exist_ok=False)
    taken: set[str] = set()
    for candidate in candidates:
        default = LANGUAGES.get(candidate.language.lower(), ".txt")
        try:
            relative = safe_relative(candidate.name, default)
        except FileRefused as refusal:
            project.refused.append(str(refusal))
            continue
        if relative.lower() in taken:
            # Two blocks with one name: keep both rather than let the second
            # silently replace the first.
            stem, dot, suffix = relative.rpartition(".")
            n = 2
            while f"{stem}-{n}.{suffix}".lower() in taken:
                n += 1
            relative = f"{stem}-{n}.{suffix}"
        taken.add(relative.lower())

        data = candidate.content
        data = data if data.endswith("\n") else data + "\n"
        if len(data.encode("utf-8")) > MAX_BYTES:
            project.refused.append(f"{relative} is over the {MAX_BYTES:,} byte limit.")
            continue

        target = (resolved_folder / relative).resolve()
        if resolved_folder not in target.parents:
            project.refused.append(f"{relative} would land outside the project.")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data, encoding="utf-8", newline="\n")
        project.files.append(WrittenFile(target, candidate.language))

    if not project.files:
        shutil.rmtree(resolved_folder, ignore_errors=True)
        raise FileRefused(
            "Nothing in that reply could be written. "
            + " ".join(project.refused)
        )
    return project


# ── opening ──────────────────────────────────────────────────────────────


def _vscode() -> str | None:
    """VS Code's own executable, if it is installed.

    `code` on PATH is a batch file. Passing a path to a batch file means
    passing it through cmd.exe's argument parsing, which is its own little
    language; going straight to Code.exe sidesteps that entirely.
    """
    launcher = shutil.which("code")
    if not launcher:
        return None
    executable = Path(launcher).resolve().parent.parent / "Code.exe"
    if executable.is_file():
        return str(executable)
    return launcher


def _editor() -> list[str] | None:
    """The command to open text with, preferring a real editor."""
    configured = getattr(config, "editor", None)
    if configured:
        return [configured]
    code = _vscode()
    if code:
        return [code]
    for candidate in ("codium", "subl", "notepad++"):
        found = shutil.which(candidate)
        if found:
            return [found]
    if sys.platform == "win32":
        return ["notepad.exe"]
    return None


def editor_name() -> str:
    """What the Open button will use, for a tooltip."""
    command = _editor()
    if not command:
        return "the folder"
    stem = Path(command[0]).stem.lower()
    return {"code": "VS Code", "codium": "VSCodium", "subl": "Sublime Text",
            "notepad++": "Notepad++", "notepad": "Notepad"}.get(stem, stem)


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
    if path.is_dir():
        return open_folder(path)
    if not path.is_file():
        raise FileRefused(f"{path.name} is no longer there.")
    if path.suffix.lower() not in TEXTUAL:
        return reveal(path)

    command = _editor()
    if not command:
        return reveal(path)
    subprocess.Popen(command + [str(path)], shell=False)
    return f"Opened {path.name} in {editor_name()}."


def open_folder(path: Path) -> str:
    """Open a project as a project.

    In VS Code that means the folder itself, so the file tree, search and
    the terminal all start in the right place. Notepad cannot open a folder,
    so without VS Code this falls back to Explorer.
    """
    path = Path(path)
    if not is_ours(path):
        raise FileRefused("That folder isn't in Betto's workspace.")
    if not path.is_dir():
        raise FileRefused(f"{path.name} is no longer there.")
    code = getattr(config, "editor", None) or _vscode()
    if code and Path(code).stem.lower() in ("code", "codium"):
        subprocess.Popen([code, str(path)], shell=False)
        return f"Opened {path.name} in {editor_name()}."
    if sys.platform == "win32":
        subprocess.Popen(["explorer", str(path)], shell=False)
        return f"Opened the {path.name} folder."
    return reveal(path)


def preview(path: Path) -> str:
    """Show a page Betto wrote in the browser.

    Only for .html, only inside the workspace, and only when asked: this is
    the one place a generated file is handed to its default application.
    See the note at the top of the module for why a page is different from
    a script.
    """
    path = Path(path)
    if not is_ours(path):
        raise FileRefused("That page isn't in Betto's workspace.")
    if not path.is_file():
        raise FileRefused(f"{path.name} is no longer there.")
    if path.suffix.lower() not in WEB_PAGE:
        raise FileRefused(f"{path.name} isn't a web page, so there is nothing to preview.")
    webbrowser.open(path.resolve().as_uri())
    return f"Opened {path.name} in your browser."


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


# Never walked into. A project someone has run `npm install` in holds tens
# of thousands of files under node_modules, and this is called from the UI
# thread every time the sidebar refreshes.
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build"}


def load_project(folder: Path) -> Project | None:
    """A project folder read back off disk, or None if it holds nothing.

    A bounded walk rather than a recursive glob: it stops at the file limit,
    goes no deeper than a project Betto could have written, and skips the
    directories that are large and never hers.
    """
    paths: list[Path] = []
    try:
        for current, folders, names in os.walk(folder):
            depth = len(Path(current).relative_to(folder).parts)
            folders[:] = sorted(
                d for d in folders
                if d not in _SKIP_DIRS and not d.startswith(".") and depth < MAX_DEPTH
            )
            for name in sorted(names):
                if Path(name).suffix.lower() in ALLOWED:
                    paths.append(Path(current) / name)
                    if len(paths) >= MAX_PROJECT_FILES:
                        break
            if len(paths) >= MAX_PROJECT_FILES:
                break
    except (OSError, ValueError):
        return None
    if not paths:
        return None
    return Project(folder, [WrittenFile(p) for p in paths])


def recent(limit: int = 8) -> list:
    """Most recently written files and projects, newest first.

    Projects are folders, and this only ever looked at files, so a website
    Betto built vanished from the sidebar the moment it was made.
    """
    found: list[tuple[float, object]] = []
    files_root = workspace()
    for root in {files_root, notes_root()}:
        try:
            for path in root.iterdir():
                if path.is_file() and path.suffix.lower() in ALLOWED:
                    found.append((path.stat().st_mtime, WrittenFile(path)))
                elif path.is_dir() and root == files_root and not path.name.startswith("."):
                    project = load_project(path)
                    if project is not None:
                        newest = max(f.path.stat().st_mtime for f in project.files)
                        found.append((newest, project))
        except OSError:
            continue
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in found[:limit]]


# ── reading a file out of a model reply ──────────────────────────────────

# The model is asked to put this immediately before a fenced block. It is a
# plain line rather than an attribute on the fence because a 4B model gets a
# line right far more often than it gets ```python name="x.py" right.
#
# Tolerant of decoration: models write `**FILE: index.html**` and
# `### FILE: index.html` about as often as the bare line they were asked for.
_FILE_LINE = re.compile(
    r"^[ \t]*[*_#`>\-]*[ \t]*(?:FILE|File|file)\s*:\s*[*_`]*[ \t]*"
    r"([^\s*_`][^\n]{0,120}?)[ \t]*[*_`]*[ \t]*$",
    re.M,
)
_PROJECT_LINE = re.compile(
    r"^[ \t]*[*_#`>\-]*[ \t]*(?:PROJECT|Project|project)\s*:\s*[*_`]*[ \t]*"
    r"([^\s*_`][^\n]{0,80}?)[ \t]*[*_`]*[ \t]*$",
    re.M,
)
_FENCE_LINE = re.compile(r"^[ \t]*```", re.M)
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


# What a web file is called when nothing says otherwise. The Save button
# used to call a lone JavaScript block `snippet.js` - and the page beside it
# was asking for `script.js`, so the saved site did nothing at all.
CONVENTIONAL = {".js": "script.js", ".css": "style.css", ".html": "index.html"}

_HINT = re.compile(r"([A-Za-z0-9][\w.\-/\\]*\.[A-Za-z0-9]{1,5})(?![\w.])")


def hinted_name(lines_before: list[str], language: str) -> str:
    """A filename in the label just above a block, if there is one.

    Models label their blocks in prose far more often than with the FILE:
    line they were asked for: `### JavaScript (script.js)`, `**style.css**`,
    `index.html:`. Only the line directly above the fence counts, it has to
    be short enough to be a label, and the extension has to agree with the
    block's language - which is what stops "Run `python hello.py`" above a
    shell block from naming the shell block hello.py.
    """
    label = next((line.strip() for line in reversed(lines_before) if line.strip()), "")
    if not label or len(label) > 90:
        return ""
    expected = LANGUAGES.get(language.lower(), "")
    for match in _HINT.finditer(label):
        name = match.group(1)
        suffix = "." + name.rsplit(".", 1)[-1].lower()
        if suffix not in ALLOWED:
            continue
        same = suffix == expected or {suffix, expected} <= {".html", ".htm"}
        if same or (not expected and suffix in ALLOWED):
            return name
    return ""


def infer_name(content: str, language: str, request: str) -> str:
    """A filename for a block the model didn't name.

    Tries the code's own vocabulary first - a function or class name, a
    Markdown heading, an HTML title - because that is what the file will be
    recognised by later. The request is the fallback.
    """
    suffix = LANGUAGES.get(language.lower(), "")
    if request in ("", "snippet") and suffix in CONVENTIONAL:
        if suffix != ".html" or not _TITLE.search(content):
            return CONVENTIONAL[suffix]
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
        name = (
            inline_name
            or (declared.group(1).strip() if declared else "")
            or hinted_name(before[-1:], language)
        )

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
    """Remove the FILE: and PROJECT: markers once they have been acted on."""
    reply = _PROJECT_LINE.sub("", _FILE_LINE.sub("", reply))
    return re.sub(r"\n{3,}", "\n\n", reply).strip()


def declared_project(reply: str) -> str:
    """The folder name the model chose, if it gave one."""
    match = _PROJECT_LINE.search(reply)
    return match.group(1).strip() if match else ""


def is_truncated(reply: str) -> bool:
    """Whether the reply stopped in the middle of a code block.

    An odd number of fences means one was opened and never closed - the
    model ran out of room. `extract` still returns that last block, because
    most of a file is worth having, but it should not be passed off as
    finished.
    """
    return len(_FENCE_LINE.findall(reply)) % 2 == 1


# ── websites: the files have to agree with each other ────────────────────

_STYLESHEET = re.compile(
    r"<link\b[^>]*?\bhref\s*=\s*[\"']([^\"'#?]+\.css)[\"'][^>]*>", re.I
)
_SCRIPT_SRC = re.compile(
    r"<script\b[^>]*?\bsrc\s*=\s*[\"']([^\"'#?]+\.m?js)[\"'][^>]*>", re.I
)
_REMOTE = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//)", re.I)

_TOPIC = re.compile(
    r"\b(?:about|for|on|of|called|named)\s+(?:my\s+|the\s+|an?\s+|our\s+)?"
    r"((?:[A-Za-z0-9][\w'\-]*\s*){1,3})",
    re.I,
)
_FILLER = {
    "a", "an", "the", "my", "me", "please", "can", "you", "make", "build",
    "create", "write", "generate", "design", "code", "with", "and", "using",
    "html", "css", "javascript", "js", "simple", "small", "basic", "new",
    "interactive", "that", "which", "it", "is", "to", "in",
}
_KIND = re.compile(
    r"\b(website|web ?site|web ?page|landing page|web ?app|home ?page|"
    r"portfolio|dashboard|game|calculator|app)\b",
    re.I,
)


def _is(candidate: "Candidate", languages: tuple, suffixes: tuple) -> bool:
    return candidate.language.lower() in languages or candidate.name.lower().endswith(
        suffixes
    )


def _local(reference: str) -> bool:
    return bool(reference) and not _REMOTE.match(reference) and not reference.startswith("/")


def project_name(request: str, declared: str, candidates: list["Candidate"]) -> str:
    """What to call the folder.

    The model's own PROJECT: line wins, because it has read the request.
    Failing that the name comes from what was asked for - "a website about
    pianos" is `pianos-website` - then from the page's own title, and only
    then from the first few words of the request.
    """
    if declared:
        slug = slugify(Path(declared.replace("\\", "/")).name, "")
        if slug:
            return slug

    kind = _KIND.search(request)
    suffix = slugify(kind.group(1), "") if kind else ""
    if suffix in ("web-site", "web-page", "home-page", "landing-page", "webpage"):
        suffix = "website"
    topic = _TOPIC.search(request)
    if topic:
        words = [
            w for w in re.findall(r"[A-Za-z0-9]+", topic.group(1))
            if w.lower() not in _FILLER
        ][:3]
        if words:
            base = slugify(" ".join(words), "")
            if base and suffix and suffix not in base:
                return f"{base}-{suffix}"
            if base:
                return base

    for candidate in candidates:
        title = _TITLE.search(candidate.content)
        if title and title.group(1).strip():
            return slugify(title.group(1), "website")

    words = [
        w for w in re.findall(r"[A-Za-z0-9]+", request) if w.lower() not in _FILLER
    ][:4]
    return slugify(" ".join(words), suffix or "project")


def _inject(html: str, tag: str, before: str) -> str | None:
    """Put `tag` on its own line ahead of a closing element, or return None."""
    match = re.search(rf"^([ \t]*)</{before}\s*>", html, re.I | re.M)
    if not match:
        return None
    indent = match.group(1)
    return html[: match.start()] + f"{indent}    {tag}\n" + html[match.start():]


def arrange_web(candidates: list["Candidate"]) -> tuple[list["Candidate"], list[str]]:
    """Make a website's files agree with each other before they are written.

    A page is only a website if its links resolve. Left as the model wrote
    them, they often do not: the stylesheet is called `styles.css` and the
    page asks for `style.css`; or three blocks arrive with no names at all;
    or the CSS and JavaScript are there and the HTML never mentions them.
    Each of those is a page that opens unstyled and does nothing.

    So the HTML is treated as the source of truth for names, unnamed blocks
    are given the names it asks for, and anything it forgot to link is
    linked. Returns the new candidates and a note for each change made.
    """
    pages = [c for c in candidates if _is(c, ("html", "htm"), WEB_PAGE)]
    if not pages:
        return candidates, []
    page = pages[0]
    notes: list[str] = []
    out = [Candidate(c.name, c.content, c.language, c.named_by_model) for c in candidates]
    page = out[candidates.index(page)]

    # The way into a site is index.html. Only the first page takes the name,
    # and only if the model did not choose one itself.
    if not page.named_by_model:
        page.name = "index.html"

    styles = [c for c in out if c is not page and _is(c, ("css", "scss"), (".css", ".scss"))]
    scripts = [
        c for c in out
        if c is not page and _is(c, ("javascript", "js", "node"), (".js", ".mjs"))
    ]

    for group, pattern, fallback in (
        (styles, _STYLESHEET, "style.css"),
        (scripts, _SCRIPT_SRC, "script.js"),
    ):
        wanted = [r for r in pattern.findall(page.content) if _local(r)]
        unclaimed = list(wanted)
        named = {c.name.replace("\\", "/").lstrip("./") for c in group if c.named_by_model}
        unclaimed = [r for r in unclaimed if r.lstrip("./") not in named]

        for index, candidate in enumerate(group):
            current = candidate.name.replace("\\", "/").lstrip("./")
            if candidate.named_by_model and current in [w.lstrip("./") for w in wanted]:
                continue  # already what the page asks for
            if unclaimed:
                # The page links a file nobody wrote, and here is a block
                # with nowhere to go: they are the same file.
                target = unclaimed.pop(0).lstrip("./")
                if candidate.named_by_model and current != target:
                    notes.append(f"renamed {current} to {target} to match the page")
                candidate.name = target
                candidate.named_by_model = True
            elif not candidate.named_by_model:
                stem, _, suffix = fallback.rpartition(".")
                candidate.name = fallback if index == 0 else f"{stem}-{index + 1}.{suffix}"
                candidate.named_by_model = True

        # Anything written that the page never asks for is dead weight
        # until it is linked.
        linked = {r.lstrip("./") for r in pattern.findall(page.content) if _local(r)}
        for candidate in group:
            name = candidate.name.replace("\\", "/").lstrip("./")
            if name in linked:
                continue
            if pattern is _STYLESHEET:
                updated = _inject(
                    page.content, f'<link rel="stylesheet" href="{name}">', "head"
                )
            else:
                updated = _inject(
                    page.content, f'<script src="{name}" defer></script>', "body"
                ) or _inject(
                    page.content, f'<script src="{name}" defer></script>', "head"
                )
            if updated is not None:
                page.content = updated
                notes.append(f"linked {name} into {page.name}")

    return out, notes


# ── checking what was written ────────────────────────────────────────────


def _node() -> str | None:
    return shutil.which("node")


def check(path: Path) -> str:
    """A problem with a file just written, or "" if none was found.

    Parsing only - nothing here runs the file. Python is parsed with the
    standard library, JSON likewise, JavaScript by Node's own parser when
    Node is installed, and a page has its local links checked against the
    disk. Finding nothing is not proof the code is right; it means it is at
    least well-formed, which a 7B model does not always manage.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""

    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError as error:
            return f"line {error.lineno}: {error.msg}"
        return undefined_names(tree) or missing_modules(tree, path.parent)

    if suffix == ".json":
        try:
            json.loads(text)
        except ValueError as error:
            return str(error)
        return ""

    if suffix in (".js", ".mjs"):
        node = _node()
        if not node:
            return ""
        try:
            result = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            # Whatever went wrong with Node, it is the checker's problem and
            # not the file's. A check that fails to run finds nothing; it
            # must never be the reason a turn that wrote files reports an
            # error.
            return ""
        if result.returncode == 0:
            return ""
        line = re.search(r":(\d+)\s*$", result.stderr.splitlines()[0] if result.stderr else "")
        reason = re.search(r"^(\w*Error: .+)$", result.stderr, re.M)
        where = f"line {line.group(1)}: " if line else ""
        return where + (reason.group(1) if reason else "does not parse")

    if suffix in WEB_PAGE:
        missing = []
        for reference in _STYLESHEET.findall(text) + _SCRIPT_SRC.findall(text):
            if _local(reference) and not (path.parent / reference).is_file():
                missing.append(reference)
        if missing:
            return "links to " + ", ".join(dict.fromkeys(missing)) + ", which is not there"
        return ""

    return ""


def undefined_names(tree: ast.AST) -> str:
    """Names a Python file uses and never defines, or "" if there are none.

    A script that parses can still fail on its first line of real work: the
    usual fault in a small model's Python is `os.path.join(...)` with no
    `import os`, or a call to a helper it meant to write and did not. Both
    are a name that is read somewhere and bound nowhere.

    Deliberately loose - a name counts as defined if it is bound *anywhere*
    in the file, whatever the scope - so this only reports what is certain
    to be a NameError, never something that merely looks odd.
    """
    import builtins

    bound = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__"}
    used: dict[str, int] = {}
    star_import = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                used.setdefault(node.id, node.lineno)
            else:
                bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    star_import = True
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.MatchAs) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchStar) and node.name:
            bound.add(node.name)
    if star_import:
        return ""  # anything could have come in with it
    missing = sorted(
        ((line, name) for name, line in used.items() if name not in bound)
    )
    if not missing:
        return ""
    line, name = missing[0]
    others = [n for _, n in missing[1:4]]
    also = f" (and {', '.join(others)})" if others else ""
    return f"line {line}: uses `{name}`{also}, which is never imported or defined"


# What to `pip install` when the import name is not the package name.
_PIP_NAMES = {
    "PIL": "Pillow", "cv2": "opencv-python", "bs4": "beautifulsoup4",
    "yaml": "PyYAML", "sklearn": "scikit-learn", "serial": "pyserial",
    "dotenv": "python-dotenv", "dateutil": "python-dateutil", "docx": "python-docx",
    "fitz": "PyMuPDF", "win32com": "pywin32", "win32api": "pywin32",
}


def missing_modules(tree: ast.AST, folder: Path | None = None) -> str:
    """Packages a script imports that are not installed here, or "".

    The first real Python script tested came back using Pillow, on a machine
    that does not have it: it parsed, Betto said so, and it would have died
    on its second line. Whether a package is installed is something she can
    simply look up - nothing is imported or run to find out.
    """
    wanted: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            wanted.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            wanted.add(node.module.split(".")[0])

    missing = []
    for name in sorted(wanted):
        if name in sys.stdlib_module_names:
            continue
        # A file or package sitting beside the script is its own module.
        if folder is not None and (
            (folder / f"{name}.py").is_file() or (folder / name).is_dir()
        ):
            continue
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError, AttributeError):
            found = False
        if not found:
            missing.append(name)
    if not missing:
        return ""
    packages = [_PIP_NAMES.get(name, name) for name in missing]
    needs = ", ".join(
        package if package == name else f"{package} (imported as {name})"
        for name, package in zip(missing, packages)
    )
    return (
        f"needs {needs}, which is not installed on this machine - "
        f"run `pip install {' '.join(packages)}` before it will start"
    )


def checkable(path: Path) -> bool:
    """Whether `check` actually looks at this kind of file."""
    suffix = Path(path).suffix.lower()
    if suffix in (".js", ".mjs"):
        return _node() is not None
    return suffix in (".py", ".json") + WEB_PAGE


# ── does this project need more work? ────────────────────────────────────
#
# `check` asks whether one file is well-formed. This asks whether the files
# work *together*, which is where a small model's websites actually fail:
# a button that calls a function nobody wrote, a script hunting for an
# element the page does not have, a page asking for `script.js` while the
# code sits next to it under another name. All of it is found by reading -
# nothing is run.

_HANDLER = re.compile(r"\bon[a-z]+\s*=\s*[\"']\s*(?:return\s+)?([A-Za-z_$][\w$]*)\s*\(", re.I)
_DEFINED = re.compile(
    r"\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("
    r"|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*="
    r"|\bwindow\.([A-Za-z_$][\w$]*)\s*=",
)
_ID_LOOKUP = re.compile(
    r"getElementById\(\s*[\"']([^\"']+)[\"']\s*\)"
    r"|querySelector(?:All)?\(\s*[\"']#([A-Za-z_][\w\-]*)[\"']\s*\)"
)
_ID_ATTR = re.compile(r"\bid\s*=\s*[\"']([^\"']+)[\"']", re.I)
_INLINE_SCRIPT = re.compile(r"<script\b(?![^>]*\bsrc\b)[^>]*>(.*?)</script>", re.I | re.S)
_SCRIPT_TAG = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"'#?]+)[\"'][^>]*>", re.I)
_PLACEHOLDER = re.compile(
    r"rest of (?:the |your )?(?:code|file|script|styles?|page|html|logic)"
    r"|(?:existing|previous|remaining|other) (?:code|styles?|functions?|content|logic) (?:here|goes here|stays|remains|unchanged)"
    r"|(?:your|add|put|insert) (?:code|logic|content|styles?|implementation) (?:goes )?here"
    r"|(?:same|unchanged) as (?:before|above)"
    r"|\.\.\.\s*(?:\(|rest|more|etc|existing|unchanged|same)",
    re.I,
)
_BROWSER_GLOBALS = {
    "alert", "confirm", "prompt", "print", "open", "close", "focus", "blur",
    "history", "location", "console", "event", "this", "void", "if",
}


def has_placeholder(text: str) -> int:
    """The line number of a "rest of the code here" style placeholder, or 0."""
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        comment = stripped.startswith(("//", "/*", "*", "#", "<!--")) or stripped in ("...", "…")
        if comment and (_PLACEHOLDER.search(stripped) or stripped in ("...", "…", "// ...", "/* ... */", "# ...")):
            return number
    return 0


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def review_project(project: "Project") -> list[str]:
    """What is still wrong with a project, in plain sentences.

    The list is what Betto tells him, and it is also what she is handed
    when asked to fix the project - a model told "it doesn't work" with no
    idea why simply writes the same code again, which is exactly what
    happened the first time.
    """
    findings: list[str] = []
    folder = project.path
    texts = {project.relative(f): _read(f.path) for f in project.files}
    pages = {n: t for n, t in texts.items() if n.lower().endswith(WEB_PAGE)}
    scripts = {n: t for n, t in texts.items() if n.lower().endswith((".js", ".mjs"))}
    styles = {n: t for n, t in texts.items() if n.lower().endswith((".css", ".scss"))}

    for written in project.files:
        problem = check(written.path) if checkable(written.path) else ""
        if problem:
            findings.append(f"{project.relative(written)}: {problem}.")

    linked: set[str] = set()
    for name, html in pages.items():
        base = (folder / name).parent
        local_scripts = []
        for reference in _SCRIPT_SRC.findall(html) + _STYLESHEET.findall(html):
            if _local(reference):
                try:
                    linked.add((base / reference).resolve().relative_to(folder).as_posix())
                except ValueError:
                    pass
        for reference in _SCRIPT_SRC.findall(html):
            if _local(reference):
                try:
                    local_scripts.append(
                        (base / reference).resolve().relative_to(folder).as_posix()
                    )
                except ValueError:
                    pass

        code = "\n".join(_INLINE_SCRIPT.findall(html))
        code += "\n".join(scripts.get(s, "") for s in local_scripts)
        defined = {n for groups in _DEFINED.findall(code) for n in groups if n}
        called = dict.fromkeys(
            h for h in _HANDLER.findall(html) if h not in _BROWSER_GLOBALS
        )
        missing = [h for h in called if h not in defined]
        if missing:
            calls = ", ".join(f"{h}()" for h in missing[:6])
            findings.append(
                f"{name} has buttons that call {calls}, and no script the page "
                "loads defines "
                + ("it." if len(missing) == 1 else "them.")
            )

        ids = set(_ID_ATTR.findall(html))
        for script in local_scripts:
            source = scripts.get(script, "")
            wanted = dict.fromkeys(a or b for a, b in _ID_LOOKUP.findall(source))
            # An id the script assigns itself is one it creates, not one it
            # expects to find.
            absent = [
                i for i in wanted
                if i not in ids and not re.search(rf"\.id\s*=\s*[\"']{re.escape(i)}[\"']", source)
            ]
            if absent:
                findings.append(
                    f"{script} looks for "
                    + ", ".join(f"#{i}" for i in absent[:6])
                    + f", which {name} does not have."
                )

        head = re.search(r"<head\b.*?</head>", html, re.I | re.S)
        if head:
            for tag in _SCRIPT_TAG.finditer(head.group(0)):
                whole = tag.group(0).lower()
                if _local(tag.group(1)) and not re.search(r"\b(defer|async)\b|type\s*=\s*[\"']module", whole):
                    findings.append(
                        f"{name} loads {tag.group(1)} in the head without `defer`, "
                        "so it runs before the page exists."
                    )

        if not _STYLESHEET.search(html) and "<style" not in html.lower():
            findings.append(f"{name} has no styles at all.")

    if pages:
        for name in list(scripts) + list(styles):
            if name not in linked:
                findings.append(f"{name} is not loaded by any page, so it does nothing.")

    for name, text in styles.items():
        if not re.sub(r"/\*.*?\*/", "", text, flags=re.S).strip():
            findings.append(f"{name} is empty.")

    for name, text in texts.items():
        line = has_placeholder(text)
        if line:
            findings.append(f"{name} still has a placeholder on line {line} where code should be.")

    return list(dict.fromkeys(findings))


# ── finding the project he means ─────────────────────────────────────────


def projects() -> list["Project"]:
    """Every project folder in the workspace, newest first."""
    found = []
    try:
        for path in workspace().iterdir():
            if path.is_dir() and not path.name.startswith("."):
                project = load_project(path)
                if project is not None:
                    newest = max(f.path.stat().st_mtime for f in project.files)
                    found.append((newest, project))
    except OSError:
        return []
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [project for _, project in found]


_WORD = re.compile(r"[a-z0-9]{3,}")
_VAGUE = {
    "the", "this", "that", "site", "website", "page", "file", "files", "code",
    "project", "folder", "work", "works", "working", "fully", "does", "doesnt",
    "dosent", "donsent", "dont", "not", "fix", "make", "add", "please", "with",
    "and", "for", "more", "needs", "need", "some", "still", "now", "can", "you",
    "html", "css", "javascript", "script", "style", "index", "app", "web",
}


def _alike(a: str, b: str) -> bool:
    """Whether two words are the same thing, give or take an ending.

    "calculator" has to find `calc-site`, and "calculater" - which is how it
    was actually typed - has to find `calculator.html`.
    """
    if a == b:
        return True
    shared = 0
    for x, y in zip(a, b):
        if x != y:
            break
        shared += 1
    return shared >= 4 and shared >= min(len(a), len(b)) - 2


def find_project(text: str, candidates: list["Project"] | None = None) -> "Project | None":
    """The project a message is about, by name, file name or page title."""
    words = [w for w in _WORD.findall(text.lower()) if w not in _VAGUE]
    if not words:
        return None
    best, best_score = None, 0
    for project in (projects() if candidates is None else candidates):
        names = set(_WORD.findall(project.name.lower()))
        for written in project.files:
            names.update(_WORD.findall(written.path.stem.lower()))
            if written.path.suffix.lower() in WEB_PAGE:
                title = _TITLE.search(_read(written.path))
                if title:
                    names.update(_WORD.findall(title.group(1).lower()))
        names -= _VAGUE
        # An exact word outranks a near one, and the folder's own name said
        # outright outranks both. With `calc-site` and `calculator` side by
        # side, "the calc site" has to mean the first; scoring every near
        # match the same sent it to whichever was newer.
        score = sum(
            3 if w in names else 1
            for w in words
            if any(_alike(w, n) for n in names)
        )
        spoken = re.sub(r"[^a-z0-9]+", " ", text.lower())
        if re.sub(r"[^a-z0-9]+", " ", project.name.lower()).strip() in spoken:
            score += 5
        if score > best_score:
            best, best_score = project, score
    return best


def find_loose(text: str) -> "Project | None":
    """A single file in the workspace that a message is about.

    "The rename script needs more work" is about one file, not a folder.
    It comes back wrapped as a one-file project so the same machinery -
    read it, check it, rewrite it, keep the old one - applies unchanged.
    """
    words = [w for w in _WORD.findall(text.lower()) if w not in _VAGUE]
    if not words:
        return None
    root = workspace()
    best, best_score = None, 0
    try:
        loose = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED]
    except OSError:
        return None
    for path in sorted(loose, key=lambda p: p.stat().st_mtime, reverse=True):
        names = set(_WORD.findall(path.stem.lower())) - _VAGUE
        score = sum(3 if w in names else 1 for w in words if any(_alike(w, n) for n in names))
        if path.name.lower() in text.lower():
            score += 5
        if score > best_score:
            best, best_score = path, score
    if best is None:
        return None
    return Project(root, [WrittenFile(best)])


def is_loose(project: "Project") -> bool:
    """Whether this "project" is really one file sitting in the workspace."""
    return len(project.files) == 1 and project.path.resolve() == workspace()


# ── changing a project that already exists ───────────────────────────────

HISTORY = ".history"


def history_name(project: "Project") -> str:
    """The folder under .history that a project's old versions go in."""
    return "loose files" if is_loose(project) else project.name


def _backup(project: "Project", relative: str, stamp: str) -> Path | None:
    """Copy a file aside before it is replaced. Returns where it went."""
    source = project.path / relative
    target = workspace() / HISTORY / history_name(project) / stamp / relative
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    except OSError:
        return None
    return target


@dataclass
class Update:
    """What happened when new versions of a project's files were applied."""

    project: "Project"
    changed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)   # with the reason
    history: Path | None = None


def _match_existing(candidate: "Candidate", project: "Project") -> str:
    """Which file in the project an unnamed block is a new version of."""
    suffix = LANGUAGES.get(candidate.language.lower(), "")
    if not suffix:
        return ""
    same = [n for n in project.listing if n.lower().endswith(suffix)]
    if suffix == ".html":
        same = [n for n in project.listing if n.lower().endswith(WEB_PAGE)]
    return same[0] if len(same) == 1 else ""


def update_project(project: "Project", candidates: list["Candidate"]) -> Update:
    """Replace files in an existing project with new versions.

    This is the one place Betto overwrites, so it is the most careful. The
    previous version of every file is copied to `Betto files/.history/`
    first. A block is refused - and the file on disk left alone - if it
    carries a "rest of the code here" placeholder, or is a fraction of the
    size of what it would replace: those are a model summarising a file, and
    writing one over the real thing would destroy it.
    """
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    result = Update(project)
    folder = project.path.resolve()
    if not is_ours(folder):
        raise FileRefused("That project isn't in Betto's workspace.")

    for candidate in candidates:
        name = candidate.name if candidate.named_by_model else _match_existing(candidate, project)
        if not name:
            result.skipped.append(
                f"a {candidate.language or 'code'} block, because I could not "
                "tell which file it was for"
            )
            continue
        default = LANGUAGES.get(candidate.language.lower(), ".txt")
        try:
            relative = safe_relative(name, default)
        except FileRefused as refusal:
            result.skipped.append(str(refusal))
            continue

        # A name that differs only by folder from an existing file means
        # that file: `index.html` for `pages/index.html` and so on.
        if not (folder / relative).exists():
            same_name = [n for n in project.listing if n.rsplit("/", 1)[-1] == relative.rsplit("/", 1)[-1]]
            if len(same_name) == 1:
                relative = same_name[0]

        target = (folder / relative).resolve()
        if folder not in target.parents:
            result.skipped.append(f"{relative}, which would land outside the project")
            continue

        data = candidate.content if candidate.content.endswith("\n") else candidate.content + "\n"
        if len(data.encode("utf-8")) > MAX_BYTES:
            result.skipped.append(f"{relative}, which is over the size limit")
            continue
        line = has_placeholder(data)
        if line:
            result.skipped.append(
                f"{relative}, because line {line} of the new version is a "
                "placeholder rather than code"
            )
            continue

        if target.exists():
            old = _read(target)
            if old == data:
                result.unchanged.append(relative)
                continue
            if len(old) > 400 and len(data) < len(old) * 0.35:
                result.skipped.append(
                    f"{relative}, because the new version is a third the size "
                    "of the old one and looks like a summary of it"
                )
                continue
            saved = _backup(project, relative, stamp)
            if saved is None:
                result.skipped.append(f"{relative}, because I could not keep a copy of the old one")
                continue
            result.history = saved.parents[len(Path(relative).parts) - 1]
            target.write_text(data, encoding="utf-8", newline="\n")
            result.changed.append(relative)
        else:
            if len(project.listing) + len(result.added) >= MAX_PROJECT_FILES:
                result.skipped.append(f"{relative}, because the project is full")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data, encoding="utf-8", newline="\n")
            result.added.append(relative)

    if is_loose(project):
        # Reloading the folder would sweep in everything else in the
        # workspace; this "project" is the one file and stays that way.
        result.project = Project(folder, [WrittenFile(project.files[0].path)])
    else:
        result.project = load_project(folder) or project
    return result


def repair_links(project: "Project") -> list[str]:
    """Fix the faults that need no thought: names and links that disagree.

    If a page asks for `script.js`, that file is missing, and exactly one
    script in the folder is loaded by nothing, they are the same file under
    two names - which is precisely how the calculator came to do nothing.
    The file is renamed to what the page asks for. A script or stylesheet
    that no page loads at all is linked into the page. Nothing is deleted,
    and every page touched is copied to the history folder first.
    """
    notes: list[str] = []
    folder = project.path.resolve()
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    texts = {project.relative(f): _read(f.path) for f in project.files}
    pages = [n for n in texts if n.lower().endswith(WEB_PAGE)]
    if not pages:
        return notes

    def loaded_by_pages() -> set[str]:
        seen: set[str] = set()
        for page in pages:
            html = _read(folder / page)
            for reference in _SCRIPT_SRC.findall(html) + _STYLESHEET.findall(html):
                if _local(reference):
                    try:
                        seen.add(((folder / page).parent / reference).resolve()
                                 .relative_to(folder).as_posix())
                    except ValueError:
                        pass
        return seen

    for pattern, suffixes in ((_SCRIPT_SRC, (".js", ".mjs")), (_STYLESHEET, (".css",))):
        on_disk = [
            p.relative_to(folder).as_posix() for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix.lower() in suffixes
            and not any(part in _SKIP_DIRS or part.startswith(".") for part in p.relative_to(folder).parts)
        ]
        loaded = loaded_by_pages()
        wanted_missing = [r for r in loaded if r.lower().endswith(suffixes) and not (folder / r).exists()]
        orphans = [n for n in on_disk if n not in loaded]
        if len(wanted_missing) == 1 and len(orphans) == 1:
            target = folder / wanted_missing[0]
            target.parent.mkdir(parents=True, exist_ok=True)
            (folder / orphans[0]).rename(target)
            notes.append(f"renamed {orphans[0]} to {wanted_missing[0]}, which is what the page asks for")
            orphans = []

        if orphans and len(pages) == 1:
            page = folder / pages[0]
            html = _read(page)
            for name in orphans:
                reference = os.path.relpath(folder / name, page.parent).replace("\\", "/")
                if pattern is _STYLESHEET:
                    updated = _inject(html, f'<link rel="stylesheet" href="{reference}">', "head")
                else:
                    updated = _inject(html, f'<script src="{reference}" defer></script>', "body") \
                        or _inject(html, f'<script src="{reference}" defer></script>', "head")
                if updated is not None:
                    if _backup(project, pages[0], stamp) is None:
                        continue
                    html = updated
                    page.write_text(html, encoding="utf-8", newline="\n")
                    notes.append(f"linked {name} into {pages[0]}")

    return notes


# Files Betto writes

Ask for a script, a note or any other file and Betto writes it, then shows a
card you can open from.

    write a python script that renames every photo in a folder
    write me a note about servo motors
    save that as config.json

## Where things go

| What | Where |
|---|---|
| Markdown notes | `Desktop/BettoVault/Inbox/` |
| Everything else | `Desktop/Betto files/` |

Both are in `config.py` (`notes_dir`, `files_dir`). Set them to `None` and
Betto works the Desktop out for itself, OneDrive redirection included. Set
`write_files = False` to switch the whole feature off.

## What it will not do

**It will not write an executable.** No `.bat`, `.ps1`, `.exe`, `.vbs`, `.cmd`
or similar. A batch file sitting in a folder is a thing you double-click six
months later having forgotten where it came from, and this one would have been
written by a 4B model. Betto says so instead, and the content is still in the
reply if you want to save it yourself.

**It will not open a file by double-click semantics.** On Windows the default
action for `.py` and `.js` is to *run* them, so `os.startfile` on something a
model just wrote would turn "show me what you made" into executing it. Open
uses your editor - VS Code if it is on `PATH`, else Notepad, or whatever
`config.editor` names. Folder just selects the file in Explorer.

**It will not choose its own folder.** A filename from the model is reduced to
its last component, stripped of anything illegal, checked against Windows
device names (`CON`, `NUL`, `LPT1`...), given an extension from an allowlist,
and resolved back under the workspace before anything is written. Directory
parts are dropped rather than honoured, so traversal is not a case to detect.

**It will not overwrite.** A second `notes.md` becomes `notes-2.md`.

**It will not write a half-finished file.** The write happens after the reply
finishes, so pressing Stop leaves nothing behind.

## When it writes

The regex fast path decides, not the model - the same rule as tasks and
memory. "write a python script", "save this as x.json", "make me a note about
servos" all route to the file intent. "write a function to reverse a list"
does not: that is a question, not a request for a file.

Every code block also has a **Save** button, so anything Betto said earlier
can become a file without asking again.

A note request gets a writing model rather than a coding one, and if the model
answers with prose instead of a fenced block - which is the reasonable thing
to do when asked for a note - the reply itself becomes the note.

## From the terminal

    /files          list what has been written
    /open 2         open one of them in your editor
    /write name.py  save the last code block

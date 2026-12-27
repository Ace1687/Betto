# Files Betto writes

Ask for a script, a note or any other file and Betto writes it, then shows a
card you can open from.

    write a python script that renames every photo in a folder
    write me a note about servo motors
    save that as config.json
    make me a website about the planets

## Websites and other projects

Ask for a website and you get a **folder**, not a wall of code:

    Desktop/Betto files/planets-website/
        index.html
        style.css
        script.js

- **One folder per project**, named for what you asked for. The model's own
  choice of name wins if it gives one; otherwise "a website about pianos"
  becomes `pianos-website`. A second one never merges into the first - it
  becomes `pianos-website-2`.
- **The files are made to agree with each other before they are written.** A
  page that asks for `style.css` when the stylesheet was saved as
  `styles.css` opens unstyled, and looks fine in the transcript. So the page
  is treated as the truth: a mismatched file is renamed to what the page
  asks for, unnamed blocks take the names it links, and anything written but
  never linked is linked. Betto says so when she does any of this.
- **Subfolders work** (`css/style.css`, `js/app.js`), two levels deep.
- **Anything with more than one code file gets a folder**, not only websites:
  two Python scripts in one reply are a project too.

The card under the reply has three buttons:

| | |
|---|---|
| **Preview** | Opens `index.html` in your browser |
| **Open** | Opens the whole folder in VS Code, so the file tree is there |
| **Folder** | Shows it in Explorer |

## Changing a project that already exists

    the calculator doesn't work
    add a plus button to the calculator
    this needs more work
    fix it

Any of those, said about a project, makes Betto **work on the files on disk**
rather than answer from memory:

1. **She finds the project** - by its name, a file's name or the page's title,
   however you spelt it. "It" and "the site" mean the one she touched last.
2. **She reads it and checks it** (see below).
3. **She fixes what needs no thought herself.** If the page asks for
   `script.js` and the code is sitting beside it as `snippet.js`, she renames
   it. If that was the whole fault she stops there and says so - no model, no
   ten-minute wait.
4. **Otherwise the coding model is sent the real files and the list of
   faults**, and writes back the files it changed.
5. **The new versions replace the old ones**, which are kept in
   `Betto files/.history/<project>/<date and time>/`.

She will not write a new version over a file if it contains a "rest of the
code here" placeholder, is a third the size of what it replaces, or arrived
cut off. Those are a model summarising a file, and the file on disk is worth
more than the summary. She says which files she left alone and why.

## Putting loose code into a folder

    put them into a folder
    put those files into one folder called calc site

If code came back in the chat rather than as files, this makes the folder out
of it on the spot - no model involved. Any reply holding more than one block
also has a **Save as folder** button under it. Either way the blocks are named
from the labels above them (`### JavaScript (script.js)`) and linked, so the
page and its script agree - saving them one at a time is how a page asking
for `script.js` ended up beside a file called `snippet.js`.

## She checks what she wrote

Every project is read back as soon as it is written, and again whenever you
ask her to work on it. She looks for the things that actually stop a site
working:

- a button that calls a function no script defines
- a script that looks up an element the page does not have
- a page that links a file which is not there
- a script or stylesheet that no page loads
- a script loaded before the page exists (no `defer`)
- an empty stylesheet, or a "rest of the code here" left in a file

If she finds any, the reply ends with **This still needs work** and the list,
and "fix it" sets her on them.

After writing, Betto parses the result and tells you what she found:

| File | Checked with |
|---|---|
| `.py` | Python's own parser |
| `.js` | Node's parser (`node --check`), when Node is installed |
| `.json` | Python's JSON parser |
| `.html` | every local `href` and `src` is looked up on disk |

Parsing only - nothing is run. "Checked: it parses" means the file is
well-formed, not that it is correct; a small model does not always manage
even that, and you should hear about it from her rather than from the
browser console. If the reply ran out of room mid-file, she says which file
is incomplete instead of saving a truncated one in silence.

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
uses your editor - VS Code if it is installed, else Notepad, or whatever
`config.editor` names. Folder just selects the file in Explorer.

The one exception is **Preview**, for `.html` only, and only when you press
it. A browser runs a page inside a sandbox that cannot touch your files, so
looking at a page is not the same act as running a script.

**It will not choose its own folder.** A filename from the model is reduced to
its last component, stripped of anything illegal, checked against Windows
device names (`CON`, `NUL`, `LPT1`...), given an extension from an allowlist,
and resolved back under the workspace before anything is written. Directory
parts are dropped rather than honoured, so traversal is not a case to detect.
Inside a project a subfolder is allowed, but each part of it goes through the
same cleaning - there is no way to spell `..`, a drive letter or an absolute
path - and the result is still checked to be inside the project.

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

    the calculator doesn't work      she works on the project, as above
    put them into a folder           likewise

    /files          list what has been written, projects included
    /open 2         open one of them in your editor
    /preview 2      show a page or a website in your browser
    /write name.py  save the last code block

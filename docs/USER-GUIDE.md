<p align="center"><img src="../assets/betto-logo.png" width="420" alt="Betto"></p>

# Betto: user guide

A personal assistant that runs entirely on this machine. No cloud, no API
keys, no account. It talks to models served by [Ollama](https://ollama.com),
picks one per message, remembers what you tell it, keeps a to-do list, writes
files, and knows what it did and where.

Version 2.3.0.

## Start it

Double-click **Betto v2** on the Desktop. Or:

    python app.py        the desktop app
    python main.py       the same assistant in a terminal

Betto starts Ollama herself if it isn't already running.

First time on a new machine:

    pip install -r requirements.txt
    ollama pull qwen3.5:4b-q4_K_M
    ollama pull qwen3.5:0.8b-q8_0
    ollama pull qwen2.5-coder:7b
    python tools/make_shortcut.py

## What to say

| You say | What happens |
|---|---|
| anything | She answers, with the model that suits the question |
| `write a python script that …` | Writes it to **Desktop/Betto files**, checks it parses, and shows a card to open it |
| `make me a website about …` | Makes a folder with `index.html`, `style.css` and `script.js`, linked and checked, with Preview and Open buttons |
| `the calculator doesn't work` · `add a plus button to it` · `fix it` | Reads the project on disk, checks it, fixes it in place and keeps the old version |
| `put them into a folder` | Turns code that came back in the chat into a linked folder, without the model |
| `write me a note about …` | Writes Markdown to the vault's **Inbox** |
| `add task …` · `list tasks` · `done 3` · `do task 3` | The to-do list. "Do" carries the task out if it is something she can do |
| `remember …` · `what do you remember about …` · `forget 2` | Facts about you |
| `search for …` | Looks it up and summarises, with links to the sources |
| `where did you put that script?` | Answers from her own record of what she did |
| `/run <command>` | Runs a shell command — only ever when you type `/run` |

## Keys

| | |
|---|---|
| Enter | Send |
| Shift+Enter | New line |
| Esc | Stop the reply |
| Ctrl+N | New conversation |
| Ctrl+S | Save the conversation as a note |
| Ctrl+R | Answer the last message again |
| Ctrl+B | Show or hide the side panel |
| Ctrl+D | Light or dark |
| Ctrl+K | Jump to the message box |
| Tab, Enter | Move through and open conversations and files |

## Where things are kept

Everything Betto stores is in one folder, `~/.betto`:

    settings.json   theme, model, window size — safe to edit or delete
    chats.db        conversations
    memory.db       facts you asked her to remember
    tasks.db        the to-do list
    journal.db      what she did, and where
    logs/betto.log  what went wrong, if something did
    backups/        a copy of a database, taken before its layout changes

Delete any one of them to start that part over; nothing else depends on it.
Files she writes go to `Desktop/Betto files` and notes to the vault's
`Inbox` — never anywhere else, and never over an existing file.

## The icon

The logo is drawn in code (`ui/brand.py`) rather than loaded from a picture,
so it is sharp at every size and works on the dark theme. To rebuild the icon
files after changing it:

    python tools/make_icon.py
    python tools/make_shortcut.py

## More

- [REVIEW.md](../REVIEW.md) — the code and bug review behind 2.1.0
- [FILES.md](../FILES.md) — files, website projects, and why writing them is safe
- [MEMORY.md](../MEMORY.md) — memory, journal and chats, and how they differ
- [CODING.md](../CODING.md) — teaching her your house style for each language
- [TESTING.md](../TESTING.md) — running the tests

## Layout

    app.py, main.py     the two front doors: window and terminal
    config.py           defaults      settings.py   what you changed
    brains/             engine (shared by both front-ends), router, model choice
    memory/ tasks/      the stores    journal.py    her record of her actions
    db.py               one locked connection per store, versioned schemas
    files.py            writing and opening files, safely
    ui/                 the window: theme, brand, widgets, motion
    coding/             house rules per language — yours to edit
    tools/              the shell tool, and the icon and shortcut builders
    tests/              unit tests and GUI smoke tests

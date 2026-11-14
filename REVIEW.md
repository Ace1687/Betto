# Code and bug review — Betto 2.1.0

15 November 2026. Every file in the project was read; each suspected bug was
reproduced against the code as it stood before anything was changed. What
follows is what was found, where, and what was done about it. Things found
and deliberately left alone are at the end.

Each fix has a test that names the bug: `tests/test_product.py` for logic,
`tests/smoke_product.py` for anything that needs the real window.

## Serious

**1. The Send button did nothing.** `ui/app.py`. Only Enter sent a message.
Qt's `clicked` signal carries a `checked` argument, so the button called
`on_send(False)`; the text became `False`, the empty-message check returned,
and nothing happened. This was my regression from the 11 November UI pass,
when `on_send` gained an optional argument for the example cards. The smoke
tests called `on_send()` directly and never clicked the button, which is why
it went unnoticed. Fixed by connecting through a lambda and by treating any
non-string argument as "read the composer". The smoke test now clicks.

**2. Toggling the theme twice quickly crashed the app.** `ui/motion.py`.
Each fade attaches an opacity effect to a widget, and attaching a second one
deletes the first. The first animation then wrote to a deleted object on its
next frame: 17 `RuntimeError`s in a quarter of a second, and PyQt aborts the
process on an uncaught exception. The same could happen to any widget faded
twice (the scroll button, for one). Now one fade per widget: a new one stops
and detaches the old one first, and every access to the effect is guarded.

**3. Any uncaught error killed the app, silently.** There was no log and no
exception hook, so PyQt's default applied — abort, no message, and under
`pythonw` no console to print to either. New `applog.py`: a rotating log at
`~/.betto/logs/betto.log` and a hook that logs the error and shows one line
in the window instead of dying.

**4. A full sidebar made the window taller than the screen.** `ui/app.py`.
The chat, task, memory and file lists sat directly in the side panel, so its
minimum height was the sum of every row. With a dozen conversations and some
tasks the *window's* minimum height was 1792px. The lists now scroll;
minimum height is 315px.

**5. Betto reported doing things she had not done.** `brains/engine.py`,
`tasks/manager.py`, `memory/store.py`. "done 99" answered "Task 99 marked
done" and "forget 99" answered "Memory 99 deleted" whether or not they
existed — the stores returned nothing, so the engine could not tell. They
now return whether a row was touched, and the reply names the task or says
there isn't one.

## Wrong behaviour

**6. File cards leaked into the next conversation.** `ui/app.py`. Starting or
opening a chat removed message rows but not file cards, so the card for a
script written in one conversation stayed at the top of the next.

**7. "(empty response)" after pressing Stop.** `ui/app.py`. Stopping before
the first word arrived was reported as the model returning nothing.

**8. Reopened conversations showed the wrong times.** `ui/widgets.py`. Every
message was stamped with the moment the widget was built, so last week's
conversation claimed to have happened just now. Times now come from the
database, with the date for anything not from today.

**9. Retry on the wrong messages.** `ui/widgets.py`, `ui/app.py`. Every reply
had a Retry, but it can only re-answer the *last* message — so on an earlier
reply it regenerated something else, and on a built-in reply ("Added task 4")
it ran the command again and added the task twice. Retry now appears only on
a model's reply to the last message.

**10. Hovering shuffled the transcript.** `ui/widgets.py`. The footer under
each message appeared on hover and took up 16px when it did, so moving the
pointer down a conversation made every row grow and shrink in turn. The
footer now keeps its space while hidden.

**11. Inline code rendered as plain text.** `ui/markdown.py`. The font list
contains double quotes and was placed inside a double-quoted `style`
attribute, which ended the attribute at the first quote. Inline code lost its
font, background and padding.

**12. Everyday words sent questions to the coding model.** `brains/coding.py`.
"can you sketch a plan for my week" was detected as C++, "how should I react
to this email" as JavaScript, "which site has the exam timetable" as HTML.
Each one cold-loaded the largest model installed and attached a language's
house rules to an unrelated question. Ambiguous words (`sketch`, `react`,
`node`, `pip`, `js`…) now only count alongside something that is clearly
about code.

**13. A study program was treated as software.** `brains/router.py`. "make me
a revision program for biology" was routed to the file writer with the coding
model, which would have saved a script to the Desktop.

**14. Offline web search produced a confident summary of an error.**
`web/search.py`, `brains/engine.py`. A failed search came back as a fake
result titled "Search error", which was then given to the model to summarise.
Failure is now an exception, reported plainly, with no model call.

**15. "search for X" searched for "for X".** `brains/engine.py`. The pattern
tried `search` before `search for`.

**16. Searching chats for `%` matched everything.** `memory/chats.py`. `%` and
`_` went into `LIKE` unescaped.

**17. Memory search matched fragments.** `memory/store.py`. A substring test,
so "art" matched "start" and "exam" matched "example" — and each false match
is a fact handed to the model as relevant. Whole words now, allowing plurals.

**18. "please remember that…" stored the instruction too.**
`brains/engine.py`. Only a bare leading "remember" was stripped. The same
fact told twice was also stored twice.

**19. The status pill lied after some actions.** `ui/app.py`. Opening a file
set a 2.5s timer that reset the pill to "Ready" unconditionally — including
in the middle of a reply that started meanwhile, and when Ollama was offline.

**20. Offline was a dead end.** `ui/app.py`. The message said "start Ollama,
then reopen Betto", and nothing ever checked again. Betto now starts Ollama
herself on launch if it isn't running, keeps checking while it is
unreachable, and the status pill is a button that checks immediately.

**21. Nothing was remembered between runs.** Theme, model, side panel and
window size were all reset on every start. New `settings.py` keeps them in
`~/.betto/settings.json`.

## Accessibility and colour

**22. Three text colours failed the contrast the theme claimed.**
`ui/theme.py` stated every pair met WCAG AA; nothing checked it. Faint text
was 3.4:1, the start of your message bubble 3.7:1, and the "thinking" pill
2.2:1. All fixed, and `tests/test_product.py` now checks every pair in both
themes, so the comment is true and stays true.

**23. The sidebar could not be used from the keyboard.** Conversations,
suggestions and files only answered the mouse. They now take focus, show a
focus ring, and activate with Enter or Space.

**24. Deleting was one stray click away.** The bin sits beside the row you
were aiming for and deletion cannot be undone. It now takes two presses.

**25. A "Clear conversation" button that cleared nothing.** It started a new
chat and kept the old one. It is now labelled for what it does.

## Data

**26. Schemas could never change.** Every store ran `CREATE TABLE IF NOT
EXISTS`, which creates a table and can never alter one. Stores now carry
numbered migrations tracked in SQLite's `user_version`, each applied in a
transaction, with a copy of the database taken first (`~/.betto/backups/`).

**27. Multi-statement writes were not atomic.** Deleting a conversation was
two separate commits; a crash between them left an empty shell in the
sidebar. Now one transaction. Foreign keys are also switched on (SQLite
leaves them off per connection).

**28. Missing indexes, and one redundant one.** The conversation list, the
pending-task list and recent memories each sorted a full table scan. The
journal indexed its own primary key.

**29. The journal stated stale paths as fact.** If you moved or deleted a
file Betto wrote, she went on telling you it was there. Entries whose file
is gone now say so.

**30. Journal search crashed on one bad timestamp**, where the listing
tolerated it. Both go through one constructor now.

**31. Sidebar actions bypassed the journal.** A task ticked off with the
mouse was not recorded; the same task ticked off in words was.

## Smaller

- `/run` output was unbounded; a long listing went whole into the transcript,
  the database and the next prompt. Capped at 6,000 characters.
- The composer showed a stub of a scrollbar beside a single line of text.
- Two of the three first-run suggestions were the same request.
- The conversation list was only re-sorted on the first message of a chat.
- Dead code removed: `config.max_context`, `config.stream`,
  `Engine.route`, `Engine.is_streaming_intent`, `TaskManager.all_pending`,
  and the empty `voice/` package.
- `closeEvent` disconnected five of the worker's six signals.

## Found, and left alone

Said out loud rather than silently skipped:

- **Ids are reused.** SQLite gives a deleted row's id to the next row
  created. Fixing it means rebuilding each table with `AUTOINCREMENT`; nothing
  currently depends on ids being unique forever, so the risk of the rebuild
  outweighed the benefit.
- **`memories.tags` is written and never read.** Harmless; dropping a column
  is a table rebuild.
- **Timestamps are local time with no timezone.** Fine for one person on one
  machine. Would matter if data ever moved between machines.
- **`/run` uses `shell=True`.** By design — it is the explicit shell tool, and
  it only runs what you type after `/run`.
- **Module layout.** `db.py`, `journal.py` and `files.py` sit at the top level
  while `memory/` and `tasks/` are packages, and conversations live under
  `memory/`. Tidier as one `storage/` package, but it is a rename across
  every import and document for no change in behaviour. Not done; say if you
  want it.
- **Tests print `ResourceWarning: unclosed database`.** The stores are never
  closed in tests. Noise, not a leak in the app, which holds them for its
  lifetime.
- **No installer.** Betto still needs Python and `pip install`. A single
  `.exe` needs PyInstaller, which is a new package — your rule is to ask
  first, so: ask me and I'll do it.
- **Not touched outside the project:** the old v1 `Betto.bat` on the Desktop
  and `%USERPROFILE%\Desktop\Betto.lnk`.
- **Still to do, unchanged from before:** the provider interface (Claude and
  Ollama behind one `stream_chat`), and a repo map for questions about a real
  codebase.

# What Betto remembers

Three separate things, easily confused:

| | What it holds | Who puts it there |
|---|---|---|
| **Memory** | Facts about you | You, with "remember ..." |
| **Journal** | What she did, and where | Her, automatically |
| **Chats** | The conversation itself | Both |

## Memory — facts you told her

    remember my biology exam is worth 40 percent
    what do you remember about my exam?
    forget 3

Stored facts are searched on every message and the relevant ones are added to
her instructions, so she answers "how much is my biology exam worth?" without
you having to say `recall` first.

The search drops stopwords. Without that, "the" matched nearly every row and
she was handed a pile of irrelevant facts as though they mattered.

## Journal — what she did, and where

Every file written, note saved and task added is recorded with a timestamp and
a path. The five most recent go into her instructions each turn, which is what
makes this work:

    > write a python script that renames photos
    Saved rename-photos.py to your Betto files.

    ...several messages later...

    > where did you put that script?
    Just now I wrote rename-photos.py to
    %USERPROFILE%\Desktop\Betto files\rename-photos.py

Before this the only record was a sentence in a reply, and it fell out of the
context window a few turns later. She genuinely did not know.

`/did` lists it in the terminal. The **FILES** panel in the sidebar shows the
files specifically, and clicking one opens it.

Facts are deliberately left *out* of the journal briefing. They are already
retrieved by relevance, and repeating them there would put every fact you have
ever saved into every prompt — the exact thing the stopword filter exists to
prevent.

## Where it lives

`~/.betto/` — `memory.db`, `journal.db`, `tasks.db`, `chats.db`. Delete any of
them to start that part over; nothing else depends on them.

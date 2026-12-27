<p align="center"><img src="assets/betto-logo.png" width="360" alt="Betto logo"></p>

<h1 align="center">Betto</h1>

<p align="center"><b>A personal AI assistant that lives on my laptop, not in the cloud.</b><br>
Python · PyQt6 · local AI models via Ollama · SQLite · 314 automated tests</p>

---

## What is Betto? (the non-technical version)

Most AI assistants, like ChatGPT or Siri, send everything you say to a company's servers. Betto doesn't. She runs entirely on my own computer: no internet account, no subscription, and nothing I tell her leaves the machine.

I talk to her in a chat window, the same way you'd message a friend, and she can:

- **Answer questions.** She picks the right "brain" for each one on her own: a small, fast model for quick questions and a bigger one for harder questions or code.
- **Write working code and save it as real files.** If I ask for "a script that renames my photos", the file is on my desktop a few seconds later, already checked to make sure it runs.
- **Build small websites** with all the pages linked together, and **come back later to fix them** when I say "the calculator doesn't work".
- **Remember things** I ask her to, and **keep a to-do list**.
- **Keep a diary of her own actions**, so "where did you put that file?" gets a real answer.

<p align="center"><img src="docs/screenshots/welcome.png" width="720" alt="Betto's welcome screen"></p>

## Why I built it

It started as a project to learn from. I called it **Jarvis** back then, after Iron Man's assistant, and I built it by following TikTok and YouTube tutorials, mostly to see whether I could make a computer talk back to me. Over time I started pulling in code from GitHub projects, AI tools like Claude, and other sources, then working out how to make all the pieces fit together.

Eventually I found a real reason for it to exist: I wanted an assistant that actually knows *me* and my projects, that I fully understand and control, and that doesn't depend on a paid service that could shut down or change its prices. So I renamed it **Betto** and started treating it as a proper project instead of an experiment.

## How it grew

| Version | When | What changed |
|---|---|---|
| **Jarvis** | 2025 | Learning phase. One Python file built from tutorials: typed commands, saving notes, opening websites. |
| **Betto v1** | Apr 2026 | Renamed and rebuilt as a desktop app with voice activation (Ctrl+B or "Hey Betto") and tools for web search and writing files. It relied on paid online AI services. |
| **Betto v2** | Sep 2026 → now | Rewritten from scratch to run 100% locally, with a modern interface, memory, tasks, and an automated test suite. **This is the version in this repo.** |

The earlier versions were stepping stones and aren't published. Everything I learned from them went into this one.

<p align="center"><img src="docs/screenshots/writing-code.png" width="720" alt="Betto writing a Python script and saving it as a file"></p>

## What I'm proudest of

**She checks her own work.** Code that comes out of an AI model can be wrong or even unsafe, so Betto treats it with suspicion. She checks that a script actually parses before calling it done, checks that every link in a website points somewhere real, never overwrites an existing file, and will only run a system command if I type `/run` myself.

**Testing caught a mistake of my own.** In November 2026 one of my automated tests accidentally deleted a real file on my desktop instead of a fake one. I got the file back, then rebuilt the test setup so that every test runs in a throwaway folder and refuses to delete anything outside it. There's now a test whose only job is to make sure that can never happen again. I wrote it up in [TESTING.md](TESTING.md).

**A full code review.** Before version 2.1 I went through every file hunting for bugs, and I reproduced each one before fixing it. Some favourites: the Send button that did nothing, a crash from switching between light and dark mode too quickly, and Betto confidently saying "Task 99 marked done" when task 99 didn't exist. All of them are in [REVIEW.md](REVIEW.md), each with the test that now guards against it.

**Measuring instead of guessing.** Before choosing which AI models Betto uses, I timed three of them on my laptop. I found that the laptop's graphics chip was sitting completely unused, and that renaming two labels fixed my message-sorting model better than switching to a bigger one would have. The whole experiment is written up in plain language in [Can an ordinary laptop run its own AI?](docs/RESEARCH-ai-on-a-laptop.md)

<p align="center"><img src="docs/screenshots/building-a-website.png" width="720" alt="Betto building a small website project"></p>

## How I build

I design Betto, decide what she should do and how she should behave, test every version on my own machine, and track down what breaks. I write code myself and also work with AI coding assistants (mainly Claude) as pair programmers, and I'm open about that: knowing how to direct, check, and fix AI-written code is a big part of what this project taught me.

## What's next

- **Voice mode:** talk to Betto hands-free, but only when I call her by name.
- **Emotional awareness:** notice when I'm tired or stressed and adjust her tone, without overdoing it.
- **A physical body:** a small wheeled robot with a screen for a face, with Betto as its brain.

---

## For developers

**Requirements:** Windows, a recent Python 3 (developed on 3.14), and [Ollama](https://ollama.com). It runs on a regular laptop CPU, no graphics card needed.

```bash
pip install -r requirements.txt
ollama pull qwen3.5:4b-q4_K_M
ollama pull qwen3.5:0.8b-q8_0
ollama pull qwen2.5-coder:7b
python app.py        # desktop app
python main.py       # same assistant in a terminal
```

Run the tests (no real files are touched):

```bash
python -m unittest discover -s tests -t .
```

**Project layout**

```
app.py, main.py   the two ways in: desktop window and terminal
brains/           the engine, plus the router that picks a model per message
memory/ tasks/    what she remembers and the to-do list (SQLite)
journal.py        her record of what she did and where
files.py          writing files safely (model output is treated as untrusted)
ui/               the desktop interface: theme, animation, logo drawn in code
coding/           per-language style guides she follows when writing code
tests/            unit tests and tests that drive the real window
```

More detail: [User guide](docs/USER-GUIDE.md) · [Research note: AI on a laptop](docs/RESEARCH-ai-on-a-laptop.md) · [How file writing stays safe](FILES.md) · [Memory and journal](MEMORY.md) · [Coding style packs](CODING.md) · [Code review](REVIEW.md) · [Testing](TESTING.md)

## License

© 2025–2026 Abdulaziz Alhammadi. **All rights reserved.** You're welcome to read the code here, but please don't copy, reuse or redistribute it without asking me first. See [LICENSE](LICENSE). If you'd like to use part of it, open an issue and ask.

<p align="center"><sub>Built by <a href="https://github.com/Ace1687">Abdulaziz Alhammadi</a> · <a href="https://ace1687.github.io">ace1687.github.io</a></sub></p>

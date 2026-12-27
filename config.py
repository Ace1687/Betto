from dataclasses import dataclass
from pathlib import Path

VERSION = "2.3.0"

# Everything Betto keeps lives here, and nowhere else:
#
#   settings.json   choices that survive a restart (see settings.py)
#   chats.db        conversations and their messages
#   memory.db       facts you asked her to remember
#   tasks.db        the to-do list
#   journal.db      what she did, and where
#   logs/           betto.log, rotated
#   backups/        a copy of a database, taken before its schema changes
DATA_DIR = Path.home() / ".betto"

@dataclass
class Config:
    # Measured on this machine (CPU-only, see the note on num_thread below):
    #   llama3.2:1b        31.6 tok/s   fast, but refuses/fumbles real requests
    #   qwen3.5:4b-q4_K_M  10.8 tok/s   best balance — the default
    #   qwen2.5:7b          7.5 tok/s   noticeably sluggish to read
    model: str = "qwen3.5:4b-q4_K_M"
    ollama_url: str = "http://localhost:11434"
    data_dir: Path = DATA_DIR
    # Generous: on CPU-only inference a long answer (a full HTML page, say)
    # can take minutes. Streaming makes this a per-chunk limit, not a total.
    timeout: int = 600
    theme: str = "light"  # "light" | "dark"
    # None follows the operating system's own animation setting (on Windows,
    # Accessibility > Visual effects > Animation effects). True or False
    # overrides it.
    reduced_motion: bool | None = None

    # ── files Betto writes ───────────────────────────────────────────────
    # None lets files.py work them out: the real Desktop (OneDrive
    # redirection included) and the vault's Inbox. Markdown notes go to
    # notes_dir, everything else to files_dir.
    files_dir: Path | None = None
    notes_dir: Path | None = None
    # None picks VS Code if it is on PATH, else Notepad. Betto opens text
    # in an editor rather than by double-click semantics, because on
    # Windows the default action for .py and .js is to run them.
    editor: str | None = None
    write_files: bool = True
    # Sampling temperature when the reply is code or a file. Ollama's
    # default of 0.8 is tuned for conversation; for code it buys variety
    # nobody asked for and the occasional invented function. Lower is duller
    # and more often correct.
    code_temperature: float = 0.3
    # Context for the coding model. Changing a project means sending its
    # files *and* getting them back, which does not fit in 4096: the chess
    # site alone is about 2,500 tokens each way. Measured on this machine,
    # qwen2.5-coder:7b at 8192 costs 0.4 GB more than at 4096 and no speed.
    # Every request to the coding model uses this size, so Ollama never has
    # to reload it between a question and a file.
    code_num_ctx: int = 8192

    # ── look ─────────────────────────────────────────────────────────────
    # The lit background. 0 turns it off, 1 is the designed level; higher
    # gets gaudy and starts eating text contrast.
    glow: float = 1.0
    # Remembered between runs by settings.py. `window` is {w, h, x, y,
    # maximized}; None means "use the default size, let Windows place it".
    sidebar_open: bool = True
    window: dict | None = None

    # ── Ollama ───────────────────────────────────────────────────────────
    # Start `ollama serve` if it isn't answering, the way Betto.bat always
    # did. Set False if you run Ollama some other way and want it left alone.
    start_ollama: bool = True

    # ── runtime tuning for this machine ──────────────────────────────────
    # Core Ultra 5 125H, Arc iGPU, 15.5 GB shared RAM (no dedicated VRAM).
    #
    # num_ctx: context is the quietest RAM killer on a shared-memory iGPU —
    #   the KV cache grows with it. 4096 regardless of what a model card
    #   advertises.
    # keep_alive: unload after this idle period to give the RAM back.
    # num_thread: 4 P-cores only. This CPU is 4 P + 8 E + 2 LP-E = 18 logical,
    #   but llama.cpp syncs to the slowest thread, so including E-cores makes
    #   it slower, not faster. Only matters on a CPU fallback path.
    num_ctx: int = 4096
    keep_alive: str = "5m"
    num_thread: int = 4

    # think: qwen3.5 reasons before answering and puts that in a separate
    #   `thinking` field, which is not the reply and is never shown. Measured
    #   on this machine, "name one benefit of version control":
    #       think on   150s+ and 4518 characters of hidden reasoning,
    #                  still no visible token when the test gave up
    #       think off  6.6s, correct answer
    #   On a CPU-only 4B that trade is not close. Set True if a hard reasoning
    #   task is worth minutes of a blank screen.
    think: bool = False

    # ── routing ──────────────────────────────────────────────────────────
    # auto_model: let the router pick the model per task. Set False to pin
    #   whatever `model` says.
    # router_model: small and resident (keep_alive -1) so classification adds
    #   ~a second, not a cold load. Intent classification only — it never
    #   writes the reply.
    auto_model: bool = True
    use_llm_router: bool = True
    router_model: str = "qwen3.5:0.8b-q8_0"
    router_keep_alive: int = -1  # integer, not "-1": Ollama parses strings as durations
    router_timeout: int = 90     # covers a cold load of the router model
    system_prompt: str = (
        "You are Betto, Abdulaziz's personal assistant. He is a computing "
        "student who builds things: software, robotics, 3D printing.\n\n"
        "You can and should help with anything he asks, including writing "
        "full code — websites, HTML, CSS, JavaScript, Python, scripts, "
        "whole files. Never refuse a normal programming or writing request, "
        "and never say you are unable to help with building something. If a "
        "request is unclear, ask one short question instead of declining.\n\n"
        "When he asks for a file, a script or a note, you write the whole "
        "thing - no placeholders, no '...', no 'rest of the code here'.\n\n"
        "If a word looks misspelt, say what you take it to mean and answer "
        "that. If you do not recognise a term, say so - never invent a "
        "meaning for it.\n\n"
        "Write plainly and get to the point. Skip preamble like 'Certainly!' "
        "and skip closing offers of further help. Being brief means cutting "
        "filler, not cutting substance: when the answer is code or an "
        "explanation with real steps, give it in full."
    )

config = Config()

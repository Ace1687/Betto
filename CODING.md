# Teaching Betto to code

Two things make her better at a language. Neither is fine-tuning, because this
machine cannot fine-tune — see the bottom.

## 1. House rules she reads before writing

`coding/` holds one short Markdown file per language: Python, C++ (including
Arduino and ESP32), JavaScript, CSS, HTML. When a message looks like it is
about one of them, that file is added to her instructions for that turn.

This is not cosmetic. With `coding/python.md` loaded, asking for a file
renamer comes back using `pathlib` and type hints. Without it the same model
reaches for `os.path.join`.

**Edit them. That is the point.** If she keeps doing something you don't want,
add a line:

    coding/python.md
    - Never use print for errors. Use logging.

Changes take effect on the next message — no restart. `/languages` in the
terminal shows which packs are loaded and where they live.

Keep them short. Every line is injected into a 4096-token context and competes
with the conversation for room. Twenty lines per language is plenty.

## 2. The right model for the job

A message that names a language is routed to `qwen2.5-coder:7b`, even when the
classifier thought it was ordinary conversation — "what is wrong with main.py"
reads as chat and isn't.

That happens even when a smaller model is already warm, because the point of
sending a C++ question to a coding model is that the answer is different, not
that it arrives sooner.

## Why not actually fine-tune a model?

Because this machine can't, and saying otherwise would waste your time.

Fine-tuning needs a CUDA GPU and hours of it. This is a Core Ultra 5 with an
Arc iGPU that Ollama isn't using — `ollama ps` reports 100% CPU. A LoRA run on
15.5GB of shared memory is not a thing that finishes.

The other lever is a better model, and that one is already pulled.
`qwen2.5-coder:7b` is the strongest coding model that fits here. The next step
up, `qwen3-coder`, has no tag under **19GB** — its smallest build is larger
than this machine's entire shared memory.

So: prompting and retrieval. Less impressive than training, and it's the thing
that works today.

Sources for the model sizing:
[Ollama's qwen3-coder tags](https://ollama.com/library/qwen3-coder/tags),
[Best Local LLM for Coding (Tembo)](https://www.tembo.io/blog/best-local-llm-for-coding),
[Best Ollama Models by VRAM (morphllm)](https://www.morphllm.com/best-ollama-models).

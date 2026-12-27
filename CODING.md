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

## 3. Settings that suit code

- **A lower temperature.** Ollama's default of 0.8 is tuned for conversation.
  For code it buys variety nobody asked for; Betto asks for 0.3
  (`config.code_temperature`) whenever the reply is code or a file.
- **Room for the file.** When you ask for a file, 2,400 tokens of the window
  are held back for the reply and older conversation gives way. Before, only
  512 were held back, so a website asked for late in a long chat was cut off
  partway through.
- **A website gets all three packs** - HTML, CSS and JavaScript - instead of
  the usual two.

Measured on this machine with `qwen2.5-coder:7b` building a three-file
website:

| Context | Prompt | Reply | Time | Memory |
|---|---|---|---|---|
| 4096 | 965 tokens | 1,273 tokens | about 5 min | 5.1 GB |
| 8192 | 965 tokens | 806 tokens | about 3 min | 5.5 GB |

So an ordinary site needs about 2,200 tokens in all. Writing one fits in
4096 - but *changing* one does not: the files have to go in and come back
out, and the chess site alone is about 2,500 tokens each way. So the coding
model runs at 8192 (`config.code_num_ctx`), on every request, which costs
0.4 GB and nothing in speed. Conversation stays at 4096.

- **The coding model writes code, whatever is loaded.** A website asked for
  straight after a chat used to be written by the chat model, because it was
  warm. It is always `qwen2.5-coder:7b` now, and the first reply waits for it
  to load.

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

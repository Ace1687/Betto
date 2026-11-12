# Teaching Betto to code

One file per language. When a request looks like it is about a language,
the matching file is added to Betto's instructions for that turn.

**These are yours to edit.** If Betto keeps writing something the way you
don't want it, add a line here and it stops. That is the practical form of
"training" on this machine - see the note at the bottom.

Rules for editing:

- Keep each file short. It is injected into a 4096-token context alongside
  the conversation, so every line here is a line of chat history that does
  not fit. Twenty lines is plenty.
- Write rules, not essays. "Use pathlib, not os.path" works. A paragraph
  about why does not.
- Say what to do, not what to avoid, where you can. Small models follow a
  positive instruction more reliably than a prohibition.

## Why not actually fine-tune a model?

Because this machine cannot, and pretending otherwise would waste your time.
Fine-tuning needs a CUDA GPU and hours of it; this is a Core Ultra 5 with an
Arc iGPU that Ollama is not even using - inference runs on the CPU. A LoRA
run on 15.5GB of shared memory is not a thing that finishes.

The next best lever is the model itself, and that is already pulled:
`qwen2.5-coder:7b` is the strongest coding model that fits. The smallest
`qwen3-coder` tag is 19GB, which does not fit in 15.5GB of shared RAM.

So what is left is prompting and retrieval, which is what this folder is.
It is less impressive than training and it works today.

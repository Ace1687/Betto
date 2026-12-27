# Can an ordinary laptop run its own AI? A small experiment

*Research note by Abdulaziz Alhammadi · measurements taken 19 September 2026 · written up December 2026*

## The question
I wanted my assistant, Betto, to run with **no internet and no paid AI service**. Big AI models normally run on expensive graphics cards in data centres. My laptop is a normal student laptop with no separate graphics card. So the question was simple: **can it run an AI that's fast enough and smart enough to actually be useful?**

## My laptop
- **Processor:** Intel Core Ultra 5 125H (14 cores)
- **Graphics:** built into the processor (Intel Arc), no separate graphics card
- **Memory:** 15.5 GB, fast LPDDR5x (about 7,500 MT/s)

## How I measured
I ran three free AI models of different sizes through a tool called Ollama and measured how fast each one writes its answer, in **tokens per second**. A token is roughly three-quarters of a word. For comparison, most people read at about 5–7 tokens per second, so anything faster than that keeps up with your reading.

## Results

| Model | Size | Speed | What it felt like |
|---|---|---|---|
| Llama 3.2 | 1 billion parameters | **31.6 tokens/s** | Very fast, but often refused or fumbled real requests |
| Qwen 3.5 | 4 billion parameters | **10.8 tokens/s** | Faster than reading, and good answers. **I chose this as the default** |
| Qwen 2.5 | 7 billion parameters | **7.5 tokens/s** | Smarter, but noticeably slow to watch |

Loading the 4-billion model from scratch took **44 seconds** the first time.

**The trade-off is clear:** smaller models are faster but less capable. For a laptop, the sweet spot was the middle model.

## The surprising finding
When I checked what the computer was actually doing, the AI was running **100% on the main processor**. The built-in graphics chip, which is better suited to this kind of maths, was **doing nothing at all**. The software I was using only speeds up graphics chips from NVIDIA, AMD and Apple, not Intel's. So my laptop was running the AI with one hand tied behind its back, and nothing warned me.

## What I did with this
1. **Let Betto pick the model herself.** Instead of making me choose, a tiny, always-loaded AI (0.8 billion parameters) reads each message and decides what kind of task it is. Coding questions go to a coding model, harder questions to the 4B model, and quick ones to whatever is already loaded, because waiting 10–45 seconds to load a "better" model for a one-line answer makes things feel slower, not smarter.
2. **Fixed my classifier by changing words, not size.** My first version sorted only **6 out of 10** test messages correctly. The problem: I had labelled one category "task", and the model read that as "something to do" instead of "a to-do list item". Renaming the labels and adding ten examples brought it to **12 out of 12**, with zero broken outputs. I didn't need a bigger model. I needed clearer instructions.
3. **Used only the fast processor cores.** My processor has fast and slow cores. Using all of them actually made it *slower*, because the work waits for the slowest core. Limiting it to the 4 fast cores helped.

## Two bugs I hit (and what they taught me)
- A setting that should be the number `-1` was rejected when sent as the text `"-1"`. Small difference, total failure.
- The Qwen 3.5 model "thinks" before it answers. When I limited how long its replies could be, it spent the whole budget thinking and came back **empty**. Turning thinking off for the classifier fixed it.

## What's next (paused until after exams)
Install Intel's IPEX-LLM software so the graphics chip finally does the work, then measure again. My target: **more than 10 tokens per second sustained** with voice recognition and the app all running, using under 13 GB of memory.

## What I learned
- Measuring beats guessing: I assumed the graphics chip was helping, and it wasn't.
- Bigger isn't always better. The right-sized model, or simply clearer instructions, often wins.
- Real-world speed includes waiting time (loading), not just the headline number.

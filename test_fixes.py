"""Checks for the five fixes. No real model: the LLM layer is faked so the
history and memory logic is tested deterministically and in milliseconds.

Uses a throwaway data dir so it never touches ~/.betto.
"""
import sys, tempfile, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from config import config
config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-test-"))
config.use_llm_router = False          # no model call for routing either

from brains import llm
from brains.engine import Engine
from memory.store import keywords

ok = fail = 0
def check(label, got, want):
    global ok, fail
    if got == want:
        ok += 1; print(f"  PASS  {label}")
    else:
        fail += 1; print(f"  FAIL  {label}\n        got:  {got!r}\n        want: {want!r}")

# ---- fake stream ----------------------------------------------------
sent = {}
def fake_stream(messages, model=None, think=None):
    sent["messages"] = messages
    for t in ["Hello", " ", "there"]:
        yield t
llm.stream_chat = fake_stream

print("\n[1] /api/chat request shape")
import json, inspect
src = inspect.getsource(__import__("brains.llm", fromlist=["x"])._payload)
check("body carries messages, not a flat prompt", '"messages": messages' in src, True)
check("no prompt key left behind", '"prompt"' in src, False)

print("\n[3] recall is not mistaken for save")
e = Engine()
e.handle_memory("remember my exam is on the 14th")
before = len(e.memory.recent(50))
out = e.handle_memory("what do you remember about my exam?")
after = len(e.memory.recent(50))
check("memory count unchanged by a question", after, before)
check("the question answered with the fact", "14th" in out, True)
check("forget still beats save", "deleted" in e.handle_memory("forget 1"), True)
check("save still works", "Remembered" in e.handle_memory("remember I use a Bambu printer"), True)

print("\n[2] stopwords, and memory reaching the model")
check("stopwords stripped", keywords("what do you remember about my exam?"), ["exam"])
check("arabic survives", keywords("remember my name is \u0639\u0628\u062f\u0627\u0644\u0639\u0632\u064a\u0632"), ["name", "\u0639\u0628\u062f\u0627\u0644\u0639\u0632\u064a\u0632"])
check("all-stopword query matches nothing", e.memory.search("what is that"), [])

e2 = Engine()
e2.handle_memory("remember my biology exam is worth 40 percent")
list(e2.stream_chat("when is my biology exam?"))
sys_msg = sent["messages"][0]["content"]
check("relevant fact injected into system prompt", "40 percent" in sys_msg, True)
list(e2.stream_chat("explain what a servo is"))
check("irrelevant turn gets no memory block", "40 percent" in sent["messages"][0]["content"], False)
check("history[0] never mutated", "40 percent" in e2.history[0]["content"], False)

print("\n[5] history survives Stop and Retry")
e3 = Engine()
list(e3.stream_chat("first question"))
check("one user + one assistant recorded", [m["role"] for m in e3.history[1:]], ["user", "assistant"])

def dying_stream(messages, model=None, think=None):
    yield "partial"
    raise RuntimeError("connection dropped")
llm.stream_chat = dying_stream
try:
    list(e3.stream_chat("second question"))
except RuntimeError:
    pass
check("partial reply kept, no double user turn",
      [m["role"] for m in e3.history[1:]], ["user", "assistant", "user", "assistant"])

def empty_stream(messages, model=None, think=None):
    if False:
        yield ""
llm.stream_chat = empty_stream
n = len(e3.history)
list(e3.stream_chat("third question"))
check("empty reply drops the dangling user turn", len(e3.history), n)

llm.stream_chat = fake_stream
e4 = Engine()
gen = e4.stream_chat("a long question")
next(gen)                 # one token, then the user hits Stop
gen.close()
check("Stop mid-stream leaves user+assistant",
      [m["role"] for m in e4.history[1:]], ["user", "assistant"])
# now simulate Retry: UI pops assistant, then pops user
e4.history.pop(); e4.history.pop()
list(e4.stream_chat("a long question"))
check("Retry does not duplicate the prompt",
      [m["content"] for m in e4.history[1:] if m["role"] == "user"], ["a long question"])

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)

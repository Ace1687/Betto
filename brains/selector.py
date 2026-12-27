"""Pick the right model for the task, without thrashing.

Two things matter on this machine and they pull against each other:

  * A coder model answers a coding question better than a general one.
  * Loading a model that isn't resident costs 10-45s on CPU.

So the choice is cost-aware. A clear quality win (code) justifies a load;
a short throwaway question does not, and is answered by whatever is already
in memory. Without that rule, "smart routing" would make Betto feel slower
than leaving it on one model.
"""

from dataclasses import dataclass

from brains import llm
from config import config

# Task kinds the router can produce.
CODE = "code"
REASON = "reason"
QUICK = "quick"
GENERAL = "general"

KINDS = (CODE, REASON, QUICK, GENERAL)

# Preference order per kind, best first. Names are matched as prefixes so a
# tag variant (qwen2.5-coder:7b-instruct-q4_K_M) still matches.
#
# The router model is deliberately absent from every list. It classifies
# intent and nothing else — letting it answer would put the weakest model in
# the app in front of the user, and it is always resident, so a
# "prefer what's loaded" rule would otherwise pick it constantly.
PREFERENCES: dict[str, tuple[str, ...]] = {
    CODE: ("qwen2.5-coder", "qwen3.5:4b", "qwen2.5:7b", "llama3.1:8b"),
    REASON: ("qwen3.5:4b", "qwen2.5:7b", "llama3.1:8b", "gemma2:9b"),
    QUICK: ("llama3.2:1b", "qwen3.5:4b", "phi3"),
    GENERAL: ("qwen3.5:4b", "qwen2.5:7b", "llama3.1:8b", "mistral:7b"),
}

# Kinds where quality justifies waiting for a model to load.
WORTH_A_LOAD = (CODE, REASON)


@dataclass
class Choice:
    model: str
    kind: str
    reason: str
    loaded: bool


def _match(prefix: str, available: list[str]) -> str | None:
    for name in available:
        if name.startswith(prefix):
            return name
    return None


def choose(kind: str, fallback: str) -> Choice:
    """Best available model for `kind`, preferring one already in memory."""
    installed = llm.list_models()
    if not installed:
        return Choice(fallback, kind, "Ollama unreachable", False)

    # Never hand the user the classifier.
    resident = [m for m in llm.loaded_models() if m != config.router_model]
    ranked = PREFERENCES.get(kind, PREFERENCES[GENERAL])

    best = None
    for prefix in ranked:
        name = _match(prefix, installed)
        if name:
            best = best or name
            # For work where the model matters, only the *best* one is taken
            # on the strength of being loaded. This loop used to return the
            # first resident model anywhere in the list, so a website asked
            # for straight after a chat was written by the chat model - it
            # was warm, and it was second on the list. The header of this
            # file said code justifies a load; the code did not agree.
            if name in resident and (kind not in WORTH_A_LOAD or name == best):
                return Choice(name, kind, f"best for {kind}, already loaded", True)
            if kind in WORTH_A_LOAD:
                break

    if best is None:
        return Choice(fallback, kind, "no preferred model installed", fallback in resident)

    # Preferred model is not resident. For a throwaway question, answering now
    # with a loaded model beats a cold load.
    if kind not in WORTH_A_LOAD and resident:
        for name in resident:
            if name in installed:
                return Choice(name, kind, "resident model, avoids a cold load", True)

    return Choice(best, kind, f"best for {kind}, needs loading", False)

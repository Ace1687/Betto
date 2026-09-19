"""Intent handling shared by the CLI and the GUI.

Both front-ends drive the same Engine, so behaviour can't drift between them.
Nothing here touches the terminal or Qt — it returns text or yields tokens.
"""

import re
from dataclasses import dataclass
from typing import Iterator

from brains import llm, router, selector
from config import config
from memory.store import MemoryStore
from tasks.manager import TaskManager
from web.search import format_results, search


@dataclass
class Plan:
    """What Betto decided to do with a message, and with which brain."""

    intent: str
    kind: str
    model: str
    why: str          # why this model
    route_source: str  # "regex" | "model" | "fallback:..."
    preloaded: bool    # was the model already in memory

    @property
    def streams(self) -> bool:
        return self.intent in ("chat", "search")


class Engine:
    def __init__(self):
        self.memory = MemoryStore()
        self.tasks = TaskManager()
        self.history: list[dict] = [{"role": "system", "content": config.system_prompt}]

    # ── routing ──────────────────────────────────────────────────────────

    def plan(self, text: str) -> Plan:
        """Classify the message and pick the model to answer it with."""
        decision = router.classify(text)

        if not config.auto_model:
            return Plan(
                decision.intent, decision.kind, config.model,
                "pinned by you", decision.source, True,
            )

        choice = selector.choose(decision.kind, config.model)
        return Plan(
            decision.intent, decision.kind, choice.model,
            choice.reason, decision.source, choice.loaded,
        )

    def route(self, text: str) -> str:
        """Intent only — kept for the CLI and older callers."""
        return router.route(text)

    def is_streaming_intent(self, intent: str) -> bool:
        """Chat and search produce a model response; tasks and memory are instant."""
        return intent in ("chat", "search")

    # ── instant intents ──────────────────────────────────────────────────

    def handle_task(self, text: str) -> str:
        lower = text.lower()

        if any(k in lower for k in ("add", "create", "new")):
            title = re.sub(
                r"\b(add|create|new)\b.*?\btask\b", "", lower, flags=re.I
            ).strip()
            title = title or re.sub(r"\b(add|create|new)\b", "", lower).strip()
            if not title:
                return "Specify the task title."
            t = self.tasks.add(title)
            return f"Added [{t['id']}] {t['title']}"

        if any(k in lower for k in ("list", "show", "what")):
            pending = self.tasks.list("pending")
            if not pending:
                return "No pending tasks."
            return "Tasks:\n" + "\n".join(f"  [{t['id']}] {t['title']}" for t in pending)

        if any(k in lower for k in ("done", "complete", "finish")):
            ids = re.findall(r"\d+", text)
            if not ids:
                return "Which task ID?"
            self.tasks.complete(int(ids[0]))
            return f"Task {ids[0]} marked done."

        if any(k in lower for k in ("delete", "remove")):
            ids = re.findall(r"\d+", text)
            if not ids:
                return "Which task ID?"
            self.tasks.delete(int(ids[0]))
            return f"Task {ids[0]} deleted."

        return "Try: add task <title> | list tasks | done <id> | delete <id>"

    def handle_memory(self, text: str) -> str:
        lower = text.lower()

        if any(k in lower for k in ("remember", "save", "store")):
            content = re.sub(
                r"\b(remember|save this|store)\b", "", text, flags=re.I
            ).strip()
            if not content:
                return "What should I remember?"
            mid = self.memory.save(content)
            return f"Remembered (#{mid})."

        if any(k in lower for k in ("recall", "what do you know", "what do you remember")):
            query = re.sub(
                r"\b(recall|what do you (know|remember) about)\b", "", text, flags=re.I
            ).strip()
            results = self.memory.search(query) if query else self.memory.recent()
            if not results:
                return "Nothing stored."
            return "\n".join(f"  [{r['id']}] {r['content']}" for r in results)

        if "forget" in lower:
            ids = re.findall(r"\d+", text)
            if not ids:
                return "Which memory ID?"
            self.memory.delete(int(ids[0]))
            return f"Memory {ids[0]} deleted."

        return "Try: remember <info> | recall <topic> | forget <id>"

    def handle_instant(self, intent: str, text: str) -> str:
        if intent == "task":
            return self.handle_task(text)
        if intent == "memory":
            return self.handle_memory(text)
        return ""

    # ── streaming intents ────────────────────────────────────────────────

    def stream_search(self, text: str, model: str | None = None) -> Iterator[str]:
        query = (
            re.sub(r"\b(search|look up|find online|search for)\b", "", text, flags=re.I).strip()
            or text
        )
        results = search(query)
        summary = format_results(results)
        msgs = [
            {
                "role": "system",
                "content": "Summarize these search results in 2-3 concise sentences.",
            },
            {"role": "user", "content": f"Query: {query}\n\n{summary}"},
        ]
        yield from llm.stream_chat(msgs, model=model)

    def stream_chat(self, text: str, model: str | None = None) -> Iterator[str]:
        self.history.append({"role": "user", "content": text})
        trimmed = [self.history[0]] + self.history[1:][-config.max_context * 2:]
        collected = []
        for token in llm.stream_chat(trimmed, model=model):
            collected.append(token)
            yield token
        self.history.append({"role": "assistant", "content": "".join(collected)})

    def stream_reply(self, intent: str, text: str, model: str | None = None) -> Iterator[str]:
        if intent == "search":
            yield from self.stream_search(text, model)
        else:
            yield from self.stream_chat(text, model)

    # ── housekeeping ─────────────────────────────────────────────────────

    def clear_history(self) -> None:
        self.history.clear()
        self.history.append({"role": "system", "content": config.system_prompt})

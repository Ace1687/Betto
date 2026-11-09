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
import tools.registry  # noqa: F401 — side-effect: registers built-in tools
from tools.registry import get as get_tool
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
            # Strip from the original, not the lowercased copy, or "L13"
            # comes back as "l13".
            title = re.sub(
                r"\b(add|create|new)\b.*?\btask\b", "", text, flags=re.I
            ).strip()
            title = title or re.sub(r"\b(add|create|new)\b", "", text, flags=re.I).strip()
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
        """Save, recall or forget.

        Order matters. "What do you remember about my exam?" contains the word
        *remember*, so testing the save branch first stored the question as a
        new memory instead of answering it. Read and delete come first now.
        """
        lower = text.lower()

        # 1) recall - a question about what's stored, not an order to store
        if any(k in lower for k in ("recall", "what do you know", "what do you remember")):
            query = re.sub(
                r"\b(recall|what do you (know|remember)( about)?)\b", "", text, flags=re.I
            ).strip(" ?.!")
            results = self.memory.search(query) if query else self.memory.recent()
            if not results:
                return f"Nothing stored about {query}." if query else "Nothing stored."
            return "\n".join(f"  [{r['id']}] {r['content']}" for r in results)

        # 2) forget
        if "forget" in lower:
            ids = re.findall(r"\d+", text)
            if not ids:
                return "Which memory ID?"
            self.memory.delete(int(ids[0]))
            return f"Memory {ids[0]} deleted."

        # 3) save - last, so it only catches what isn't a read or a delete
        if any(k in lower for k in ("remember", "save", "store")):
            content = re.sub(
                r"\b(remember|save this|store)\b", "", text, flags=re.I
            ).strip()
            if not content:
                return "What should I remember?"
            mid = self.memory.save(content)
            return f"Remembered (#{mid})."

        return "Try: remember <info> | recall <topic> | forget <id>"

    def handle_tool(self, text: str) -> str:
        """Shell requests.

        Running a command parsed out of prose is a foot-gun — "delete the old
        build" is not something to hand to a shell on a guess. Execution stays
        explicit via /run; this just shows what would run.
        """
        command = re.sub(
            r"^.*?\b(run|execute)\b\s*(the\s+)?(command|shell)?\s*", "", text, flags=re.I
        ).strip()
        if text.strip().startswith("/run "):
            tool = get_tool("shell")
            return tool.run(command=text.strip()[5:]) if tool else "Shell tool unavailable."
        if not command:
            return "Use /run <command> to execute something."
        return (
            f"I don't run commands parsed from a sentence — too easy to get wrong.\n"
            f"Send this instead:\n\n    /run {command}"
        )

    def handle_instant(self, intent: str, text: str) -> str:
        if intent == "task":
            return self.handle_task(text)
        if intent == "memory":
            return self.handle_memory(text)
        if intent == "tool":
            return self.handle_tool(text)
        # Unknown intent — answer it as conversation rather than saying nothing.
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
        yield from llm.stream_chat(msgs, model=model, think=config.think)

    def _system_with_memory(self, text: str) -> str:
        """The system prompt plus any stored facts relevant to this message.

        Saving a memory wrote a row to a database the model never saw, so
        Betto only "knew" a fact if you typed `recall`. Facts are injected per
        turn rather than written into history[0], so nothing accumulates and a
        fact that stops being relevant simply stops being sent.
        """
        base = self.history[0]["content"]
        facts = self.memory.search(text, limit=5)
        if not facts:
            return base
        notes = "\n".join(f"- {f['content']}" for f in facts)
        return (
            base
            + "\n\nThings he asked you to remember (use only if relevant to "
            "what he just said, and don't recite them back):\n"
            + notes
        )

    def stream_chat(self, text: str, model: str | None = None) -> Iterator[str]:
        self.history.append({"role": "user", "content": text})
        system = {"role": "system", "content": self._system_with_memory(text)}
        trimmed = [system] + self.history[1:][-config.max_context * 2:]

        collected: list[str] = []
        try:
            for token in llm.stream_chat(trimmed, model=model, think=config.think):
                collected.append(token)
                yield token
        finally:
            # Stop, or an error, closes this generator early. Without the
            # finally, history ended on two user turns in a row and the next
            # reply answered the wrong message.
            if collected:
                self.history.append(
                    {"role": "assistant", "content": "".join(collected)}
                )
            else:
                self.history.pop()  # nothing came back - drop the dangling user turn

    def stream_reply(self, intent: str, text: str, model: str | None = None) -> Iterator[str]:
        if intent == "search":
            yield from self.stream_search(text, model)
        else:
            yield from self.stream_chat(text, model)

    # ── housekeeping ─────────────────────────────────────────────────────

    def clear_history(self) -> None:
        self.history.clear()
        self.history.append({"role": "system", "content": config.system_prompt})

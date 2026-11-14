"""Intent handling shared by the CLI and the GUI.

Both front-ends drive the same Engine, so behaviour can't drift between them.
Nothing here touches the terminal or Qt — it returns text or yields tokens.
"""

import re
import threading
from dataclasses import dataclass
from typing import Iterator

import files
import journal
from brains import coding, llm, router, selector
from config import config
from memory.store import MemoryStore
from tasks.manager import TaskManager
import tools.registry  # noqa: F401 — side-effect: registers built-in tools
from tools.registry import get as get_tool
from web.search import SearchFailed, format_results, format_sources, search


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
        return self.intent in ("chat", "search", "file")


class Engine:
    def __init__(self):
        self.memory = MemoryStore()
        self.tasks = TaskManager()
        self.journal = journal.Journal()
        # Files written during the turn just finished, for the front-end
        # to offer. Cleared at the start of every turn.
        self.written: list = []
        self.refused: list = []
        self.history: list[dict] = [{"role": "system", "content": config.system_prompt}]

    # ── routing ──────────────────────────────────────────────────────────

    def plan(self, text: str) -> Plan:
        """Classify the message and pick the model to answer it with."""
        decision = router.classify(text)

        # A message that names a language is a coding message, whatever
        # the classifier made of it. "what is wrong with main.py" reads as
        # general conversation and is not; this is what sends it to the
        # coding model instead of to whatever happens to be warm.
        if decision.kind != selector.CODE and coding.detect(text):
            decision.kind = selector.CODE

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

    # ── instant intents ──────────────────────────────────────────────────

    # Matched in a fixed order, and on sentence *shape* rather than on a
    # keyword appearing anywhere. Two things went wrong with a loose match:
    #   "show my new tasks"                -> created a task of that name
    #   "add task finish L13 revision"     -> completed task 13
    # So create has to be a leading verb, and complete/delete need an id.
    _CREATE = re.compile(
        r"^\s*(please\s+)?(add|create|new)\b[^.?!]*?\btask\b"
        r"|^\s*(please\s+)?add\b.{0,40}\bto my to-?do\b",
        re.I,
    )
    _LIST = re.compile(
        r"\b(list|show)\b[^.?!]*\btasks?\b"
        r"|\bmy tasks?\b"
        r"|\bwhat'?s?( is)?\b[^.?!]*\bon my (list|plate|to-?do)\b",
        re.I,
    )
    _DONE = re.compile(r"\b(done|complete[d]?|finish(ed)?)\b", re.I)
    _DROP = re.compile(r"\b(delete|remove|drop)\b", re.I)

    def handle_task(self, text: str) -> str:
        if self._CREATE.search(text):
            # Strip from the original, not a lowercased copy, or "L13" comes
            # back as "l13".
            title = re.sub(
                r"^\s*(please\s+)?(add|create|new)\b.*?\btask\b[:\s]*",
                "", text, flags=re.I,
            ).strip()
            if not title:
                title = re.sub(
                    r"^\s*(please\s+)?(add|create|new)\b", "", text, flags=re.I
                ).strip()
            if not title:
                return "Specify the task title. Try: add task finish revision"
            t = self.tasks.add(title)
            self.journal.record(journal.TASK, f"added task '{t['title']}'")
            return f"Added [{t['id']}] {t['title']}"

        if self._LIST.search(text):
            return self._list_tasks()

        ids = re.findall(r"\d+", text)

        if self._DONE.search(text):
            if not ids:
                return "Which task ID? Try: done 3"
            return self.complete_task(int(ids[0]))

        if self._DROP.search(text):
            if not ids:
                return "Which task ID? Try: delete 3"
            return self.delete_task(int(ids[0]))

        return "Try: add task <title> | list tasks | done <id> | delete <id>"

    # These three are what the sidebar buttons call too, so a task ticked
    # off with the mouse is recorded exactly like one ticked off in words.
    #
    # They look the row up first. They used to act on whatever number was in
    # the message and report success regardless: "done 99" answered "Task 99
    # marked done" with no task 99 anywhere.

    def complete_task(self, task_id: int) -> str:
        task = self.tasks.get(task_id)
        if task is None:
            return f"There is no task {task_id}. Say 'list tasks' to see the ids."
        if not self.tasks.complete(task_id):
            return f"Task {task_id} was already done."
        self.journal.record(journal.TASK, f"completed task '{task['title']}'")
        return f"Marked done: [{task_id}] {task['title']}"

    def delete_task(self, task_id: int) -> str:
        task = self.tasks.get(task_id)
        if task is None or not self.tasks.delete(task_id):
            return f"There is no task {task_id}. Say 'list tasks' to see the ids."
        self.journal.record(journal.TASK, f"deleted task '{task['title']}'")
        return f"Task {task_id} deleted: {task['title']}"

    def forget(self, memory_id: int) -> str:
        fact = self.memory.get(memory_id)
        if fact is None or not self.memory.delete(memory_id):
            return (
                f"There is no memory {memory_id}. "
                "Ask 'what do you remember' to see the ids."
            )
        return f"Memory {memory_id} deleted: {fact['content']}"

    def _list_tasks(self) -> str:
        pending = self.tasks.list("pending")
        if not pending:
            return "No pending tasks."
        return "Tasks:\n" + "\n".join(f"  [{t['id']}] {t['title']}" for t in pending)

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
                return "Which memory ID? Try: forget 3"
            return self.forget(int(ids[0]))

        # 3) save - last, so it only catches what isn't a read or a delete
        if any(k in lower for k in ("remember", "save", "store", "note that")):
            # Take the instruction off the front and keep the fact. Only the
            # bare verb used to be stripped, so "please remember that my exam
            # is on the 14th" was stored with "please remember that" still
            # attached - and then fed to the model in that form.
            content = re.sub(
                r"^\s*(please\s+)?((can|could|will|would) you\s+)?(please\s+)?"
                r"(remember|save this|store this|make a note (that|of)|note that)\b"
                r"[:,\s]*(that\b[:,\s]*)?",
                "", text, flags=re.I,
            ).strip()
            if not content:
                return "What should I remember?"
            before = self.memory.db.scalar("SELECT COUNT(*) FROM memories")
            mid = self.memory.save(content)
            if self.memory.db.scalar("SELECT COUNT(*) FROM memories") == before:
                return f"I already have that (#{mid})."
            self.journal.record(journal.FACT, f"remembered '{content[:60]}'")
            return f"Remembered (#{mid})."

        return "Try: remember <info> | recall <topic> | forget <id>"

    def handle_tool(self, text: str) -> str:
        """Shell requests.

        Running a command parsed out of prose is a foot-gun — "delete the old
        build" is not something to hand to a shell on a guess. Execution stays
        explicit via /run; this just shows what would run.
        """
        if text.strip().startswith("/run "):
            tool = get_tool("shell")
            if tool is None:
                return "Shell tool unavailable."
            return tool.run(command=text.strip()[5:])
        command = re.sub(
            r"^.*?\b(run|execute)\b\s*(the\s+)?(command|shell)?\s*", "", text, flags=re.I
        ).strip()
        if not command:
            return "Use /run <command> to execute something."
        return (
            "I don't run commands parsed from a sentence — too easy to get wrong.\n"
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

    # ── context ──────────────────────────────────────────────────────────

    # Characters per token, roughly, for English and code. Deliberately
    # pessimistic: under-filling the window costs a little context, over-filling
    # it costs the system prompt.
    CHARS_PER_TOKEN = 4
    # Headroom for the reply itself plus the chat template's own tokens.
    RESERVE_TOKENS = 512

    def _budget_chars(self) -> int:
        return max(1024, (config.num_ctx - self.RESERVE_TOKENS) * self.CHARS_PER_TOKEN)

    def _context(self, system: str) -> list[dict]:
        """System message plus as much recent history as the window can hold.

        The old rule kept the last `max_context * 2` *messages* regardless of
        size. Sixteen turns of code review is comfortably 8000 tokens against a
        4096-token window, and llama.cpp discards from the front — which is the
        system prompt and the memories just injected into it. So the trim is by
        size, newest first, and the system message is never a candidate.

        Turns are taken in whole user/assistant pairs: half a pair is a reply
        with no question, which is worse context than none.
        """
        budget = self._budget_chars() - len(system)
        turns = self.history[1:]

        kept: list[dict] = []
        i = len(turns)
        while i > 0:
            # Walk back in pairs where the shape allows it.
            start = i - 2 if i >= 2 and turns[i - 2]["role"] == "user" else i - 1
            block = turns[start:i]
            cost = sum(len(m["content"]) for m in block)
            if kept and cost > budget:
                break
            kept[:0] = block
            budget -= cost
            i = start
            if budget <= 0:
                break

        # The newest user turn has to go in even if it alone blows the budget;
        # truncating it is the model's problem, dropping it is ours.
        if not kept and turns:
            kept = turns[-1:]

        return [{"role": "system", "content": system}] + kept

    def _system_with_memory(self, text: str) -> str:
        """The system prompt, plus what Betto knows that bears on this turn.

        Three blocks, each only when it has something to say:

        * **Facts he asked her to remember.** Saving a memory used to write a
          row to a database the model never saw, so she only knew a fact if
          you typed `recall`.
        * **What she has done.** Files written, tasks added. Without it,
          "where did you put that script?" was unanswerable the moment the
          reply fell out of the context window.
        * **House rules for the language in play**, from `coding/`.

        All of it is assembled per turn rather than written into history[0],
        so nothing accumulates and anything that stops being relevant stops
        being sent.
        """
        parts = [self.history[0]["content"]]

        facts = self.memory.search(text, limit=5)
        if facts:
            notes = "\n".join(f"- {f['content']}" for f in facts)
            parts.append(
                "Things he asked you to remember (use only if relevant to "
                "what he just said, and don't recite them back):\n" + notes
            )

        briefing = self.journal.briefing()
        if briefing:
            parts.append(briefing)

        rules = coding.guidance(text)
        if rules:
            parts.append(rules)

        return "\n\n".join(parts)

    # ── streaming intents ────────────────────────────────────────────────

    def _record(self, collected: list[str]) -> None:
        """Close out a turn: keep what arrived, or drop the unanswered question.

        Stop, or an error, closes the generator early. Without this, history
        ended on two user turns in a row and the next reply answered the wrong
        message.
        """
        if collected:
            self.history.append({"role": "assistant", "content": "".join(collected)})
        else:
            self.history.pop()

    def stream_search(
        self, text: str, model: str | None = None, cancel: threading.Event | None = None
    ) -> Iterator[str]:
        """Summarise web results, and record the exchange like any other turn.

        This used to yield without touching history at all, so the transcript
        showed a question and answer the model had no record of — the next
        "what did you just say" was answered blind.
        """
        # Longest phrase first. With bare "search" ahead of "search for",
        # the alternation took the short one and the query sent to the
        # search engine began with a stray "for".
        query = (
            re.sub(
                r"\b(search (the web |online )?for|search|look up|find online|google)\b",
                "", text, count=1, flags=re.I,
            ).strip(" ?.!,:")
            or text
        )
        self.history.append({"role": "user", "content": text})
        collected: list[str] = []
        try:
            # A failed search used to come back as a fake result titled
            # "Search error", which was then handed to the model to
            # summarise - so being offline produced a confident paragraph
            # about an error message.
            try:
                results = search(query)
            except SearchFailed as failure:
                results = None
                problem = f"I couldn't search the web just now: {failure}"
            else:
                problem = "" if results else f"Nothing came back for \u201c{query}\u201d."
            if problem:
                collected.append(problem)
                yield problem
                return

            summary = format_results(results)
            msgs = [
                {
                    "role": "system",
                    "content": "Summarize these search results in 2-3 concise sentences.",
                },
                {"role": "user", "content": f"Query: {query}\n\n{summary}"},
            ]
            for token in llm.stream_chat(
                msgs, model=model, think=config.think, cancel=cancel
            ):
                collected.append(token)
                yield token
            # Where it came from. A summary of the web with nothing to check
            # it against is a rumour. Shown, but kept out of history: links
            # are no use to the model and cost context on every later turn.
            if collected and not (cancel is not None and cancel.is_set()):
                yield format_sources(results)
        finally:
            self._record(collected)

    def stream_chat(
        self, text: str, model: str | None = None, cancel: threading.Event | None = None
    ) -> Iterator[str]:
        self.history.append({"role": "user", "content": text})
        messages = self._context(self._system_with_memory(text))

        collected: list[str] = []
        try:
            for token in llm.stream_chat(
                messages, model=model, think=config.think, cancel=cancel
            ):
                collected.append(token)
                yield token
        finally:
            self._record(collected)

    # ── writing files ────────────────────────────────────────────────────

    FILE_BRIEF = (
        "He has asked you to produce a file.\n\n"
        "Put the complete contents in ONE fenced code block with its language "
        "tag, and put a line of the form\n"
        "    FILE: short-name.ext\n"
        "on its own, immediately before the fence. Choose a short, lowercase, "
        "descriptive filename.\n\n"
        "Write the whole file. No placeholders, no '...', no 'rest of the code "
        "goes here'. One short sentence before the FILE: line saying what it "
        "does, and nothing after the closing fence."
    )

    NOTE_BRIEF = (
        "He has asked you to write a note. Write it as Markdown, starting "
        "with a single `# Title` line, then the note itself. Write only the "
        "note - no preamble, no commentary about what you are about to do, "
        "and nothing after it. It will be saved to a file exactly as you "
        "write it."
    )

    def stream_file(
        self, text: str, model: str | None = None, cancel: threading.Event | None = None
    ) -> Iterator[str]:
        """Answer, then write what was produced to disk.

        The writing happens after the stream finishes rather than as tokens
        arrive: a half-streamed file is not a file, and pressing Stop should
        leave nothing behind. If the generator is closed early the loop raises
        and this never reaches the write.
        """
        brief = self.NOTE_BRIEF if router.wants_prose(text) else self.FILE_BRIEF
        self.history.append({"role": "user", "content": text})
        system = self._system_with_memory(text) + "\n\n" + brief
        messages = self._context(system)

        collected: list[str] = []
        try:
            for token in llm.stream_chat(
                messages, model=model, think=config.think, cancel=cancel
            ):
                collected.append(token)
                yield token
            for line in self._save(("".join(collected)), text):
                collected.append(line)
                yield line
        finally:
            self._record(collected)

    def _save(self, reply: str, request: str) -> Iterator[str]:
        """Write every file the reply contains, and narrate it."""
        if not config.write_files:
            return
        candidates = files.extract(reply, request)
        if not candidates and router.wants_prose(request):
            # Models answer 'write me a note about X' with the note itself,
            # not with a fenced block, and they are not wrong to. Take the
            # reply as the note rather than making him ask twice.
            body = files.strip_file_lines(reply).strip()
            if body:
                candidates = [
                    files.Candidate(
                        name=files.infer_name(body, "markdown", request),
                        content=body,
                        language="markdown",
                        named_by_model=False,
                    )
                ]
        if not candidates:
            yield "\n\n_(Nothing in that reply looked like a file. Ask again " \
                  "naming the file, or use the Save button on the code block.)_"
            return

        for candidate in candidates:
            try:
                written = files.write(
                    candidate.name, candidate.content, candidate.language
                )
            except files.FileRefused as refusal:
                self.refused.append(str(refusal))
                yield f"\n\n**Not written.** {refusal}"
            except OSError as exc:
                self.refused.append(str(exc))
                yield f"\n\n**Could not write {candidate.name}:** {exc}"
            else:
                self.written.append(written)
                self.journal.record(
                    journal.NOTE if written.is_note else journal.FILE,
                    f"wrote {written.name}",
                    str(written.path),
                )
                where = "vault Inbox" if written.is_note else "Betto files"
                yield f"\n\nSaved **{written.name}** to your {where}."

    def save_snippet(self, content: str, language: str = "", name: str = ""):
        """Write one block on demand - the Save button, and /write.

        Separate from the streaming path so saving something Betto said three
        messages ago doesn't involve the model at all.
        """
        if not name:
            name = files.infer_name(content, language, "snippet")
        written = files.write(name, content, language)
        self.journal.record(
            journal.NOTE if written.is_note else journal.FILE,
            f"saved {written.name}",
            str(written.path),
        )
        self.written = [written]
        return written

    def stream_reply(
        self,
        intent: str,
        text: str,
        model: str | None = None,
        cancel: threading.Event | None = None,
    ) -> Iterator[str]:
        self.written = []
        self.refused = []
        if intent == "search":
            yield from self.stream_search(text, model, cancel)
        elif intent == "file":
            yield from self.stream_file(text, model, cancel)
        else:
            yield from self.stream_chat(text, model, cancel)

    # ── housekeeping ─────────────────────────────────────────────────────

    def clear_history(self) -> None:
        self.history.clear()
        self.history.append({"role": "system", "content": config.system_prompt})

    def load_history(self, messages: list[dict]) -> None:
        """Replace history with a saved conversation.

        Trimming happens per turn in `_context`, so this can take the whole
        conversation without risking the window.
        """
        self.clear_history()
        for m in messages:
            if m.get("role") in ("user", "assistant") and m.get("content"):
                self.history.append({"role": m["role"], "content": m["content"]})

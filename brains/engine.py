"""Intent handling shared by the CLI and the GUI.

Both front-ends drive the same Engine, so behaviour can't drift between them.
Nothing here touches the terminal or Qt — it returns text or yields tokens.
"""

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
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
    # What to act on. Usually what was typed; for "do task 3" it is the
    # task's own words.
    request: str = ""
    # The project a "this needs more work" message is about.
    project: object = None

    @property
    def streams(self) -> bool:
        return self.intent in ("chat", "search", "file", "revise")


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

    _DO_TASK = re.compile(
        r"^\s*(please\s+)?(do|start|perform|carry out|execute|run|work on|begin)\s+"
        r"(task|todo|to-do)\s+#?(\d+)\s*[.!]?\s*$",
        re.I,
    )

    def plan(self, text: str) -> Plan:
        """Classify the message and pick the model to answer it with."""
        # "Do task 1." He added a task that was really a request - "put
        # those files into a folder" - and then asked for it to be done,
        # and got the usage line back twice. If the task says something
        # Betto can do, she does it.
        request = text
        doing = self._DO_TASK.match(text)
        if doing:
            task = self.tasks.get(int(doing.group(4)))
            if task is not None:
                as_request = router.classify(task["title"])
                if as_request.intent != "task":
                    request = task["title"]

        decision = router.classify(request)
        if doing and request == text:
            decision.intent, decision.kind = "task", "quick"

        # A message that names a language is a coding message, whatever
        # the classifier made of it. "what is wrong with main.py" reads as
        # general conversation and is not; this is what sends it to the
        # coding model instead of to whatever happens to be warm.
        if decision.kind != selector.CODE and coding.detect(request):
            decision.kind = selector.CODE

        # "The calculator doesn't work." That is about a project on disk,
        # and answering it from memory of the conversation is how she came
        # to print the same broken code a second time.
        project = None
        # "search" as well: the small classifier sometimes files a complaint
        # about a site under needing the internet, and a web search for "the
        # calculator doesn't work" helps nobody.
        if decision.intent in ("chat", "file", "search"):
            project = self._project_meant(request)
            if project is not None:
                decision.intent, decision.kind = "revise", selector.CODE

        if not config.auto_model:
            return Plan(
                decision.intent, decision.kind, config.model,
                "pinned by you", decision.source, True, request, project,
            )

        choice = selector.choose(decision.kind, config.model)
        return Plan(
            decision.intent, decision.kind, choice.model,
            choice.reason, decision.source, choice.loaded, request, project,
        )

    # How long "it" and "the site" go on meaning the project just touched.
    STILL_CURRENT = timedelta(hours=3)

    def _project_meant(self, text: str):
        """The existing project a message wants changed, or None."""
        how = router.wants_revision(text)
        if not how:
            return None
        named = files.find_project(text)
        if named is not None:
            return named
        loose = files.find_loose(text)
        if loose is not None:
            return loose
        if how != "refers":
            return None
        for entry in self.journal.recent(8):
            if entry.kind != journal.FILE or not entry.path:
                continue
            if datetime.now() - entry.when > self.STILL_CURRENT:
                break
            folder = Path(entry.path)
            if folder.is_dir() and files.is_ours(folder):
                return files.load_project(folder)
        return None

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

        doing = self._DO_TASK.match(text)
        if doing:
            task = self.tasks.get(int(doing.group(4)))
            if task is None:
                return f"There is no task {doing.group(4)}. Say 'list tasks' to see the ids."
            return (
                f"Task {task['id']} is \u201c{task['title']}\u201d. Tasks are your "
                "to-do list - I keep them, I don't carry them out - and that one "
                "isn't something I know how to do. Ask me for it directly, or "
                f"say 'done {task['id']}' when you have finished it."
            )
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
        self.written = []
        self.refused = []
        if intent == "collect":
            return self.collect_project(text)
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
    # A file is a much longer reply than a sentence. Measured here, a
    # three-file website from qwen2.5-coder:7b ran to 1273 tokens for a
    # modest site, and a fuller one is twice that. With only the 512 above
    # held back, a file asked for late in a long conversation had the window
    # packed with history first and was cut off a third of the way in.
    FILE_RESERVE_TOKENS = 2400

    def _budget_chars(self, reserve: int | None = None, ctx: int | None = None) -> int:
        held_back = self.RESERVE_TOKENS if reserve is None else reserve
        window = ctx or config.num_ctx
        return max(1024, (window - held_back) * self.CHARS_PER_TOKEN)

    def _context(
        self, system: str, reserve: int | None = None, ctx: int | None = None
    ) -> list[dict]:
        """System message plus as much recent history as the window can hold.

        The old rule kept the last `max_context * 2` *messages* regardless of
        size. Sixteen turns of code review is comfortably 8000 tokens against a
        4096-token window, and llama.cpp discards from the front — which is the
        system prompt and the memories just injected into it. So the trim is by
        size, newest first, and the system message is never a candidate.

        Turns are taken in whole user/assistant pairs: half a pair is a reply
        with no question, which is worse context than none.
        """
        budget = self._budget_chars(reserve, ctx) - len(system)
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
        about_code = bool(coding.detect(text)) or self._is_coder(model)
        options = self._code_options(model) if about_code else None
        messages = self._context(
            self._system_with_memory(text), ctx=(options or {}).get("num_ctx")
        )

        collected: list[str] = []
        try:
            for token in llm.stream_chat(
                messages,
                model=model,
                think=config.think,
                cancel=cancel,
                options=options,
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

    WEB_BRIEF = (
        "He has asked you to build a website. Make it a small project of "
        "separate files, in exactly this shape:\n\n"
        "PROJECT: short-folder-name\n\n"
        "FILE: index.html\n```html\n(the page)\n```\n\n"
        "FILE: style.css\n```css\n(the styles)\n```\n\n"
        "FILE: script.js\n```javascript\n(the behaviour)\n```\n\n"
        "Rules:\n"
        "- index.html links the other two with relative paths: "
        '<link rel="stylesheet" href="style.css"> in the head, and '
        '<script src="script.js" defer></script>.\n'
        "- No CSS in a <style> block and no JavaScript inside the HTML. Each "
        "goes in its own file.\n"
        "- It must actually work. Every function a button calls is defined in "
        "script.js. Every id the script looks up exists in index.html. "
        "Everything he asked for is implemented, not described.\n"
        "- Use addEventListener in script.js rather than onclick attributes.\n"
        "- Write every file in full. No placeholders, no '...'.\n"
        "- Before the PROJECT: line, list in at most four short bullets what "
        "the site will do. Nothing after the last closing fence."
    )

    REVISE_BRIEF = (
        "He is asking you to change a project that already exists. Its files, "
        "exactly as they are on disk, are in his message, followed by any "
        "problems found by checking them.\n\n"
        "Work out what is wrong or missing and fix it. Then write out every "
        "file you changed, each in this shape:\n\n"
        "FILE: the-same-file-name\n```language\n(the whole file)\n```\n\n"
        "Rules:\n"
        "- Keep the existing file names. Add a new file only if it is needed, "
        "and link it from the page.\n"
        "- A file you write REPLACES the one on disk, so write it in full - "
        "never '...', never 'rest of the code here', never a summary.\n"
        "- Leave out files you did not change.\n"
        "- Keep what already works. Change what he asked for and what is "
        "broken.\n"
        "- Start with one or two sentences saying what was wrong and what "
        "you changed. Nothing after the last closing fence."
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
        prose = router.wants_prose(text)
        if prose:
            brief = self.NOTE_BRIEF
        elif coding.is_web(text):
            brief = self.WEB_BRIEF
        else:
            brief = self.FILE_BRIEF
        self.history.append({"role": "user", "content": text})
        system = self._system_with_memory(text) + "\n\n" + brief
        options = None if prose else self._code_options(model)
        # History gives way to the file: the newest turn always goes in, and
        # older ones only if there is still room for a whole file after them.
        messages = self._context(
            system,
            reserve=self.FILE_RESERVE_TOKENS,
            ctx=(options or {}).get("num_ctx"),
        )

        collected: list[str] = []
        try:
            for token in llm.stream_chat(
                messages,
                model=model,
                think=config.think,
                cancel=cancel,
                options=options,
            ):
                collected.append(token)
                yield token
            for line in self._save(("".join(collected)), text):
                collected.append(line)
                yield line
        finally:
            self._record(collected)

    @staticmethod
    def _is_coder(model: str | None) -> bool:
        """Whether `model` is the coding model."""
        return bool(model) and model.startswith(selector.PREFERENCES[selector.CODE][0])

    @classmethod
    def _code_options(cls, model: str | None = None, roomy: bool = False) -> dict:
        """Settings for replies that are code.

        The coding model always gets its larger window, on every request, so
        the size never changes between one call and the next - Ollama reloads
        a model whose context size changes, and that is ten seconds each
        way. `roomy` asks for the larger window on any model, for the one
        job that cannot be done without it.
        """
        options = {"temperature": config.code_temperature}
        if cls._is_coder(model) or roomy:
            options["num_ctx"] = config.code_num_ctx
        return options

    def _needs_work(self, project) -> Iterator[str]:
        """Read a project back and say whether it is finished.

        This is how she knows a site needs more work without being told:
        the faults that stop a small model's website doing anything are
        nearly all visible by reading it - a button calling a function
        nobody wrote, a page asking for a file that is not there.
        """
        findings = files.review_project(project)
        if not findings:
            yield "\n\nChecked: the files load each other and I can't find a fault by reading them."
            return
        yield "\n\n**This still needs work:**"
        for finding in findings:
            yield f"\n- {finding}"
        yield "\n\nSay \u201cfix it\u201d and I'll go through these."

    def _checked(self, written_files: list) -> Iterator[str]:
        """Parse what was just written and say what was found.

        Betto is a small model writing unattended. Telling him a file was
        saved when it does not parse is the same kind of lie as "task 99
        marked done". This does not prove the code is right - it proves it
        is well-formed, and says so in those words.
        """
        looked_at = [w for w in written_files if files.checkable(w.path)]
        if not looked_at:
            return
        problems = [(w, files.check(w.path)) for w in looked_at]
        bad = [(w, problem) for w, problem in problems if problem]
        if not bad:
            # Say only what was actually looked at. A page has its links
            # checked, not its markup parsed, and CSS is not checked at all.
            pages = [w for w in looked_at if w.path.suffix.lower() in files.WEB_PAGE]
            code = [w for w in looked_at if w not in pages]
            found = []
            if code:
                kinds = sorted({w.path.suffix.lower().lstrip(".") for w in code})
                found.append(f"the {' and '.join(kinds)} parses")
            if pages:
                found.append("the page's links resolve")
            yield "\n\nChecked: " + ", and ".join(found) + "."
            return
        for written, problem in bad:
            yield f"\n\n**Check {written.name}:** {problem}."

    def _save(self, reply: str, request: str) -> Iterator[str]:
        """Write every file the reply contains, and narrate it."""
        if not config.write_files:
            return
        candidates = files.extract(reply, request)
        # A folder for a website, or for several files the model named on
        # purpose. Not for one script plus the usage example that came with
        # it: that second block is unnamed, and it is not a second file.
        named = [
            c for c in candidates
            if c.named_by_model and c.language.lower() not in ("markdown", "md")
        ]
        if candidates and not router.wants_prose(request) and (
            coding.is_web(request) or len(named) > 1
        ):
            yield from self._save_project(candidates, reply, request)
            return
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
                yield from self._checked([written])
        if files.is_truncated(reply):
            yield (
                "\n\n**The reply was cut off** before the last block closed, "
                "so that file is probably incomplete. Ask me to continue, or "
                "for a shorter version."
            )

    def _save_project(self, candidates: list, reply: str, request: str) -> Iterator[str]:
        """Several files that belong together: one folder, named, linked.

        A website is the usual case. The files are made to agree with each
        other first (`files.arrange_web`), because a page that asks for
        `style.css` when the stylesheet was saved as `styles.css` is a page
        that opens unstyled - and written to disk like that it looks, from
        the transcript, exactly like a working site.
        """
        candidates, notes = files.arrange_web(candidates)
        name = files.project_name(request, files.declared_project(reply), candidates)
        try:
            project = files.write_project(name, candidates)
        except files.FileRefused as refusal:
            self.refused.append(str(refusal))
            yield f"\n\n**Not written.** {refusal}"
            return
        except OSError as exc:
            self.refused.append(str(exc))
            yield f"\n\n**Could not make the {name} folder:** {exc}"
            return

        project.notes = notes
        self.written.append(project)
        listing = ", ".join(project.listing)
        self.journal.record(
            journal.FILE,
            f"created the {project.name} project ({listing})",
            str(project.path),
        )
        yield f"\n\nMade **{project.name}/** in your Betto files: {listing}."
        for note in notes:
            yield f"\n- I {note}."
        for refusal in project.refused:
            self.refused.append(refusal)
            yield f"\n\n**Left out.** {refusal}"
        yield from self._needs_work(project)
        if files.is_truncated(reply):
            last = project.listing[-1]
            yield (
                f"\n\n**The reply was cut off** before {last} was finished, "
                "so that file is incomplete. Ask me to write it again on its own."
            )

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

    # ── putting what is already in the conversation into a folder ────────

    def collect_project(self, text: str, source: str | None = None) -> str:
        """Make a project out of code that has already been written.

        "Put them into a folder." No model is involved: the blocks are in
        the conversation, and what they need is names that agree and a
        folder to live in. `source` is one reply to take them from (the
        Save-all button); otherwise it is the most recent reply that has
        any.
        """
        self.written = []
        if source is None:
            for message in reversed(self.history):
                if message["role"] == "assistant" and files.extract(message["content"]):
                    source = message["content"]
                    break
        candidates = files.extract(source or "")
        if not candidates:
            return "There is no code in this conversation to put in a folder yet."

        candidates, notes = files.arrange_web(candidates)
        name = files.project_name(text, files.declared_project(source or ""), candidates)
        try:
            project = files.write_project(name, candidates)
        except (files.FileRefused, OSError) as problem:
            return f"I could not make the folder: {problem}"

        self.written = [project]
        listing = ", ".join(project.listing)
        self.journal.record(
            journal.FILE,
            f"created the {project.name} project ({listing})",
            str(project.path),
        )
        reply = [f"Made **{project.name}/** in your Betto files: {listing}."]
        reply += [f"\n- I {note}." for note in notes]
        reply += list(self._needs_work(project))
        return "".join(reply)

    # ── changing a project that already exists ───────────────────────────

    # Kept for the reply when a whole project is sent in and comes back.
    REVISE_RESERVE_TOKENS = 3200

    def _files_for_prompt(self, project, findings: list[str], text: str, room: int) -> str:
        """The project's files as a block of text, most relevant first.

        Everything goes in if it fits. If it does not, the files the
        findings or the message name go first and the rest are listed by
        name, so the model knows they exist and are not to be rewritten.
        """
        entries = []
        for written in project.files:
            name = project.relative(written)
            try:
                body = written.path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            wanted = any(name in f for f in findings) or name.lower() in text.lower()
            language = written.path.suffix.lstrip(".") or "text"
            entries.append((not wanted, len(body), name, language, body))
        entries.sort()

        shown, left_out = [], []
        for _, size, name, language, body in entries:
            if size <= room or not shown:
                shown.append(f"FILE: {name}\n```{language}\n{body.rstrip()}\n```")
                room -= size
            else:
                left_out.append(name)
        block = "\n\n".join(shown)
        if left_out:
            block += (
                "\n\n(Also in the project, not shown and not to be rewritten: "
                + ", ".join(left_out) + ".)"
            )
        return block

    def stream_revise(
        self,
        text: str,
        model: str | None = None,
        cancel: threading.Event | None = None,
        project=None,
    ) -> Iterator[str]:
        """Work on a project that is already on disk.

        Three things the first version of Betto could not do, and which is
        why "the calculator doesn't work" got the same code back:

        * **Look at the files.** The model is sent what is on disk now, not
          what it remembers writing - he may have edited them since.
        * **Know what is wrong.** The project is checked first and the
          faults go into the prompt as facts.
        * **Change the files.** New versions replace the old ones, which are
          kept in `.history`.
        """
        self.history.append({"role": "user", "content": text})
        collected: list[str] = []

        def say(line: str) -> str:
            collected.append(line)
            return line

        try:
            if project is None:
                yield say("I can't tell which project you mean. Name it, or ask me to make one.")
                return

            single = files.is_loose(project)
            label = project.files[0].name if single else f"{project.name}/"

            # The faults that need no thought first, and no model.
            repairs = [] if single else files.repair_links(project)
            if repairs:
                project = files.load_project(project.path) or project
                yield say(f"Looking at **{label}** - I " + ", and ".join(repairs) + ".")
                self.journal.record(
                    journal.FILE,
                    f"repaired the {project.name} project ({'; '.join(repairs)})",
                    str(project.path),
                )

            findings = files.review_project(project)
            only_a_complaint = bool(router._BROKEN.search(text)) and not (
                router._CHANGE.search(text) or router._MORE_WORK.search(text)
            )
            if repairs and not findings and only_a_complaint:
                # That was the whole fault. Ten minutes of the model
                # rewriting files that are now fine would add nothing.
                self.written.append(project)
                yield say(
                    " That is why it did nothing: the page and its code "
                    "disagreed about a name. I can't find anything else "
                    "wrong by reading it - try it now, and if something is "
                    "still off tell me what you see."
                )
                return
            if repairs:
                yield say("\n\n")

            options = self._code_options(model, roomy=True)
            packs = coding.guidance_for(coding.languages_of(project.listing))
            system = "\n\n".join(
                part for part in (self.history[0]["content"], packs, self.REVISE_BRIEF) if part
            )
            room = (
                self._budget_chars(self.REVISE_RESERVE_TOKENS, options["num_ctx"])
                - len(system) - len(text) - 600
            )
            shown = self._files_for_prompt(project, findings, text, max(room, 2000))
            problems = (
                "Problems found by checking the files:\n"
                + "\n".join(f"- {f}" for f in findings)
                if findings
                else "Checking the files found no fault in how they load each other, "
                "so the problem is in what the code does."
            )
            ask = (
                f"{text}\n\nThe project is {label} and these are its files as "
                f"they are on disk now:\n\n{shown}\n\n{problems}"
            )
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": ask},
            ]

            reply: list[str] = []
            for token in llm.stream_chat(
                messages, model=model, think=config.think, cancel=cancel, options=options
            ):
                reply.append(token)
                collected.append(token)
                yield token

            for line in self._apply_revision(project, "".join(reply), text, label):
                yield say(line)
        finally:
            self._record(collected)

    def _apply_revision(self, project, reply: str, text: str, label: str) -> Iterator[str]:
        candidates = files.extract(reply, text)
        cut_off = files.is_truncated(reply)
        dropped = ""
        if cut_off and candidates:
            # The last block never closed. Most of a file is not a file,
            # and here it would replace a whole one.
            dropped = candidates[-1].name
            candidates = candidates[:-1]
        if not candidates:
            yield (
                "\n\n**Nothing was changed.** "
                + ("The reply was cut off before a whole file came back."
                   if cut_off else "The reply had no files in it.")
            )
            return

        try:
            update = files.update_project(project, candidates)
        except (files.FileRefused, OSError) as problem:
            self.refused.append(str(problem))
            yield f"\n\n**Nothing was changed.** {problem}"
            return

        touched = update.changed + update.added
        loose = files.is_loose(update.project)
        if touched:
            # One loose file is shown and recorded as a file, not a folder.
            self.written.append(update.project.files[0] if loose else update.project)
            self.journal.record(
                journal.FILE,
                f"updated {update.project.files[0].name}" if loose
                else f"updated the {update.project.name} project ({', '.join(touched)})",
                str(update.project.files[0].path if loose else update.project.path),
            )
            parts = []
            if update.changed:
                parts.append("rewrote " + ", ".join(update.changed))
            if update.added:
                parts.append("added " + ", ".join(update.added))
            yield f"\n\nUpdated **{label}**: {' and '.join(parts)}."
            if update.changed:
                yield (
                    f" The versions from before are kept in "
                    f"Betto files/{files.HISTORY}/{files.history_name(update.project)}/."
                )
        else:
            yield "\n\n**Nothing was changed on disk.**"
        for name in update.unchanged:
            yield f"\n- {name} came back identical, so I left it."
        for reason in update.skipped:
            self.refused.append(reason)
            yield f"\n- I left out {reason}."
        if dropped:
            yield f"\n- The reply was cut off partway through {dropped}, so that file was not touched."
        if touched:
            yield from self._needs_work(update.project)

    def stream_reply(
        self,
        intent: str,
        text: str,
        model: str | None = None,
        cancel: threading.Event | None = None,
        project=None,
    ) -> Iterator[str]:
        self.written = []
        self.refused = []
        if intent == "search":
            yield from self.stream_search(text, model, cancel)
        elif intent == "file":
            yield from self.stream_file(text, model, cancel)
        elif intent == "revise":
            yield from self.stream_revise(text, model, cancel, project)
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

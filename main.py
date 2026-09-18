import re
import sys

from config import config
from brains import llm, router
from memory.store import MemoryStore
from tasks.manager import TaskManager
from web.search import search, format_results
from ui import cli
import tools.registry  # noqa: F401 — side-effect: registers built-in tools
from tools.registry import get as get_tool

memory = MemoryStore()
tasks = TaskManager()
_history: list[dict] = [{"role": "system", "content": config.system_prompt}]


# ── intent handlers ──────────────────────────────────────────────────────────

def handle_task(text: str) -> str:
    lower = text.lower()

    if any(k in lower for k in ("add", "create", "new")):
        title = re.sub(
            r"\b(add|create|new)\b.*?\btask\b", "", lower, flags=re.I
        ).strip()
        title = title or re.sub(r"\b(add|create|new)\b", "", lower).strip()
        if not title:
            return "Specify the task title."
        t = tasks.add(title)
        return f"Added [{t['id']}] {t['title']}"

    if any(k in lower for k in ("list", "show", "what")):
        pending = tasks.list("pending")
        if not pending:
            return "No pending tasks."
        lines = [f"  [{t['id']}] {t['title']}" for t in pending]
        return "Tasks:\n" + "\n".join(lines)

    if any(k in lower for k in ("done", "complete", "finish")):
        ids = re.findall(r"\d+", text)
        if not ids:
            return "Which task ID?"
        tasks.complete(int(ids[0]))
        return f"Task {ids[0]} marked done."

    if any(k in lower for k in ("delete", "remove")):
        ids = re.findall(r"\d+", text)
        if not ids:
            return "Which task ID?"
        tasks.delete(int(ids[0]))
        return f"Task {ids[0]} deleted."

    return "Try: add task <title> | list tasks | done <id> | delete <id>"


def handle_memory(text: str) -> str:
    lower = text.lower()

    if any(k in lower for k in ("remember", "save", "store")):
        content = re.sub(r"\b(remember|save this|store)\b", "", text, flags=re.I).strip()
        if not content:
            return "What should I remember?"
        mid = memory.save(content)
        return f"Remembered (#{mid})."

    if any(k in lower for k in ("recall", "what do you know", "what do you remember")):
        query = re.sub(
            r"\b(recall|what do you (know|remember) about)\b", "", text, flags=re.I
        ).strip()
        results = memory.search(query) if query else memory.recent()
        if not results:
            return "Nothing stored."
        return "\n".join(f"  [{r['id']}] {r['content']}" for r in results)

    if "forget" in lower:
        ids = re.findall(r"\d+", text)
        if not ids:
            return "Which memory ID?"
        memory.delete(int(ids[0]))
        return f"Memory {ids[0]} deleted."

    return "Try: remember <info> | recall <topic> | forget <id>"


def handle_search(text: str) -> str:
    query = re.sub(
        r"\b(search|look up|find online|search for)\b", "", text, flags=re.I
    ).strip() or text
    results = search(query)
    summary = format_results(results)
    msgs = [
        {"role": "system", "content": "Summarize these search results in 2-3 concise sentences."},
        {"role": "user", "content": f"Query: {query}\n\n{summary}"},
    ]
    return cli.stream_response(llm.chat(msgs))


def handle_chat(text: str) -> str:
    _history.append({"role": "user", "content": text})
    # trim to max_context pairs + system message
    trimmed = [_history[0]] + _history[1:][-config.max_context * 2:]
    response = cli.stream_response(llm.chat(trimmed))
    _history.append({"role": "assistant", "content": response})
    return response


# ── slash commands ───────────────────────────────────────────────────────────

def handle_slash(text: str) -> bool:
    """Handle /commands. Returns True if consumed."""
    if text in ("/exit", "/quit"):
        cli.print_info("Bye.")
        sys.exit(0)

    if text == "/help":
        cli.print_info(
            "Commands:\n"
            "  /tasks              — list pending tasks\n"
            "  /run <cmd>          — execute shell command\n"
            "  /model <name>       — switch Ollama model\n"
            "  /clear              — clear conversation history\n"
            "  /exit               — quit"
        )
        return True

    if text == "/tasks":
        cli.print_response(handle_task("list tasks"))
        return True

    if text == "/clear":
        _history.clear()
        _history.append({"role": "system", "content": config.system_prompt})
        cli.print_info("History cleared.")
        return True

    if text.startswith("/run "):
        tool = get_tool("shell")
        cli.print_response(tool.run(command=text[5:].strip()))
        return True

    if text.startswith("/model "):
        config.model = text[7:].strip()
        cli.print_info(f"Model set to {config.model}")
        return True

    return False


# ── main loop ────────────────────────────────────────────────────────────────

def run():
    cli.print_info(f"Betto v2  |  model: {config.model}  |  /help for commands")

    while True:
        text = cli.get_input()
        if not text:
            continue

        if text.startswith("/"):
            if not handle_slash(text):
                cli.print_error(f"Unknown command: {text}")
            continue

        intent = router.route(text)

        if intent == "task":
            cli.print_response(handle_task(text))
        elif intent == "memory":
            cli.print_response(handle_memory(text))
        elif intent == "search":
            handle_search(text)
        else:
            handle_chat(text)


if __name__ == "__main__":
    run()

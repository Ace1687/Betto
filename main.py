"""Betto — terminal interface.

Shares brains.engine.Engine with the desktop app (see app.py), so both
front-ends behave identically.
"""

import sys

import applog
import files
import settings
from brains import llm
from brains.engine import Engine
from config import VERSION, config
from ui import cli
import tools.registry  # noqa: F401 — side-effect: registers built-in tools
from tools.registry import get as get_tool

engine = Engine()


def handle_slash(text: str) -> bool:
    """Handle /commands. Returns True if consumed."""
    if text in ("/exit", "/quit"):
        cli.print_info("Bye.")
        sys.exit(0)

    if text == "/help":
        cli.print_info(
            "Commands:\n"
            "  /tasks              — list pending tasks\n"
            "  /memory             — list what Betto remembers\n"
            "  /files              — list files Betto has written\n"
            "  /did                — what Betto has done, and where\n"
            "  /languages          — coding guidance she has loaded\n"
            "  /open <n>           — open one of them in your editor\n"
            "  /preview <n>        — show a page or website in your browser\n"
            "  /write [name]       — save the last code block to a file\n"
            "  /run <cmd>          — execute shell command\n"
            "  /model <name>       — switch Ollama model\n"
            "  /model auto         — let Betto pick per message\n"
            "  /models             — list installed models\n"
            "  /clear              — clear conversation history\n"
            "  /gui                — open the desktop interface\n"
            "  /exit               — quit"
        )
        return True

    if text == "/tasks":
        cli.print_response(engine.handle_task("list tasks"))
        return True

    if text == "/memory":
        rows = engine.memory.recent(20)
        cli.print_response(
            "\n".join(f"  [{r['id']}] {r['content']}" for r in rows)
            if rows else "Nothing remembered yet."
        )
        return True

    if text == "/models":
        models = llm.list_models(refresh=True)
        if not models:
            cli.print_error("Ollama offline — nothing to list.")
            return True
        cli.print_info(
            "\n".join(
                f"  {'*' if m == config.model else ' '} {m}" for m in models
            )
            + ("\n  (auto: Betto picks per message)" if config.auto_model else "")
        )
        return True

    if text == "/did":
        entries = engine.journal.recent(15)
        if not entries:
            cli.print_info("Nothing yet.")
            return True
        cli.print_info("\n".join("  " + e.line() for e in entries))
        return True

    if text == "/languages":
        from brains import coding

        coding.reload()
        names = coding.languages_available()
        if not names:
            cli.print_error("No coding packs found.")
            return True
        cli.print_info(
            "House rules loaded for: " + ", ".join(names)
            + f"\n  Edit them in {coding.PACKS}"
        )
        return True

    if text == "/files":
        recent = files.recent(10)
        if not recent:
            cli.print_info("Nothing written yet.")
            return True
        cli.print_info(
            "\n".join(
                f"  [{i}] {f.name}{'/' if f.is_project else ''}  "
                f"({f.size:,} bytes)  {f.path.parent}"
                for i, f in enumerate(recent, 1)
            )
        )
        return True

    if text.startswith("/open"):
        recent = files.recent(10)
        argument = text[5:].strip()
        if not recent:
            cli.print_error("Nothing written yet.")
            return True
        if not argument.isdigit() or not 1 <= int(argument) <= len(recent):
            cli.print_error(f"Which one? /open 1 to /open {len(recent)}.")
            return True
        try:
            cli.print_info(files.open_file(recent[int(argument) - 1].path))
        except (files.FileRefused, OSError) as exc:
            cli.print_error(str(exc))
        return True

    if text.startswith("/preview"):
        recent = files.recent(10)
        argument = text[8:].strip()
        if not argument.isdigit() or not 1 <= int(argument) <= len(recent):
            cli.print_error(f"Which one? /preview 1 to /preview {len(recent)}.")
            return True
        entry = recent[int(argument) - 1].entry
        if entry is None:
            cli.print_error("That one isn't a web page.")
            return True
        try:
            cli.print_info(files.preview(entry))
        except (files.FileRefused, OSError) as exc:
            cli.print_error(str(exc))
        return True

    if text.startswith("/write"):
        block = last_code_block()
        if block is None:
            cli.print_error("No code block in the last reply to save.")
            return True
        code, language = block
        try:
            written = engine.save_snippet(code, language, text[6:].strip())
        except (files.FileRefused, OSError) as exc:
            cli.print_error(str(exc))
        else:
            cli.print_info(f"Wrote {written.describe()}")
        return True

    if text == "/clear":
        engine.clear_history()
        cli.print_info("History cleared.")
        return True

    if text == "/gui":
        from ui.app import run as run_gui

        run_gui()
        return True

    if text.startswith("/run "):
        tool = get_tool("shell")
        if tool is None:
            cli.print_error("Shell tool is not registered.")
        else:
            cli.print_response(tool.run(command=text[5:].strip()))
        return True

    if text.startswith("/model "):
        name = text[7:].strip()
        if name.lower() in ("auto", "-"):
            config.auto_model = True
            settings.save()
            cli.print_info("Auto: Betto picks a model per message.")
            return True
        # Validate against what's installed. Setting an uninstalled name used
        # to succeed silently and then fail on every single request.
        installed = llm.list_models(refresh=True)
        if installed and name not in installed:
            cli.print_error(
                f"'{name}' isn't installed. Try /models, or `ollama pull {name}`."
            )
            return True
        config.model = name
        config.auto_model = False
        settings.save()
        cli.print_info(f"Model pinned to {config.model}")
        return True

    return False


def last_code_block() -> tuple[str, str] | None:
    """The most recent fenced block Betto produced, for /write."""
    for message in reversed(engine.history):
        if message["role"] != "assistant":
            continue
        found = files.extract(message["content"], "")
        if found:
            return found[-1].content, found[-1].language
    return None


def answer(text: str) -> None:
    """One turn. Routing and the reply both report what they chose."""
    try:
        plan = engine.plan(text)
    except Exception as exc:
        cli.print_error(f"Routing failed ({exc}) — answering as conversation.")
        plan = None

    if plan is None:
        cli.stream_response(engine.stream_chat(text))
        return

    request = plan.request or text
    if not plan.streams:
        cli.print_response(engine.handle_instant(plan.intent, request))
        for written in engine.written:
            cli.print_info(f"wrote {written.path}  (/open 1 to read it)")
        return

    # Say which brain is about to answer, and why — a quality drop from a
    # fallback model is otherwise indistinguishable from the app getting worse.
    cli.print_info(f"{plan.model}  ({plan.kind} · {plan.why} · route: {plan.route_source})")
    if not plan.preloaded:
        cli.print_info("loading that model — first reply will be slow")
    if plan.project is not None:
        cli.print_info(f"working on {plan.project.path}")
    cli.stream_response(
        engine.stream_reply(plan.intent, request, plan.model, project=plan.project)
    )
    for written in engine.written:
        cli.print_info(f"wrote {written.path}  (/open 1 to read it)")


def run():
    applog.setup()
    # The same saved choices as the window: a model pinned there is pinned
    # here too.
    settings.load()
    if llm.is_available():
        requested = config.model
        resolved = llm.resolve_model()
        if resolved and resolved != requested:
            cli.print_info(f"'{requested}' not installed — using {resolved}.")
    else:
        cli.print_error(f"Ollama unreachable at {config.ollama_url} — start `ollama serve`.")

    mode = "auto" if config.auto_model else config.model
    cli.print_info(f"Betto {VERSION}  |  model: {mode}  |  /help for commands")

    while True:
        try:
            text = cli.get_input()
        except KeyboardInterrupt:
            cli.print_info("Bye.")
            return
        if not text:
            continue

        if text.startswith("/"):
            if not handle_slash(text):
                cli.print_error(f"Unknown command: {text}")
            continue

        # A failed turn must not end the session. Ollama going away mid-reply
        # used to print a traceback and exit, taking the conversation with it.
        try:
            answer(text)
        except KeyboardInterrupt:
            cli.print_info("Stopped.")
        except Exception as exc:
            cli.print_error(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    run()

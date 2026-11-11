"""Betto — terminal interface.

Shares brains.engine.Engine with the desktop app (see app.py), so both
front-ends behave identically.
"""

import sys

from brains import llm
from brains.engine import Engine
from config import config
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
        cli.print_info(f"Model pinned to {config.model}")
        return True

    return False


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

    if not plan.streams:
        cli.print_response(engine.handle_instant(plan.intent, text))
        return

    # Say which brain is about to answer, and why — a quality drop from a
    # fallback model is otherwise indistinguishable from the app getting worse.
    cli.print_info(f"{plan.model}  ({plan.kind} · {plan.why} · route: {plan.route_source})")
    if not plan.preloaded:
        cli.print_info("loading that model — first reply will be slow")
    cli.stream_response(engine.stream_reply(plan.intent, text, plan.model))


def run():
    if llm.is_available():
        requested = config.model
        resolved = llm.resolve_model()
        if resolved and resolved != requested:
            cli.print_info(f"'{requested}' not installed — using {resolved}.")
    else:
        cli.print_error(f"Ollama unreachable at {config.ollama_url} — start `ollama serve`.")

    mode = "auto" if config.auto_model else config.model
    cli.print_info(f"Betto v2  |  model: {mode}  |  /help for commands")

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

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
            "  /run <cmd>          — execute shell command\n"
            "  /model <name>       — switch Ollama model\n"
            "  /models             — list installed models\n"
            "  /clear              — clear conversation history\n"
            "  /gui                — open the desktop interface\n"
            "  /exit               — quit"
        )
        return True

    if text == "/tasks":
        cli.print_response(engine.handle_task("list tasks"))
        return True

    if text == "/models":
        models = llm.list_models()
        cli.print_info("\n".join(f"  {m}" for m in models) if models else "Ollama offline.")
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
        cli.print_response(tool.run(command=text[5:].strip()))
        return True

    if text.startswith("/model "):
        config.model = text[7:].strip()
        cli.print_info(f"Model set to {config.model}")
        return True

    return False


def run():
    if llm.is_available():
        requested = config.model
        resolved = llm.resolve_model()
        if resolved and resolved != requested:
            cli.print_info(f"'{requested}' not installed — using {resolved}.")
    else:
        cli.print_error(f"Ollama unreachable at {config.ollama_url} — start `ollama serve`.")

    cli.print_info(f"Betto v2  |  model: {config.model}  |  /help for commands")

    while True:
        text = cli.get_input()
        if not text:
            continue

        if text.startswith("/"):
            if not handle_slash(text):
                cli.print_error(f"Unknown command: {text}")
            continue

        intent = engine.route(text)

        if engine.is_streaming_intent(intent):
            cli.stream_response(engine.stream_reply(intent, text))
        else:
            cli.print_response(engine.handle_instant(intent, text))


if __name__ == "__main__":
    run()

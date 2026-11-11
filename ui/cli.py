import sys
from typing import Iterator

# The Windows console defaults to cp1252, which raises UnicodeEncodeError on
# Arabic, em-dashes and most non-Latin output — crashing the CLI mid-reply.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # not a reconfigurable stream
        pass

CYAN  = "\033[36m"
YELLOW= "\033[33m"
RED   = "\033[31m"
DIM   = "\033[2m"
RESET = "\033[0m"


def print_response(text: str) -> None:
    print(f"{CYAN}Betto:{RESET} {text}")


def print_info(text: str) -> None:
    print(f"{YELLOW}>{RESET} {text}")


def print_error(text: str) -> None:
    print(f"{RED}Error:{RESET} {text}", file=sys.stderr)


def get_input(prompt: str = "You: ") -> str:
    try:
        return input(f"\n{DIM}{prompt}{RESET}").strip()
    except (EOFError, KeyboardInterrupt):
        return "/exit"


def stream_response(chunks: Iterator[str]) -> str:
    """Print tokens as they arrive. Ctrl+C stops the reply, not the program.

    Closing the generator matters: it runs the engine's own cleanup, which is
    what keeps the conversation history consistent after an interrupted turn.
    """
    print(f"{CYAN}Betto:{RESET} ", end="", flush=True)
    full = ""
    try:
        for chunk in chunks:
            print(chunk, end="", flush=True)
            full += chunk
    except KeyboardInterrupt:
        print()
        print(f"{DIM}(stopped){RESET}")
        chunks.close()
        return full
    except Exception as exc:
        print()
        print(f"{RED}Reply failed:{RESET} {exc}")
        chunks.close()
        return full
    print()
    return full

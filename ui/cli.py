import sys
from typing import Iterator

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
    print(f"{CYAN}Betto:{RESET} ", end="", flush=True)
    full = ""
    for chunk in chunks:
        print(chunk, end="", flush=True)
        full += chunk
    print()
    return full

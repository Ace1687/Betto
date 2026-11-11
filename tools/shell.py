import subprocess
from tools.base import Tool


class ShellTool(Tool):
    name = "shell"
    description = "Run a shell command and return its output."

    def run(self, command: str, timeout: int = 15) -> str:
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                # text=True alone decodes with the console codepage (cp1252
                # here), so any non-ASCII byte in the output raised
                # UnicodeDecodeError instead of returning the output.
                encoding="utf-8",
                errors="replace",
            )
            out = result.stdout.strip() or result.stderr.strip()
            return out or "(no output)"
        except subprocess.TimeoutExpired:
            return f"Timed out after {timeout}s."
        except Exception as e:
            return f"Error: {e}"

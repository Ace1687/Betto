from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path.home() / ".betto"

@dataclass
class Config:
    model: str = "llama3.2"
    ollama_url: str = "http://localhost:11434"
    data_dir: Path = DATA_DIR
    max_context: int = 8
    stream: bool = True
    timeout: int = 120
    theme: str = "light"  # "light" | "dark"
    system_prompt: str = (
        "You are Betto, a concise AI assistant. "
        "Be direct and brief. No filler. No pleasantries."
    )

config = Config()

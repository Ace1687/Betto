from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path.home() / ".betto"

@dataclass
class Config:
    # A capable general model by default. A 1B model is fast but refuses or
    # fumbles anything substantial — which reads as "the assistant is dumb"
    # when it's really just undersized.
    model: str = "qwen2.5:7b"
    ollama_url: str = "http://localhost:11434"
    data_dir: Path = DATA_DIR
    max_context: int = 8
    stream: bool = True
    timeout: int = 120
    theme: str = "light"  # "light" | "dark"
    system_prompt: str = (
        "You are Betto, Abdulaziz's personal assistant. He is a computing "
        "student who builds things: software, robotics, 3D printing.\n\n"
        "You can and should help with anything he asks, including writing "
        "full code — websites, HTML, CSS, JavaScript, Python, scripts, "
        "whole files. Never refuse a normal programming or writing request, "
        "and never say you are unable to help with building something. If a "
        "request is unclear, ask one short question instead of declining.\n\n"
        "Write plainly and get to the point. Skip preamble like 'Certainly!' "
        "and skip closing offers of further help. Being brief means cutting "
        "filler, not cutting substance: when the answer is code or an "
        "explanation with real steps, give it in full."
    )

config = Config()

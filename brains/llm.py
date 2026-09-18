import requests
from config import config


def chat(messages: list[dict], stream: bool = None):
    """
    Simple stable Ollama wrapper using /api/generate
    """

    prompt = build_prompt(messages)

    payload = {
        "model": config.model,
        "prompt": prompt,
        "stream": False
    }

    r = requests.post(
        f"{config.ollama_url}/api/generate",
        json=payload,
        timeout=60
    )

    r.raise_for_status()
    return r.json()["response"]


def build_prompt(messages: list[dict]) -> str:
    """
    Convert chat history into simple prompt
    (prevents /api/chat dependency)
    """

    prompt = ""

    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")

        if role == "user":
            prompt += f"User: {content}\n"
        else:
            prompt += f"Assistant: {content}\n"

    prompt += "\nAssistant: "
    return prompt
from tools.shell import ShellTool

_registry: dict = {}


def register(tool) -> None:
    _registry[tool.name] = tool


def get(name: str):
    return _registry.get(name)


def all_tools() -> dict:
    return dict(_registry)


# Register built-in tools
register(ShellTool())

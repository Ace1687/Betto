def _ddgs_class():
    """The search client, under whichever name is installed.

    `duckduckgo_search` was renamed to `ddgs`; the old package still works but
    warns on every call and will stop being updated.
    """
    try:
        from ddgs import DDGS
        return DDGS
    except ImportError:
        pass
    try:
        from duckduckgo_search import DDGS
        return DDGS
    except ImportError:
        return None


def search(query: str, max_results: int = 5) -> list[dict]:
    DDGS = _ddgs_class()
    if DDGS is None:
        return [{"title": "Missing dependency", "body": "pip install ddgs", "url": ""}]
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
        return [
            {
                "title": r.get("title", ""),
                "body": r.get("body", ""),
                "url": r.get("href") or r.get("url", ""),
            }
            for r in results
        ]
    except Exception as e:
        return [{"title": "Search error", "body": str(e), "url": ""}]


def format_results(results: list[dict]) -> str:
    if not results:
        return "No results."
    lines = []
    for i, r in enumerate(results, 1):
        snippet = r["body"][:200].rstrip()
        lines.append(f"{i}. {r['title']}\n   {snippet}")
    return "\n".join(lines)

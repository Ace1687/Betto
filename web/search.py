def search(query: str, max_results: int = 5) -> list[dict]:
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
        return [{"title": r["title"], "body": r["body"], "url": r["href"]} for r in results]
    except ImportError:
        return [{"title": "Missing dependency", "body": "pip install duckduckgo-search", "url": ""}]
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

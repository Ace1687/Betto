class SearchFailed(Exception):
    """The search could not be run - offline, blocked, or not installed."""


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
    """Results for `query`, or an empty list if there were none.

    Raises SearchFailed when the search itself could not happen. That used
    to be reported in-band, as a single result whose title was "Search
    error" - indistinguishable, to the caller, from a real page.
    """
    DDGS = _ddgs_class()
    if DDGS is None:
        raise SearchFailed("the search package is missing (pip install ddgs)")
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
    except Exception as exc:
        raise SearchFailed(str(exc) or type(exc).__name__) from exc
    return [
        {
            "title": r.get("title", ""),
            "body": r.get("body", ""),
            "url": r.get("href") or r.get("url", ""),
        }
        for r in results
    ]


def format_results(results: list[dict]) -> str:
    if not results:
        return "No results."
    lines = []
    for i, r in enumerate(results, 1):
        snippet = r["body"][:200].rstrip()
        lines.append(f"{i}. {r['title']}\n   {snippet}")
    return "\n".join(lines)


def format_sources(results: list[dict], limit: int = 4) -> str:
    """The pages a summary was drawn from, as a Markdown list of links."""
    lines = []
    for r in results[:limit]:
        url = r.get("url", "")
        if not url.startswith(("http://", "https://")):
            continue
        # Square brackets would end the link text early.
        title = (r.get("title") or url).replace("[", "(").replace("]", ")")
        lines.append(f"- [{title[:80]}]({url})")
    if not lines:
        return ""
    return "\n\n**Sources**\n" + "\n".join(lines)

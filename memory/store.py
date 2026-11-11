"""Things Abdulaziz asked Betto to remember.

Rows here are fed into the system prompt every turn (see
`Engine._system_with_memory`), so search precision matters more than it looks:
a bad match doesn't just print noise, it tells the model something irrelevant
is important.
"""

import json
import re
from datetime import datetime

from config import config
from db import Db

# Matching on any word longer than two characters meant "the", "what" and
# "about" scored against nearly every row, so a question like "what do you
# know about my exam" pulled back unrelated memories - and once search feeds
# the model's system prompt, that junk becomes something it tries to use.
_STOP = {
    "the", "and", "but", "not", "what", "when", "where", "which", "who",
    "whom", "whose", "how", "why", "are", "was", "were", "you", "your",
    "yours", "for", "with", "that", "this", "these", "those", "have", "has",
    "had", "can", "could", "would", "should", "does", "did", "doing", "about",
    "tell", "know", "remember", "recall", "please", "there", "they", "them",
    "from", "into", "than", "then", "some", "any", "all", "its", "his", "her",
    "him", "mine", "ours", "just", "also", "too", "very", "say", "said",
}


def keywords(query: str) -> list[str]:
    """Content words from a query, lowercased and de-duplicated.

    A word-character scan rather than `split()`, so trailing punctuation
    isn't glued to a word ("exam?" never matched "exam") and non-Latin
    scripts - Arabic included - survive.
    """
    seen: list[str] = []
    for w in re.findall(r"\w+", query.lower()):
        if len(w) > 2 and w not in _STOP and w not in seen:
            seen.append(w)
    return seen


class MemoryStore:
    def __init__(self):
        self.db = Db(config.data_dir / "memory.db")
        self.db.script(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id       INTEGER PRIMARY KEY,
                content  TEXT NOT NULL,
                tags     TEXT DEFAULT '[]',
                created  TEXT NOT NULL
            );
            """
        )

    def save(self, content: str, tags: list[str] | None = None) -> int:
        return self.db.write(
            "INSERT INTO memories (content, tags, created) VALUES (?, ?, ?)",
            (content.strip(), json.dumps(tags or []), datetime.now().isoformat()),
        )

    def search(self, query: str, limit: int = 5) -> list[dict]:
        words = keywords(query)
        if not words:
            return []
        rows = self.db.query(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT 200"
        )
        scored = []
        for row in rows:
            lowered = row["content"].lower()
            score = sum(1 for w in words if w in lowered)
            if score:
                scored.append({"id": row["id"], "content": row["content"], "score": score})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:limit]

    def recent(self, limit: int = 10) -> list[dict]:
        rows = self.db.query(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in rows]

    def delete(self, memory_id: int) -> None:
        self.db.write("DELETE FROM memories WHERE id = ?", (memory_id,))

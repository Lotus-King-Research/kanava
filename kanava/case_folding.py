(
    """Search that ignores case in English and keeps Tibetan exact (#404).\n"""
    "\n"
    "Find, project search (which ⌘P also asks) and the passage list's query all match through `matcher`. A "
    "query with a\n"
    "letter that has case is compared with the text lowercased one character for one; a query without one, "
    "such as any\n"
    "Tibetan query, is compared exactly. Folding keeps a character whose lowercase is not one character of "
    "the same width,\n"
    "so the folded text has every character where the original has it: a match found in it is the match at "
    "the same place\n"
    "in the original, and its highlight lands on the right characters. Tibetan has no case, so neither a "
    "Tibetan text nor\n"
    "a Tibetan query is ever changed, tsheg included. frontend/src/find_marks.ts folds the same way, so "
    "Find's marks fall\n"
    "where these counts say."
)


class _Lower(dict):
    """Each character's fold, worked out the first time it is met."""

    def __missing__(self, code):
        lower = chr(code).lower()
        folded = ord(lower) if len(lower) == 1 and (ord(lower) > 0xFFFF) == (code > 0xFFFF) else code
        self[code] = folded
        return folded


_LOWER = _Lower()


def fold(text):
    (
        """`text` with its letters lowercased one for one: every position in the result is the same """
        "position in `text`."
    )
    return text.lower() if text.isascii() else text.translate(_LOWER)


def cased(query):
    """Whether case can matter to `query`: it has a letter with an upper and a lower case."""
    return query.lower() != query.upper()


def matcher(query):
    (
        """The query to look for and how to read each text for it: folded when case can matter, else """
        "exactly as written."
    )
    return (fold(query), fold) if cased(query) else (query, str)


def install(db):
    """`kanava_fold(text)` for SQL, so a search that reads the library with SQL folds as `fold` does."""
    db.create_function(
        'kanava_fold', 1, lambda value: fold(value) if isinstance(value, str) else value, deterministic=True
    )

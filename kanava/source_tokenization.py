"""Pinned, offline Tibetan word tokenization over exact source slices."""

import logging
from functools import lru_cache
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unicodedata import category
from warnings import catch_warnings, filterwarnings
from zipfile import ZipFile

from botok import WordTokenizer
from botok.config import Config

from .errors import fail
from .integrity import WHITESPACE, digest

PACK = Path(__file__).with_name("resources") / "botok" / "general.zip"
PACK_SHA = "54cd194354f21d034d45c1e382dc93a0fc029c1d403e8f265cf468a7a49745b7"
OPTIONS = {"split_affixes": False}
LOCK = Lock()
STRIP_SPACES = "".join(sorted(WHITESPACE))


@lru_cache(maxsize=1)
def _engine():
    data = PACK.read_bytes()
    if digest(data) != PACK_SHA:
        fail("INTEGRITY_CHECK_FAILED", "The installed Botok dictionary differs from the pinned release.", 500)
    with TemporaryDirectory(prefix="kanava-botok-") as directory, ZipFile(BytesIO(data)) as archive:
        archive.extractall(directory)
        config = Config.from_path(Path(directory) / "general")
        for component in (config.dictionary, config.adjustments):
            for paths in component.values():
                paths.sort()
        with catch_warnings():
            filterwarnings(
                "ignore", message="Beware of unexpected results: input string contains the non-expanded char"
            )
            tokenizer = WordTokenizer(config=config, build_trie=True)
    return tokenizer, data


def prepare_tokenizer():
    """Build the process-wide dictionary before the first Ready transaction needs it."""
    try:
        with LOCK:
            _engine()
    except Exception:
        # Keep unrelated work available. Tokenization retries the same verified load on demand.
        logging.getLogger(__name__).exception("Could not preload the Tibetan dictionary.")


def word_tokens(text, *, split_affixes=OPTIONS["split_affixes"]):
    with LOCK:
        tokenizer, dictionary = _engine()
        return tokenizer.tokenize(text, split_affixes=split_affixes), dictionary


def word_chunks(text):
    tokens, dictionary = word_tokens(text)
    chunks, cursor = [], 0
    for token in tokens:
        start, end = token.start, token.start + token.len
        if not cursor <= start < end <= len(text):
            fail("TOKEN_SNAPSHOT_INVALID", "Botok word spans do not partition the exact Tibetan source.")
        # The general pack can leave a standalone tsheg after closing punctuation.
        # Retain every such separator without guessing an uncovered word.
        chunks.extend(_punctuation_gap(text[cursor:start]))
        chunk = text[start:end].strip(STRIP_SPACES)
        if chunk:
            chunks.append(chunk)
        cursor = end
    chunks.extend(_punctuation_gap(text[cursor:]))
    return chunks, dictionary


def _punctuation_gap(text):
    for char in text:
        if char in WHITESPACE:
            continue
        if not category(char).startswith("P"):
            fail("TOKEN_SNAPSHOT_INVALID", "Botok word spans omit a non-punctuation source character.")
        yield char


def retain_profile(repo, db, dictionary):
    return repo.artifact(
        db,
        {
            "schema_version": 1,
            "profile_id": "botok-general-1",
            "engine": "botok",
            "version": version("botok"),
            "options": OPTIONS,
            "dictionary_release": "https://github.com/Esukhia/botok-data/releases/tag/v0.0.1",
            "dictionary_ref": repo.artifact(db, dictionary, "application/zip"),
            "projection": (
                "Exact scalar spans with outer whitespace and unclaimed punctuation retained separately."
            ),
        },
    )

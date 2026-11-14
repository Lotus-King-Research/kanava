"""Pinned, offline Tibetan word tokenization over exact source slices."""
from functools import lru_cache
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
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
        fail("HASH_MISMATCH", "The installed Botok dictionary differs from the pinned release.", 500)
    with TemporaryDirectory(prefix="kanava-botok-") as directory, ZipFile(BytesIO(data)) as archive:
        archive.extractall(directory)
        config = Config.from_path(Path(directory) / "general")
        for component in (config.dictionary, config.adjustments):
            for paths in component.values():
                paths.sort()
        with catch_warnings():
            filterwarnings("ignore", message="Beware of unexpected results: input string contains the non-expanded char")
            tokenizer = WordTokenizer(config=config, build_trie=True)
    return tokenizer, data


def word_chunks(text):
    with LOCK:
        tokenizer, dictionary = _engine()
        tokens = tokenizer.tokenize(text, **OPTIONS)
    chunks, cursor = [], 0
    for token in tokens:
        start, end = token.start, token.start + token.len
        if not cursor <= start < end <= len(text) or any(c not in WHITESPACE for c in text[cursor:start]):
            fail("TOKEN_SNAPSHOT_INVALID", "Botok word spans do not partition the exact Tibetan source.")
        chunk = text[start:end].strip(STRIP_SPACES)
        if chunk:
            chunks.append(chunk)
        cursor = end
    if any(c not in WHITESPACE for c in text[cursor:]):
        fail("TOKEN_SNAPSHOT_INVALID", "Botok word spans omit the end of the Tibetan source.")
    return chunks, dictionary


def retain_profile(repo, db, dictionary):
    return repo.artifact(db, {"schema_version": 1, "profile_id": "botok-general-1",
        "engine": "botok", "version": version("botok"), "options": OPTIONS,
        "dictionary_release": "https://github.com/Esukhia/botok-data/releases/tag/v0.0.1",
        "dictionary_ref": repo.artifact(db, dictionary, "application/zip"),
        "projection": "Exact scalar spans with leading and trailing whitespace restored as separate tokens."})

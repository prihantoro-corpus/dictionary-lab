import json
import pathlib

BASE_DIR = pathlib.Path(r"C:/Users/priha/Documents/dictionary-lab")
CACHE_DIR = BASE_DIR / ".cache"

def get_cache_path(corpus_id: str) -> pathlib.Path:
    """Return the full path to the cache file for a given corpus.
    The file name is ``corpus_<id>_ngrams.json``.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_id = corpus_id.replace("/", "_")
    return CACHE_DIR / f"corpus_{safe_id}_ngrams.json"

def read_cache(path: pathlib.Path):
    """Read JSON from a cache file and return the Python object."""
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)

def write_cache(path: pathlib.Path, data) -> None:
    """Write ``data`` (a JSON‑serialisable object) to ``path``.
    The target directory is created if missing.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

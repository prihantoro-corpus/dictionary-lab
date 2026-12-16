import pathlib
import json

# Base directories (adjust if needed)
BASE_DIR = pathlib.Path(r"C:/Users/priha/Documents/dictionary-lab")
CORPORA_DIR = BASE_DIR / "corpora"
CACHE_DIR = BASE_DIR / ".cache"

def get_corpus_path(corpus_id: str) -> pathlib.Path:
    """Return the folder path for a given corpus identifier.
    - "user" refers to the workspace root (all *.txt files under BASE_DIR).
    - Any other id is looked up under CORPORA_DIR/<id>.
    """
    if corpus_id == "user":
        return BASE_DIR
    return CORPORA_DIR / corpus_id

def load_corpus_text(corpus_id: str) -> str:
    """Read all *.txt files from the corpus directory and concatenate them.
    Files are read in UTF‑8; any decoding errors are ignored.
    Returns a single large string.
    """
    corpus_path = get_corpus_path(corpus_id)
    if not corpus_path.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {corpus_path}")
    texts = []
    # For the "user" corpus we include all sub‑folders except .cache and assets
    exclude_dirs = {".cache", "assets"}
    for txt_file in corpus_path.rglob("*.txt"):
        if txt_file.parent.name in exclude_dirs:
            continue
        try:
            texts.append(txt_file.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
    return "\n".join(texts)

# ---------------------------------------------------------------------
# N‑gram builder (POS‑augmented)
# ---------------------------------------------------------------------
import spacy
from collections import defaultdict

# Load a small English model – it ships with spaCy and requires no licence
nlp = spacy.load("en_core_web_sm")

def _process_chunk(chunk: str, n_range: range) -> dict:
    """Process a chunk of text and return a partial n‑gram dict.
    The returned dict has the shape {str(n): {posPattern: {tokenString: count}}}.
    """
    doc = nlp(chunk)
    tokens = [t.text for t in doc]
    poses = [t.pos_ for t in doc]
    partial = {str(n): defaultdict(lambda: defaultdict(int)) for n in n_range}
    for n in n_range:
        for i in range(len(tokens) - n + 1):
            token_ng = " ".join(tokens[i:i+n])
            pos_ng   = " ".join(poses[i:i+n])
            partial[str(n)][pos_ng][token_ng] += 1
    return partial

def _merge_dicts(main: dict, other: dict) -> None:
    """Merge `other` into `main` in‑place. Both have the same nested structure.
    """
    for n_key, pos_map in other.items():
        main_pos = main.setdefault(n_key, defaultdict(lambda: defaultdict(int)))
        for pos_pat, token_map in pos_map.items():
            main_token = main_pos.setdefault(pos_pat, defaultdict(int))
            for token, cnt in token_map.items():
                main_token[token] += cnt

def build_ngrams(text: str, n_min: int = 2, n_max: int = 6, chunk_size: int = 1_000_000) -> dict:
    """Generate POS‑augmented n‑grams for the whole text.
    - `n_min`/`n_max` define the range of n‑gram lengths.
    - For large inputs we split the text into ~`chunk_size`‑byte chunks to keep memory low.
    Returns a plain dict ready for JSON serialization.
    """
    n_range = range(n_min, n_max + 1)
    # Initialize an empty structure with the same nested default factories
    result = {str(n): defaultdict(lambda: defaultdict(int)) for n in n_range}
    # Split by byte size but keep line boundaries for nicer chunking
    start = 0
    text_len = len(text)
    while start < text_len:
        end = min(start + chunk_size, text_len)
        # Avoid cutting a word in the middle – backtrack to the last whitespace
        if end < text_len:
            back = text.rfind(" ", start, end)
            if back != -1:
                end = back
        chunk = text[start:end]
        partial = _process_chunk(chunk, n_range)
        _merge_dicts(result, partial)
        start = end
    # Convert defaultdicts to plain dicts for JSON output
    plain = {}
    for n_key, pos_map in result.items():
        plain[n_key] = {pos: dict(tok) for pos, tok in pos_map.items()}
    return plain

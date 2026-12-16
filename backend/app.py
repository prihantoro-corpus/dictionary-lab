import json
import pathlib
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .pipeline import load_corpus_text, build_ngrams
from .cache import get_cache_path, read_cache, write_cache

app = FastAPI()

# Serve static front‑end files
app.mount("/", StaticFiles(directory=str(pathlib.Path(__file__).parent.parent / "static"), html=True), name="static")

@app.get("/api/ngrams")
async def get_ngrams(corpus: str):
    """Return cached N‑gram JSON for the given corpus.
    If not cached, generate it on the fly (chunked for large corpora) and cache it.
    """
    cache_path = get_cache_path(corpus)
    if cache_path.is_file():
        data = read_cache(cache_path)
        return JSONResponse(content=data)

    # Load raw text (user workspace or built‑in corpora)
    try:
        text = load_corpus_text(corpus)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Corpus not found")

    # Build n‑grams for n=2..6
    data = build_ngrams(text)
    write_cache(cache_path, data)
    return JSONResponse(content=data)

@app.get("/api/expanded")
async def get_expanded(corpus: str, n: int, ngram: str):
    """Return the full token‑level list for a specific token n‑gram.
    The backend keeps a simple per‑corpus cache of the full token list in the same JSON.
    For this MVP we reuse the aggregated data: the caller can retrieve the count directly.
    """
    cache_path = get_cache_path(corpus)
    if not cache_path.is_file():
        raise HTTPException(status_code=404, detail="Cache not built yet")
    data = read_cache(cache_path)
    n_str = str(n)
    # Find the POS pattern that contains the requested token n‑gram
    for pos_pat, tokens in data.get(n_str, {}).items():
        if ngram in tokens:
            # Return just the count for now (full list could be added later)
            return {"ngram": ngram, "pos_pattern": pos_pat, "count": tokens[ngram]}
    raise HTTPException(status_code=404, detail="N‑gram not found")

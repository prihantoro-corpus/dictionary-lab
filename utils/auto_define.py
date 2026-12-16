import json
import os
import math
import re
from typing import Dict, List, Tuple, Any
import duckdb


OVERRIDES_FILE = "personal_overrides.json"
DB_FILE = "dictionary.duckdb"


def load_overrides(overrides_path: str = OVERRIDES_FILE) -> Dict[str, Any]:
    if os.path.exists(overrides_path):
        try:
            with open(overrides_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_overrides(overrides: Dict[str, Any], overrides_path: str = OVERRIDES_FILE) -> None:
    with open(overrides_path, "w", encoding="utf-8") as f:
        json.dump(overrides, f, indent=2, ensure_ascii=False)


def assess_undefined_words(
    where_clause: str = "1=1",
    params: Tuple = (),
    overrides_path: str = OVERRIDES_FILE,
    batch_size: int = 25,
    sec_per_batch: float = 3.0,
) -> Dict[str, Any]:
    """
    Assess how many unique (token, pos) pairs in the active corpus lack a definition.
    Returns counts, sorted word list (most frequent first), and estimated duration.
    """
    if not os.path.exists(DB_FILE):
        return {
            "total_unique": 0,
            "undefined_words": [],
            "undefined_count": 0,
            "batch_size": batch_size,
            "num_batches": 0,
            "est_minutes": 0.0,
        }

    from pipeline.indexing import get_connection

    conn, _ = get_connection()
    cols = {r[0].lower() for r in conn.execute("DESCRIBE tokens").fetchall()}
    pos_expr = "COALESCE(tag, 'NA')" if "tag" in cols else ("COALESCE(pos, 'NA')" if "pos" in cols else "'NA'")
    query = f"""
        SELECT LOWER(token) AS tok, {pos_expr} AS pos_tag, COUNT(*) AS freq
        FROM tokens
        WHERE {where_clause}
          AND regexp_matches(token, '^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ''-]*$')
        GROUP BY tok, pos_tag
        ORDER BY freq DESC
    """
    rows = conn.execute(query, list(params)).fetchall()

    overrides = load_overrides(overrides_path)
    undefined: List[Tuple[str, str, int]] = []
    for tok, pos_tag, freq in rows:
        existing_def = overrides.get(tok, {}).get(pos_tag, {}).get("definition", "").strip()
        if not existing_def:
            undefined.append((tok, pos_tag, freq))

    num_batches = math.ceil(len(undefined) / batch_size) if undefined else 0
    est_minutes = (num_batches * sec_per_batch) / 60.0

    return {
        "total_unique": len(rows),
        "undefined_words": undefined,
        "undefined_count": len(undefined),
        "batch_size": batch_size,
        "num_batches": num_batches,
        "est_minutes": est_minutes,
    }


def generate_batch_definitions(ai_helper: Any, batch: List[Tuple[str, str, int]]) -> Dict[str, str]:
    """
    Send a batch of (token, pos, freq) tuples to the AI helper and parse JSON definitions.
    Returns a dict mapping "token|pos" -> "definition".
    """
    items_str = "\n".join([f'- "{tok}|{pos}"' for tok, pos, _ in batch])
    prompt = (
        "You are a concise lexicographer. Provide a clear, 1-sentence dictionary definition "
        "for each word and part-of-speech pair below.\n"
        "Return ONLY a valid JSON object where each key is the exact \"word|POS\" string "
        "and each value is the definition string. No markdown fences, no extra text.\n\n"
        f"Words:\n{items_str}"
    )

    raw = ai_helper._call_ai(prompt, max_tokens=1800)
    if not raw:
        return {}

    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return {str(k): str(v).strip() for k, v in parsed.items() if str(v).strip()}
    except Exception:
        # Fallback: try extracting JSON object substring
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, dict):
                    return {str(k): str(v).strip() for k, v in parsed.items() if str(v).strip()}
            except Exception:
                pass
    return {}

import re

_URL_OR_EMAIL_RE = re.compile(r"(https?://|www\.|@)", re.IGNORECASE)
_HAS_DIGIT_RE = re.compile(r"\d")
_PUNCT_ONLY_RE = re.compile(r"^[^\w\s]+$")
_NOISY_CHAR_RE = re.compile(r"[<>{}\[\]|\\/~`^*_]")


def _to_text(val) -> str:
    if not val:
        return ""
    if isinstance(val, (list, tuple)):
        s = " ".join(str(x) for x in val)
    else:
        s = str(val)
    # Strip sentence boundary tags if present before scoring
    s = re.sub(r"</?s>", "", s).strip()
    return s


def score_sentence(left_text, node_text, right_text, collocate: str | None = None) -> float:
    """
    Scores a concordance sentence using GDEX-inspired heuristics (Kilgarriff et al., 2008).
    Higher score = cleaner, more readable, more prototypical dictionary example.
    """
    left_str = _to_text(left_text)
    node_str = _to_text(node_text)
    right_str = _to_text(right_text)
    full_text = f"{left_str} {node_str} {right_str}".strip()
    if not full_text:
        return -100.0

    left_tokens = left_str.split() if left_str else []
    node_tokens = node_str.split() if node_str else []
    right_tokens = right_str.split() if right_str else []
    tokens = left_tokens + node_tokens + right_tokens
    n_tok = len(tokens)

    score = 0.0

    # 1. Sentence length (ideal: 10–25 tokens)
    if 10 <= n_tok <= 25:
        score += 30.0
    elif 7 <= n_tok < 10 or 25 < n_tok <= 32:
        score += 15.0
    elif n_tok < 6:
        score -= 25.0
    elif n_tok > 40:
        score -= 30.0

    # 2. Whole-sentence completeness (capital start + sentence-final punctuation)
    first_tok = tokens[0] if tokens else ""
    last_tok = tokens[-1] if tokens else ""
    if first_tok and first_tok[0].isupper():
        score += 15.0
    else:
        score -= 10.0

    if full_text[-1] in ".!?":
        score += 15.0
    else:
        score -= 10.0

    # 3. Low noise (URLs, emails, digits, noisy symbols, excessive punctuation/quotes)
    if _URL_OR_EMAIL_RE.search(full_text):
        score -= 40.0

    digit_tokens = sum(1 for t in tokens if _HAS_DIGIT_RE.search(t))
    if digit_tokens > 0:
        score -= min(25.0, digit_tokens * 8.0)

    noisy_chars = len(_NOISY_CHAR_RE.findall(full_text))
    if noisy_chars > 0:
        score -= min(30.0, noisy_chars * 10.0)

    quote_count = full_text.count('"') + full_text.count("'") + full_text.count("“") + full_text.count("”")
    if quote_count > 2:
        score -= 10.0

    # All-caps words (acronyms/headings)
    all_caps = sum(1 for t in tokens if len(t) > 1 and t.isalpha() and t.isupper())
    if all_caps > 1:
        score -= min(20.0, all_caps * 6.0)

    # Prefer single-clause sentences (no or fewer commas)
    comma_count = full_text.count(",")
    if comma_count == 0:
        score += 15.0
    else:
        score -= min(45.0, comma_count * 15.0)

    # 4. Target word position (avoid very start or very end)
    if len(left_tokens) >= 2 and len(right_tokens) >= 2:
        score += 8.0

    # 5. Collocate proximity bonus (if applicable)
    if collocate:
        col_lower = collocate.lower()
        min_dist = None
        for idx, t in enumerate(left_tokens[::-1], start=1):
            if t.lower().strip(".,!?;:\"'()") == col_lower:
                min_dist = idx
                break
        for idx, t in enumerate(right_tokens, start=1):
            if t.lower().strip(".,!?;:\"'()") == col_lower:
                if min_dist is None or idx < min_dist:
                    min_dist = idx
                break
        if min_dist is not None:
            score += max(0.0, 12.0 - min_dist * 1.5)

    return round(score, 2)


def rank_kwic_lines(lines: list[dict], limit: int, collocate: str | None = None) -> list[dict]:
    """Scores and ranks a list of KWIC dicts by GDEX score (descending) and returns top `limit`."""
    for item in lines:
        item["gdex_score"] = score_sentence(
            item.get("left", ""),
            item.get("node", ""),
            item.get("right", ""),
            collocate=collocate or item.get("col_token"),
        )
    lines.sort(key=lambda x: x.get("gdex_score", 0.0), reverse=True)
    return lines[:limit]

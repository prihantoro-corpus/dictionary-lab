import streamlit as st
from stats import frequency, collocation, kwic

# Wrapper to invalidate cache when corpus changes
# The 'corpus_hash' argument must change when the DB changes.
# We will use total_tokens as a simple proxy for the hash.

@st.cache_data(persist="disk", show_spinner=False)
def get_metrics(corpus_hash, token, where_clause="1=1", params=(), pos_tag=None):
    return frequency.get_metrics(token, where_clause, params, pos_tag)

@st.cache_data(persist="disk", show_spinner=False)
def get_max_frequency(corpus_hash, where_clause="1=1", params=()):
    return frequency.get_max_frequency(where_clause, params)

@st.cache_data(persist="disk", show_spinner=False)
def get_pmw_range(corpus_hash, where_clause="1=1", params=()):
    return frequency.get_pmw_range(where_clause, params)

@st.cache_data(persist="disk", show_spinner=False)
def get_ngrams(corpus_hash, token, limit=10, where_clause="1=1", params=(), stop_words=None, skip_punct=True, pos_tag=None, include_tags=False):
    # Retrieve raw results from collocation (may include POS tag)
    raw = collocation.get_ngrams(token, limit, where_clause, params, stop_words, skip_punct, pos_tag, include_tags)
    if include_tags:
        return raw
    # Strip POS tag column if present, handling both 2‑tuple and 3‑tuple rows
    cleaned = {}
    for k, rows in raw.items():
        cleaned_rows = []
        for row in rows:
            if len(row) == 3:
                ngram, _, freq = row
            else:
                ngram, freq = row
            cleaned_rows.append((ngram, freq))
        cleaned[k] = cleaned_rows
    return cleaned

@st.cache_data(persist="disk", show_spinner=False)
def get_collocates(corpus_hash, token, window=5, limit=20, where_clause="1=1", params=(), stop_words=None, allowed_words=None, skip_punct=True, pos_tag=None, measure="Log-Likelihood", v=3):
    return collocation.get_collocates(token, window, limit, where_clause, params, stop_words, allowed_words, skip_punct, pos_tag, measure=measure)

@st.cache_data(persist="disk", show_spinner=False)
def get_collocate_rank(corpus_hash, token, collocate, window=5, where_clause="1=1", params=(), stop_words=None, allowed_words=None, skip_punct=True, pos_tag=None, measure="Log-Likelihood"):
    return collocation.get_collocate_rank(token, collocate, window, where_clause, params, stop_words, allowed_words, skip_punct, pos_tag, measure=measure)

@st.cache_data(persist="disk", show_spinner=False)
def get_kwic_lines(corpus_hash, token, window=7, limit=50, where_clause="1=1", params=(), pos_tag=None, use_gdex=True, gdex_v=2):
    return kwic.get_kwic_lines(token, window, limit, where_clause, params, pos_tag, use_gdex=use_gdex)

@st.cache_data(persist="disk", show_spinner=False)
def get_collocate_kwic(corpus_hash, token, collocate, window=7, limit=5, where_clause="1=1", params=(), pos_tag=None, use_gdex=True, gdex_v=2):
    return kwic.get_collocate_kwic(token, collocate, window, limit, where_clause, params, pos_tag, use_gdex=use_gdex)

@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_metrics(corpus_hash, phrase, where_clause="1=1", params=(), skip_punct=True):
    return frequency.get_phrase_metrics(phrase, where_clause=where_clause, params=params, skip_punct=skip_punct)

@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_ngrams(corpus_hash, phrase, limit=10, where_clause="1=1", params=(), stop_words=None, skip_punct=True):
    return collocation.get_phrase_ngrams(phrase, limit, where_clause, params, stop_words, skip_punct)

@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_collocates(corpus_hash, phrase, window=5, limit=20, where_clause="1=1", params=(), stop_words=None, allowed_words=None, skip_punct=True, measure="Log-Likelihood"):
    return collocation.get_phrase_collocates(phrase, limit=limit, window=window, where_clause=where_clause, params=params, stop_words=stop_words, allowed_words=allowed_words, skip_punct=skip_punct, measure=measure)

@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_collocate_rank(corpus_hash, phrase, collocate, window=5, where_clause="1=1", params=(), stop_words=None, allowed_words=None, skip_punct=True, measure="Log-Likelihood"):
    return collocation.get_phrase_collocate_rank(phrase, collocate, window, where_clause, params, stop_words, allowed_words, skip_punct, measure=measure)

@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_kwic_lines(corpus_hash, phrase, window=7, limit=50, where_clause="1=1", params=(), skip_punct=True, use_gdex=True, gdex_v=2):
    return kwic.get_phrase_kwic_lines(phrase, window, limit, where_clause, params, skip_punct=skip_punct, use_gdex=use_gdex)
@st.cache_data(persist="disk", show_spinner=False)
def get_phrase_collocate_kwic(corpus_hash, phrase, collocate, window=7, limit=5, where_clause="1=1", params=(), skip_punct=True, use_gdex=True, gdex_v=2):
    return kwic.get_phrase_collocate_kwic(phrase, collocate, window, limit, where_clause, params, skip_punct=skip_punct, use_gdex=use_gdex)

def get_parallel_extra(corpus_hash, src_results, tgt_corpus):
    return kwic.get_parallel_extra(src_results, tgt_corpus)

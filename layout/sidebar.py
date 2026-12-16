import streamlit as st
import duckdb
from pipeline.converters import SUPPORTED_UPLOAD_TYPES, ConvertedFile
import os
import json
import tempfile
import time
from pipeline.indexing import get_connection
import math

CACHE_COLUMNS = ['id', 'token', 'tag', 'lemma', 'corpus', 'file_id', 'sentence_id', 'doc_id', 'sentence_num']
from pipeline.overrides_io import load_overrides, save_overrides

CORPORA_DIR = os.path.join(os.getcwd(), "corpora")

# Maximum number of corpora that can be loaded simultaneously on Streamlit Cloud
MAX_CORPORA_CLOUD = 3

WORDLIST_DEFAULTS_BY_LANGUAGE = {
    'English': {'AWL', 'CEFR', 'GSL'},
    'Indonesian': {'USER-DEFINED: ID-TBIK'},
}

# Built-in corpus filename prefix -> language
CORPUS_PREFIX_LANGUAGE = {
    'bawe': 'English', 'en': 'English',
    'id': 'Indonesian', 'jv': 'Javanese', 'ar': 'Arabic',
    'ch': 'Chinese', 'jp': 'Japanese', 'kr': 'Korean',
}

def _infer_loaded_corpus_language():
    """Infer language from loaded built-in corpus names (e.g. 'id-koslat-full', 'BAWE').
    Returns a language only if all loaded corpora agree, else None."""
    import re as _re
    langs = set()
    for name in st.session_state.get('loaded_corpora', []) or []:
        prefix = _re.split(r'[-_ ]', str(name).lower(), maxsplit=1)[0]
        lang = CORPUS_PREFIX_LANGUAGE.get(prefix)
        if lang is None:
            return None
        langs.add(lang)
    return langs.pop() if len(langs) == 1 else None

def _on_source_language_change():
    """Source Language radio callback.
    Keeps a copy of the language that survives the radio being hidden (Streamlit drops
    widget state when a widget is not rendered) and asks wordlist defaults to follow it."""
    lang = st.session_state.get('corpus_language', 'English')
    st.session_state['_source_language'] = lang
    st.session_state['_wl_lang_request'] = lang

def _wordlist_widget_keys(name):
    """All checkbox keys controlling one wordlist (main list + User-Defined expander)."""
    keys = [f"wl_cb_{name}"]
    if name.startswith('USER-DEFINED: '):
        try:
            for f in os.listdir("wordlist"):
                if f.endswith('.txt') and f"USER-DEFINED: {os.path.splitext(f)[0].upper()}" == name:
                    keys.append(f"wl_cb_{f}")
        except Exception:
            pass
    return keys

def _on_wordlist_toggle(name, widget_key):
    """Checkbox callback: store the choice and mirror it to the twin checkbox."""
    val = bool(st.session_state.get(widget_key, True))
    st.session_state.setdefault('active_wordlists', {})[name] = val
    for k in _wordlist_widget_keys(name):
        if k != widget_key:
            st.session_state[k] = val

def _wordlist_checkbox(name, label, widget_key):
    """Renders a wordlist checkbox whose state lives in st.session_state['active_wordlists']."""
    active = st.session_state.setdefault('active_wordlists', {})
    if name not in active:
        active[name] = True  # Default to active if newly added
    if st.session_state.get(widget_key) != active[name]:
        st.session_state[widget_key] = active[name]
    val = st.checkbox(label, key=widget_key, on_change=_on_wordlist_toggle, args=(name, widget_key))
    active[name] = val
    return val

def _wordlist_target_language():
    """Decides which language the wordlist defaults should follow (latest change wins):
    1. the user picked a Source Language,
    2. the loaded corpora changed -> detect from built-in corpus names, else Source Language,
    3. very first run -> same as 2.
    Returns None when nothing changed."""
    ss = st.session_state
    source_lang = ss.get('_source_language') or ss.get('corpus_language', 'English')
    lang = ss.pop('_wl_lang_request', None)

    loaded_sig = tuple(sorted(ss.get('loaded_corpora', []) or []))
    if ss.get('_wl_loaded_sig') != loaded_sig:
        ss['_wl_loaded_sig'] = loaded_sig
        if lang is None and loaded_sig:
            lang = _infer_loaded_corpus_language() or source_lang

    if lang is None and '_wl_defaults_lang' not in ss:
        lang = _infer_loaded_corpus_language() or source_lang
    return lang

def _apply_wordlist_language_defaults():
    """Tick/untick wordlists by default based on the corpus language.
    Only runs when the language changes, so manual choices are kept afterwards."""
    lang = _wordlist_target_language()
    if not lang or st.session_state.get('_wl_defaults_lang') == lang:
        return
    st.session_state['_wl_defaults_lang'] = lang
    defaults = WORDLIST_DEFAULTS_BY_LANGUAGE.get(lang)
    if defaults is None:
        return  # other languages: leave current selection untouched
    try:
        from wordlist import manager as wl_manager
        names = set(wl_manager.load_wordlists().keys())
        if wl_manager.HAS_CEFR:
            names.add('CEFR')
    except Exception:
        return
    active = st.session_state.setdefault('active_wordlists', {})
    for name in names:
        on = name in defaults
        active[name] = on
        for k in _wordlist_widget_keys(name):
            st.session_state[k] = on

def _is_streamlit_cloud():
    """Detect if running on Streamlit Community Cloud."""
    return os.environ.get('STREAMLIT_SHARING_MODE') is not None or os.path.exists('/mount/src')

@st.cache_data
def get_corpora():
    """Returns list of corpora names already indexed as .duckdb files."""
    corpora = []
    
    # 1. Search corpora directory
    if os.path.exists(CORPORA_DIR):
        for f in os.listdir(CORPORA_DIR):
            if f.endswith('.duckdb'):
                corpora.append(os.path.splitext(f)[0])
                
    # 2. Search root directory (for explicitly tracked large corpora like bawe.duckdb)
    root_dir = os.getcwd()
    for f in os.listdir(root_dir):
        if f.endswith('.duckdb') and f != 'dictionary.duckdb' and not f.startswith('test'):
            name = os.path.splitext(f)[0]
            if name not in corpora:
                corpora.append(name)
                
    return sorted(corpora)

def get_disk_corpora():
    """Returns a dictionary of {corpus_name: filename} from the relative corpora/ folder."""
    if not os.path.exists(CORPORA_DIR):
        return {}
    
    disk_files = {}
    valid_exts = {'.xml', '.txt', '.xlsx', '.csv'}
    for f in os.listdir(CORPORA_DIR):
        name, ext = os.path.splitext(f)
        if ext.lower() in valid_exts:
            disk_files[name] = f
    return disk_files

REPO_URL = "https://github.com/prihantoro-corpus/dictionary-lab"

def render_licence():
    """Renders the About / Licence section at the bottom of the sidebar."""
    st.sidebar.divider()
    with st.sidebar.expander("📜 About / Licence", expanded=False):
        st.markdown(
            f"""
| Component | Licence |
|---|---|
| Source code | [GNU AGPL-3.0-or-later]({REPO_URL}/blob/main/LICENSE) |
| Documentation, manual & original data | [CC BY-NC 4.0]({REPO_URL}/blob/main/LICENSE-DOCS) |
| Third-party corpora/tools (BAWE, ICNALE, BPPT, TreeTagger, …) | Their original licences |
"""
        )

def clean_name(n):
    """Helper to map common filenames to cleaner names."""
    if "EN-BPPT" in n: return "EN-BPPT"
    if "KOSLAT" in n: return "KOSLAT"
    return n

@st.cache_data
def get_metadata_keys(corpora=None):
    """Returns list of unique keys found in metadata JSON, optionally filtered by corpora."""
    conn, is_shared = get_connection()
    try:
        where_sql = ""
        params = []
        if corpora:
            placeholders = ",".join(["?"] * len(corpora))
            where_sql = f"AND corpus IN ({placeholders})"
            params = list(corpora)
        
        query = f"""
            SELECT DISTINCT unnest(json_keys(metadata)) as k 
            FROM tokens 
            WHERE metadata IS NOT NULL {where_sql}
        """
        res = conn.execute(query, params).fetchall()
        return sorted([r[0] for r in res])
    except Exception:
        return []
    finally:
        if not is_shared:
            conn.close()

@st.cache_data
def get_metadata_values(key, corpora=None):
    """Returns list of unique values for a specific metadata key, optionally filtered."""
    conn, is_shared = get_connection()
    try:
        where_sql = ""
        params = []
        if corpora:
            placeholders = ",".join(["?"] * len(corpora))
            where_sql = f"AND corpus IN ({placeholders})"
            params = list(corpora)

        if key in CACHE_COLUMNS:
            query = f"SELECT DISTINCT {key} as v FROM tokens WHERE 1=1 {where_sql} ORDER BY v"
        else:
            query = f"""
                SELECT DISTINCT json_extract_string(metadata, '$.{key}') as v 
                FROM tokens 
                WHERE 1=1 {where_sql} 
                ORDER BY v
            """
        res = conn.execute(query, params).fetchall()
        vals = [r[0] for r in res if r[0] is not None]
        # Add N/A if there are tokens without this metadata key
        has_null = any(r[0] is None for r in res)
        if has_null:
            vals.append("None/N/A")
        return vals
    except Exception:
        return []
    finally:
        if not is_shared:
            conn.close()

def render():
    # Inject CSS fix for selectbox dropdown popover clickability and top z-index
    st.markdown(
        """
        <style>
        section[data-testid="stSidebar"] div[data-baseweb="select"] {
            z-index: 100 !important;
            pointer-events: auto !important;
        }
        section[data-testid="stSidebar"] div[data-baseweb="popover"],
        section[data-testid="stSidebar"] div[data-baseweb="menu"],
        section[data-testid="stSidebar"] div[role="listbox"],
        section[data-testid="stSidebar"] ul[role="listbox"] {
            z-index: 200 !important;
            pointer-events: auto !important;
        }
        section[data-testid="stSidebar"] li[role="option"] {
            cursor: pointer !important;
            pointer-events: auto !important;
        }
        </style>
        """,
        unsafe_allow_html=True
    )
    
    # Manual Link at the top
    st.sidebar.markdown(
        '<div style="text-align: left; margin-bottom: 10px;">'
        '<a href="https://docs.google.com/document/d/1x-arcEkxjMc_9DeBYZUcGxnrWl0JW0Bj5_N6o_Jfyfc/edit?usp=drive_link" '
        'target="_blank" style="text-decoration: none; color: #1976d2; font-size: 16px; font-weight: bold;">'
        '📖 Manual</a><br/>'
        '<span style="font-size: 12px; color: gray;">Version 110726</span>'
        '</div>',
        unsafe_allow_html=True
    )
    st.sidebar.title("DICTIONARY EDITOR")
    
    # Initialize session state
    if 'is_parallel' not in st.session_state:
        st.session_state['is_parallel'] = False
    if 'corpus_language' not in st.session_state:
        # Restore the last chosen Source Language (widget state is dropped while the radio is hidden)
        st.session_state['corpus_language'] = st.session_state.get('_source_language', 'English')
    if 'target_language' not in st.session_state:
        st.session_state['target_language'] = 'Indonesian'
    
    # --- Corpus Selection Section ---
    with st.sidebar.expander("📁 Corpus Selection", expanded=True):
        # 1. Choose Parallel vs Monolingual
        is_parallel = st.toggle("Parallel Corpus Mode", value=st.session_state['is_parallel'])
        st.session_state['is_parallel'] = is_parallel

        # Initialize session state for corpus selection
        if 'corpus_selection_mode' not in st.session_state:
            st.session_state['corpus_selection_mode'] = None
        if 'staged_files' not in st.session_state:
            st.session_state['staged_files'] = []
        if 'staged_builtin' not in st.session_state:
            st.session_state['staged_builtin'] = []

        # Step 1: Show initial selection buttons or the selected mode interface
        if st.session_state['corpus_selection_mode'] is None:
            st.caption("Choose how to add corpora:")
            col1, col2, col3 = st.columns(3)
            
            if col1.button("📤 File Upload", use_container_width=True):
                st.session_state['corpus_selection_mode'] = "File Upload"
                st.rerun()
            
            if col2.button("📚 Built-in", use_container_width=True):
                st.session_state['corpus_selection_mode'] = "Built-in Corpora"
                st.rerun()
                
            if col3.button("🌐 Online", use_container_width=True):
                st.session_state['corpus_selection_mode'] = "Online Corpus"
                st.rerun()

        if st.session_state['corpus_selection_mode'] is not None:
            lang_options = ['English', 'Indonesian', 'Malagasy', 'Swahili', 'Other']
            if not is_parallel:
                st.caption("Select Source Language:")
                if 'corpus_language' not in st.session_state or st.session_state['corpus_language'] not in lang_options:
                    st.session_state['corpus_language'] = 'English'
                st.radio(
                    "Source Language", 
                    lang_options, 
                    key="corpus_language",
                    on_change=_on_source_language_change
                )
            else:
                st.info("🔗 **Parallel Mode Active**")
                colA, colB = st.columns(2)
                with colA:
                    if 'corpus_language' not in st.session_state or st.session_state['corpus_language'] not in lang_options:
                        st.session_state['corpus_language'] = 'English'
                    st.radio(
                        "Source Language", 
                        lang_options, 
                        key="corpus_language",
                        on_change=_on_source_language_change
                    )
                with colB:
                    if 'target_language' not in st.session_state or st.session_state['target_language'] not in lang_options:
                        st.session_state['target_language'] = 'Indonesian'
                    st.radio(
                        "Target Language", 
                        lang_options, 
                        key="target_language"
                    )

            # Step 2: Show appropriate interface based on mode
            if st.session_state['corpus_selection_mode'] == "File Upload":
                if not is_parallel:
                    st.caption("📤 Upload one or more corpus files (DOCX, PDF):")
                    uploaded_files = st.file_uploader(
                        "Select files",
                        type=SUPPORTED_UPLOAD_TYPES,
                        accept_multiple_files=True,
                        key="mono_upload"
                    )
                    if uploaded_files:
                        st.session_state['staged_files'] = [(uf.name, uf.getvalue()) for uf in uploaded_files]
                        st.info(f"📋 **{len(uploaded_files)} file(s) ready**")
                    else:
                        st.session_state['staged_files'] = []
                else:
                    st.markdown("**1. Source Corpus**")
                    src_selection = st.file_uploader("Upload Source File", type=['xml', 'txt'], key="ups_src")
                    st.markdown("**2. Target Corpus**")
                    tgt_selection = st.file_uploader("Upload Target File", type=['xml', 'txt'], key="ups_tgt")
                    st.session_state['staged_parallel'] = (src_selection, tgt_selection) if src_selection and tgt_selection else None

            elif st.session_state['corpus_selection_mode'] == "Built-in Corpora":
                disk_corpora_map = get_disk_corpora()
                db_corpora = get_corpora()
                available_corpora = sorted(list(set([clean_name(c) for c in disk_corpora_map.keys()] + db_corpora)))
                if not available_corpora:
                    st.warning("No built-in or indexed corpora found.")
                    st.session_state['staged_parallel'] = None
                else:
                    if not is_parallel:
                        st.caption("📚 Select from available built-in corpora:")
                        mode_b = st.radio("Selection Mode", ["Single Corpus (Radio)", "Multiple Corpora (Checkboxes)"], horizontal=True, key="builtin_select_mode")
                        if mode_b == "Single Corpus (Radio)":
                            chosen_corpus = st.radio("Choose corpus:", options=available_corpora, key="mono_builtin_radio")
                            st.session_state['staged_builtin'] = [chosen_corpus] if chosen_corpus else []
                        else:
                            selected_builtin = []
                            st.caption("Select corpora to load:")
                            if _is_streamlit_cloud():
                                st.info(f"\u2601\ufe0f Cloud mode: max **{MAX_CORPORA_CLOUD}** corpora at a time to stay within memory limits.")
                            for corp in available_corpora:
                                if st.checkbox(corp, value=True, key=f"builtin_cb_{corp}"):
                                    selected_builtin.append(corp)
                            if _is_streamlit_cloud() and len(selected_builtin) > MAX_CORPORA_CLOUD:
                                st.warning(f"\u26a0\ufe0f You selected {len(selected_builtin)} corpora but the cloud limit is {MAX_CORPORA_CLOUD}. Only the first {MAX_CORPORA_CLOUD} will be loaded.")
                                selected_builtin = selected_builtin[:MAX_CORPORA_CLOUD]
                            st.session_state['staged_builtin'] = selected_builtin
                    else:
                        st.markdown("**1. Source Corpus**")
                        src_selection = st.radio("Select Source Corpus", options=available_corpora, key="para_src_builtin")
                        st.markdown("**2. Target Corpus**")
                        tgt_selection = st.radio("Select Target Corpus", options=available_corpora, key="para_tgt_builtin")
                        st.session_state['staged_parallel'] = (src_selection, tgt_selection) if src_selection and tgt_selection else None

            elif st.session_state['corpus_selection_mode'] == "Online Corpus":
                st.caption("🌐 Build Corpus from Online Sources:")
                online_mode = st.radio("Source Mode", ["YouTube", "Mastodon", "BlueSky", "Link Collection", "Keyword Search", "Detik.com"], horizontal=True, key="online_mode_radio")
                st.session_state['online_builder_mode'] = online_mode
                
                if online_mode == "YouTube":
                    st.session_state['online_url'] = st.text_input("YouTube Video URL", placeholder="https://www.youtube.com/watch?v=...", key="online_yt_url")
                    st.session_state['online_yt_mode'] = st.radio("What to extract?", ["both", "transcript", "comments"], horizontal=True, key="online_yt_mode_sb")
                    if st.session_state['online_yt_mode'] in ["comments", "both"]:
                        col1, col2 = st.columns(2)
                        with col1:
                            st.session_state['online_yt_max_comments'] = st.selectbox("Max Comments", [10, 50, 100, 250, 500], index=2, key="online_yt_max_comments_sb")
                        with col2:
                            st.session_state['online_yt_strategy'] = st.selectbox("Comment Selection", ["From top (Fastest)", "From bottom", "Random", "By likes", "By keyword"], key="online_yt_strategy_sb")
                        if st.session_state.get('online_yt_strategy') == "By keyword":
                            kw_input = st.text_input("Comment Keywords (comma separated)", key="online_yt_kw_input")
                            st.session_state['online_yt_keywords'] = [k.strip() for k in kw_input.split(',') if k.strip()] if kw_input else []
                elif online_mode == "Mastodon" or online_mode == "BlueSky":
                    urls = st.text_area(f"{online_mode} URLs (one per line)", placeholder="https://...", key="online_social_urls")
                    st.session_state['online_urls'] = [u.strip() for u in urls.split('\n') if u.strip()]
                    st.session_state['online_social_mode'] = st.radio("Extract:", ["both", "post", "replies"], horizontal=True, key="online_social_mode_sb")
                    if st.session_state['online_social_mode'] in ["replies", "both"]:
                        col1, col2 = st.columns(2)
                        with col1:
                            st.session_state['online_social_max'] = st.selectbox("Max Replies", [10, 50, 100, 250], index=2, key="online_social_max_sb")
                        with col2:
                            st.session_state['online_social_strategy'] = st.selectbox("Reply Selection", ["From top (Fastest)", "From bottom", "Random", "By likes", "By keyword"], key="online_social_strategy_sb")
                        if st.session_state.get('online_social_strategy') == "By keyword":
                            kw_input = st.text_input("Reply Keywords (comma separated)", key="online_social_kw_input")
                            st.session_state['online_social_keywords'] = [k.strip() for k in kw_input.split(',') if k.strip()] if kw_input else []
                elif online_mode == "Link Collection":
                    urls = st.text_area("URLs to scrape (one per line)", placeholder="https://...", key="online_link_coll_urls")
                    st.session_state['online_urls'] = [u.strip() for u in urls.split('\n') if u.strip()]
                elif online_mode == "Detik.com":
                    detik_mode = st.radio("Scrape Mode", ["By Tag", "By Section"], horizontal=True, key="online_detik_mode_sb")
                    st.session_state['online_detik_mode'] = detik_mode
                    if detik_mode == "By Tag":
                        st.session_state['online_detik_tag'] = st.text_input("Tag Keyword", value="ppds", placeholder="ppds, stunting, pemilu, ai", key="online_detik_tag_input")
                    else:
                        section_options = [
                            "News (https://news.detik.com/indeks)",
                            "Food (https://food.detik.com/indeks)",
                            "Hikmah (https://www.detik.com/hikmah/indeks)",
                            "Finance (https://finance.detik.com/indeks)",
                            "Health (https://health.detik.com/indeks)",
                            "Inet (https://inet.detik.com/indeks)",
                            "Hot (https://hot.detik.com/indeks)",
                            "Sport (https://sport.detik.com/indeks)",
                            "Travel (https://travel.detik.com/indeks)",
                            "Oto (https://oto.detik.com/indeks)",
                            "Wolipop (https://wolipop.detik.com/indeks)",
                            "Edu (https://edu.detik.com/indeks)",
                            "Properti (https://properti.detik.com/indeks)",
                            "Custom Section URL..."
                        ]
                        sec_choice = st.selectbox("Select Detik Section", section_options, index=0, key="online_detik_sec_sb")
                        if sec_choice == "Custom Section URL...":
                            st.session_state['online_detik_section'] = st.text_input("Enter Custom Section Index URL", value="https://food.detik.com/indeks", key="online_detik_custom_sec_input")
                        else:
                            m = re.search(r'\((https?://[^\)]+)\)', sec_choice)
                            st.session_state['online_detik_section'] = m.group(1) if m else sec_choice.split()[0].lower()
                    
                    st.session_state['online_detik_count'] = st.radio("Target Article Count", [10, 50, 100, 150, 200, 300, "All (Max 500)"], index=2, horizontal=True, key="online_detik_count_radio")
                    
                    enable_date_filter = st.checkbox("📅 Filter by Date Range", value=False, key="online_detik_date_filter_cb")
                    if enable_date_filter:
                        import datetime
                        d_col1, d_col2 = st.columns(2)
                        with d_col1:
                            st.session_state['online_detik_start_date'] = st.date_input("Start Date", value=datetime.date.today() - datetime.timedelta(days=30), key="online_detik_start_date_input")
                        with d_col2:
                            st.session_state['online_detik_end_date'] = st.date_input("End Date", value=datetime.date.today(), key="online_detik_end_date_input")
                    else:
                        st.session_state['online_detik_start_date'] = None
                        st.session_state['online_detik_end_date'] = None
                elif online_mode == "Keyword Search":
                    kw = st.text_input("Keywords (comma separated)", placeholder="corpus linguistics, parsing", key="online_kw_input")
                    st.session_state['online_keywords'] = [k.strip() for k in kw.split(',') if k.strip()]
                    
                    st.session_state['online_max_links'] = st.radio("Max Links to Fetch", [25, 50, 75, 100], index=1, horizontal=True, key="online_max_links_sb")
                    
                    if st.button("🔍 Find Links"):
                        if not st.session_state['online_keywords']:
                            st.warning("Please provide keywords.")
                        else:
                            with st.spinner("Searching for links..."):
                                from pipeline.online_corpus import build_online_corpus
                                params = {
                                    'keywords': st.session_state['online_keywords'],
                                    'max_results': st.session_state['online_max_links'],
                                    'language': st.session_state.get('corpus_language', 'English')
                                }
                                links, _ = build_online_corpus("keyword_fetch", params)
                                if links:
                                    st.session_state['keyword_found_links'] = links
                                else:
                                    st.warning("No links found.")
                                    if 'keyword_found_links' in st.session_state:
                                        del st.session_state['keyword_found_links']
                                        
                    if st.session_state.get('keyword_found_links'):
                        st.caption("Select links to scrape (Easy-to-scrape domains at top):")
                        scraped_links = []
                        for link in st.session_state['keyword_found_links']:
                            if st.checkbox(link, value=True, key=f"online_link_cb_{link}"):
                                scraped_links.append(link)
                        st.session_state['online_links_to_scrape'] = scraped_links
                        
                        if st.session_state['online_links_to_scrape']:
                            est_time = max(1, len(st.session_state['online_links_to_scrape']) // 15)
                            if is_parallel:
                                est_time = max(1, len(st.session_state['online_links_to_scrape']) // 3) # Much longer for sentence-by-sentence translation
                            st.info(f"⏱️ Estimated processing time: ~{est_time} minute(s)")
        
        # Step 3: Load Corpus button
        st.divider()
        if not is_parallel:
            has_staged_content = False
            if st.session_state['corpus_selection_mode'] == "File Upload" and st.session_state.get('staged_files'):
                has_staged_content = True
            elif st.session_state['corpus_selection_mode'] == "Built-in Corpora" and st.session_state.get('staged_builtin'):
                has_staged_content = True
            elif st.session_state['corpus_selection_mode'] == "Online Corpus":
                has_staged_content = True
        else:
            if st.session_state.get('corpus_selection_mode') == "Online Corpus":
                has_staged_content = True
            else:
                has_staged_content = st.session_state.get('staged_parallel') is not None
        
        if st.button("🚀 Load Corpus", type="primary", use_container_width=True, disabled=not has_staged_content):
            start_time_total = time.time()
            loaded_names = []
            
            # 1. Process Monolingual Uploads
            if not is_parallel and st.session_state['corpus_selection_mode'] == "File Upload" and st.session_state['staged_files']:
                from pipeline import ingest
                parser = ingest.CorpusParser()
                
                for uploaded_file in st.session_state['staged_files']:
                    # uploaded_file is a tuple (original_name, raw_bytes)
                    original_name, raw_bytes = uploaded_file
                    corpus_name_display = os.path.splitext(original_name)[0]
                    with st.spinner(f"Processing {original_name}..."):
                        try:
                            start_time = time.time()
                            with ConvertedFile(original_name, raw_bytes) as conv:
                                parser.process_file(conv.path, corpus_name_display, lang_code=st.session_state.get('corpus_language', 'English'))
                            end_time = time.time()
                            loaded_names.append(corpus_name_display)
                            st.success(f"Corpus '{corpus_name_display}' successfully loaded in {end_time - start_time:.2f} seconds.")
                        except Exception as e:
                            if "used by another process" in str(e):
                                st.error(f"❌ Failed to load {original_name}: Database locked by another process.")
                            else:
                                st.error(f"❌ Failed to load {original_name}: {e}")
            
            # 2. Process Parallel Uploads
            elif is_parallel and st.session_state.get('staged_parallel'):
                src_selection, tgt_selection = st.session_state['staged_parallel']
                from pipeline import ingest
                parser = ingest.CorpusParser()
                disk_corpora_map = get_disk_corpora()
                clean_to_disk = {clean_name(k): k for k in disk_corpora_map.keys()}
                
                db_corpora = get_corpora()
                def load_parallel_unit(selection, label):
                   if isinstance(selection, str):
                       # Built-in logic
                       if selection in db_corpora:
                           return selection
                       elif selection in clean_to_disk:
                           disk_key = clean_to_disk[selection]
                           f_path = os.path.join(CORPORA_DIR, disk_corpora_map[disk_key])
                           parser.process_file(f_path, selection, lang_code=st.session_state.get('corpus_language') if label == "SRC" else st.session_state.get('target_language'))
                           return selection
                       return None
                   else:
                       # Upload logic
                       tmp_fd, tmp_path = tempfile.mkstemp()
                       try:
                           with os.fdopen(tmp_fd, 'wb') as tmp:
                               tmp.write(selection.getvalue())
                           name = os.path.splitext(selection.name)[0]
                           parser.process_file(tmp_path, name, lang_code=st.session_state.get('corpus_language') if label == "SRC" else st.session_state.get('target_language'))
                           return name
                       finally:
                           if os.path.exists(tmp_path): os.remove(tmp_path)

                with st.spinner("Processing Source..."):
                    src_name = load_parallel_unit(src_selection, "SRC")
                with st.spinner("Processing Target..."):
                    tgt_name = load_parallel_unit(tgt_selection, "TGT")
                
                loaded_names = [src_name, tgt_name]
                st.session_state['parallel_pair'] = (src_name, tgt_name)
                
                # Alignment Check (Simple sentence count check)
                conn, _ = get_connection()
                src_count = conn.execute("SELECT COUNT(DISTINCT sentence_id) FROM tokens WHERE corpus=?", (src_name,)).fetchone()[0]
                tgt_count = conn.execute("SELECT COUNT(DISTINCT sentence_id) FROM tokens WHERE corpus=?", (tgt_name,)).fetchone()[0]
                
                if src_count != tgt_count:
                    st.warning(f"⚠️ **Alignment Warning**: Source has {src_count} sentences, Target has {tgt_count}. Results may mismatch.")
                else:
                    st.success(f"✅ Parallel Corpora perfectly aligned ({src_count} sentences).")
            
            # Process Online Corpus
            elif st.session_state['corpus_selection_mode'] == "Online Corpus":
                from pipeline import ingest
                from pipeline.online_corpus import build_online_corpus
                parser = ingest.CorpusParser()
                
                mode = st.session_state.get('online_builder_mode', '').lower().replace(' ', '_').replace('.', '')
                if mode == "link_collection": mode = "links"
                if mode == "keyword_search": mode = "keyword"
                if mode == "detikcom": mode = "detik"
                
                params = {}
                if mode == "youtube":
                    params['url'] = st.session_state.get('online_url', '')
                    params['mode'] = st.session_state.get('online_yt_mode', 'both')
                    params['max_comments'] = st.session_state.get('online_yt_max_comments', 100)
                    params['selection_strategy'] = st.session_state.get('online_yt_strategy', 'From top (Fastest)')
                    params['keywords'] = st.session_state.get('online_yt_keywords', [])
                elif mode in ("mastodon", "bluesky", "links"):
                    params['urls'] = st.session_state.get('online_urls', [])
                    params['links'] = st.session_state.get('online_urls', [])
                    params['mode'] = st.session_state.get('online_social_mode', 'both')
                    params['max_comments'] = st.session_state.get('online_social_max', 100)
                    params['selection_strategy'] = st.session_state.get('online_social_strategy', 'From top (Fastest)')
                    params['keywords'] = st.session_state.get('online_social_keywords', [])
                elif mode == "keyword":
                    params['keywords'] = st.session_state.get('online_keywords', [])
                    if 'online_links_to_scrape' in st.session_state:
                        mode = "keyword_scrape"
                        params['links'] = st.session_state['online_links_to_scrape']
                    else:
                        st.error("Please click 'Find Links' and select links first.")
                        st.stop()
                elif mode == "detik":
                    det_mode = st.session_state.get('online_detik_mode', 'By Tag')
                    params['scrape_mode'] = "tag" if det_mode == "By Tag" else "section"
                    params['tag'] = st.session_state.get('online_detik_tag', 'ppds')
                    params['section_target'] = st.session_state.get('online_detik_section', 'news')
                    params['target_count'] = st.session_state.get('online_detik_count', 100)
                    params['start_date'] = st.session_state.get('online_detik_start_date')
                    params['end_date'] = st.session_state.get('online_detik_end_date')
                
                progress_bar = st.progress(0)
                status_text = st.empty()
                
                def ui_progress_callback(fraction, message):
                    progress_bar.progress(fraction)
                    status_text.text(message)
                    
                files, warning = build_online_corpus(mode, params, progress_callback=ui_progress_callback)
                    
                if warning:
                    st.warning(warning)
                        
                if files:
                    corpus_clean_name = f"Online_{mode.capitalize()}"
                    if mode == "keyword_scrape":
                        corpus_clean_name = "Online_Keyword"
                    elif mode == "detik":
                        target_lbl = params['section_target'] if params['scrape_mode'] == 'section' else params['tag']
                        clean_lbl = target_lbl.replace('https://', '').replace('/', '_').replace('.', '_')
                        corpus_clean_name = f"Detik_{clean_lbl}"
                    
                    # Show which URLs were scraped
                    scraped_urls = [f.get('url') for f in files if f.get('url')]
                    if scraped_urls:
                        with st.expander(f"🌐 Successfully scraped {len(scraped_urls)} webpages"):
                            for u in scraped_urls:
                                st.markdown(f"- [{u}]({u})")
                    
                    # Combine all files into one big file and ingest it
                    suffix = ".xml" if mode == "detik" or any(isinstance(f, dict) and f.get('filename', '').endswith('.xml') for f in files) else ".txt"
                    tmp_fd, tmp_path = tempfile.mkstemp(suffix=suffix)
                    try:
                        with os.fdopen(tmp_fd, 'w', encoding='utf-8') as tmp:
                            for file_data in files:
                                tmp.write(file_data['content'])
                                tmp.write("\n")
                        
                        if not is_parallel:
                            status_text.text(f"Starting NLP processing for {corpus_clean_name}...")
                            parser.process_file(tmp_path, corpus_clean_name, lang_code=st.session_state.get('corpus_language', 'English'), progress_callback=ui_progress_callback)
                            loaded_names.append(corpus_clean_name)
                        else:
                            import spacy
                            from pipeline.translator import translate_sentences
                            
                            status_text.text("Segmenting sentences for parallel translation...")
                            # Segment using SpaCy Sentencizer before translation
                            with open(tmp_path, 'r', encoding='utf-8') as f:
                                raw_text = f.read()
                                
                            nlp = spacy.blank("en")
                            nlp.add_pipe('sentencizer')
                            # Because it could be very large, parse in chunks if needed. For 500k words, it's fine.
                            doc = nlp(raw_text)
                            sentences = [s.text.strip() for s in doc.sents if s.text.strip()]
                            
                            # Auto-translate
                            target_lang = st.session_state.get('target_language', 'English')
                            translated_sentences = translate_sentences(sentences, target_lang, progress_callback=ui_progress_callback)
                            
                            # Ingest both!
                            src_name = f"{corpus_clean_name}_SRC"
                            tgt_name = f"{corpus_clean_name}_TGT"
                            
                            tmp_fd_src, tmp_path_src = tempfile.mkstemp(suffix=".txt")
                            tmp_fd_tgt, tmp_path_tgt = tempfile.mkstemp(suffix=".txt")
                            
                            try:
                                with os.fdopen(tmp_fd_src, 'w', encoding='utf-8') as fs:
                                    fs.write("\n".join(sentences))
                                with os.fdopen(tmp_fd_tgt, 'w', encoding='utf-8') as ft:
                                    ft.write("\n".join(translated_sentences))
                                    
                                status_text.text(f"Ingesting Source Corpus ({src_name})...")
                                parser.process_file(tmp_path_src, src_name, lang_code=st.session_state.get('corpus_language', 'English'), progress_callback=ui_progress_callback)
                                
                                status_text.text(f"Ingesting Target Corpus ({tgt_name})...")
                                parser.process_file(tmp_path_tgt, tgt_name, lang_code=target_lang, progress_callback=ui_progress_callback)
                                
                                loaded_names.extend([src_name, tgt_name])
                                st.session_state['parallel_pair'] = (src_name, tgt_name)
                            finally:
                                if os.path.exists(tmp_path_src): os.remove(tmp_path_src)
                                if os.path.exists(tmp_path_tgt): os.remove(tmp_path_tgt)
                        
                        # Clean up UI state
                        if 'keyword_found_links' in st.session_state:
                            del st.session_state['keyword_found_links']
                    except Exception as e:
                        st.error(f"❌ Failed to process online corpus: {e}")
                    finally:
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                        status_text.empty()
                        progress_bar.empty()
                else:
                    st.error("No content could be retrieved from the online source.")

            # Process built-in corpora
            elif st.session_state['corpus_selection_mode'] == "Built-in Corpora" and st.session_state['staged_builtin']:
                from pipeline import ingest
                parser = ingest.CorpusParser()
                disk_corpora_map = get_disk_corpora()
                
                # Create reverse mapping: clean_name -> disk_key
                clean_to_disk = {clean_name(k): k for k in disk_corpora_map.keys()}
                db_corpora = get_corpora()
                
                for corpus_clean_name in st.session_state['staged_builtin']:
                    with st.spinner(f"Loading {corpus_clean_name}..."):
                        if corpus_clean_name in db_corpora:
                            loaded_names.append(corpus_clean_name)
                        elif corpus_clean_name in clean_to_disk:
                            disk_key = clean_to_disk[corpus_clean_name]
                            f_path = os.path.join(CORPORA_DIR, disk_corpora_map[disk_key])
                            try:
                                start_time = time.time()
                                parser.process_file(f_path, corpus_clean_name, lang_code=st.session_state.get('corpus_language', 'English'))
                                end_time = time.time()
                                loaded_names.append(corpus_clean_name)
                                st.success(f"Corpus '{corpus_clean_name}' successfully loaded in {end_time - start_time:.2f} seconds.")
                            except Exception as e:
                                if "used by another process" in str(e):
                                     st.error(f"❌ Failed to load {corpus_clean_name}: Database locked by another process (Try closing other python scripts).")
                                else:
                                     st.error(f"❌ Failed to load {corpus_clean_name}: {e}")
            
            # Activate loaded corpora immediately
            if loaded_names:
                current_loaded = st.session_state.get('loaded_corpora', [])
                new_loaded = list(set(current_loaded + loaded_names))
                
                # Enforce max corpora limit on Streamlit Cloud
                if _is_streamlit_cloud() and len(new_loaded) > MAX_CORPORA_CLOUD:
                    st.warning(f"\u26a0\ufe0f Cloud memory limit: only {MAX_CORPORA_CLOUD} corpora can be active. Keeping the {MAX_CORPORA_CLOUD} most recently loaded.")
                    # Prioritize newly loaded corpora, then fill with existing
                    new_loaded = (loaded_names + [c for c in current_loaded if c not in loaded_names])[:MAX_CORPORA_CLOUD]
                
                st.session_state['loaded_corpora'] = new_loaded
                st.session_state['last_selection'] = st.session_state['loaded_corpora']
                
                # Re-attach databases to the active memory connection
                from pipeline.indexing import get_connection, attach_corpora
                conn, _ = get_connection()
                attach_corpora(conn, st.session_state['loaded_corpora'])
                
                # Clear staged items
                st.session_state['staged_files'] = []
                st.session_state['staged_builtin'] = []
                st.session_state['corpus_selection_mode'] = None
                
                st.cache_data.clear()
                total_time = time.time() - start_time_total
                mins = int(total_time // 60)
                secs = int(total_time % 60)
                time_str = f" Load completed in {mins} minutes and {secs} seconds." if total_time >= 1 else ""
                st.session_state['corpus_loaded_success_msg'] = f"Corpus loaded successfully: '{', '.join(loaded_names)}'.{time_str}"
                st.rerun()
        
        # Reset button
        if st.session_state['corpus_selection_mode'] is not None:
            if st.button("↩️ Back to Selection", use_container_width=True):
                st.session_state['corpus_selection_mode'] = None
                st.session_state['staged_files'] = []
                st.session_state['staged_builtin'] = []
                st.rerun()

    # --- Language-based wordlist defaults ---
    # When the corpus language changes (Source Language radio, or the language detected
    # from loaded built-in corpus names), reset which wordlists are ticked:
    #   English    -> AWL, CEFR, GSL on; everything else off
    #   Indonesian -> USER-DEFINED: ID-TBIK on; everything else off
    _apply_wordlist_language_defaults()

    # --- User-Defined Wordlists ---
    with st.sidebar.expander("📝 User-Defined Wordlists", expanded=False):
        st.caption("Upload .txt files to check against your corpus searches. One word per line.")
        uploaded_wordlists = st.file_uploader("Upload Wordlists (.txt)", type=['txt'], accept_multiple_files=True, key="user_wl_upload")
        
        if uploaded_wordlists:
            if st.button("💾 Save Wordlists", use_container_width=True, key="save_wl"):
                from wordlist import manager
                # Ensure wordlist directory exists
                if not os.path.exists("wordlist"):
                    os.makedirs("wordlist")
                    
                saved_count = 0
                for wl_file in uploaded_wordlists:
                    file_path = os.path.join("wordlist", wl_file.name)
                    try:
                        with open(file_path, "wb") as f:
                            f.write(wl_file.getvalue())
                        saved_count += 1
                    except Exception as e:
                        st.error(f"Failed to save {wl_file.name}: {e}")
                
                if saved_count > 0:
                    st.success(f"Saved {saved_count} wordlist(s)!")
                    # Clear the cache so it reloads immediately
                    manager._cache = {}
                    st.rerun()
                    
        # Show existing user lists
        try:
            val_files = [f for f in os.listdir("wordlist") if f.endswith(".txt") and f.lower() != "basic_english.csv"] 
            if val_files:
                st.caption("**Active Wordlists:**")
                if 'active_wordlists' not in st.session_state:
                    st.session_state['active_wordlists'] = {}
                    
                for f in val_files:
                    list_key = f"USER-DEFINED: {os.path.splitext(f)[0].upper()}"
                    _wordlist_checkbox(list_key, f, f"wl_cb_{f}")
        except:
            pass

    # --- Personal Overrides File (Persistence) ---
    with st.sidebar.expander("🛠️ Personal Overrides Management", expanded=True):
        st.caption("Manage your personal JSON dictionary file:")
        
        col1, col2 = st.columns(2)
        
        if col1.button("📂 Open Existing", use_container_width=True):
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.wm_attributes('-topmost', 1)
            file_path = filedialog.askopenfilename(filetypes=[("JSON files", "*.json")])
            root.destroy()
            
            if file_path:
                st.session_state['personal_file_path'] = file_path
                loaded_data = load_overrides(file_path)
                if loaded_data is not None:
                    st.session_state['overrides'] = loaded_data
                    st.success(f"Loaded from {file_path}!")
                else:
                    st.error("Failed to load file.")
                st.rerun()

        if col2.button("🆕 Create New", use_container_width=True):
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.wm_attributes('-topmost', 1)
            file_path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON files", "*.json")])
            root.destroy()
            
            if file_path:
                st.session_state['personal_file_path'] = file_path
                try:
                    save_overrides(file_path, {})
                    st.session_state['overrides'] = {}
                    st.success(f"Created new file: {file_path}")
                except Exception as e:
                    st.error(f"Could not create file: {e}")
                st.rerun()

        p_path = st.session_state.get('personal_file_path', 'personal_overrides.json')
        st.info(f"**Current file:**\n`{p_path}`")

        if st.button("🔄 Sync from File (Read)", help="Re-load overrides from your personal JSON file into the current session (discards unsaved session changes).", use_container_width=True):
             loaded_data = load_overrides(p_path)
             if loaded_data is not None:
                 st.session_state['overrides'] = loaded_data
                 st.success(f"Synced from {p_path}!")
                 st.rerun()
             else:
                 st.error("Failed to load from file.")
        
        st.sidebar.divider()
        if st.sidebar.button("🗑️ Clear All Corpus Data", help="Delete all tokens from the database."):
            try:
                # Close memory connection first so Windows releases file handles
                if 'duckdb_conn' in st.session_state:
                    try:
                        st.session_state.duckdb_conn.close()
                    except: pass
                    del st.session_state['duckdb_conn']
                
                if os.path.exists(CORPORA_DIR):
                    for f in os.listdir(CORPORA_DIR):
                        if f.endswith('.duckdb') or f.endswith('.duckdb.wal'):
                            try: os.remove(os.path.join(CORPORA_DIR, f))
                            except: pass
                
                # Re-initialize empty memory view
                from pipeline.indexing import get_connection, attach_corpora
                conn, _ = get_connection()
                attach_corpora(conn, [])
                
                st.sidebar.warning("Database cleared!")
                st.session_state['loaded_corpora'] = []
                st.session_state['last_selection'] = []
                st.cache_data.clear()
                st.rerun()
            except Exception as e:
                st.sidebar.error(f"Error clearing: {e}")

    # --- Active Search & Filtering ---
    st.sidebar.divider()
    
    # Check if corpora are loaded
    if 'loaded_corpora' not in st.session_state:
        st.session_state['loaded_corpora'] = []
    
    active_corpora = st.session_state['loaded_corpora']
    
    # In parallel mode, we only search the Source corpus
    if st.session_state.get('is_parallel') and st.session_state.get('parallel_pair'):
        src_name = st.session_state['parallel_pair'][0]
        if src_name in active_corpora:
            active_corpora = [src_name]
    
    # If nothing loaded, stop here
    if not active_corpora:
        st.sidebar.warning("⚠️ No corpora loaded. Use **Corpus Selection** above to load corpora.")
        render_licence()
        return {
            'where_clause': "1=0",
            'params': [],
            'stop_words': [],
            'collocate_filter': [],
            'no_corpora': True
        }

    
    # --- Random Words Explorer ---
    with st.sidebar.expander("🎲 Random Words", expanded=False):
        from stats.frequency import get_distinct_pos_tags, get_random_words

        rw_placeholders = ", ".join(["?"] * len(active_corpora))
        rw_where = f"corpus IN ({rw_placeholders})"
        rw_params = tuple(active_corpora)

        rw_n = st.slider("Number of words (n)", min_value=5, max_value=10, value=5, key="rw_n")

        pos_options = get_distinct_pos_tags(rw_where, rw_params)
        selected_pos = []
        if pos_options:
            selected_pos = st.multiselect(
                "POS",
                options=pos_options,
                default=[],
                placeholder="All POS",
                key="rw_pos",
            )

        col_abs_min, col_abs_max = st.columns(2)
        with col_abs_min:
            abs_min = st.number_input("Freq Min", min_value=1, value=1, step=1, key="rw_abs_min")
        with col_abs_max:
            abs_max = st.number_input("Freq Max (0=∞)", min_value=0, value=0, step=10, key="rw_abs_max")

        col_rel_min, col_rel_max = st.columns(2)
        with col_rel_min:
            rel_min = st.number_input("PMW Min", min_value=0.0, value=0.0, step=1.0, format="%.2f", key="rw_rel_min")
        with col_rel_max:
            rel_max = st.number_input("PMW Max (0=∞)", min_value=0.0, value=0.0, step=10.0, format="%.2f", key="rw_rel_max")

        zipf_range = st.slider("Zipf Band", min_value=1, max_value=5, value=(1, 5), key="rw_zipf")

        filter_sig = (
            tuple(active_corpora),
            rw_n,
            tuple(selected_pos),
            abs_min,
            abs_max,
            rel_min,
            rel_max,
            zipf_range,
        )

        roll_clicked = st.button("🎲 Roll Random Words", key="rw_roll_btn", use_container_width=True)
        if roll_clicked or st.session_state.get("rw_filter_sig") != filter_sig or "rw_results" not in st.session_state:
            st.session_state["rw_filter_sig"] = filter_sig
            st.session_state["rw_results"] = get_random_words(
                n=rw_n,
                where_clause=rw_where,
                params=rw_params,
                pos_tags=selected_pos if selected_pos else None,
                abs_min=abs_min,
                abs_max=abs_max if abs_max > 0 else None,
                rel_min=rel_min if rel_min > 0 else None,
                rel_max=rel_max if rel_max > 0 else None,
                zipf_min=zipf_range[0],
                zipf_max=zipf_range[1],
            )

        rw_results = st.session_state.get("rw_results", [])
        if not rw_results:
            st.caption("No words match the selected filters.")
        else:
            for idx, item in enumerate(rw_results):
                pos_badge = f" `{item['pos']}`" if item['pos'] else ""
                if st.button(
                    f"🔍 {item['word']}",
                    key=f"rw_word_btn_{idx}_{item['word']}",
                    use_container_width=True,
                ):
                    st.session_state["search_box"] = item["word"]
                    st.session_state["main_nav"] = "Search"
                    st.rerun()
                st.caption(
                    f"{pos_badge.strip() + ' | ' if pos_badge else ''}"
                    f"Freq: `{item['freq']}` | PMW: `{item['pmw']}` | Zipf: `{item['zipf']}`"
                )

    # --- Wordlists Section ---
    from wordlist import manager as wl_manager
    loaded_wlists = wl_manager.load_wordlists()
    
    with st.sidebar.expander("📚 Wordlists", expanded=False):
        st.caption("Active Wordlists for profiling & entry badges:")
        
        if 'active_wordlists' not in st.session_state:
            st.session_state['active_wordlists'] = {}
            
        all_wl_names = list(loaded_wlists.keys())
        if wl_manager.HAS_CEFR and "CEFR" not in all_wl_names:
            all_wl_names.insert(0, "CEFR")
            
        if not all_wl_names:
            st.caption("No wordlists found in `wordlist/` folder.")
        else:
            for wl_name in sorted(all_wl_names):
                _wordlist_checkbox(wl_name, f"🏷️ {wl_name}", f"wl_cb_{wl_name}")
                
        st.write("---")
        if st.button("📊 Open Vocabulary Profiler", key="btn_open_profiler", use_container_width=True):
            st.session_state['main_nav'] = "Vocabulary Profiler"
            st.rerun()

    st.sidebar.title("METADATA")
    meta_keys = get_metadata_keys(active_corpora)
    selected_metadata = {}
    
    # ⏱️ Select Feature of Time Attribute in Sidebar
    time_candidate_options = list(meta_keys)
    for col in ['corpus', 'doc_id', 'file_id']:
        if col not in time_candidate_options:
            time_candidate_options.append(col)
            
    if time_candidate_options:
        if 'selected_time_attribute' not in st.session_state or st.session_state['selected_time_attribute'] not in time_candidate_options:
            # Prioritize time-like key if present
            time_words = ['year', 'date', 'month', 'time', 'period', 'decade']
            prioritized = [k for k in time_candidate_options if any(tw in k.lower() for tw in time_words)]
            st.session_state['selected_time_attribute'] = prioritized[0] if prioritized else time_candidate_options[0]
            
        with st.sidebar.expander("⏱️ Feature of Time (Attribute)", expanded=True):
            st.caption("Select metadata or structural field to group time periods:")
            st.radio(
                "Select feature of time:",
                options=time_candidate_options,
                key="selected_time_attribute",
                label_visibility="collapsed"
            )
            
    if not meta_keys:
        st.sidebar.caption("No custom JSON metadata found in loaded corpora.")
    
    for key in meta_keys:
        values = get_metadata_values(key, active_corpora)
        if values and len(values) <= 30:
            with st.sidebar.expander(f"🏷️ {key}", expanded=True):
                selected_vals = []
                for val in values:
                    val_str = str(val)
                    cb_key = f"meta_cb_{key}_{val_str}"
                    if cb_key not in st.session_state:
                        st.session_state[cb_key] = True
                    if st.checkbox(val_str, key=cb_key):
                        selected_vals.append(val)
                selected_metadata[key] = selected_vals
            
    st.sidebar.divider()
    st.sidebar.subheader("Filters")
    skip_punct = st.sidebar.checkbox("Skip Punctuation", value=True)
    stop_words_str = st.sidebar.text_input("N-gram Stop Words", placeholder="in, the, of...")
    col_filter_help = "Advanced Collocate Filtering (word, _TAG, car*, etc.)"
    collocate_filter_str = st.sidebar.text_input("Collocate Filter", placeholder="word, _TAG, ...", help=col_filter_help)
    st.sidebar.selectbox(
        "Collocation Measure",
        ["Log-Likelihood", "Log Dice", "Dice Coefficient", "Mutual Information"],
        key="collocation_measure",
        help="Statistical association measure used to rank collocates"
    )
    st.sidebar.checkbox(
        "✨ SMART example extraction",
        value=True,
        key="use_gdex",
        help="Rank concordance examples by readability, length, and sentence completeness"
    )
    
    st.sidebar.divider()
    with st.sidebar.expander("👁️ Display Settings", expanded=False):
        st.caption("Choose which sections to show when looking up a word.")
        display_sections = [
            ("pronunciation_definition", "Pronunciation & Definition"),
            ("frequency_badges", "Frequency & Badges"),
            ("related_words", "Lemma & Related Words"),
            ("volatility_tracker", "Volatility Tracker"),
            ("sense_editor", "Sense Editor"),
            ("ngrams", "N-grams & Pattern Gram"),
            ("collocates", "Top-20 Collocates"),
            ("examples", "KWIC Examples"),
            ("collocate_examples", "Examples by Collocates"),
        ]
        c_all, c_min = st.columns(2)
        if c_all.button("Select All", key="display_select_all", use_container_width=True):
            for sec_key, _ in display_sections:
                st.session_state[f"display_{sec_key}"] = True
        if c_min.button("Minimal", key="display_minimal", use_container_width=True):
            minimal_keys = {"pronunciation_definition", "examples"}
            for sec_key, _ in display_sections:
                st.session_state[f"display_{sec_key}"] = (sec_key in minimal_keys)

        display_settings = {}
        for sec_key, sec_label in display_sections:
            display_settings[sec_key] = st.checkbox(
                sec_label,
                value=st.session_state.get(f"display_{sec_key}", True),
                key=f"display_{sec_key}"
            )
    
    stop_words = [s.strip() for s in stop_words_str.split(',')] if stop_words_str else []
    collocate_filter = [s.strip() for s in collocate_filter_str.split(',')] if collocate_filter_str else []
    
    # AI Assistant Configuration
    st.sidebar.divider()
    st.sidebar.subheader("🤖 AI Assistant")
    
    ai_provider = st.sidebar.radio(
        "AI Provider",
        ["None", "Local (Ollama)", "Google Gemini"],
        key="ai_provider",
        help="Enable AI to help generate dictionary entries"
    )
    
    if ai_provider == "Local (Ollama)":
        from utils.ai_helper import AIHelper, detect_ollama_disk_models, list_ollama_models
        
        # Initialize or fetch Ollama models from API and disk
        if 'ollama_models' not in st.session_state or not st.session_state['ollama_models']:
            st.session_state['ollama_models'] = list_ollama_models()
        
        disk_models = detect_ollama_disk_models()
        all_detected = sorted(list(set(st.session_state['ollama_models'] + disk_models)))
        
        if disk_models:
            st.sidebar.caption(f"💾 **Models Detected on Disk**: `{', '.join(disk_models)}`")
        
        display_models = list(all_detected)
        if "custom" not in display_models:
            display_models.append("custom")
        
        if 'ollama_model' not in st.session_state or st.session_state['ollama_model'] not in display_models:
            st.session_state['ollama_model'] = display_models[0] if display_models else 'llama3.2'

        ollama_model = st.sidebar.radio(
            "Ollama Model",
            display_models,
            key="ollama_model",
            help="Select an Ollama model detected on your hard disk or running server"
        )

        if ollama_model == "custom":
            st.sidebar.text_input(
                "Custom Model Name",
                key="ollama_custom_model",
                placeholder="e.g. qwen2.5:7b, tinyllama:latest"
            )
        
        col_test, col_refresh = st.sidebar.columns(2)
        
        # Test connection button
        if col_test.button("⚡ Test Connection", key="test_ollama", use_container_width=True):
            with st.spinner("Testing Ollama connection..."):
                try:
                    model = ollama_model if ollama_model != "custom" else st.session_state.get('ollama_custom_model', 'llama3.2')
                    helper = AIHelper(provider="ollama", model=model)
                    result = helper.test_connection()
                    if result['success']:
                        st.session_state['ollama_models'] = result.get('models', [])
                        models_str = ", ".join(result.get('models', []))
                        st.sidebar.success(f"✅ {result['message']}\n\n**All Detected Models:** {models_str}")
                    else:
                        st.sidebar.error(f"❌ {result['message']}")
                except Exception as e:
                    st.sidebar.error(f"Connection test failed: {str(e)}")
        
        if col_refresh.button("🔍 Detect Models", key="refresh_ollama", use_container_width=True):
            with st.spinner("Scanning hard disk & Ollama daemon..."):
                found = list_ollama_models()
                st.session_state['ollama_models'] = found
                st.sidebar.success(f"Detected {len(found)} model(s) on hard disk / server!")
                st.rerun()
        
        st.sidebar.caption("💡 Make sure Ollama is installed and running on `localhost:11434`")
        
    elif ai_provider == "Google Gemini":
        from utils.ai_helper import AIHelper, list_gemini_models
        
        # Load saved API key if available and not yet set
        if not st.session_state.get('gemini_api_key'):
            config_path = os.path.join(os.getcwd(), ".gemini_config.json")
            if os.path.exists(config_path):
                try:
                    with open(config_path, 'r') as f:
                        config = json.load(f)
                        if 'api_key' in config:
                            st.session_state['gemini_api_key'] = config['api_key']
                except:
                    pass

        api_key = st.sidebar.text_input(
            "Gemini API Key",
            type="password",
            key="gemini_api_key",
            help="Get your API key from https://aistudio.google.com/apikey"
        )
        
        if 'gemini_models' not in st.session_state:
            st.session_state['gemini_models'] = list_gemini_models(api_key if api_key else None)
            
        display_gemini = sorted(list(set(st.session_state['gemini_models'])))
        if "custom" not in display_gemini:
            display_gemini.append("custom")
            
        if 'gemini_model' not in st.session_state or st.session_state['gemini_model'] not in display_gemini:
            st.session_state['gemini_model'] = 'gemini-2.0-flash-exp'
            
        gemini_model = st.sidebar.radio(
            "Gemini Model",
            display_gemini,
            key="gemini_model",
            help="Select official Google Gemini model"
        )

        if gemini_model == "custom":
            st.sidebar.text_input(
                "Custom Gemini Model Name",
                key="gemini_custom_model",
                placeholder="e.g. gemini-2.0-flash, gemini-3.0-preview"
            )
            
        st.sidebar.caption(
            "ℹ️ **Gemini Version Note**: Google Gemini official models are Gemini 2.0 (Flash/Pro) and Gemini 1.5. "
            "If looking for 'Gemini v3', it may refer to Gemini 2.0 or custom preview model names. You can select 'custom' to enter custom model IDs."
        )

        col_test_g, col_fetch_g = st.sidebar.columns(2)

        # Test connection button
        if col_test_g.button("⚡ Test Connection", key="test_gemini", use_container_width=True):
            if not api_key:
                st.sidebar.warning("Please enter your Gemini API key first.")
            else:
                with st.spinner("Testing Gemini connection..."):
                    try:
                        model = gemini_model if gemini_model != "custom" else st.session_state.get('gemini_custom_model', 'gemini-2.0-flash-exp')
                        helper = AIHelper(provider="gemini", api_key=api_key, model=model)
                        result = helper.test_connection()
                        if result['success']:
                            st.sidebar.success(f"✅ {result['message']}")
                            if result.get('models'):
                                st.session_state['gemini_models'] = result['models']
                        else:
                            st.sidebar.error(f"❌ {result['message']}")
                    except Exception as e:
                        st.sidebar.error(f"Connection test failed: {str(e)}")
                        
        if col_fetch_g.button("🔄 Fetch Models", key="fetch_gemini", use_container_width=True):
            if not api_key:
                st.sidebar.warning("Please enter API key first.")
            else:
                with st.spinner("Fetching accessible Gemini models..."):
                    fetched = list_gemini_models(api_key)
                    st.session_state['gemini_models'] = fetched
                    st.sidebar.success(f"Fetched {len(fetched)} Gemini model(s)!")
                    st.rerun()
        
        # Save API key option
        if api_key and st.sidebar.checkbox("Save API key locally", key="save_gemini_key"):
            config_path = os.path.join(os.getcwd(), ".gemini_config.json")
            try:
                with open(config_path, 'w') as f:
                    json.dump({"api_key": api_key}, f)
                st.sidebar.info("API key saved to .gemini_config.json")
            except Exception as e:
                st.sidebar.error(f"Failed to save: {str(e)}")
        
        # Load saved API key
        if not api_key:
            config_path = os.path.join(os.getcwd(), ".gemini_config.json")
            if os.path.exists(config_path):
                try:
                    with open(config_path, 'r') as f:
                        config = json.load(f)
                        if 'api_key' in config:
                            st.session_state['gemini_api_key'] = config['api_key']
                            st.sidebar.info("Loaded saved API key")
                except:
                    pass

    render_licence()
    
    where_parts = []
    params = []
    placeholders = ",".join(["?"] * len(active_corpora))
    where_parts.append(f"corpus IN ({placeholders})")
    params.extend(active_corpora)
    
    for key, selected_vals in selected_metadata.items():
        if not selected_vals:
             where_parts.append("1=0")
        else:
            if "None/N/A" in selected_vals:
                actual_vals = [v for v in selected_vals if v != "None/N/A"]
                if key in CACHE_COLUMNS:
                    if not actual_vals:
                        where_parts.append(f"{key} IS NULL")
                    else:
                        placeholders = ",".join(["?"] * len(actual_vals))
                        where_parts.append(f"({key} IN ({placeholders}) OR {key} IS NULL)")
                        params.extend(actual_vals)
                else:
                    if not actual_vals:
                        where_parts.append(f"json_extract_string(metadata, '$.{key}') IS NULL")
                    else:
                        placeholders = ",".join(["?"] * len(actual_vals))
                        where_parts.append(f"(json_extract_string(metadata, '$.{key}') IN ({placeholders}) OR json_extract_string(metadata, '$.{key}') IS NULL)")
                        params.extend(actual_vals)
            else:
                placeholders = ",".join(["?"] * len(selected_vals))
                if key in CACHE_COLUMNS:
                    where_parts.append(f"{key} IN ({placeholders})")
                else:
                    where_parts.append(f"json_extract_string(metadata, '$.{key}') IN ({placeholders})")
                params.extend(selected_vals)
            
    where_clause = " AND ".join(where_parts)

    # Auto-Define Corpus with AI
    st.sidebar.divider()
    with st.sidebar.expander("✨ Auto-Define Corpus (AI)", expanded=False):
        st.caption("Automatically generate definitions for words in the active corpus using your configured AI Assistant.")
        if st.button("1. Assess Corpus Size", key="auto_def_assess", use_container_width=True):
            from utils.auto_define import assess_undefined_words
            is_gemini = st.session_state.get("ai_provider") == "Gemini (Google)"
            b_size = 25 if is_gemini else 10
            sec_est = 2.0 if is_gemini else 12.0
            with st.spinner("Assessing corpus..."):
                st.session_state["auto_def_assessment"] = assess_undefined_words(
                    where_clause=where_clause,
                    params=tuple(params),
                    batch_size=b_size,
                    sec_per_batch=sec_est,
                )

        assessment = st.session_state.get("auto_def_assessment")
        if assessment:
            undef_count = assessment["undefined_count"]
            est_mins = assessment["est_minutes"]
            if undef_count == 0:
                st.success("✅ All words in the active corpus already have definitions!")
            else:
                st.info(
                    f"Found **{undef_count:,}** undefined word(s) "
                    f"({assessment['num_batches']} batches).\n\n"
                    f"⏱️ Estimated time: **~{est_mins:.1f} minute(s)**.\n\n"
                    "Do you want to proceed?"
                )
                if st.button("2. Yes, Generate Definitions", key="auto_def_start", type="primary", use_container_width=True):
                    from utils.ai_helper import get_ai_helper
                    from utils.auto_define import load_overrides, save_overrides, generate_batch_definitions

                    ai_helper = get_ai_helper(st.session_state)
                    if not ai_helper:
                        st.error("❌ No AI provider configured. Please set up Ollama or Gemini above.")
                    else:
                        conn_res = ai_helper.test_connection()
                        if not conn_res.get("success"):
                            st.error(f"❌ AI connection failed: {conn_res.get('message', 'Unknown error')}")
                        else:
                            words = assessment["undefined_words"]
                            b_size = assessment["batch_size"]
                            total_batches = assessment["num_batches"]
                            overrides = load_overrides()

                            prog = st.progress(0.0)
                            status = st.empty()
                            st.session_state["auto_def_stop"] = False
                            if st.button("⏹️ Stop", key="auto_def_stop_btn"):
                                st.session_state["auto_def_stop"] = True

                            saved_count = 0
                            for b_idx in range(total_batches):
                                if st.session_state.get("auto_def_stop"):
                                    st.warning(f"Stopped by user after saving {saved_count} definitions.")
                                    break
                                batch = words[b_idx * b_size : (b_idx + 1) * b_size]
                                status.caption(f"Batch {b_idx + 1}/{total_batches} ({saved_count} saved)...")
                                try:
                                    defs = generate_batch_definitions(ai_helper, batch)
                                    for k, d in defs.items():
                                        if "|" in k:
                                            tok, pos_tag = k.split("|", 1)
                                        else:
                                            tok, pos_tag = k, "NA"
                                        tok = tok.strip().lower()
                                        pos_tag = pos_tag.strip() or "NA"
                                        overrides.setdefault(tok, {}).setdefault(pos_tag, {})["definition"] = d
                                        saved_count += 1
                                    save_overrides(overrides)
                                    st.session_state["overrides"] = overrides
                                except Exception as e:
                                    st.warning(f"Batch {b_idx + 1} error: {e}")
                                prog.progress((b_idx + 1) / total_batches)

                            status.empty()
                            st.success(f"🎉 Done! Saved **{saved_count:,}** new definitions.")
                            st.session_state.pop("auto_def_assessment", None)
    
    return {
        'where_clause': where_clause,
        'params': params,
        'stop_words': stop_words,
        'collocate_filter': collocate_filter,
        'skip_punct': skip_punct,
        'display_settings': display_settings
    }

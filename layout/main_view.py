
import streamlit as st
import re
import pandas as pd
import eng_to_ipa as ipa
from utils import indo_g2p
import json
from pipeline import search, cache_manager as cache, profiler
from stats import frequency, collocation, kwic, word_tracker
from wordlist import manager
from layout import components
from pipeline.overrides_io import save_overrides
from utils.ai_helper import get_ai_helper
import matplotlib.pyplot as plt
import uuid
import html

def parse_manual_list(text, delimiter="|"):
    """Parses text area input into a list of dicts/tuples."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    results = []
    for line in lines:
        parts = [p.strip() for p in line.split(delimiter)]
        results.append(parts)
    return results

def cb_update_query(new_term):
    """Callback to update search query."""
    st.session_state.search_box = new_term

def cb_search_token(token):
    """Callback to search for a token and switch to Search tab."""
    st.session_state.search_box = token
    st.session_state.main_nav = "Search"


def render_clickable_word_row(label, words, key_prefix="nav", context=""):
    if not words: return
    st.write(f"**{label}**:")
    cols = st.columns(len(words) if len(words) < 10 else 10)
    for i, w in enumerate(words[:20]): # Limit to 20 visually
        cols[i % 10].button(w, key=f"{key_prefix}_{context}_{w}_{i}", on_click=cb_search_token, args=(w,))

def render_ngram_badges(ngrams, key_prefix="ngram"):
    """Renders N-grams as clickable badges."""
    if not ngrams:
        st.caption("-")
        return
    for i, row in enumerate(ngrams[:3]):  # Show top 3
        text = row[0]
        freq = row[1]
        safe_text = text.replace(' ', '_')
        unique_id = uuid.uuid4().hex[:8]
        safe_key = f"{key_prefix}_{i}_{safe_text}_{unique_id}"
        st.button(f"{text} ({freq})", key=safe_key,
                  use_container_width=True,
                  on_click=cb_search_token, args=(text,))

def render_sense_editor(token, tag, initial_data, where_clause="1=1", params=()):
    """
    Renders a form to edit sense fields.
    initial_data: dict with definition, pronunciation, frequency, etc.
    """
    with st.expander(f"📝 Edit Sense ({tag})", expanded=False):
        ai_helper = get_ai_helper(st.session_state)
        
        if not ai_helper:
            st.info("💡 **AI Assistant**: Enable AI in the sidebar to automatically generate content.")
            
        def render_ai_field(label, value, field_key, ai_method_name, is_area=False, placeholder="", extra_args=None):
            if extra_args is None: extra_args = {}
            
            if field_key not in st.session_state:
                st.session_state[field_key] = value
                
            if ai_helper and ai_method_name:
                col1, col2 = st.columns([5, 1], vertical_alignment="bottom")
            else:
                col1, col2 = st.columns([1, 0.01]) # Dummy
                
            with col1:
                if is_area:
                    result = st.text_area(label, placeholder=placeholder, key=field_key)
                else:
                    result = st.text_input(label, placeholder=placeholder, key=field_key)
            
            if ai_helper and ai_method_name:
                with col2:
                    if st.button("✨", key=f"btn_{field_key}", use_container_width=True, help=f"Generate {label.lower()}"):
                        with st.spinner("..."):
                            try:
                                if ai_method_name == "generate_definition":
                                    context_examples = kwic.get_kwic_lines(token, window=5, limit=5, where_clause=where_clause, params=params, pos_tag=tag)
                                    suggestion = ai_helper.generate_definition(token, tag, context_examples)
                                else:
                                    method = getattr(ai_helper, ai_method_name)
                                    suggestion = method(token, tag, **extra_args)
                                st.session_state[f"ai_sugg_{field_key}"] = suggestion
                            except Exception as e:
                                st.error(str(e))
                                
            # Show suggestion if exists
            sugg_key = f"ai_sugg_{field_key}"
            
            def apply_suggestion(f_key=field_key, s_key=sugg_key):
                st.session_state[f_key] = st.session_state[s_key]
                del st.session_state[s_key]
                
            def dismiss_suggestion(s_key=sugg_key):
                del st.session_state[s_key]
            
            if sugg_key in st.session_state and st.session_state[sugg_key]:
                sugg = st.session_state[sugg_key]
                st.info(f"**Suggestion:**\n{sugg}")
                col_a, col_b = st.columns([1, 5])
                with col_a:
                    st.button("✅ Apply", key=f"apply_{field_key}", on_click=apply_suggestion)
                with col_b:
                    st.button("❌ Dismiss", key=f"dimiss_{field_key}", on_click=dismiss_suggestion)
                        
            return result

        tag_key = f"val_tag_{token}_{tag}"
        if tag_key not in st.session_state:
            st.session_state[tag_key] = tag
        new_tag = st.text_input("POS Tag / Label", key=tag_key)
        
        new_pron = render_ai_field("Pronunciation", initial_data.get('pronunciation', ''), f"edit_pron_{token}_{tag}", "generate_pronunciation")
        
        freq_key = f"edit_freq_{token}_{tag}"
        if freq_key not in st.session_state:
            st.session_state[freq_key] = int(initial_data.get('frequency', 0))
        new_freq = st.number_input("Frequency", key=freq_key)
        
        new_def = render_ai_field("Definition", initial_data.get('definition', ''), f"edit_def_{token}_{tag}", "generate_definition", is_area=True)
        
        st.write("---")
        st.caption("Manual Statistics & Examples (Format: 'Item | Value')")
        m_bigrams = render_ai_field("Bigrams (manual)", initial_data.get('manual_bigrams', ''), f"edit_bi_{token}_{tag}", "generate_ngrams", is_area=True, placeholder="node word | 10\nword node | 5", extra_args={"n_type": "Bigrams"})
        m_trigrams = render_ai_field("Trigrams (manual)", initial_data.get('manual_trigrams', ''), f"edit_tri_{token}_{tag}", "generate_ngrams", is_area=True, placeholder="node w1 w2 | 3", extra_args={"n_type": "Trigrams"})
        m_collocs = render_ai_field("Collocates (manual)", initial_data.get('manual_collocates', ''), f"edit_coll_list_{token}_{tag}", "generate_formatted_collocates", is_area=True, placeholder="word | score")
        m_examples = render_ai_field("KWIC Examples (manual)", initial_data.get('manual_examples', ''), f"edit_ex_{token}_{tag}", "generate_kwic_examples", is_area=True, placeholder="left | node | right")
        m_collo_ex = render_ai_field("Collocate Examples (manual)", initial_data.get('manual_collo_ex', ''), f"edit_collo_ex_{token}_{tag}", "generate_collocate_examples", is_area=True, placeholder="collocate | left | node | right")

        st.write("---")
        st.caption("Custom Fields")
        cf_state_key = f"custom_fields_{token}_{tag}"
        if cf_state_key not in st.session_state:
            st.session_state[cf_state_key] = [dict(item) for item in initial_data.get('custom_fields', [])]

        cf_list = st.session_state[cf_state_key]

        def _remove_cf(idx_to_rm):
            st.session_state[cf_state_key].pop(idx_to_rm)
            for k_prefix in ("cf_cat", "cf_lbl", "cf_desc"):
                st.session_state.pop(f"{k_prefix}_{token}_{tag}_{idx_to_rm}", None)

        def _add_cf():
            st.session_state[cf_state_key].append({"category": "", "label": "", "description": ""})

        for idx, cf_item in enumerate(cf_list):
            cat_key = f"cf_cat_{token}_{tag}_{idx}"
            lbl_key = f"cf_lbl_{token}_{tag}_{idx}"
            desc_key = f"cf_desc_{token}_{tag}_{idx}"
            if cat_key not in st.session_state:
                st.session_state[cat_key] = cf_item.get("category", "")
            if lbl_key not in st.session_state:
                st.session_state[lbl_key] = cf_item.get("label", "")
            if desc_key not in st.session_state:
                st.session_state[desc_key] = cf_item.get("description", "")

            c_cat, c_lbl, c_del = st.columns([2, 2, 0.5], vertical_alignment="bottom")
            with c_cat:
                cat_val = st.text_input("Category", key=cat_key, placeholder="e.g. Dialect")
            with c_lbl:
                lbl_val = st.text_input("Label", key=lbl_key, placeholder="e.g. London")
            with c_del:
                st.button("🗑️", key=f"cf_del_{token}_{tag}_{idx}", help="Remove custom field", on_click=_remove_cf, args=(idx,))
            desc_val = st.text_area("Description", key=desc_key, placeholder="e.g. A word that means xxx, typically used by male", height=68)
            cf_list[idx] = {
                "category": cat_val,
                "label": lbl_val,
                "description": desc_val,
            }

        st.button("➕ Add Custom Field", key=f"add_cf_{token}_{tag}", on_click=_add_cf)

        if st.button("Save Changes", key=f"save_{token}_{tag}"):
            if token not in st.session_state['overrides']:
                st.session_state['overrides'][token] = {}
                
            if new_tag != tag and tag in st.session_state['overrides'][token]:
                 # Only delete the old override if it was purely manual and they are renaming it
                 if st.session_state['overrides'][token][tag].get('is_manual'):
                     del st.session_state['overrides'][token][tag]

            cleaned_custom_fields = [
                {
                    "category": item.get("category", "").strip(),
                    "label": item.get("label", "").strip(),
                    "description": item.get("description", "").strip(),
                }
                for item in cf_list
                if item.get("category", "").strip() or item.get("label", "").strip() or item.get("description", "").strip()
            ]
            st.session_state[cf_state_key] = cleaned_custom_fields
                     
            st.session_state['overrides'][token][new_tag] = {
                "pronunciation": new_pron,
                "frequency": new_freq,
                "definition": new_def,
                "manual_bigrams": m_bigrams,
                "manual_trigrams": m_trigrams,
                "manual_collocates": m_collocs,
                "manual_examples": m_examples,
                "manual_collo_ex": m_collo_ex,
                "custom_fields": cleaned_custom_fields,
                "is_manual": True
            }
            # Auto-save to personal file
            p_path = st.session_state.get('personal_file_path')
            if p_path:
                save_overrides(p_path, st.session_state['overrides'])
                st.success(f"Saved and synced to {p_path}!")
            else:
                st.success("Saved to session (Set personal file path in sidebar to persist)!")
            st.rerun()

def render(where_clause="1=1", params=(), stop_words=None, collocate_filter=None, skip_punct=True, no_corpora=False, display_settings=None):
    if stop_words is None: stop_words = []
    if collocate_filter is None: collocate_filter = []
    
    if 'overrides' not in st.session_state:
        st.session_state['overrides'] = {}

    # Initialize search box in session state
    if 'search_box' not in st.session_state:
        st.session_state.search_box = ""

    # ── Frozen header: title → corpus notice → nav → search box ────────
    st.markdown("""
    <style>
    /* Sticky sub-header */
    div.st-key-sticky_header,
    [data-testid="stMainBlockContainer"] div:has(div.st-key-sticky_header):not(:has(div.st-key-main_body)),
    .block-container div:has(div.st-key-sticky_header):not(:has(div.st-key-main_body)) {
        position: sticky !important; top: 2.75rem; z-index: 990;
    }
    div.st-key-sticky_header {
        padding: 0.35rem 0.6rem 0.5rem; border-radius: 0 0 10px 10px;
        border-bottom: 1px solid color-mix(in srgb, currentColor 15%, transparent);
        box-shadow: 0 6px 12px -8px color-mix(in srgb, currentColor 40%, transparent);
        gap: 0.35rem !important;
    }
    .stApp *:has(div.st-key-sticky_header),
    div.st-key-sticky_header {
        background-color: inherit !important;
    }
    div.st-key-sticky_header div[data-testid="stAlert"] {padding: 0.25rem 0.6rem !important;}
    div.st-key-sticky_header div[data-testid="stAlert"] p {font-size: 0.85rem; margin: 0 !important;}
    /* Title row */
    #cortex-title-bar {
        text-align: center;
        font-size: 0.85rem;
        font-weight: 700;
        letter-spacing: 2.5px;
        opacity: 0.6;
        margin: 0;
        padding: 0;
        line-height: 1.4;
    }
    </style>
    """, unsafe_allow_html=True)

    header = st.container(key="sticky_header")
    with header:
        loaded_corpora = st.session_state.get('loaded_corpora', [])
        # Title + status on one row
        col_title, col_status = st.columns([1, 4])
        with col_title:
            st.markdown('<p id="cortex-title-bar">CORTEX DICTIONARY LAB</p>', unsafe_allow_html=True)
        with col_status:
            if loaded_corpora:
                active_lang = st.session_state.get('_source_language') or st.session_state.get('corpus_language', 'English')
                st.info(f"📚 **Actively Analyzing Corpus:** {', '.join(loaded_corpora)}, **Lang is:** {active_lang}")
            else:
                st.info("💡 **Getting Started**: Select one or more corpora from the sidebar to begin searching and indexing.")

        nav = st.radio("Navigation", ["Search", "Corpus Statistic", "Vocabulary Profiler"], horizontal=True, label_visibility="collapsed", key="main_nav")

        if nav == "Search":
            col_search, col_case = st.columns([8, 1.5], vertical_alignment="center")
            with col_search:
                st.text_input(
                    "Search word:",
                    placeholder="Enter a word to see its dictionary entry...",
                    key="search_box",
                    label_visibility="collapsed"
                )
            with col_case:
                st.checkbox("Enforce case", key="enforce_case", help="Match exact letter case (e.g. WHO vs who)")

    with st.container(key="main_body"):
        if nav == "Corpus Statistic":
            render_entry_tab(where_clause, params)
        elif nav == "Vocabulary Profiler":
            render_profiler_tab(where_clause, params)
        elif nav == "Word Tracker":
            render_word_tracker_tab(where_clause, params)
        else:
            render_search_tab(where_clause, params, stop_words, collocate_filter, skip_punct, display_settings=display_settings)

def _natural_sort_key(s):
    """Sorts strings naturally, e.g. 'Sublist 2' before 'Sublist 10', with 'Not in Wordlist' last."""
    if s == "Not in Wordlist":
        return [float('inf')]
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', str(s))]


def render_profiler_tab(where_clause, params):
    st.title("📊 Vocabulary Profiler")
    st.info("Analyzes corpus text coverage by word counts and percentages against selected wordlists.")
    st.caption(
        "Coverage is calculated based on running words in the text. "
        "Inflected words (e.g. 'needs', 'needed') are matched using their base form so they are properly recognized. "
        "Punctuation and numbers are excluded."
    )
    disabled = sorted(k for k, v in st.session_state.get('active_wordlists', {}).items() if not v)
    if disabled:
        st.caption(f"Skipped (disabled in sidebar): {', '.join(disabled)}")
    
    with st.spinner("Calculating profile..."):
        all_profiles = profiler.get_vocabulary_profile(
            where_clause, params,
            active_lists=st.session_state.get('active_wordlists', {})
        )
        
    if not all_profiles or not all_profiles['Aggregate']:
        st.warning("No data found to profile. Please ensure you have loaded a corpus and selected it in the sidebar.")
        return
        
    # Download Button at Top
    import io
    def generate_excel(data):
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
            # Sheet 1: Aggregate Summary
            agg_rows = []
            agg_br_rows = []
            for list_name, ldata in data['Aggregate'].items():
                tot = ldata.get('total_words', 0)
                cov = ldata.get('covered_words', 0)
                ncov = ldata.get('not_covered_words', 0)
                pct = ldata.get('coverage_pct', 0)
                agg_rows.append({
                    "Wordlist": list_name,
                    "Total Words": tot,
                    "Covered Words": cov,
                    "Not Covered Words": ncov,
                    "Coverage %": f"{pct:.2f}%"
                })

                br = ldata.get('breakdown', {})
                for cat in sorted(br.keys(), key=_natural_sort_key):
                    cnt = br[cat]
                    agg_br_rows.append({
                        "Wordlist": list_name,
                        "Category": cat,
                        "Word Count": cnt,
                        "% of Text": f"{(cnt / tot * 100):.2f}%" if tot > 0 else "0%"
                    })
                if ncov > 0:
                    agg_br_rows.append({
                        "Wordlist": list_name,
                        "Category": "Not in Wordlist",
                        "Word Count": ncov,
                        "% of Text": f"{(ncov / tot * 100):.2f}%" if tot > 0 else "0%"
                    })

            pd.DataFrame(agg_rows).to_excel(writer, sheet_name="Aggregate Summary", index=False)
            if agg_br_rows:
                pd.DataFrame(agg_br_rows).to_excel(writer, sheet_name="Aggregate Breakdown", index=False)

            # Sheet 2: By Corpus
            corp_rows = []
            for cname, cdata in data['By Corpus'].items():
                for list_name, ldata in cdata.items():
                    corp_rows.append({
                        "Corpus": cname,
                        "Wordlist": list_name,
                        "Total Words": ldata.get('total_words', 0),
                        "Covered Words": ldata.get('covered_words', 0),
                        "Not Covered Words": ldata.get('not_covered_words', 0),
                        "Coverage %": f"{ldata.get('coverage_pct', 0):.2f}%"
                    })
            if corp_rows:
                pd.DataFrame(corp_rows).to_excel(writer, sheet_name="By Corpus", index=False)

            # Sheet 3: By File
            file_rows = []
            for fname, fdata in data['By File'].items():
                for list_name, ldata in fdata.items():
                    file_rows.append({
                        "File": fname,
                        "Wordlist": list_name,
                        "Total Words": ldata.get('total_words', 0),
                        "Covered Words": ldata.get('covered_words', 0),
                        "Not Covered Words": ldata.get('not_covered_words', 0),
                        "Coverage %": f"{ldata.get('coverage_pct', 0):.2f}%"
                    })
            if file_rows:
                pd.DataFrame(file_rows).to_excel(writer, sheet_name="By File", index=False)

        return output.getvalue()

    excel_data = generate_excel(all_profiles)
    st.download_button(
        label="📥 Download Comprehensive Excel Report (All Wordlists)",
        data=excel_data,
        file_name="vocabulary_profile_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True
    )

    # Wordlist Selection UI
    profiles = all_profiles['Aggregate']
    available_lists = sorted(list(profiles.keys()))
    
    st.divider()
    selected_list = st.radio(
        "🎯 Select wordlists to display detailed results:",
        options=available_lists,
        index=0,
        horizontal=True,
        help="Choose a wordlist to see its coverage tables and charts below. The Excel download above always contains all data.",
        key="profiler_selected_wordlist"
    )

    if not selected_list:
        st.info("Pick a wordlist above to view its detailed profile.")
        return

    data = profiles[selected_list]
    st.divider()
    st.subheader(f"📋 Wordlist: {selected_list}")

    tot = data.get('total_words', 0)
    cov = data.get('covered_words', 0)
    ncov = data.get('not_covered_words', 0)
    pct = data.get('coverage_pct', 0)
    breakdown = data.get('breakdown', {})
    has_categories = len(breakdown) > 0 and not (len(breakdown) == 1 and ("Generic" in breakdown or "" in breakdown))

    # Metric Cards at top
    m1, m2, m3 = st.columns(3)
    m1.metric("Corpus Size", f"{tot:,} words")
    m2.metric("Coverage", f"{cov:,} words", f"{pct:.1f}%")
    m3.metric("Not in Wordlist", f"{ncov:,} words", f"{(ncov / tot * 100 if tot else 0):.1f}%")

    st.write("")

    # If has categories: 2-column layout [Category Table | Visual Charts]
    if has_categories:
        c1, c2 = st.columns([1.5, 1.2])

        cat_rows = []
        for cat in sorted(breakdown.keys(), key=_natural_sort_key):
            cnt = breakdown[cat]
            cat_pct = (cnt / tot * 100) if tot else 0
            cat_rows.append({"Category": cat, "Words": f"{cnt:,}", "% of Text": f"{cat_pct:.2f}%", "_raw": cnt})
        
        ncov_pct = (ncov / tot * 100) if tot else 0
        cat_rows.append({"Category": "Not in Wordlist", "Words": f"{ncov:,}", "% of Text": f"{ncov_pct:.2f}%", "_raw": ncov})
        cat_df = pd.DataFrame(cat_rows)
        cat_df.index = range(1, len(cat_df) + 1)

        with c1:
            st.markdown("#### 📋 Word Breakdown by Category")
            st.table(cat_df.drop(columns=['_raw']))

        with c2:
            st.markdown("#### 📊 Coverage & Distribution")
            # 1. Pie chart of covered vs not covered
            fig1, ax1 = plt.subplots(figsize=(2.8, 2.0))
            ax1.pie(
                [cov, ncov],
                labels=['Covered', 'Not in list'],
                autopct='%1.1f%%',
                startangle=90,
                colors=['#4CAF50', '#FF5252'],
                explode=(0.05, 0),
                textprops={'fontsize': 8}
            )
            ax1.axis('equal')
            plt.tight_layout()
            st.pyplot(fig1, use_container_width=True)

            # 2. Bar chart of top categories
            top_cats = [r for r in cat_rows if r['Category'] != 'Not in Wordlist'][:10]
            if top_cats:
                fig2, ax2 = plt.subplots(figsize=(2.8, 1.8))
                ax2.bar([r['Category'] for r in top_cats], [r['_raw'] for r in top_cats], color='#2196F3', width=0.6)
                ax2.set_ylabel('Words', fontsize=7)
                ax2.tick_params(axis='x', rotation=45, labelsize=7)
                ax2.tick_params(axis='y', labelsize=7)
                ax2.spines['top'].set_visible(False)
                ax2.spines['right'].set_visible(False)
                plt.tight_layout()
                st.pyplot(fig2, use_container_width=True)

    else:
        # Simple wordlist without subcategories (e.g. GSL or a single custom list)
        c1, c2 = st.columns([1.5, 1.2])

        summary_df = pd.DataFrame([
            {"Metric": "Corpus Size", "Words": f"{tot:,}", "% of Text": "100.0%"},
            {"Metric": "Covered in Wordlist", "Words": f"{cov:,}", "% of Text": f"{pct:.2f}%"},
            {"Metric": "Not in Wordlist", "Words": f"{ncov:,}", "% of Text": f"{(ncov / tot * 100 if tot else 0):.2f}%"}
        ])
        summary_df.index = range(1, len(summary_df) + 1)

        with c1:
            st.markdown("#### 📋 Coverage Summary")
            st.table(summary_df)

        with c2:
            st.markdown("#### 📊 Coverage Visual")
            fig1, ax1 = plt.subplots(figsize=(2.8, 2.2))
            ax1.pie(
                [cov, ncov],
                labels=['Covered', 'Not in list'],
                autopct='%1.1f%%',
                startangle=90,
                colors=['#4CAF50', '#FF5252'],
                explode=(0.05, 0),
                textprops={'fontsize': 8}
            )
            ax1.axis('equal')
            plt.tight_layout()
            st.pyplot(fig1, use_container_width=True)



def render_word_tracker_tab(where_clause="1=1", params=()):
    st.title("⏱️ CORTEX Word Tracker")
    st.info("Tracks word usage volatility across time using corpus metadata and document attributes.")
    
    # 1. Feature of Time — controlled by sidebar radio (key="selected_time_attribute")
    available_attrs = word_tracker.get_available_time_attributes(where_clause, params)
    if not available_attrs:
        available_attrs = ['corpus', 'doc_id', 'file_id']

    # Ensure session state has a valid value
    if 'selected_time_attribute' not in st.session_state or st.session_state['selected_time_attribute'] not in available_attrs:
        st.session_state['selected_time_attribute'] = available_attrs[0]

    selected_time_attr = st.session_state['selected_time_attribute']

    st.subheader("1. Feature of Time")
    st.caption(f"Currently grouping by: **{selected_time_attr}** — change this in the sidebar under ⏱️ Feature of Time.")
    
    st.divider()
    
    # 2. Target Word Search Input
    st.subheader("2. Target Word Search")
    
    default_word = st.session_state.get('search_box', '').strip()
    if not default_word:
        default_word = "the"
        
    col_input, _ = st.columns([3, 1])
    with col_input:
        token_input = st.text_input("Enter Word / Token:", value=default_word, key="word_tracker_target_word")
        
    token = token_input.strip()
    
    if not token:
        st.warning("Please enter a word to track volatility.")
        return
        
    # 3. Calculate Volatility
    with st.spinner(f"Calculating volatility for '{token}' across '{selected_time_attr}'..."):
        try:
            vol_result = word_tracker.calculate_word_volatility(token, selected_time_attr, where_clause, params)
        except Exception:
            vol_result = {'success': False, 'message': 'Volatility calculation skipped due to memory constraints.'}
        
    if not vol_result.get('success'):
        st.error(vol_result.get('message', 'No volatility data available.'))
        return
        
    # 4. Volatility Status Banner & Label
    label = vol_result['volatility_label']
    score = vol_result['volatility_score']
    desc = vol_result['description']
    
    st.markdown("### Volatility Status")
    
    label_colors = {
        "🔴 Highly Volatile": ("#ffebee", "#c62828", "#b71c1c"),
        "🟡 Moderately Volatile": ("#fff8e1", "#f57f17", "#e65100"),
        "🟢 Stable / Low Volatility": ("#e8f5e9", "#2e7d32", "#1b5e20"),
        "⚪ Insufficient Time Bins": ("#f5f5f5", "#616161", "#424242")
    }
    bg, fg, border = label_colors.get(label, ("#f5f5f5", "#333333", "#cccccc"))
    
    cv_tt = vol_result.get('cv_tooltip', desc)
    
    st.markdown(f"""
    <div title="{cv_tt}" style="background-color: {bg}; border-left: 6px solid {border}; padding: 16px 20px; border-radius: 6px; margin-bottom: 15px; cursor: help;">
        <span style="font-size: 26px; font-weight: bold; color: {fg};">{label}</span>
        <div style="font-size: 15px; color: #444; margin-top: 6px;">{desc}</div>
        <div style="font-size: 12px; color: #666; margin-top: 4px; font-style: italic;">💡 Hover over this banner or badges for CV calculation details & score thresholds</div>
    </div>
    """, unsafe_allow_html=True)
    
    # 5. Volatility Metrics Cards
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Coefficient of Var (CV)", f"{score:.3f}")
    m2.metric("Time Periods", vol_result['num_periods'])
    m3.metric("Mean PMW", f"{vol_result['mean_pmw']:.2f}")
    m4.metric("Max PMW", f"{vol_result['max_pmw']:.2f}")
    m5.metric("Min PMW", f"{vol_result['min_pmw']:.2f}")

    with st.expander("ℹ️ **What is CV Score & How is CV counted?**", expanded=False):
        std_dev_val = vol_result.get('std_dev', 0.0)
        mean_pmw_val = vol_result.get('mean_pmw', 0.0)
        st.markdown(f"""
        **Coefficient of Variation (CV)** measures the relative fluctuation or stability of a word's usage frequency across different time periods.

        #### 📊 How CV is Counted / Calculated:
        $$\\text{{CV Score}} = \\frac{{\\text{{Standard Deviation of PMW }} (\\sigma)}}{{\\text{{Mean PMW }} (\\mu)}} = \\frac{{{std_dev_val:.2f}}}{{{mean_pmw_val:.2f}}} = \\mathbf{{{score:.3f}}}$$

        - **Mean PMW ($\\mu$)**: The average usage frequency per million words across all time periods ({mean_pmw_val:.2f}).
        - **Standard Deviation ($\\sigma$)**: Measures how widely frequencies spread out around the mean ({std_dev_val:.2f}).

        #### 🎯 Volatility Score Ranges & Interpretation:
        - 🟢 **Stable / Low Volatility** ($\\text{{CV}} < 0.40$): Word usage is steady and consistent across time.
        - 🟡 **Moderately Volatile** ($0.40 \\le \\text{{CV}} < 0.85$): Usage shifts noticeably between time periods.
        - 🔴 **Highly Volatile** ($\\text{{CV}} \\ge 0.85$): Usage experiences sharp spikes or steep drop-offs.
        """)
    
    st.divider()
    
    # 6. Time Series Visualization & Breakdown Data Table
    st.subheader(f"📈 Usage Frequency Across Time ({selected_time_attr})")
    
    df_ts = vol_result['time_series_df']
    if not df_ts.empty:
        col_chart, col_data = st.columns([6, 4])
        
        with col_chart:
            st.caption("PMW (Per Million Words) per Time Period")
            fig, ax = plt.subplots(figsize=(6, 3.5))
            ax.plot(df_ts['time_period'].astype(str), df_ts['pmw'], marker='o', color='#2196F3', linewidth=2, markersize=6)
            ax.set_xlabel(selected_time_attr.capitalize(), fontsize=10)
            ax.set_ylabel("PMW", fontsize=10)
            ax.grid(True, linestyle='--', alpha=0.5)
            plt.xticks(rotation=45, ha='right', fontsize=8)
            plt.tight_layout()
            st.pyplot(fig)
            
        with col_data:
            st.caption("Detailed Breakdown Table")
            st.dataframe(
                df_ts.rename(columns={
                    'time_period': selected_time_attr,
                    'frequency': 'Freq',
                    'total_tokens': 'Total Tokens',
                    'pmw': 'PMW'
                }),
                use_container_width=True,
                hide_index=True
            )
            
            csv_data = df_ts.to_csv(index=False).encode('utf-8')
            st.download_button(
                "📥 Download Time Series CSV",
                csv_data,
                file_name=f"word_volatility_{token}_{selected_time_attr}.csv",
                mime="text/csv",
                use_container_width=True
            )


def render_entry_tab(where_clause, params):
    st.title("Corpus Statistic")
    st.info("ℹ️ **NLP Engine:** Part-of-Speech (POS) tagging and lemmatisation for raw text processing are performed using lightweight **SpaCy** language models. For low-resource languages (e.g., Javanese), no actual tagger is used and tags default to 'NA'. Pre-tagged built-in corpora retain their original tags.")
    
    # 1. Stats
    stats = search.get_corpus_stats(where_clause, params)
    
    c1, c2, c3 = st.columns(3)
    c1.metric("Total Tokens", f"{stats['total_tokens']:,}")
    c2.metric("Total Lemmas", f"{stats['total_lemmas']:,}")
    c3.metric("Unique POS Tags", len(stats['pos_tags']))
    
    
    # Display POS Tags as Badges
    st.caption("**POS Tags:**")
    if stats['pos_tags']:
        badges_html = "<div style='margin-top: 8px; margin-bottom: 12px;'>" + " ".join([
            f"<span style='background:#e3f2fd; color:#1976d2; padding:4px 8px; border-radius:4px; font-size:13px; margin-right:6px; display:inline-block; margin-bottom:4px;'>{tag}</span>" 
            for tag in sorted(stats['pos_tags'])
        ]) + "</div>"
        st.markdown(badges_html, unsafe_allow_html=True)
    else:
        st.write("No POS tags found.")

    
        
    st.divider()
    
    # Header with download button
    col1, col2 = st.columns([3, 1])
    with col1:
        st.subheader("Frequency List")
    
    # 2. Data
    df = search.get_full_frequency_list(where_clause, params)
    
    if df.empty:
        st.info("No tokens found in current selection.")
        return
        
    # Add Definition Column (from overrides)
    def get_def(token):
        # Optimistic check
        ov = st.session_state['overrides'].get(token, {})
        if not ov:
             ov = st.session_state['overrides'].get(token.lower(), {})
        return ov.get('definition', '')

    df['Definition'] = df['token'].apply(get_def)
    
    # Sort: Definition (Desc -> items with def first), then Freq (Desc)
    df = df.sort_values(by=['Definition', 'freq'], ascending=[False, False])
    
    # Excel download button
    from io import BytesIO
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine='xlsxwriter') as writer:
        df.to_excel(writer, sheet_name='Frequency List', index=False)
    buffer.seek(0)
    
    with col2:
        st.download_button(
            label="📥 Excel",
            data=buffer,
            file_name="frequency_list.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    
    # 3. Interactive Table with clickable tokens
    # Display with pagination
    items_per_page = 50
    total_items = len(df)
    total_pages = (total_items - 1) // items_per_page + 1
    
    if 'freq_list_page' not in st.session_state:
        st.session_state.freq_list_page = 0
    
    page = st.session_state.freq_list_page
    start_idx = page * items_per_page
    end_idx = min(start_idx + items_per_page, total_items)
    
    df_page = df.iloc[start_idx:end_idx].reset_index(drop=True)
    
    # Display table with clickable tokens
    for idx, row in df_page.iterrows():
        col1, col2, col3 = st.columns([2, 1, 4])
        with col1:
            st.button(row['token'], key=f"tok_{start_idx + idx}", use_container_width=True, 
                     on_click=cb_search_token, args=(row['token'],))
        with col2:
            st.write(f"**{row['freq']}**")
        with col3:
            st.write(row['Definition'][:100] + "..." if len(row['Definition']) > 100 else row['Definition'])
    
    # Pagination controls
    if total_pages > 1:
        col_prev, col_info, col_next = st.columns([1, 2, 1])
        with col_prev:
            if st.button("← Previous", disabled=(page == 0)):
                st.session_state.freq_list_page = max(0, page - 1)
                st.rerun()
        with col_info:
            st.write(f"Page {page + 1} of {total_pages} ({start_idx + 1}-{end_idx} of {total_items})")
        with col_next:
            if st.button("Next →", disabled=(page >= total_pages - 1)):
                st.session_state.freq_list_page = min(total_pages - 1, page + 1)
                st.rerun()

def get_rank_html(label, rank):
    """Returns HTML for a small box showing the collocation rank."""
    if rank is None:
        rank_text = ">500"
        color = "#888"
    else:
        rank_text = f"#{rank}"
        if rank <= 10: color = "#1d2a57"
        elif rank <= 50: color = "#2196F3"
        else: color = "#90CAF9"

    return (
        f'<div style="display:inline-flex; flex-direction:column; align-items:center; background:#f5f5f5; padding:6px 10px; border-radius:4px; border:1px solid #e0e0e0;">'
        f'<span style="font-size:11px; color:#666; margin-bottom:2px;">{label}</span>'
        f'<span style="font-weight:bold; font-size:16px; color:{color};">{rank_text}</span>'
        f'</div>'
    )

def render_multiword_view(query, where_clause, params, stop_words, collocate_filter, skip_punct):
    """
    Renders the view for multi-word phrases.
    """
    parallel_tgt = None
    if st.session_state.get('is_parallel') and st.session_state.get('parallel_pair'):
        parallel_tgt = st.session_state['parallel_pair'][1]

    # 1. Corpus Hash
    corpus_hash = frequency.get_total_tokens(where_clause, params)
    
    # 2. Metrics
    metrics = cache.get_phrase_metrics(corpus_hash, query, where_clause, params, skip_punct=skip_punct)
    freq = metrics['frequency']
    
    if freq == 0:
        st.error(f"❌ **{query}** was not found in the current filtered database.")
        st.info("Try searching for the individual words.")
        parts = query.split()
        cols = st.columns(len(parts))
        for i, p in enumerate(parts):
            cols[i].button(p, key=f"notfound_{p}", on_click=cb_search_token, args=(p,))
        return

    # 3. Header & Transcription
    language = st.session_state.get('corpus_language', 'English')
    st.header(f"{query}")
    
    # Transcription (Word by word)
    parts = query.split()
    prons = []
    if language == 'English':
        for p in parts:
            try:
                prons.append(ipa.convert(p))
            except:
                prons.append(p)
        pron_str = " ".join([f"/{p}/" for p in prons])
        st.markdown(f"<div style='font-size: 20px; color: #555; margin-bottom: 10px;'>{pron_str} (Phrase)</div>", unsafe_allow_html=True)
    elif language == 'Indonesian':
         for p in parts:
            try:
                prons.append(indo_g2p.convert(p))
            except:
                prons.append(p)
         pron_str = " ".join([f"[{p}]" for p in prons])
         st.markdown(f"<div style='font-size: 20px; color: #555; margin-bottom: 10px;'>{pron_str}</div>", unsafe_allow_html=True)

    # 4. Stats Bands (PMW & Zipf purely counting)
    pmw_val = metrics.get('pmw', 0)
    zipf_val = metrics.get('zipf', 1)
    
    # PMW Range
    pmw_range = cache.get_pmw_range(corpus_hash, where_clause, params)
    min_pmw = pmw_range['min_pmw']
    max_pmw = pmw_range['max_pmw']
    
    if max_pmw > min_pmw:
        pmw_pct = ((pmw_val - min_pmw) / (max_pmw - min_pmw)) * 100
        pmw_pct = min(100, max(1, pmw_pct))
    else:
        pmw_pct = 100

    # Render Bands (Reusing HTML logic)
    pmw_band_parts = [
        f'<div style="display:inline-flex; flex-direction:column; align-items:flex-start; margin-right:12px; background:#f5f5f5; padding:6px 10px; border-radius:4px;">',
        f'<span style="font-size:12px; color:#666; margin-bottom:2px;">PMW</span>',
        f'<div style="display:flex; align-items:center; gap:6px;">',
        f'<span style="font-weight:bold; font-size:18px; min-width:60px;">{pmw_val:.2f}</span>',
        f'<div style="background-color:#e0e0e0; width:120px; height:12px; border-radius:6px; overflow:hidden;">',
        f'<div style="background-color:#2196F3; width:{pmw_pct:.1f}%; height:100%;"></div>',
        f'</div>',
        f'<span style="font-size:11px; color:#888;">{pmw_pct:.0f}%</span>',
        f'</div>',
        f'</div>'
    ]
    pmw_band_html = "".join(pmw_band_parts)
    
    zipf_bars = []
    for i in range(1, 6):
        color = "#1d2a57" if i <= zipf_val else "#e0e0e0"
        zipf_bars.append(f"<div style=\"width:10px; height:20px; background-color:{color}; border-radius:2px;\"></div>")
        
    zipf_band_parts = [
        f'<div title="Zipf Scale" style="display:inline-flex; flex-direction:column; align-items:center; background:#f5f5f5; padding:6px 10px; border-radius:4px;">',
        f'<span style="font-size:12px; color:#666; margin-bottom:4px;">Zipf {zipf_val}</span>',
        f'<div style="display:flex; gap:3px;">',
        " ".join(zipf_bars),
        f'</div>',
        f'</div>'
    ]
    # Volatility Band next to ZIPF
    selected_time_attr = st.session_state.get('selected_time_attribute')
    if not selected_time_attr:
        avail_attrs = word_tracker.get_available_time_attributes(where_clause, params)
        selected_time_attr = avail_attrs[0] if avail_attrs else 'corpus'
        
    try:
        vol_res = word_tracker.calculate_word_volatility(query, selected_time_attr, where_clause, params)
    except Exception:
        vol_res = {'success': False, 'message': 'Volatility calculation skipped due to memory constraints.'}
    vol_band_html = ""
    if vol_res.get('success'):
        v_label = vol_res['volatility_label']
        v_score = vol_res['volatility_score']
        v_desc = vol_res['description']
        
        label_styles = {
            "🔴 Highly Volatile": ("#ffebee", "#c62828", "#b71c1c"),
            "🟡 Moderately Volatile": ("#fff8e1", "#f57f17", "#e65100"),
            "🟢 Stable / Low Volatility": ("#e8f5e9", "#2e7d32", "#1b5e20"),
            "⚪ Insufficient Time Bins": ("#f5f5f5", "#616161", "#424242")
        }
        bg, fg, border = label_styles.get(v_label, ("#f5f5f5", "#333333", "#cccccc"))
        
        v_tt = vol_res.get('cv_tooltip', f"Volatility across {selected_time_attr}: {v_desc}")
        vol_band_parts = [
            f'<div title="{v_tt}" style="display:inline-flex; flex-direction:column; align-items:center; background:{bg}; border:1px solid {border}; padding:6px 10px; border-radius:4px; cursor:help;">',
            f'<span style="font-size:12px; color:#666; margin-bottom:4px;">Volatility</span>',
            f'<span style="font-weight:bold; font-size:13px; color:{fg};">{v_label}</span>',
            f'</div>'
        ]
        vol_band_html = "".join(vol_band_parts)

    # Rank Boxes
    parts = query.split()
    rank_htmls = []
    if len(parts) >= 2:
        # P1: Node=all but last, Coll=last
        n1, c1 = " ".join(parts[:-1]), parts[-1]
        if len(parts[:-1]) > 1:
            r1 = cache.get_phrase_collocate_rank(corpus_hash, n1, c1, where_clause=where_clause, params=params, skip_punct=skip_punct)
        else:
            r1 = cache.get_collocate_rank(corpus_hash, n1, c1, where_clause=where_clause, params=params, skip_punct=skip_punct)
        rank_htmls.append(get_rank_html(f"Rank of '{c1}' for '{n1}'", r1))
        
        # P2: Node=all but first, Coll=first
        n2, c2 = " ".join(parts[1:]), parts[0]
        if len(parts[1:]) > 1:
            r2 = cache.get_phrase_collocate_rank(corpus_hash, n2, c2, where_clause=where_clause, params=params, skip_punct=skip_punct)
        else:
            r2 = cache.get_collocate_rank(corpus_hash, n2, c2, where_clause=where_clause, params=params, skip_punct=skip_punct)
        rank_htmls.append(get_rank_html(f"Rank of '{c2}' for '{n2}'", r2))

    rank_container = " ".join(rank_htmls)
    
    col_m1, col_m2 = st.columns([8.5, 1.5], vertical_alignment="center")
    with col_m1:
        st.markdown(f'<div style="display: flex; align-items: center; gap: 12px; margin-bottom: 16px; flex-wrap: wrap;"><span style="font-size: 24px;">Freq: <strong>{freq}</strong></span>{pmw_band_html}{zipf_band_html}{vol_band_html}{rank_container}</div>', unsafe_allow_html=True)
    with col_m2:
        if vol_res.get('success'):
            with st.popover("📈 See Chart", use_container_width=True):
                st.write(f"**Usage Volatility across '{selected_time_attr}':**")
                st.markdown(f"### {v_label}")
                st.caption(f"{v_desc} (CV = **{v_score:.3f}**, Mean PMW = **{vol_res.get('mean_pmw', 0):.2f}**)")
                
                df_chart = vol_res.get('time_series_df')
                if df_chart is not None and not df_chart.empty:
                    fig_p, ax_p = plt.subplots(figsize=(5, 2.5))
                    ax_p.plot(df_chart['time_period'].astype(str), df_chart['pmw'], marker='o', color='#2196F3', linewidth=2)
                    ax_p.set_xlabel(selected_time_attr, fontsize=8)
                    ax_p.set_ylabel("PMW", fontsize=8)
                    ax_p.grid(True, linestyle='--', alpha=0.5)
                    plt.xticks(rotation=45, ha='right', fontsize=7)
                    plt.tight_layout()
                    st.pyplot(fig_p)
                    st.dataframe(
                        df_chart.rename(columns={
                            'time_period': selected_time_attr,
                            'frequency': 'Freq',
                            'total_tokens': 'Total Tokens',
                            'pmw': 'PMW'
                        }),
                        use_container_width=True,
                        hide_index=True
                    )
    
    # 5. External Links
    def_url, img_url = components.get_google_links(query, language)
    google_links_html = f"<a href=\"{def_url}\" target=\"_blank\">Google Definition</a> • <a href=\"{img_url}\" target=\"_blank\">Google Images</a>"

    if language == 'English':
        ph_collins = query.replace(" ", "-")
        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\"><a href=\"https://www.collinsdictionary.com/dictionary/english/{ph_collins}\" target=\"_blank\">Collins Dictionary</a> • <a href=\"https://www.collinsdictionary.com/dictionary/english-thesaurus/{ph_collins}\" target=\"_blank\">Thesaurus</a> • {google_links_html}</div>", unsafe_allow_html=True)
    elif language == 'Indonesian':
        ph_kbbi = query.replace(" ", "%20")
        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\"><a href=\"https://kbbi.kemendikdasmen.go.id/entri/{ph_kbbi}\" target=\"_blank\">KBBI (Kemendikbud)</a> • <a href=\"https://tesaurus.kemendikdasmen.go.id/tematis/lema/{ph_kbbi}\" target=\"_blank\">Tesaurus</a> • {google_links_html}</div>", unsafe_allow_html=True)
    else:
        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\">{google_links_html}</div>", unsafe_allow_html=True)

    st.divider()

    # 6. Constituent Words
    st.subheader("Constituent Words")
    c_cols = st.columns(len(parts))
    for i, p in enumerate(parts):
        c_cols[i].button(p, key=f"const_{p}_{i}", use_container_width=True, on_click=cb_search_token, args=(p,))
        
    st.divider()

    # 7. N-Grams
    st.subheader("N-Grams")
    st.caption(f"Showing {len(parts)+1}-grams")
    ngrams = cache.get_phrase_ngrams(corpus_hash, query, limit=5, where_clause=where_clause, params=params, stop_words=stop_words, skip_punct=skip_punct)
    
    c_fwd, c_bwd = st.columns(2)
    with c_fwd:
        st.caption("Phrase + Word")
        render_ngram_badges(ngrams.get('forward', []), key_prefix=f"phrase_fwd_{query}")
             
    with c_bwd:
        st.caption("Word + Phrase")
        render_ngram_badges(ngrams.get('backward', []), key_prefix=f"phrase_bwd_{query}")

    # 7b. Experimental POS‑grouped N‑grams
    st.subheader("N‑gram (experimental)")
    # Get forward bigrams with POS tags (include_tags=True)
    exp_ngrams = cache.get_ngrams(
        corpus_hash,
        query,
        limit=1000,
        where_clause=where_clause,
        params=params,
        stop_words=stop_words,
        skip_punct=skip_punct,
        pos_tag=None,
        include_tags=True,
    )
    forward_tagged = exp_ngrams.get('bi_search_word', [])
    # Aggregate by POS tag
    tag_groups = {}
    tag_totals = {}
    for ngram, tag, freq in forward_tagged:
        tag_groups.setdefault(tag, []).append((ngram, freq))
        tag_totals[tag] = tag_totals.get(tag, 0) + freq
    # Select top 3 POS tags by total frequency
    top_tags = sorted(tag_totals.items(), key=lambda x: x[1], reverse=True)[:3]
    for tag, _ in top_tags:
        items = sorted(tag_groups[tag], key=lambda x: x[1], reverse=True)[:3]
        with st.expander(f"{tag}"):
            render_ngram_badges(items, key_prefix=f"exp_{query}_{tag}")

    
    color_options = {
        "Nouns (Blue)": ['NN', 'NNS', 'NP', 'NPS', 'NNP', 'NNPS'],
        "Verbs (Red)": ['VV', 'VVP', 'VVZ', 'VVD', 'VVG', 'VVN', 'VB', 'VH'],
        "Adjectives (Green)": ['JJ', 'JJR', 'JJS'],
        "Adverbs (Purple)": ['RB', 'RBR', 'RBS'],
        "Prepositions (Brown)": ['IN'],
        "Others": ['DT', 'PRP', 'PP', 'PP$', 'MD', 'CD', 'FW']
    }
    selected_colors = st.multiselect("Filter Collocates by POS Category", options=list(color_options.keys()), default=list(color_options.keys()), key=f"pos_filter_phrase_{query}")
    allowed_pos_tags = []
    for sc in selected_colors:
        allowed_pos_tags.extend(color_options[sc])
        
    colloc_measure = st.session_state.get("collocation_measure", "Log-Likelihood")
    measure_abbr = {"Log-Likelihood": "LL", "Log Dice": "Log Dice", "Dice Coefficient": "Dice", "Mutual Information": "MI"}.get(colloc_measure, colloc_measure)
    raw_collocs = cache.get_phrase_collocates(corpus_hash, query, limit=100, where_clause=where_clause, params=params, stop_words=stop_words, allowed_words=collocate_filter, skip_punct=skip_punct, measure=colloc_measure)
    
    collocs = []
    for c in raw_collocs:
        ctag = c.get('tag', '')
        if ctag in allowed_pos_tags or ctag[:2] in [t[:2] for t in allowed_pos_tags]:
            collocs.append(c)
        elif "Others" in selected_colors and ctag not in sum(color_options.values(), []):
            collocs.append(c)
            
    collocs_subset = collocs[:20]
    
    if collocs_subset:
        c_tab1, c_tab2 = st.tabs(["📋 List View", "🕸️ Network Graph"])
        with c_tab1:
            chunk_size = 5
            chunks = [collocs_subset[i:i + chunk_size] for i in range(0, len(collocs_subset), chunk_size)]
            cols_grid = st.columns(4)
            for col_idx, chunk in enumerate(chunks):
                if col_idx < 4:
                    with cols_grid[col_idx]:
                        for item in chunk:
                            col_txt = item['collocate']
                            col_tag = item.get('tag', '')
                            score_val = item.get('score', 0)
                            freq_val = item.get('freq', 0)
                            score_fmt = f"{score_val:.3f}" if colloc_measure == "Dice Coefficient" else f"{score_val:.1f}"
                            st.button(f"{col_txt} ({score_fmt} {measure_abbr})", key=f"p_coll_{col_txt}_{col_tag}", help=f"Frequency: {freq_val}\n{colloc_measure} ({measure_abbr}): {score_val:.4f}", use_container_width=True, on_click=cb_search_token, args=(col_txt,))
                            
        with c_tab2:
            st.caption("Collocates positioned by left/right dominance. Distance = Strength.")
            c_size = st.slider("Chart Size", 0.5, 2.0, 1.0, 0.1, key=f"size_phrase_{query}")
            
            examples_dict = {}
            for item in collocs_subset:
                c_word = item['collocate']
                kwic_line = cache.get_phrase_collocate_kwic(corpus_hash, query, c_word, window=5, limit=1, where_clause=where_clause, params=params, skip_punct=skip_punct)
                if kwic_line:
                    kl = kwic_line[0]
                    l_str = " ".join(kl['left']) if isinstance(kl['left'], list) else str(kl['left'])
                    r_str = " ".join(kl['right']) if isinstance(kl['right'], list) else str(kl['right'])
                    if kl.get('full_sentence'):
                        examples_dict[c_word] = f"{l_str} {kl['node']} {r_str}"
                    else:
                        examples_dict[c_word] = f"... {l_str} {kl['node']} {r_str} ..."
                        
            components.render_collocate_chart(collocs_subset, node_word=query, chart_size=c_size, examples_dict=examples_dict)
    else:
        st.info("No strong collocates found.")

    # 9. Examples (KWIC)
    st.divider()
    st.subheader("Examples")
    use_gdex = st.session_state.get("use_gdex", True)
    kwic_lines = cache.get_phrase_kwic_lines(corpus_hash, query, window=7, limit=10, where_clause=where_clause, params=params, skip_punct=skip_punct, use_gdex=use_gdex)
    if parallel_tgt:
        kwic_lines = cache.get_parallel_extra(corpus_hash, kwic_lines, parallel_tgt)
    
    for line in kwic_lines:
        if line.get('full_sentence') or parallel_tgt:
            components.render_collocate_example(line['left'], line['node'], line['right'], translation=line.get('translation'))
        else:
            st.markdown(f"""
            <div style="display: flex; justify-content: center; font-family: monospace; font-size: 0.95rem; margin-bottom: 4px;">
                <span style="text-align: right; width: 45%; margin-right: 10px;">{line['left']}</span>
                <span style="font-weight: bold; color: #c00;">{line['node']}</span>
                <span style="text-align: left; width: 45%; margin-left: 10px;">{line['right']}</span>
            </div>
            """, unsafe_allow_html=True)

    # 10. Collocation Examples
    st.divider()
    st.subheader("Examples by Collocates")
    top_collocs = [c['collocate'] for c in collocs[:3]]
    if top_collocs:
        for col_word in top_collocs:
            with st.expander(f"Usage with '{col_word}'", expanded=False):
                col_examples = cache.get_phrase_collocate_kwic(corpus_hash, query, col_word, where_clause=where_clause, params=params, limit=3, skip_punct=skip_punct, use_gdex=use_gdex)
                if parallel_tgt:
                    col_examples = cache.get_parallel_extra(corpus_hash, col_examples, parallel_tgt)
                if col_examples:
                    for ex in col_examples:
                        components.render_collocate_example(ex['left'], ex['node'], ex['right'], ex['col_token'], translation=ex.get('translation'))
                else:
                    st.caption("No examples found matching this collocate.")
    else:
        st.caption("No strong word partners found.")


def render_search_tab(where_clause, params, stop_words, collocate_filter, skip_punct, display_settings=None):
    display = display_settings or {}
    # Search input is rendered in the frozen header (see render()).

    # Use the widget's current value as the query
    query = st.session_state.search_box.strip()
    
    if query:
        parallel_tgt = None
        if st.session_state.get('is_parallel') and st.session_state.get('parallel_pair'):
            parallel_tgt = st.session_state['parallel_pair'][1]

        # Multi-word Check
        if " " in query:
             render_multiword_view(query, where_clause, params, stop_words, collocate_filter, skip_punct)
             return

        # Autocomplete (Respecting filters) - Show suggestions for quick picking
        suggestions = search.autocomplete(query, where_clause, params)
        if suggestions and query not in suggestions:
             st.caption("Did you mean:")
             cols = st.columns(len(suggestions) if len(suggestions) < 5 else 5)
             for i, sugg in enumerate(suggestions[:5]):
                 cols[i].button(sugg, key=f"sugg_{sugg}", on_click=cb_update_query, args=(sugg,))

        # 1. Exact Search (Filtered by your sidebar)
        enforce_case = st.session_state.get("enforce_case", False)
        df = search.search_exact(query, where_clause, params, enforce_case=enforce_case)
        
        # 2. Check for manual overrides even if not in current corpus
        query_overrides = st.session_state['overrides'].get(query, {})
        
        if df.empty and not query_overrides:
            # Check if it exists GLOBALLY to give helpful feedback
            global_count = frequency.get_metrics(query, "1=1", [])['frequency']
            if global_count > 0:
                st.warning(f"⚠️ **{query}** exists in the database ({global_count} times), but it is hidden by your current **Corpus** or **Metadata** filters.")
                st.info("Check your sidebar selections to unhide this data.")
            else:
                st.error(f"❌ **{query}** was not found in the current database.")
                
                st.markdown("---")
                st.write("Would you like to create a new dictionary entry for this word?")
                if st.button(f"➕ Create Entry for '{query}'"):
                    if query not in st.session_state['overrides']:
                         st.session_state['overrides'][query] = {}
                    # Create a default "General" sense to get them started
                    st.session_state['overrides'][query]['General'] = {
                        "definition": "",
                        "frequency": 0,
                        "is_manual": True
                    }
                    # Auto-save
                    p_path = st.session_state.get('personal_file_path')
                    if p_path:
                        save_overrides(p_path, st.session_state['overrides'])
                    st.rerun()
            
            # Fuzzy match as fallback for typos
            fuzzy = search.search_fuzzy(query)
            if fuzzy:
                st.write("Similar words in database:")
                for ft in fuzzy:
                    st.button(ft, key=f"fuzzy_{ft}", on_click=cb_update_query, args=(ft,))
            return
            
        # Group by POS (Found in corpus)
        grouped = df.groupby('tag') if not df.empty else None

        # Tags from BOTH corpus and overrides
        corpus_tags = list(grouped.groups.keys()) if grouped is not None else []
        all_display_tags_unsorted = list(set(corpus_tags + list(query_overrides.keys())))
        
        # Calculate Corpus Hash (for Caching)
        # We use the total token count of the current filtered corpus as a proxy for versioning.
        corpus_hash = frequency.get_total_tokens(where_clause, params)
        
        # Sort senses by per-sense frequency (highest first)
        def _sense_freq(tag):
            m = cache.get_metrics(corpus_hash, query, where_clause, params, pos_tag=tag)
            override_f = query_overrides.get(tag, {}).get('frequency')
            return override_f if override_f is not None else m.get('frequency', 0)
        all_display_tags = sorted(all_display_tags_unsorted, key=_sense_freq, reverse=True)
        
        # Sense Tabs + Add Sense
        sense_labels = [f"Sense: {tag}" for tag in all_display_tags]
        sense_labels.append("➕ Add Sense")
        
        tabs = st.tabs(sense_labels)
        
        # Pre-fetch common data
        lemma = search.get_lemma(query)
        same_lemma_words = search.get_forms_by_lemma(lemma)
        
        # Global metrics (Removed - calculated per sense now)
        # metrics_corpus = frequency.get_metrics(query, where_clause, params)

        # Render senses
        for i, tag in enumerate(all_display_tags):
            with tabs[i]:
                # Data from overrides
                override = query_overrides.get(tag, {})
                
                # 1. Definition
                def_edit_key = f"edit_def_{query}_{tag}"
                curr_def = st.session_state.get(def_edit_key) or override.get('definition', "")
                
                # Header - Professional Style
                # Get language setting
                language = st.session_state.get('corpus_language', 'English')
                
                # Generate pronunciation based on language
                if language == 'English':
                    try:
                        default_pron = ipa.convert(query)
                    except:
                        default_pron = query
                elif language == 'Indonesian':
                    try:
                        default_pron = indo_g2p.convert(query)
                    except:
                        default_pron = query
                else:
                    # Other languages - no transcription
                    default_pron = ""
                
                pron = override.get('pronunciation') or default_pron
                
                # Check metrics (Per Sense)
                # Check metrics (Per Sense)
                metrics_corpus = cache.get_metrics(corpus_hash, query, where_clause, params, pos_tag=tag)
                
                freq = override.get('frequency') if 'frequency' in override else metrics_corpus['frequency']
                is_manual_freq = 'frequency' in override
                
                # Calculate dynamic metrics (PMW, Zipf)
                total_toks = metrics_corpus.get('total_subset', 1) or 1
                if is_manual_freq:
                    pmw_val = (freq / total_toks) * 1000000
                    if pmw_val > 1000: zipf_val = 5
                    elif pmw_val > 100: zipf_val = 4
                    elif pmw_val > 10: zipf_val = 3
                    elif pmw_val > 1: zipf_val = 2
                    else: zipf_val = 1
                else:
                    pmw_val = metrics_corpus.get('pmw', 0)
                    zipf_val = metrics_corpus.get('zipf', 1)

                # Consolidated Header - All on one line
                st.header(f"{query}")
                
                # Build pronunciation links based on language
                pron_links_html = ""
                if language == 'English' and pron:
                    us_link = f"https://youglish.com/pronounce/{query}/english/us"
                    uk_link = f"https://youglish.com/pronounce/{query}/english/uk"
                    pron_links_parts = [
                        f"<a href=\"{us_link}\" target=\"_blank\" title=\"US Pronunciation\" style=\"text-decoration: none; font-size: 20px;\">🎤 US</a>",
                        f"<a href=\"{uk_link}\" target=\"_blank\" title=\"UK Pronunciation\" style=\"text-decoration: none; font-size: 20px;\">🎤 UK</a>"
                    ]
                    pron_links_html = " ".join(pron_links_parts)
                elif language == 'Indonesian' and pron:
                    # Indonesian pronunciation (could add Indonesian audio links if desired)
                    pron_links_html = "<span style=\"font-size: 18px; color: #666;\">🇮🇩</span>"
                
                # Build wordlist badges (for all languages now)
                wl_badges = manager.check_token(query, lemma=lemma, language=language)
                
                # Get PMW range for relative percentage calculation
                pmw_range = cache.get_pmw_range(corpus_hash, where_clause, params)
                min_pmw = pmw_range['min_pmw']
                max_pmw = pmw_range['max_pmw']
                
                # Calculate percentage position in PMW range
                if max_pmw > min_pmw:
                    pmw_pct = ((pmw_val - min_pmw) / (max_pmw - min_pmw)) * 100
                    pmw_pct = min(100, max(1, pmw_pct))  # Clamp between 1% and 100%
                else:
                    pmw_pct = 100
                
                # PMW Visual Band (Single line construction to avoid Markdown issues)
                pmw_band_parts = [
                    f"<div style=\"display:inline-flex; flex-direction:column; align-items:flex-start; margin-right:12px; background:#f5f5f5; padding:6px 10px; border-radius:4px;\">",
                    f"<span style=\"font-size:12px; color:#666; margin-bottom:2px;\">PMW</span>",
                    f"<div style=\"display:flex; align-items:center; gap:6px;\">",
                    f"<span style=\"font-weight:bold; font-size:18px; min-width:60px;\">{pmw_val:.2f}</span>",
                    f"<div style=\"background-color:#e0e0e0; width:120px; height:12px; border-radius:6px; overflow:hidden;\">",
                    f"<div style=\"background-color:#2196F3; width:{pmw_pct:.1f}%; height:100%;\"></div>",
                    f"</div>",
                    f"<span style=\"font-size:11px; color:#888;\">{pmw_pct:.0f}%</span>",
                    f"</div>",
                    f"</div>"
                ]
                pmw_band_html = "".join(pmw_band_parts)
                
                # Zipf Visual Band (5 bars)
                zipf_bars = []
                for i in range(1, 6):
                    color = "#1d2a57" if i <= zipf_val else "#e0e0e0"
                    zipf_bars.append(f"<div style=\"width:10px; height:20px; background-color:{color}; border-radius:2px;\"></div>")
                
                # Tooltip text for Zipf band
                zipf_tooltip = "Zipf Scale (Frequency per Million Words):&#10;Band 1: < 1 (Very Low)&#10;Band 2: 1 - 10 (Low)&#10;Band 3: 10 - 100 (Medium)&#10;Band 4: 100 - 1,000 (High)&#10;Band 5: > 1,000 (Very High)"
                
                zipf_band_parts = [
                    f"<div title=\"{zipf_tooltip}\" style=\"display:inline-flex; flex-direction:column; align-items:center; background:#f5f5f5; padding:6px 10px; border-radius:4px; cursor:help;\">",
                    f"<span style=\"font-size:12px; color:#666; margin-bottom:4px;\">Zipf {zipf_val}</span>",
                    f"<div style=\"display:flex; gap:3px;\">",
                    " ".join(zipf_bars),
                    f"</div>",
                    f"</div>"
                ]
                zipf_band_html = "".join(zipf_band_parts)
                
                # Volatility Band next to ZIPF
                selected_time_attr = st.session_state.get('selected_time_attribute')
                if not selected_time_attr:
                    avail_attrs = word_tracker.get_available_time_attributes(where_clause, params)
                    selected_time_attr = avail_attrs[0] if avail_attrs else 'corpus'
                    
                try:
                    vol_res = word_tracker.calculate_word_volatility(query, selected_time_attr, where_clause, params, pos_tag=tag)
                except Exception:
                    vol_res = {'success': False, 'message': 'Volatility calculation skipped due to memory constraints.'}
                vol_band_html = ""
                if vol_res.get('success'):
                    v_label = vol_res['volatility_label']
                    v_score = vol_res['volatility_score']
                    v_desc = vol_res['description']
                    
                    label_styles = {
                        "🔴 Highly Volatile": ("#ffebee", "#c62828", "#b71c1c"),
                        "🟡 Moderately Volatile": ("#fff8e1", "#f57f17", "#e65100"),
                        "🟢 Stable / Low Volatility": ("#e8f5e9", "#2e7d32", "#1b5e20"),
                        "⚪ Insufficient Time Bins": ("#f5f5f5", "#616161", "#424242")
                    }
                    bg, fg, border = label_styles.get(v_label, ("#f5f5f5", "#333333", "#cccccc"))
                    
                    v_tt = vol_res.get('cv_tooltip', f"Volatility across {selected_time_attr}: {v_desc}")
                    vol_band_parts = [
                        f'<div title="{v_tt}" style="display:inline-flex; flex-direction:column; align-items:center; background:{bg}; border:1px solid {border}; padding:6px 10px; border-radius:4px; cursor:help;">',
                        f'<span style="font-size:12px; color:#666; margin-bottom:4px;">Volatility</span>',
                        f'<span style="font-weight:bold; font-size:13px; color:{fg};">{v_label}</span>',
                        f"</div>"
                    ]
                    vol_band_html = "".join(vol_band_parts)
                
                # Pronunciation display (conditional)
                pron_display = ""
                if pron:
                    pron_display = f"<span style=\"font-size: 24px; font-weight: bold;\">/{pron}/</span>"
                
                # Build badges HTML string
                badges_list = []
                # POS tag badge
                badges_list.append(f"<span style=\"background:#1976d2; color:#ffffff; padding:4px 10px; border-radius:4px; font-size:24px; margin-right:6px; font-weight:bold;\">{tag}</span>")
                # Wordlist badges (for all languages)
                if wl_badges:
                    for b in wl_badges:
                        val_str = f" {b['value']}" if b['value'] else ""
                        badges_list.append(f"<span style=\"background:#e0f2f1; color:#00695c; padding:4px 10px; border-radius:4px; font-size:24px; margin-right:6px;\">{b['name']}{val_str}</span>")
                
                badges_html = " ".join(badges_list)
                
                # Build complete HTML for metadata row
                html_parts = []
                if display.get("pronunciation_definition", True):
                    html_parts.extend([pron_display, pron_links_html])
                if display.get("frequency_badges", True):
                    html_parts.append(f"<span style=\"font-size: 24px;\">Freq: <strong>{freq}</strong> {'(Manual)' if is_manual_freq else ''}</span>")
                    html_parts.append(badges_html)
                    html_parts.append(pmw_band_html)
                    html_parts.append(zipf_band_html)
                    if vol_band_html:
                        html_parts.append(vol_band_html)
                
                # Filter out empty strings
                html_parts = [p for p in html_parts if p]
                
                # Combine all parts
                combined_html = " ".join(html_parts)
                
                # Render metadata row + See Chart popover
                show_chart_popover = display.get("frequency_badges", True) and vol_res.get('success')
                if combined_html or show_chart_popover:
                    c_meta1, c_meta2 = st.columns([8.5, 1.5], vertical_alignment="center")
                    with c_meta1:
                        if combined_html:
                            st.markdown(f'<div style="display: flex; align-items: center; gap: 12px; margin-bottom: 16px; flex-wrap: wrap;">{combined_html}</div>', unsafe_allow_html=True)
                    with c_meta2:
                        if show_chart_popover:
                            with st.popover("📈 See Chart", use_container_width=True):
                                st.write(f"**Usage Volatility across '{selected_time_attr}':**")
                                st.markdown(f"### {v_label}")
                                st.caption(f"{v_desc} (CV = **{v_score:.3f}**, Mean PMW = **{vol_res.get('mean_pmw', 0):.2f}**)")
                            
                                df_chart = vol_res.get('time_series_df')
                                if df_chart is not None and not df_chart.empty:
                                    fig_p, ax_p = plt.subplots(figsize=(5, 2.5))
                                    ax_p.plot(df_chart['time_period'].astype(str), df_chart['pmw'], marker='o', color='#2196F3', linewidth=2)
                                    ax_p.set_xlabel(selected_time_attr, fontsize=8)
                                    ax_p.set_ylabel("PMW", fontsize=8)
                                    ax_p.grid(True, linestyle='--', alpha=0.5)
                                    plt.xticks(rotation=45, ha='right', fontsize=7)
                                    plt.tight_layout()
                                    st.pyplot(fig_p)
                                    st.dataframe(
                                        df_chart.rename(columns={
                                            'time_period': selected_time_attr,
                                            'frequency': 'Freq',
                                            'total_tokens': 'Total Tokens',
                                            'pmw': 'PMW'
                                        }),
                                        use_container_width=True,
                                        hide_index=True
                                    )
                # Definition Block & External Links
                if display.get("pronunciation_definition", True):
                    st.markdown(f"""
                    <div class="sense-block">
                        <div class="definition">{curr_def if curr_def else "<span style='color:#999; font-style:italic;'>No definition provided.</span>"}</div>
                    </div>
                    """, unsafe_allow_html=True)

                    custom_fields = override.get('custom_fields', [])
                    if custom_fields:
                        cf_html_parts = []
                        for cf in custom_fields:
                            cat = html.escape(str(cf.get('category', '')).strip())
                            lbl = html.escape(str(cf.get('label', '')).strip())
                            desc = html.escape(str(cf.get('description', '')).strip())
                            if not (cat or lbl or desc):
                                continue
                            cf_html_parts.append(
                                f"<div style='margin-top:6px; font-size:14px;'>"
                                f"<span style='font-weight:600; color:#4a90e2;'>{cat}</span> "
                                f"<span style='font-weight:600; color:#2e9e6b; background:rgba(46,158,107,0.12); padding:1px 6px; border-radius:4px; margin:0 4px;'>{lbl}</span> "
                                f"<span style='color:#e67e22;'>{desc}</span>"
                                f"</div>"
                            )
                        if cf_html_parts:
                            st.markdown("".join(cf_html_parts), unsafe_allow_html=True)
                    
                    # Dictionary and Thesaurus Links (language-specific)
                    def_url, img_url = components.get_google_links(query, language)
                    google_links_html = f"<a href=\"{def_url}\" target=\"_blank\">Google Definition</a> • <a href=\"{img_url}\" target=\"_blank\">Google Images</a>"

                    if language == 'English':
                        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\"><a href=\"https://www.collinsdictionary.com/dictionary/english/{query}\" target=\"_blank\">Collins Dictionary</a> • <a href=\"https://www.collinsdictionary.com/dictionary/english-thesaurus/{query}\" target=\"_blank\">Thesaurus</a> • {google_links_html}</div>", unsafe_allow_html=True)
                    elif language == 'Indonesian':
                        # Single line construction for Indonesian links
                        indo_links = [
                            f"<a href=\"https://kbbi.kemendikdasmen.go.id/entri/{query}\" target=\"_blank\">KBBI (Kemendikbud)</a>",
                            f"<a href=\"https://kbbi.web.id/{query}\" target=\"_blank\">KBBI (Web)</a>",
                            f"<a href=\"https://tesaurus.kemendikdasmen.go.id/tematis/lema/{query}\" target=\"_blank\">Tesaurus</a>"
                        ]
                        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\">{' • '.join(indo_links)} • {google_links_html}</div>", unsafe_allow_html=True)
                    else:
                        st.markdown(f"<div style=\"font-size:12px; margin-top:5px;\">{google_links_html}</div>", unsafe_allow_html=True)
                
                # Navigation Rows
                if display.get("related_words", True):
                    render_clickable_word_row("Words from same Lemma", same_lemma_words, key_prefix="lemma", context=tag)
                    related = search.get_related_words(query, limit=10)
                    render_clickable_word_row("Related Words", related, key_prefix="related", context=tag)

                # Volatility Expander
                if display.get("volatility_tracker", True):
                    with st.expander("⏱️ CORTEX Word Volatility Tracker", expanded=False):
                        avail_time_attrs = word_tracker.get_available_time_attributes(where_clause, params)
                        if not avail_time_attrs:
                            avail_time_attrs = ['corpus', 'doc_id', 'file_id']
                        
                        st.write("**Feature of Time (Select Attribute):**")
                        sel_time_attr = st.radio(
                            "Time Feature Attribute",
                            options=avail_time_attrs,
                            horizontal=True,
                            key=f"vol_attr_radio_{query}_{tag}"
                        )
                        try:
                            vol_res = word_tracker.calculate_word_volatility(query, sel_time_attr, where_clause, params, pos_tag=tag)
                        except Exception:
                            vol_res = {'success': False, 'message': 'Volatility calculation skipped due to memory constraints.'}
                            st.warning('⚠️ Volatility calculation skipped due to memory constraints on the server.')
                        if vol_res.get('success'):
                            v_label = vol_res['volatility_label']
                            v_score = vol_res['volatility_score']
                            v_desc = vol_res['description']
                            st.markdown(f"### {v_label}")
                            std_d = vol_res.get('std_dev', 0.0)
                            mean_p = vol_res.get('mean_pmw', 0.0)
                            st.caption(f"{v_desc} (CV = **{v_score:.3f}** = StdDev **{std_d:.2f}** / Mean PMW **{mean_p:.2f}**)")
                            st.info("💡 **What is CV?** Coefficient of Variation (CV = StdDev / Mean PMW) measures relative usage fluctuation over time. Scores: <0.40 (🟢 Stable), 0.40–0.84 (🟡 Moderate), ≥0.85 (🔴 Highly Volatile).")
                            
                            df_ts_s = vol_res['time_series_df']
                            if not df_ts_s.empty:
                                fig_v, ax_v = plt.subplots(figsize=(5, 2))
                                ax_v.plot(df_ts_s['time_period'].astype(str), df_ts_s['pmw'], marker='o', color='#2196F3', linewidth=2)
                                ax_v.set_xlabel(sel_time_attr, fontsize=8)
                                ax_v.set_ylabel("PMW", fontsize=8)
                                ax_v.grid(True, linestyle='--', alpha=0.5)
                                plt.xticks(rotation=45, ha='right', fontsize=7)
                                plt.tight_layout()
                                st.pyplot(fig_v)

                st.empty()  # minimal vertical spacer (replaces 10px div)
                
                # Form to Edit
                if display.get("sense_editor", True):
                    render_sense_editor(query, tag, {
                        "definition": curr_def,
                        "pronunciation": st.session_state.get(f"edit_pron_{query}_{tag}") or pron,
                        "frequency": st.session_state.get(f"edit_freq_{query}_{tag}") or freq,
                        "manual_bigrams": st.session_state.get(f"edit_bi_{query}_{tag}") or override.get('manual_bigrams', ''),
                        "manual_trigrams": st.session_state.get(f"edit_tri_{query}_{tag}") or override.get('manual_trigrams', ''),
                        "manual_collocates": st.session_state.get(f"edit_coll_list_{query}_{tag}") or override.get('manual_collocates', ''),
                        "manual_examples": st.session_state.get(f"edit_ex_{query}_{tag}") or override.get('manual_examples', ''),
                        "manual_collo_ex": st.session_state.get(f"edit_collo_ex_{query}_{tag}") or override.get('manual_collo_ex', ''),
                        "custom_fields": override.get('custom_fields', [])
                    }, where_clause=where_clause, params=params)
                

                
                st.divider()
                
                if display.get("ngrams", True):
                    # N-Grams
                    # Classic N‑grams layout (bigram left, trigram right) with tabs
                    classic_tabs = st.tabs(["Classic N‑grams", "Pattern Gram"])

                    with classic_tabs[0]:
                        # Bigram/Trigram Manual Overrides
                        bi_over = parse_manual_list(override.get('manual_bigrams', ''))
                        tri_over = parse_manual_list(override.get('manual_trigrams', ''))

                        if bi_over or tri_over:
                            ngrams = {
                                'bi_search_word': [(r[0], r[1]) for r in bi_over if len(r) >= 2],
                                'bi_word_search': [],
                                'tri_s_w_w': [(r[0], r[1]) for r in tri_over if len(r) >= 2],
                                'tri_w_s_w': [],
                                'tri_w_w_s': []
                            }
                        else:
                            ngrams = cache.get_ngrams(
                                corpus_hash, query,
                                where_clause=where_clause, params=params,
                                stop_words=stop_words, skip_punct=skip_punct,
                                pos_tag=tag
                            )

                        c_bi, c_tri = st.columns([4, 6])  # Left: Bigrams, Right: Trigrams

                        # ----- Bigrams (left) -----
                        with c_bi:
                            st.caption("**Bigrams**")
                            b1, b2 = st.columns(2)
                            with b1:
                                st.caption(f"{query} + Word")
                                render_ngram_badges(
                                    ngrams.get('bi_search_word', []),
                                    key_prefix=f"bi_fwd_{query}_{tag}"
                                )
                            with b2:
                                st.caption(f"Word + {query}")
                                render_ngram_badges(
                                    ngrams.get('bi_word_search', []),
                                    key_prefix=f"bi_bwd_{query}_{tag}"
                                )

                        # ----- Trigrams (right) -----
                        with c_tri:
                            st.caption("**Trigrams**")
                            t1, t2, t3 = st.columns(3)
                            with t1:
                                st.caption(f"{query}+W+W")
                                render_ngram_badges(
                                    ngrams.get('tri_s_w_w', []),
                                    key_prefix=f"tri_fwd_{query}_{tag}"
                                )
                            with t2:
                                st.caption(f"W+{query}+W")
                                render_ngram_badges(
                                    ngrams.get('tri_w_s_w', []),
                                    key_prefix=f"tri_mid_{query}_{tag}"
                                )
                            with t3:
                                st.caption(f"W+W+{query}")
                                render_ngram_badges(
                                    ngrams.get('tri_w_w_s', []),
                                    key_prefix=f"tri_bwd_{query}_{tag}"
                                )

                            # Download Trigrams
                            all_tri = []
                            if ngrams['tri_s_w_w']:
                                all_tri.extend([{'Type': f"{query}+W+W", 'Trigram': x[0], 'Freq': x[1]}
                                                for x in ngrams['tri_s_w_w']])
                            if ngrams['tri_w_s_w']:
                                all_tri.extend([{'Type': f"W+{query}+W", 'Trigram': x[0], 'Freq': x[1]}
                                                for x in ngrams['tri_w_s_w']])
                            if ngrams['tri_w_w_s']:
                                all_tri.extend([{'Type': f"W+W+{query}", 'Trigram': x[0], 'Freq': x[1]}
                                                for x in ngrams['tri_w_w_s']])
                            if all_tri:
                                st.download_button(
                                    "📥 CSV",
                                    pd.DataFrame(all_tri).to_csv(index=False).encode('utf-8'),
                                    f"trigrams_{query}.csv", "text/csv",
                                    key=f"dl_tri_{query}_{tag}_{uuid.uuid4().hex[:8]}"
                                )

                    with classic_tabs[1]:
                        # Pattern Gram (experimental POS‑tagged N‑grams)
                        st.subheader("Pattern Gram")
                        st.caption("Each pattern shows the POS context around the target word (W). Ranked by strength.")

                        raw_ngrams = cache.get_ngrams(
                            corpus_hash, query,
                            where_clause=where_clause, params=params,
                            stop_words=stop_words, skip_punct=skip_punct,
                            pos_tag=tag, include_tags=True,
                        )

                        # Build pattern_groups: {pattern: [(ngram, freq), ...]}
                        # Labels use the actual search term and W for the other word position.
                        pattern_groups: dict[str, list[tuple[str, int]]] = {}
                        for _cat, rows in raw_ngrams.items():
                            for ngram, pos, freq in rows:
                                tokens = ngram.split()
                                if len(tokens) == 2:
                                    pg_key = f"{query}+{pos}" if tokens[0] == query else f"{pos}+{query}"
                                elif len(tokens) == 3:
                                    if tokens[0] == query:
                                        pg_key = f"{query}+W+{pos}"
                                    elif tokens[1] == query:
                                        pg_key = f"W+{query}+{pos}"
                                    elif tokens[2] == query:
                                        pg_key = f"{pos}+W+{query}"
                                    else:
                                        pg_key = f"{pos}+W+{query}"
                                else:
                                    continue
                                pattern_groups.setdefault(pg_key, []).append((ngram, freq))

                        if not pattern_groups:
                            st.info("No POS-tagged n-gram data available for this word/tag.")
                        else:
                            # Compute rank metrics per pattern
                            pattern_stats = {}
                            for pg_key, items in pattern_groups.items():
                                agg_freq = sum(f for _, f in items)
                                n_patterns = len(items)
                                pattern_stats[pg_key] = {
                                    "agg_freq": agg_freq,
                                    "n_patterns": n_patterns,
                                    "items": sorted(items, key=lambda x: x[1], reverse=True)
                                }

                            # Ranking basis selector
                            rank_basis = st.radio(
                                "Rank patterns by:",
                                ["Aggregate Frequency", "Number of Patterns Captured"],
                                index=0,
                                horizontal=True,
                                key=f"pg_rank_{query}_{tag}"
                            )

                            if rank_basis == "Aggregate Frequency":
                                sort_key = "agg_freq"
                                size_label = "Agg. Freq"
                            else:
                                sort_key = "n_patterns"
                                size_label = "# Patterns"

                            # Sort patterns by chosen metric (descending = rank 1 = strongest)
                            ranked = sorted(
                                pattern_stats.items(),
                                key=lambda kv: kv[1][sort_key],
                                reverse=True
                            )

                            # ── Word Cloud (HTML/CSS) ─────────────────────────────
                            import html as html_pg
                            import math

                            n = len(ranked)
                            weights = [stats[sort_key] for _, stats in ranked]
                            w_max, w_min = max(weights), min(weights)

                            palette = [
                                "#1565C0", "#2E7D32", "#EF6C00", "#6A1B9A",
                                "#00838F", "#C62828", "#558B2F", "#4527A0",
                                "#AD1457", "#E65100", "#283593", "#00695C",
                            ]

                            # Rank order: strongest first (top-left), flowing
                            # left-to-right and wrapping to the next line.
                            spans = []
                            for i in range(n):
                                pg_key, stats = ranked[i]
                                w = stats[sort_key]
                                # sqrt scaling keeps small patterns readable
                                if w_max > w_min:
                                    norm = (math.sqrt(w) - math.sqrt(w_min)) / (math.sqrt(w_max) - math.sqrt(w_min))
                                else:
                                    norm = 1.0
                                size = 12 + norm * 26          # 12px → 38px
                                weight = 800 if norm > 0.6 else (600 if norm > 0.3 else 500)
                                opacity = 0.65 + 0.35 * norm
                                color = palette[i % len(palette)]
                                rotate = "none"
                                examples = "&#10;".join(
                                    f"• {html_pg.escape(ng)} ({fr})" for ng, fr in stats["items"][:5]
                                )
                                tip = (
                                    f"#{i + 1} {html_pg.escape(pg_key)}&#10;"
                                    f"Agg. Freq: {stats['agg_freq']}&#10;"
                                    f"Patterns: {stats['n_patterns']}&#10;&#10;{examples}"
                                )
                                spans.append(
                                    f"<span class='pg-word' title='{tip}' style='font-size:{size:.0f}px;"
                                    f"font-weight:{weight};color:{color};opacity:{opacity:.2f};"
                                    f"transform:{rotate};'>{html_pg.escape(pg_key)}</span>"
                                )

                            cloud_html = f"""
                            <style>
                            .pg-cloud {{
                                display:flex; flex-wrap:wrap; justify-content:flex-start; align-items:baseline;
                                gap:2px 14px; padding:10px 14px; border-radius:10px;
                                background:radial-gradient(circle at center, #ffffff 0%, #f3f6fb 100%);
                                border:1px solid #e3e8f0;
                            }}
                            .pg-word {{
                                display:inline-block; line-height:1.05; cursor:default;
                                font-family:'Segoe UI', 'Inter', sans-serif; letter-spacing:-0.5px;
                                transition:transform .15s ease, opacity .15s ease, text-shadow .15s ease;
                            }}
                            .pg-word:hover {{
                                opacity:1 !important; transform:scale(1.15) !important;
                                text-shadow:0 2px 8px rgba(0,0,0,.18);
                            }}
                            </style>
                            <div class='pg-cloud'>{''.join(spans)}</div>
                            <div style='text-align:right;color:#888;font-size:11px;margin:2px 0 6px;'>
                                Word size = {size_label} · hover for details
                            </div>
                            """
                            cloud_html = "".join(ln.strip() for ln in cloud_html.splitlines())
                            st.markdown(cloud_html, unsafe_allow_html=True)

                            # ── Ranked Expanders (3-column grid) ──────────────────
                            st.caption(f"Patterns ranked #1 → #{n} by **{rank_basis}** (left→right, top→bottom)")
                            n_cols_pg = 3
                            for row_start in range(0, n, n_cols_pg):
                                row_cols = st.columns(n_cols_pg)
                                for offset, (pg_key, stats) in enumerate(ranked[row_start:row_start + n_cols_pg]):
                                    rank_i = row_start + offset + 1
                                    agg_f = stats["agg_freq"]
                                    n_p   = stats["n_patterns"]
                                    with row_cols[offset]:
                                        with st.expander(f"#{rank_i} {pg_key} · {agg_f} · {n_p}p"):
                                            render_ngram_badges(
                                                stats["items"][:5],
                                                key_prefix=f"pg_{rank_i}_{pg_key}_{query}_{tag}"
                                            )
                
                # Collocates
                collocs = []
                if display.get("collocates", True):
                    st.subheader("Top-20 Collocates")
                
                    color_options = {
                        "Nouns (Blue)": ['NN', 'NNS', 'NP', 'NPS', 'NNP', 'NNPS'],
                        "Verbs (Red)": ['VV', 'VVP', 'VVZ', 'VVD', 'VVG', 'VVN', 'VB', 'VH'],
                        "Adjectives (Green)": ['JJ', 'JJR', 'JJS'],
                        "Adverbs (Purple)": ['RB', 'RBR', 'RBS'],
                        "Prepositions (Brown)": ['IN'],
                        "Others": ['DT', 'PRP', 'PP', 'PP$', 'MD', 'CD', 'FW']
                    }
                    selected_colors = st.multiselect("Filter Collocates by POS Category", options=list(color_options.keys()), default=list(color_options.keys()), key=f"pos_filter_{query}_{tag}")
                    allowed_pos_tags = []
                    for sc in selected_colors:
                        allowed_pos_tags.extend(color_options[sc])
                
                    colloc_measure = st.session_state.get("collocation_measure", "Log-Likelihood")
                    measure_abbr = {"Log-Likelihood": "LL", "Log Dice": "Log Dice", "Dice Coefficient": "Dice", "Mutual Information": "MI"}.get(colloc_measure, colloc_measure)
                    coll_over = parse_manual_list(override.get('manual_collocates', ''))
                    if coll_over:
                        collocs = [{'collocate': r[0], 'score': float(r[1]) if len(r)>1 and r[1].replace('.', '', 1).isdigit() else 0.0, 'freq': 0} for r in coll_over]
                        collocs_subset = collocs[:20]
                    else:
                        raw_collocs = cache.get_collocates(corpus_hash, query, limit=100, where_clause=where_clause, params=params, stop_words=stop_words, allowed_words=collocate_filter, skip_punct=skip_punct, pos_tag=tag, measure=colloc_measure)
                        collocs = []
                        for c in raw_collocs:
                            ctag = c.get('tag', '')
                            if ctag in allowed_pos_tags or ctag[:2] in [t[:2] for t in allowed_pos_tags]:
                                collocs.append(c)
                            elif "Others" in selected_colors and ctag not in sum(color_options.values(), []):
                                collocs.append(c)
                        collocs_subset = collocs[:20]
                
                    if collocs_subset:
                        # Create Tabs
                        c_tab1, c_tab2 = st.tabs(["📋 List View", "🕸️ Network Graph"])
                    
                        with c_tab1:
                            chunk_size = 5
                            chunks = [collocs_subset[i:i + chunk_size] for i in range(0, len(collocs_subset), chunk_size)]
                        
                            cols_grid = st.columns(4)
                        
                            for col_idx, chunk in enumerate(chunks):
                                if col_idx < 4:
                                    with cols_grid[col_idx]:
                                        for item in chunk:
                                            col_txt = item['collocate']
                                            col_tag = item.get('tag', '')
                                            score_val = item.get('score', item.get('LL', 0))
                                            freq_val = item.get('freq', 0)
                                        
                                            score_fmt = f"{score_val:.3f}" if colloc_measure == "Dice Coefficient" else f"{score_val:.1f}"
                                            if st.button(
                                                f"{col_txt} ({score_fmt} {measure_abbr})", 
                                                key=f"coll_{col_txt}_{col_tag}_{tag}", 
                                                help=f"Frequency: {freq_val}\n{colloc_measure} ({measure_abbr}): {score_val:.4f}",
                                                use_container_width=True
                                            ):
                                                st.session_state.query = col_txt
                                                st.rerun()
                    
                        with c_tab2:
                            st.caption("Collocates positioned by left/right dominance. Distance = Strength.")
                            c_size = st.slider("Chart Size", 0.5, 2.0, 1.0, 0.1, key=f"size_{query}_{tag}")
                        
                            examples_dict = {}
                            if not coll_over:
                                for item in collocs_subset:
                                    c_word = item['collocate']
                                    kwic_line = cache.get_collocate_kwic(corpus_hash, query, c_word, window=5, limit=1, where_clause=where_clause, params=params, pos_tag=tag)
                                    if kwic_line:
                                        kl = kwic_line[0]
                                        l_str = " ".join(kl['left']) if isinstance(kl['left'], list) else str(kl['left'])
                                        r_str = " ".join(kl['right']) if isinstance(kl['right'], list) else str(kl['right'])
                                        if kl.get('full_sentence'):
                                            examples_dict[c_word] = f"{l_str} {kl['node']} {r_str}"
                                        else:
                                            examples_dict[c_word] = f"... {l_str} {kl['node']} {r_str} ..."
                        
                            components.render_collocate_chart(collocs_subset, node_word=query, chart_size=c_size, examples_dict=examples_dict)
                    
                        st.divider()
                    
                        df_collocs = pd.DataFrame(collocs)
                        csv_collocs = df_collocs.to_csv(index=False).encode('utf-8')
                        st.download_button("📥 Download Full Collocates", csv_collocs, f"collocates_{query}_{tag}.csv", "text/csv", key=f"dl_coll_{query}_{tag}")
                    else:
                        st.info("No collocates found.")
                
                    st.divider()
                
                    # KWIC Examples
                if display.get("examples", True):
                    st.subheader("Examples")
                    ex_over = parse_manual_list(override.get('manual_examples', ''))
                
                    if ex_over:
                        kwic_lines = [{'left': r[0], 'node': r[1], 'right': r[2]} for r in ex_over if len(r) >= 3]
                    else:
                        use_gdex = st.session_state.get("use_gdex", True)
                        kwic_lines = cache.get_kwic_lines(corpus_hash, query, where_clause=where_clause, params=params, limit=10, pos_tag=tag, use_gdex=use_gdex)
                        if parallel_tgt:
                            kwic_lines = cache.get_parallel_extra(corpus_hash, kwic_lines, parallel_tgt)
                
                    if kwic_lines:
                         df_kwic = pd.DataFrame(kwic_lines)
                         csv_kwic = df_kwic.to_csv(index=False).encode('utf-8')
                         st.download_button("📥 Download Examples", csv_kwic, f"examples_{query}_{tag}.csv", "text/csv", key=f"dl_kwic_{query}_{tag}")
                
                    for line in kwic_lines:
                         if line.get('full_sentence') or parallel_tgt:
                             components.render_collocate_example(line['left'], line['node'], line['right'], translation=line.get('translation'))
                         else:
                             st.markdown(f"""
                            <div style="display: flex; justify-content: center; font-family: monospace; font-size: 0.95rem; margin-bottom: 4px;">
                                <span style="text-align: right; width: 45%; margin-right: 10px;">{line['left']}</span>
                                <span style="font-weight: bold; color: #c00;">{line['node']}</span>
                                <span style="text-align: left; width: 45%; margin-left: 10px;">{line['right']}</span>
                            </div>
                            """, unsafe_allow_html=True)
                
                    if st.button("Choose", key=f"btn_choose_kwic_{query}_{tag}", help="Select specific lines"):
                        open_selection_dialog(query, tag, "general", where_clause=where_clause, params=params)

                    # Collocations & Examples
                if display.get("collocate_examples", True):
                    st.subheader("Examples by Collocates")
                
                    collo_ex_over = parse_manual_list(override.get('manual_collo_ex', ''))
                
                    if collo_ex_over:
                         df_collo_ex = pd.DataFrame(collo_ex_over, columns=['Collocate', 'Left', 'Node', 'Right'])
                         csv_collo_ex = df_collo_ex.to_csv(index=False).encode('utf-8')
                         st.download_button("📥 Download Collocate Examples", csv_collo_ex, f"collo_examples_{query}.csv", "text/csv", key=f"dl_ce_{query}_{tag}")

                    if collo_ex_over:
                        manual_collo_data = {}
                        for r in collo_ex_over:
                             if len(r) >= 4:
                                col_word = r[0]
                                if col_word not in manual_collo_data: manual_collo_data[col_word] = []
                                manual_collo_data[col_word].append({'left': r[1], 'node': r[2], 'right': r[3], 'col_token': col_word})
                    
                        for col_word, examples in manual_collo_data.items():
                            with st.expander(f"**{col_word}**", expanded=False):
                                for ex in examples:
                                    components.render_collocate_example(ex['left'], ex['node'], ex['right'], ex['col_token'])
                                if st.button("Edit", key=f"edit_coll_sel_{query}_{tag}_{col_word}"):
                                     open_selection_dialog(query, tag, "collocate", collocate_word=col_word, where_clause=where_clause, params=params)
                    else:
                        top_collocs = [c['collocate'] for c in collocs[:3]]
                        if top_collocs:
                             for col_word in top_collocs:
                                with st.expander(f"Usage with '{col_word}'", expanded=False):
                                    col_examples = cache.get_collocate_kwic(corpus_hash, query, col_word, where_clause=where_clause, params=params, limit=3, pos_tag=tag, use_gdex=st.session_state.get("use_gdex", True))
                                    if parallel_tgt:
                                        col_examples = cache.get_parallel_extra(corpus_hash, col_examples, parallel_tgt)
                                    if col_examples:
                                        for ex in col_examples:
                                             components.render_collocate_example(ex['left'], ex['node'], ex['right'], ex['col_token'], translation=ex.get('translation'))
                                
                                    if st.button("Choose", key=f"btn_choose_coll_{query}_{tag}_{col_word}"):
                                        open_selection_dialog(query, tag, "collocate", collocate_word=col_word, where_clause=where_clause, params=params)
                        else:
                             st.caption("No strong word partners found.")
                
                    st.divider()
                    p_path = st.session_state.get('personal_file_path')
                    if st.button("💾 Save Entry to Personal File", key=f"save_personal_{query}_{tag}"):
                        if p_path:
                            if query not in st.session_state['overrides']:
                                st.session_state['overrides'][query] = {}
                        
                            st.session_state['overrides'][query][tag] = {
                                "definition": curr_def,
                                "pronunciation": pron,
                                "frequency": freq,
                                "manual_bigrams": override.get('manual_bigrams', ''),
                                "manual_trigrams": override.get('manual_trigrams', ''),
                                "manual_collocates": override.get('manual_collocates', ''),
                                "manual_examples": override.get('manual_examples', ''),
                                "manual_collo_ex": override.get('manual_collo_ex', ''),
                                "is_manual": True
                            }
                            if save_overrides(p_path, st.session_state['overrides']):
                                st.success(f"Entry for '{query}' saved to {p_path}!")
                            else:
                                st.error("Failed to save to personal file.")
                        else:
                            st.warning("⚠️ Please set a 'Personal Overrides File Path' in the sidebar first.")

            # "Add Sense" Tab content
        with tabs[-1]:
            st.header("Add New Sense")
            st.info("Manually define all fields for a new sense.")
            
            with st.form("new_sense_form"):
                new_tag = st.text_input("POS Tag (e.g., NN, VB)")
                new_pron = st.text_input("Pronunciation")
                new_freq = st.number_input("Initial Frequency", value=0)
                new_def_manual = st.text_area("Definition")
                
                st.write("---")
                st.caption("Manual Statistics & Examples (Format: 'Item | Value')")
                m_bi = st.text_area("Bigrams", placeholder="node word | 10")
                m_tri = st.text_area("Trigrams", placeholder="node w1 w2 | 3")
                m_coll = st.text_area("Collocates", placeholder="word | score")
                m_ex = st.text_area("Examples (KWIC)", placeholder="left | node | right")
                m_col_ex = st.text_area("Collocate Examples", placeholder="collocate | left | node | right")
                
                submitted = st.form_submit_button("➕ Add Sense to Dictionary")
                if submitted:
                    if not new_tag:
                        st.error("POS Tag is required.")
                    else:
                        if query not in st.session_state['overrides']:
                            st.session_state['overrides'][query] = {}
                        st.session_state['overrides'][query][new_tag] = {
                            "pronunciation": new_pron,
                            "frequency": new_freq,
                            "definition": new_def_manual,
                            "manual_bigrams": m_bi,
                            "manual_trigrams": m_tri,
                            "manual_collocates": m_coll,
                            "manual_examples": m_ex,
                            "manual_collo_ex": m_col_ex,
                            "is_manual": True
                        }
                        # Auto-save
                        p_path = st.session_state.get('personal_file_path')
                        if p_path:
                            save_overrides(p_path, st.session_state['overrides'])
                            st.success(f"New sense added and synced to {p_path}!")
                        else:
                            st.success(f"New sense for {query} ({new_tag}) added!")
                        st.rerun()

@st.cache_data(show_spinner=False)
def get_cached_candidates(token, tag, type, collocate_word, where_clause, params):
    """Cached wrapper to ensure stable dataframe generation for data_editor."""
    # We recalculate hash here or pass it? Better to recalculate to keep signature simple for this specific component
    corpus_hash = frequency.get_total_tokens(where_clause, params)
    
    if type == "general":
        return cache.get_kwic_lines(corpus_hash, token, where_clause=where_clause, params=params, limit=50, pos_tag=tag)
    else:
        # Collocate
        return cache.get_collocate_kwic(corpus_hash, token, collocate_word, where_clause=where_clause, params=params, limit=50, pos_tag=tag)

@st.dialog("Choose Concordance Lines", width="large")
def open_selection_dialog(token, tag, type, collocate_word=None, where_clause="1=1", params=()):
    st.write(f"Select examples for **{token}** ({tag}).")
    limit_cnt = 10 if type == "general" else 3
    st.caption(f"You can select up to **{limit_cnt}** lines.")
    
    # 1. Fetch Candidates (Pool of 50) - Cached
    candidates = get_cached_candidates(token, tag, type, collocate_word, where_clause, params)
    
    if not candidates:
        st.warning("No concordance lines found to select from.")
        return

    # 2. Prepare Data for Editor
    # We need a boolean column for selection
    df = pd.DataFrame(candidates)
    
    # Ensuring columns exist (handle empty case safely)
    if df.empty:
         st.warning("No concordance lines found to select from.")
         return

    # st.data_editor needs a stable key and input. By caching 'candidates', the input DF is stable.
    # We also need to PRESERVE selection state if possible, but st.data_editor handles that with 'key' 
    # as long as the underlying data structure hasn't "re-shuffled".
    
    if 'selected' not in df.columns:
        df.insert(0, "selected", False)
    
    # Show user-friendly columns
    display_cols = ['selected', 'left', 'node', 'right']
    
    edited_df = st.data_editor(
        df[display_cols], 
        hide_index=True, 
        column_config={"selected": st.column_config.CheckboxColumn(required=True)},
        disabled=["left", "node", "right"], # Read-only text
        key=f"editor_{token}_{tag}_{type}_{collocate_word}"
    )
    
    # 3. Validation & Save
    selected_rows = edited_df[edited_df.selected]
    count = len(selected_rows)
    
    st.write(f"Selected: {count} / {limit_cnt}")
    
    if st.button("Confirm Selection"):
        if count > limit_cnt:
            st.error(f"Please select at most {limit_cnt} lines (you selected {count}).")
        else:
            # Format for storage
            # GENERAL: "left | node | right"
            # COLLOCATE: "col_token | left | node | right"
            
            lines_str = []
            for _, row in selected_rows.iterrows():
                if type == "general":
                    lines_str.append(f"{row['left']} | {row['node']} | {row['right']}")
                else:
                    # For collocate examples, we need to preserve existing other-collocate examples?
                    # The override structure for manual_collo_ex is a single big string/list.
                    # This dialog is specific to ONE collocate.
                    # So we need to merge this selection with existing ones for other collocates.
                    lines_str.append(f"{collocate_word} | {row['left']} | {row['node']} | {row['right']}")
            
            # Update Session State / Overrides
            if token not in st.session_state['overrides']:
                st.session_state['overrides'][token] = {}
            if tag not in st.session_state['overrides'][token]:
                st.session_state['overrides'][token][tag] = {} # partial init
            
            target_key = 'manual_examples' if type == 'general' else 'manual_collo_ex'
            
            # Logic to merge logic for collocates
            if type == 'collocate':
                curr_str = st.session_state['overrides'][token][tag].get(target_key, '')
                curr_list = parse_manual_list(curr_str)
                # Filter out lines for THIS collocate from existing list
                # format: [col, left, node, right]
                kept_list = [r for r in curr_list if len(r) > 0 and r[0] != collocate_word]
                
                # Append new ones
                # We need to construct the list lines manually for new ones
                for _, row in selected_rows.iterrows():
                    kept_list.append([collocate_word, row['left'], row['node'], row['right']])
                
                # Re-serialize
                final_str = "\n".join([" | ".join(r) for r in kept_list])
            else:
                # General: Just replace
                final_str = "\n".join(lines_str)
                
            st.session_state['overrides'][token][tag][target_key] = final_str
            st.session_state['overrides'][token][tag]['is_manual'] = True
            
            # Auto-save
            p_path = st.session_state.get('personal_file_path')
            if p_path:
                save_overrides(p_path, st.session_state['overrides'])
                st.success("Saved!")
            else:
                st.success("Saved to session!")
            
            st.rerun()

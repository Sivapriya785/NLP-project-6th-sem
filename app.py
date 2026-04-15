import streamlit as st
import os
import hashlib
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

from db_engine import (
    save_dataset,
    get_all_datasets,
    load_dataset_by_id,
    get_schema,
    execute_query,
    log_query,
    get_query_history,
    delete_dataset,
    delete_query_log,
    clear_query_history,
)
from nl2sql_router import NL2SQLRouter

# ─── PAGE CONFIG ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="NL2SQL Data Explorer",
    layout="centered",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
  html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
  h1 { color: #1f77b4; font-weight: 700; }
  h3 { color: #2c3e50; }
  .stButton > button {
    background-color: #1f77b4;
    color: white;
    border-radius: 6px;
    padding: 10px 26px;
    border: none;
    font-weight: 600;
    font-size: 14px;
    transition: background 0.18s ease;
  }
  .stButton > button:hover { background-color: #155a8a; }
  .stTextInput > div > div > input { border-radius: 6px; }
  .dataset-meta {
    background: #f0f6ff;
    border-left: 3px solid #1f77b4;
    padding: 9px 13px;
    border-radius: 0 6px 6px 0;
    font-size: 0.82em;
    line-height: 1.7;
    margin-top: 6px;
  }
  .section-divider { margin: 18px 0; border: none; border-top: 1px solid #e3e8f0; }
  .main-header {
    background: linear-gradient(90deg, #1f77b4, #00d2ff);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    font-weight: 800;
    font-size: 2.2em;
    margin-bottom: 20px;
    letter-spacing: -0.5px;
  }
</style>
""", unsafe_allow_html=True)

PROVIDER = "groq/llama-3.3-70b-versatile"


# ─── APP ───────────────────────────────────────────────────────────────────────
def main():

    active_dataset = None

    # ══ SIDEBAR ════════════════════════════════════════════════════════════════
    with st.sidebar:
        st.header("⚙️ Configuration")
        
        # ── LLM Model Switcher ──────────────────────────────────────────────
        llm_model = st.selectbox(
            "AI Model Version",
            options=["llama-3.3-70b-versatile", "llama-4-pre-release"], # llama-4 as a placeholder label if needed, or stick to actual groq names
            index=0,
            help="Switch between LLaMA-3 and LLaMA-4 versions."
        )
        
        groq_key = st.text_input(
            "Groq API Key",
            type="password",
            value=os.environ.get("GROQ_API_KEY", ""),
        )
        st.caption(f"Powered by Groq · {llm_model}")
        st.markdown('<hr class="section-divider">', unsafe_allow_html=True)

        # ── Upload Dataset ──────────────────────────────────────────────────
        st.subheader("📤 Upload Dataset")
        dataset_name_input = st.text_input(
            "Dataset name (required)",
            placeholder="e.g. Q1 Sales 2024",
            key="upload_name",
        )
        uploaded_file = st.file_uploader("Choose a CSV file", type=["csv"])

        if uploaded_file is not None:
            if not dataset_name_input.strip():
                st.warning("⚠️ Enter a dataset name before saving.")
            else:
                file_hash = hashlib.md5(uploaded_file.getvalue()).hexdigest()
                dedupe_key = f"upload_{file_hash}_{dataset_name_input.strip()}_duckdb"
                if st.session_state.get("last_upload_key") != dedupe_key:
                    with st.spinner("Saving dataset…"):
                        try:
                            meta = save_dataset(
                                uploaded_file,
                                custom_name=dataset_name_input.strip()
                            )
                            st.session_state["last_upload_key"] = dedupe_key
                            st.success(f"✅ **{meta['dataset_name']}** saved.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Upload failed: {e}")

        st.markdown('<hr class="section-divider">', unsafe_allow_html=True)

        # ── Available Datasets ──────────────────────────────────────────────
        st.subheader("📂 Available Datasets")
        all_datasets = get_all_datasets()

        if all_datasets.empty:
            st.info("No datasets yet — upload a CSV above.")
        else:
            options: dict[str, dict] = {}
            for i, (_, row) in enumerate(all_datasets.iterrows(), start=1):
                label = f"{i}. {row['dataset_name']}"
                options[label] = row.to_dict()

            selected_label = st.selectbox(
                "Select dataset",
                list(options.keys()),
                key="dataset_selector",
            )
            active_dataset = options[selected_label]

            # Meta Display with Delete
            col_meta, col_del = st.columns([4, 1])
            with col_meta:
                st.markdown(
                    f"<div class='dataset-meta'>"
                    f"📁 <b>{active_dataset['dataset_name']}</b><br>"
                    f"💾 {active_dataset['file_size_mb']:.4f} MB<br>"
                    f"🕒 {str(active_dataset['uploaded_at'])[:16]}"
                    f"</div>",
                    unsafe_allow_html=True,
                )
            with col_del:
                if st.button("🗑️", help="Delete dataset"):
                    delete_dataset(active_dataset["dataset_id"])
                    st.success("Deleted.")
                    st.rerun()

    # ══ MAIN CONTENT ═══════════════════════════════════════════════════════════
    if active_dataset is None:
        st.info("👈 Upload a CSV or select an existing dataset from the sidebar.")
        return

    if not os.path.exists(active_dataset["file_path"]):
        st.error(
            f"❌ Dataset file not found on disk: `{active_dataset['file_path']}`\n\n"
            "Please re-upload the file."
        )
        return

    try:
        load_dataset_by_id(active_dataset["dataset_id"], active_dataset)
    except Exception as e:
        st.error(f"❌ Failed to load dataset: {e}")
        return

    schema_text, schema_columns = get_schema(active_dataset)
    if schema_text is None:
        st.error("❌ Could not extract schema from the selected dataset.")
        return

    with st.expander("📋 Schema Preview"):
        st.code(schema_text)

    # ── AI Dataset Summary ───────────────────────────────────────────────
    summary_key = f"summary_{active_dataset['dataset_id']}"
    if summary_key not in st.session_state:
        if not groq_key:
            st.session_state[summary_key] = "Provide your Groq API key in the sidebar to generate an AI summary."
        else:
            with st.spinner("🤖 Generating AI Dataset Summary..."):
                try:
                    router = NL2SQLRouter(groq_key=groq_key, model=llm_model)
                    st.session_state[summary_key] = router.get_dataset_summary(
                        active_dataset["dataset_name"], schema_text
                    )
                except Exception as e:
                    st.session_state[summary_key] = f"Failed to generate summary: {e}"

    st.markdown("### 🤖 AI Dataset Summary")
    st.info(st.session_state[summary_key])

    # ── Query Input (supports pending re-run from history) ───────────────────
    st.markdown("### 🔍 Ask a Question")

    # Pick up a query that was re-fired from query history
    pending_nl  = st.session_state.pop("pending_nl", "")
    auto_run    = st.session_state.pop("auto_run", False)

    user_question = st.text_input(
        "Natural language question:",
        placeholder="e.g., Show total sales by state",
        value=pending_nl,
    )

    run_clicked = st.button("▶ Run Analytics") or auto_run

    if run_clicked:
        if not user_question.strip():
            st.error("Please enter a question.")
            return
        if not groq_key:
            st.error("Please enter your Groq API key in the sidebar.")
            return

        try:
            router = NL2SQLRouter(groq_key=groq_key, model=llm_model)

            with st.spinner("Generating SQL and querying dataset…"):
                sql = router.get_sql(user_question, schema_text, schema_columns)

            # ── SQL Display ─────────────────────────────────────────────────
            st.subheader("📝 Generated SQL")
            st.code(sql, language="sql")

            # ── Execute ─────────────────────────────────────────────────────
            result_df, row_count, exec_time = execute_query(sql)
            exec_time_ms = int(exec_time * 1000)

            # ── Results ─────────────────────────────────────────────────────
            st.subheader("📊 Results")
            c1, c2 = st.columns(2)
            c1.metric("Rows Returned", row_count)
            c2.metric("Execution Time", f"{exec_time_ms} ms")
            st.dataframe(result_df, use_container_width=True)

            # ── Log query ───────────────────────────────────────────────────
            log_query(
                dataset_id=active_dataset["dataset_id"],
                nl_query=user_question,
                sql_query=sql,
                execution_time_ms=exec_time_ms,
                row_count=row_count,
                provider=f"Groq/{llm_model}",
            )



        except Exception as e:
            st.error(f"❌ {str(e)}")

    # ── Query History ───────────────────────────────────────────────────────
    st.markdown('<hr class="section-divider">', unsafe_allow_html=True)
    with st.expander("🕒 Query History", expanded=False):
        history_df = get_query_history(active_dataset["dataset_id"])
        if history_df.empty:
            st.info("No queries run yet for this dataset.")
        else:
            # Clear All Button
            if st.button("🗑️ Clear All History", use_container_width=True):
                clear_query_history(active_dataset["dataset_id"])
                st.rerun()
            
            st.divider()

            for i, (_, row) in enumerate(history_df.iterrows()):
                col_q, col_run, col_del = st.columns([5, 1, 1])
                with col_q:
                    st.markdown(f"**Q:** {row['nl_query']}")
                with col_run:
                    if st.button("↩ Re-run", key=f"rerun_{i}_{row['id']}"):
                        st.session_state["pending_nl"] = row["nl_query"]
                        st.session_state["auto_run"]   = True
                        st.rerun()
                with col_del:
                    if st.button("🗑️", key=f"del_q_{i}_{row['id']}", help="Delete this query"):
                        delete_query_log(row["id"])
                        st.rerun()

                st.code(row["sql_query"], language="sql")
                c1, c2, c3 = st.columns(3)
                c1.caption(f"Rows: {row['row_count']}")
                c2.caption(f"Time: {row['execution_time_ms']} ms")
                c3.caption(str(row["created_at"])[:19])
                st.caption(f"Provider: {row['provider']}")
                st.divider()


if __name__ == "__main__":
    main()

import duckdb
import pandas as pd
import streamlit as st
import time
import uuid
import os
import json
import logging
from datetime import datetime
from typing import List, Tuple, Dict, Any, Optional

logger = logging.getLogger(__name__)

# ─── PATHS ─────────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_STORAGE_DIR = os.path.join(BASE_DIR, "data_storage")
METADATA_FILE = os.path.join(DATA_STORAGE_DIR, "metadata.json")
HISTORY_FILE = os.path.join(DATA_STORAGE_DIR, "history.json")
os.makedirs(DATA_STORAGE_DIR, exist_ok=True)


# ─── ENGINES ───────────────────────────────────────────────────────────────────

class QueryEngine:
    def execute(self, sql: str) -> Tuple[pd.DataFrame, int, float]:
        raise NotImplementedError()

    def delete_dataset(self, metadata: dict):
        raise NotImplementedError()

    def load_dataset(self, metadata: dict):
        pass

class DuckDBEngine(QueryEngine):
    @st.cache_resource
    def _get_conn(_self):
        return duckdb.connect(database=":memory:", read_only=False)

    def execute(self, sql: str):
        conn = self._get_conn()
        start = time.time()
        result_df = conn.execute(sql).df()
        exec_time = time.time() - start
        return result_df, len(result_df), exec_time

    def load_dataset(self, metadata: dict):
        dataset_id = metadata["dataset_id"]
        file_path = metadata["file_path"]
        
        if st.session_state.get("active_dataset_id") == dataset_id:
            return

        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Dataset file not found on disk: {file_path}")

        conn = self._get_conn()
        safe_path = file_path.replace("\\", "/")
        conn.execute("DROP TABLE IF EXISTS dataset")
        conn.execute(f"CREATE TABLE dataset AS SELECT * FROM read_csv_auto('{safe_path}')")
        st.session_state["active_dataset_id"] = dataset_id
        logger.info(f"Loaded dataset {dataset_id} into DuckDB")

    def delete_dataset(self, metadata: dict):
        file_path = metadata.get("file_path")
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
            logger.info(f"Deleted local file: {file_path}")

def get_engine() -> QueryEngine:
    return DuckDBEngine()


# ─── JSON METADATA HELPERS ─────────────────────────────────────────────────────
def _load_metadata() -> list:
    if not os.path.exists(METADATA_FILE):
        return []
    try:
        with open(METADATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def _save_metadata(records: list):
    with open(METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, default=str)


def _load_history() -> list:
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def _save_history(records: list):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, default=str)


# ─── DATASET MANAGEMENT ────────────────────────────────────────────────────────
def save_dataset(file, custom_name: str = None) -> dict:
    dataset_id = str(uuid.uuid4())
    dataset_name = (custom_name.strip() or file.name) if custom_name else file.name
    file_bytes = file.getvalue()

    safe_filename = "".join(
        c if c.isalnum() or c in "._-" else "_" for c in file.name
    )
    file_path = os.path.join(DATA_STORAGE_DIR, f"{dataset_id}_{safe_filename}")

    with open(file_path, "wb") as f:
        f.write(file_bytes)

    file_size_mb = round(len(file_bytes) / (1024 * 1024), 4)
    uploaded_at = str(datetime.now())

    record = {
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "file_path": file_path,
        "file_size_mb": file_size_mb,
        "uploaded_at": uploaded_at,
        "storage_type": "duckdb"
    }

    records = _load_metadata()
    records.insert(0, record)   # newest first
    _save_metadata(records)

    logger.info(f"Dataset saved: '{dataset_name}'")
    return record


def delete_dataset(dataset_id: str):
    records = _load_metadata()
    target = next((r for r in records if r["dataset_id"] == dataset_id), None)
    if not target:
        return

    engine = get_engine()
    engine.delete_dataset(target)

    new_records = [r for r in records if r["dataset_id"] != dataset_id]
    _save_metadata(new_records)
    
    # Also clear history
    history = _load_history()
    new_history = [h for h in history if h["dataset_id"] != dataset_id]
    _save_history(new_history)
    
    if st.session_state.get("active_dataset_id") == dataset_id:
        st.session_state["active_dataset_id"] = None


def get_all_datasets() -> pd.DataFrame:
    records = _load_metadata()
    if not records:
        return pd.DataFrame(columns=["dataset_id", "dataset_name", "file_path",
                                      "file_size_mb", "uploaded_at", "storage_type"])
    df = pd.DataFrame(records)
    if "storage_type" not in df.columns:
        df["storage_type"] = "duckdb"
    else:
        df["storage_type"] = df["storage_type"].fillna("duckdb")
    return df


def load_dataset_by_id(dataset_id: str, metadata: dict):
    engine = get_engine()
    engine.load_dataset(metadata)


# ─── SCHEMA ────────────────────────────────────────────────────────────────────
def get_schema(metadata: dict):
    # DuckDB
    engine = DuckDBEngine()
    conn = engine._get_conn()
    try:
        schema_df = conn.execute("DESCRIBE dataset").df()
        schema_text = schema_df[["column_name", "column_type"]].to_string(index=False)
        schema_columns = schema_df["column_name"].tolist()
        return schema_text, schema_columns
    except Exception as e:
        logger.error(f"Schema extraction failed (DuckDB): {e}")
        return None, None


# ─── QUERY EXECUTION ───────────────────────────────────────────────────────────
def execute_query(sql: str):
    engine = get_engine()
    return engine.execute(sql)


# ─── QUERY HISTORY ─────────────────────────────────────────────────────────────
def log_query(
    dataset_id: str,
    nl_query: str,
    sql_query: str,
    execution_time_ms: int,
    row_count: int,
    provider: str,
):
    record = {
        "id": str(uuid.uuid4()),
        "dataset_id": dataset_id,
        "nl_query": nl_query,
        "sql_query": sql_query,
        "execution_time_ms": execution_time_ms,
        "row_count": row_count,
        "provider": provider,
        "created_at": str(datetime.now()),
    }
    history = _load_history()
    history.insert(0, record)   # newest first
    _save_history(history)


def get_query_history(dataset_id: str) -> pd.DataFrame:
    history = _load_history()
    filtered = [r for r in history if r["dataset_id"] == dataset_id]
    if not filtered:
        return pd.DataFrame(columns=["id", "dataset_id", "nl_query", "sql_query",
                                      "execution_time_ms", "row_count",
                                      "provider", "created_at"])
    return pd.DataFrame(filtered)


def delete_query_log(entry_id: str):
    history = _load_history()
    new_history = [h for h in history if h["id"] != entry_id]
    _save_history(new_history)


def clear_query_history(dataset_id: str):
    history = _load_history()
    new_history = [h for h in history if h["dataset_id"] != dataset_id]
    _save_history(new_history)

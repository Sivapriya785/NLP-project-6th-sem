import re
import logging

logger = logging.getLogger(__name__)

class SQLValidationError(Exception):
    pass

def validate_sql(sql: str, schema_columns: list):
    """
    Validates the generated SQL for security and correctness.
    """
    # 1. Strip whitespace and markdown backticks if any (safety fallback)
    sql = sql.strip().replace("```sql", "").replace("```", "").strip()
    
    # 2. Block forbidden keywords
    forbidden = ["DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "TRUNCATE", "CREATE", "GRANT", "REVOKE"]
    for word in forbidden:
        if re.search(rf"\b{word}\b", sql, re.IGNORECASE):
            raise SQLValidationError(f"Forbidden keyword detected: {word}")
    
    # 3. Ensure starts with SELECT
    if not sql.upper().startswith("SELECT"):
        raise SQLValidationError("Query must start with SELECT.")
    
    # 4. Ensure LIMIT 1000 exists
    if not re.search(r"\bLIMIT\s+\d+\b", sql, re.IGNORECASE):
        sql = sql.rstrip(";") + " LIMIT 1000"
    else:
        # If LIMIT exists, ensure it's not larger than 1000
        match = re.search(r"\bLIMIT\s+(\d+)\b", sql, re.IGNORECASE)
        if match and int(match.group(1)) > 1000:
            sql = re.sub(r"\bLIMIT\s+\d+\b", "LIMIT 1000", sql, flags=re.IGNORECASE)

    # 5. Column validation (Basic check)
    # This is a bit tricky with complex queries, but we can ensure that 
    # no obviously hallucinated columns are used if we check for identifiers.
    # For now, we rely on DuckDB to throw an error if columns are missing,
    # but the prompt strictly enforces using schema columns.
    
    return sql

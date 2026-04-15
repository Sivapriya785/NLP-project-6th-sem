import os
import re
import logging
from groq_provider import GroqProvider
from sql_validator import validate_sql

logger = logging.getLogger(__name__)

# ── Keywords that signal "one result per group" intent ─────────────────────────
_TOP1_KEYWORDS = re.compile(
    r"\b(most|highest|largest|biggest|best|top|lowest|smallest|least|worst|"
    r"minimum|maximum|cheapest|expensive)\b",
    re.IGNORECASE,
)
_EACH_KEYWORDS = re.compile(
    r"\b(each|every|per|for each|in each)\b",
    re.IGNORECASE,
)

SUMMARY_SYSTEM_TEMPLATE = """You are a precise data analyst AI. 
Provide a strict 2-paragraph summary of the requested dataset schema.

Paragraph 1: Signify what the data is about based on the column names and table name.
Paragraph 2: Describe the columns, the rows (what a single row represents), and what categories/domains the data covers.

Rules:
- Exactly 2 paragraphs. No headings, no bullet points.
- Do not mention the total number of rows unless explicitly provided.
- Keep it professional, objective, and concise. Only these 2 paragraphs."""


SYSTEM_TEMPLATE = """You are a strict SQL generator for DuckDB.

Table name: dataset

Schema:
{schema}

Rules:
- Use ONLY columns from schema.
- Only generate SELECT queries.
- Never use DROP, DELETE, UPDATE, INSERT.
- Return ONLY SQL — no explanation, no markdown, no backticks.

Column selection rules:
- NEVER select ID / code columns (e.g. ProductID, CustomerID, OrderID, _id, _code)
  unless the user explicitly asks for an ID.
- Always prefer human-readable NAME columns over ID columns
  (e.g. select ProductName not ProductID, StateName not StateCode).
- Only select columns relevant to answering the user's question.

Aggregation & Grouping rules (CRITICAL):
- If question contains "total", "sum", "revenue", "count", "average", "per", "each", or "by":
    - You MUST use aggregate functions (SUM, COUNT, AVG, etc.).
    - You MUST include a GROUP BY clause for ALL non-aggregated columns in the SELECT.
- Always include LIMIT 1000 unless a smaller limit is required.

Ranking Rules (NEW):
- If the question contains "most", "highest", or "top" (and doesn't specify a count like "top 10"):
    - You MUST use ORDER BY <metric> DESC LIMIT 5.
    - This overrides "one" or "best" defaults to return the Top 5.

Top-1 per group rules (STILL APPLY if "each/per" is used with a ranking keyword):
- If the question asks for the BEST / WORST item within each group (e.g. "most sales in each state"):
    - Use the QUALIFY clause with ROW_NUMBER() to return exactly ONE row per group.
    - Pattern:
        SELECT <group_col>, <item_col>, SUM(<metric>) AS total
        FROM dataset
        GROUP BY <group_col>, <item_col>
        QUALIFY ROW_NUMBER() OVER (PARTITION BY <group_col> ORDER BY SUM(<metric>) DESC) = 1
        LIMIT 1000
- Use DESC for "most/highest/best/largest", ASC for "least/lowest/worst/smallest".
- DO NOT add any extra columns (IDs, codes) not asked for."""


class NL2SQLRouter:
    def __init__(self, groq_key: str = None, model: str = "llama-3.3-70b-versatile"):
        effective_groq_key = groq_key or os.environ.get("GROQ_API_KEY")
        if not effective_groq_key:
            raise RuntimeError(
                "No Groq API key configured. Please enter your Groq API key in the sidebar."
            )
        self.groq = GroqProvider(effective_groq_key, model=model)

    def get_sql(self, user_question: str, schema_text: str, schema_columns: list) -> str:
        sys_prompt = SYSTEM_TEMPLATE.format(schema=schema_text)
        try:
            logger.info("Generating SQL with Groq...")
            raw_sql = self.groq.generate_sql(sys_prompt, user_question)

            # Post-process: if intent is top-1-per-group but LLM omitted QUALIFY, warn in log
            if self._is_top1_query(user_question) and not self._has_qualify(raw_sql):
                logger.warning(
                    "Top-1-per-group query detected but QUALIFY missing — "
                    "prompting LLM again with stricter instruction."
                )
                raw_sql = self._retry_top1(user_question, schema_text)

            valid_sql = validate_sql(raw_sql, schema_columns)
            logger.info("Groq succeeded.")
            return valid_sql
        except Exception as e:
            logger.error(f"Groq failed: {e}")
            raise RuntimeError(f"Groq error: {e}")

    def get_dataset_summary(self, dataset_name: str, schema_text: str) -> str:
        """Generates a 2-paragraph summary of the dataset using the LLM."""
        user_prompt = f"Dataset Name: {dataset_name}\n\nSchema Preview:\n{schema_text}"
        try:
            logger.info(f"Generating summary for {dataset_name} with Groq...")
            summary = self.groq.generate_sql(SUMMARY_SYSTEM_TEMPLATE, user_prompt)
            return summary
        except Exception as e:
            logger.error(f"Summary generation failed: {e}")
            return "Failed to generate dataset summary. Please check your API key and connection."

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _is_top1_query(question: str) -> bool:
        """True if the question asks for a single best/worst item per group."""
        return bool(
            _TOP1_KEYWORDS.search(question) and _EACH_KEYWORDS.search(question)
        )

    @staticmethod
    def _has_qualify(sql: str) -> bool:
        return bool(re.search(r"\bQUALIFY\b", sql, re.IGNORECASE))

    def _retry_top1(self, user_question: str, schema_text: str) -> str:
        """
        Second attempt with an explicit few-shot example so the LLM cannot miss it.
        """
        retry_system = f"""You are a strict SQL generator for DuckDB.

Table name: dataset

Schema:
{schema_text}

The user wants the SINGLE item with the highest/lowest metric value within EACH group.
You MUST use the QUALIFY clause with ROW_NUMBER().

Example — "Show the product with the most sales in each state":
  SELECT State, ProductName, SUM(TotalSales) AS total_sales
  FROM dataset
  GROUP BY State, ProductName
  QUALIFY ROW_NUMBER() OVER (PARTITION BY State ORDER BY SUM(TotalSales) DESC) = 1
  LIMIT 1000

Return ONLY SQL. No markdown. No backticks. No explanation."""

        return self.groq.generate_sql(retry_system, user_question)

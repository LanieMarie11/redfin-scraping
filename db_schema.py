"""Create redfin_updated_listings schema if missing."""
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).resolve().parent / "redfin_schema.sql"


def ensure_schema(get_connection):
    """Run redfin_schema.sql once at pipeline startup."""
    if not SCHEMA_FILE.is_file():
        raise FileNotFoundError(f"Schema file not found: {SCHEMA_FILE}")

    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    # Split on semicolons outside $$ blocks (function body)
    statements = []
    buf = []
    in_dollar = False
    for line in sql.splitlines():
        if line.strip().startswith("--"):
            continue
        if "$$" in line:
            in_dollar = not in_dollar
        buf.append(line)
        if not in_dollar and line.rstrip().endswith(";"):
            stmt = "\n".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
    if buf:
        stmt = "\n".join(buf).strip()
        if stmt:
            statements.append(stmt)

    conn = get_connection()
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)
        logger.info("Database schema ready (redfin_updated_listings)")
    finally:
        conn.close()

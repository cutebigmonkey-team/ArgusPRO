"""Use only the existing local, disposable native TypeSafe CI database."""
import json
import os
import re
import sys

import psycopg
from psycopg import ClientCursor

port = os.getenv("PGPORT", "")
if os.getenv("ARGUS_CI_DISPOSABLE_PG") != "1" or not re.fullmatch("[0-9]{1,5}", port):
    raise SystemExit("native fixture requires the isolated CI PostgreSQL service")
with psycopg.connect(
    host="127.0.0.1", hostaddr="127.0.0.1", port=int(port), dbname="recurring_acl_fixture",
    user="postgres", password="disposable_canary_test_only",
    sslmode="disable", connect_timeout=2, autocommit=True, cursor_factory=ClientCursor,
) as conn:
    for line in sys.stdin:
        query, params, wanted_rows = json.loads(line)
        try:
            if params:
                ordered = []
                # Exact synthetic fixture queries use only numbered placeholders.
                def slot(m):
                    ordered.append(params[int(m.group(1)) - 1])
                    return "%s"
                sql = re.sub(r"\$(\d+)\b", slot, query.replace("%", "%%"))
                cur = conn.execute(sql, ordered)
            else:
                cur = conn.execute(query)
            result = [dict(zip([d.name for d in cur.description], row)) for row in cur] if wanted_rows else []
            response = {"rows": result}
        except psycopg.Error as e:
            response = {"code": e.sqlstate, "error": e.diag.message_primary or "fixture SQL rejected"}
        print(json.dumps(response, default=str), flush=True)

"""Wait for Doris FE, register BE if needed, and execute scripts/init_doris.sql."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pymysql


def main() -> None:
    host = os.getenv("DORIS_HOST", "127.0.0.1")
    port = int(os.getenv("DORIS_QUERY_PORT", "9030"))
    user = os.getenv("DORIS_USER", "root")
    password = os.getenv("DORIS_PASSWORD", "")
    be_addr = os.getenv("DORIS_BE_ADDR", "172.28.0.11:9050")
    sql_path = Path(__file__).with_name("init_doris.sql")

    conn = None
    for attempt in range(1, 31):
        try:
            conn = pymysql.connect(host=host, port=port, user=user, password=password, autocommit=True)
            break
        except Exception as exc:
            print(f"[doris] waiting ({attempt}/30): {exc}")
            time.sleep(3)

    if conn is None:
        raise SystemExit("Doris FE did not become ready in time.")

    with conn, conn.cursor() as cur:
        cur.execute("SHOW BACKENDS")
        backends = cur.fetchall()
        if not backends:
            print(f"[doris] registering BE {be_addr}")
            cur.execute(f"ALTER SYSTEM ADD BACKEND '{be_addr}'")
            time.sleep(5)

        raw_sql = sql_path.read_text(encoding="utf-8")
        for stmt in [s.strip() for s in raw_sql.split(";") if s.strip()]:
            lines = [line for line in stmt.splitlines() if not line.strip().startswith("--")]
            cleaned = "\n".join(lines).strip()
            if not cleaned:
                continue
            print(f"[doris] executing: {cleaned.splitlines()[0]}")
            cur.execute(cleaned)
            if cleaned.upper().startswith("SHOW"):
                for row in cur.fetchall():
                    print("  ", row)
    print("[doris] bootstrap complete.")


if __name__ == "__main__":
    main()

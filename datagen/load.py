"""Load generated Parquet datasets into Doris via HTTP Stream Load.

Gracefully skips Doris loading when --if-available is set and Doris is unreachable.
Usage:
    python -m datagen.load --scale small
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pyarrow.parquet as pq
import pymysql
import requests

TABLE_DDLS = {
    "events_daily": """
        CREATE TABLE IF NOT EXISTS demo.events_daily (
            dt VARCHAR(16),
            user_id BIGINT,
            platform VARCHAR(32),
            app_version VARCHAR(32),
            country VARCHAR(16),
            events DOUBLE,
            revenue DOUBLE,
            latency_ms DOUBLE,
            is_active INT
        ) DUPLICATE KEY(dt, user_id)
        DISTRIBUTED BY HASH(user_id) BUCKETS 4
        PROPERTIES ("replication_num" = "1");
    """,
    "transactions": """
        CREATE TABLE IF NOT EXISTS demo.transactions (
            tx_id BIGINT,
            dt VARCHAR(16),
            region VARCHAR(32),
            channel VARCHAR(32),
            payment_method VARCHAR(32),
            customer_tier VARCHAR(32),
            amount DOUBLE,
            items INT,
            is_refund INT
        ) DUPLICATE KEY(tx_id)
        DISTRIBUTED BY HASH(tx_id) BUCKETS 4
        PROPERTIES ("replication_num" = "1");
    """,
    "noise_only": """
        CREATE TABLE IF NOT EXISTS demo.noise_only (
            dt VARCHAR(16),
            group_a VARCHAR(16),
            group_b VARCHAR(16),
            x1 DOUBLE,
            x2 DOUBLE,
            x3 DOUBLE
        ) DUPLICATE KEY(dt, group_a)
        DISTRIBUTED BY HASH(dt) BUCKETS 4
        PROPERTIES ("replication_num" = "1");
    """,
}


def _rewrite_redirect_host(location: str, target_host: str) -> str:
    """Rewrite Doris FE's internal Docker BE IP (e.g. 172.28.0.11:8040) to fe_host (127.0.0.1:8040)."""
    parts = urlsplit(location)
    if parts.hostname in (None, target_host, "localhost", "127.0.0.1"):
        return location
    netloc = f"{target_host}:{parts.port}" if parts.port else target_host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _stream_load_parquet(
    fe_host: str,
    http_port: int,
    db: str,
    table: str,
    parquet_file: Path,
    user: str,
    password: str,
) -> None:
    url = f"http://{fe_host}:{http_port}/api/{db}/{table}/_stream_load"
    label = f"autoeda_{table}_{parquet_file.stem}_{int(time.time() * 1000)}".replace("=", "_")
    headers = {
        "Expect": "100-continue",
        "format": "parquet",
        "label": label,
    }
    # Probe FE with allow_redirects=False so we can rewrite Docker internal BE IP to reachable host
    resp = requests.put(
        url,
        headers=headers,
        auth=(user, password),
        allow_redirects=False,
        timeout=30,
    )
    if resp.status_code in (301, 302, 303, 307, 308) and "Location" in resp.headers:
        target_url = _rewrite_redirect_host(resp.headers["Location"], fe_host)
        with parquet_file.open("rb") as fh:
            resp = requests.put(
                target_url,
                headers=headers,
                data=fh,
                auth=(user, password),
                allow_redirects=False,
                timeout=120,
            )
    body = resp.json()
    status = body.get("Status")
    if status not in ("Success", "Publish Timeout"):
        raise RuntimeError(f"Stream Load failed for {table} ({parquet_file}): {body}")
    print(f"[load] {table} <- {parquet_file.name}: {status} (rows={body.get('NumberLoadedRows')})")


def _create_users_wide_ddl(parquet_file: Path) -> str:
    schema = pq.read_schema(parquet_file)
    cols_sql = []
    for field in schema:
        t = str(field.type)
        if "int64" in t:
            dt = "BIGINT"
        elif "int" in t:
            dt = "INT"
        elif "double" in t or "float" in t:
            dt = "DOUBLE"
        else:
            dt = "VARCHAR(128)"
        cols_sql.append(f"`{field.name}` {dt}")
    cols_block = ",\n            ".join(cols_sql)
    return f"""
        CREATE TABLE IF NOT EXISTS demo.users_wide (
            {cols_block}
        ) DUPLICATE KEY(user_id)
        DISTRIBUTED BY HASH(user_id) BUCKETS 4
        PROPERTIES ("replication_num" = "1");
    """


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default="small")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--if-available", action="store_true")
    args = parser.parse_args()

    host = os.getenv("DORIS_HOST", "127.0.0.1")
    query_port = int(os.getenv("DORIS_QUERY_PORT", "9030"))
    http_port = int(os.getenv("DORIS_HTTP_PORT", "8030"))
    db = os.getenv("DORIS_DB", "demo")
    user = os.getenv("DORIS_USER", "root")
    password = os.getenv("DORIS_PASSWORD", "")
    data_dir = Path(args.data_dir)

    try:
        conn = pymysql.connect(host=host, port=query_port, user=user, password=password, autocommit=True, connect_timeout=5)
    except Exception as exc:
        if args.if_available:
            print(f"[load] Doris unavailable ({exc}); skipping Stream Load (DuckDB oracle still works on {data_dir}).")
            return
        raise

    with conn, conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS {db}")
        for tbl, ddl in TABLE_DDLS.items():
            cur.execute(ddl)
            cur.execute(f"TRUNCATE TABLE {db}.{tbl}")

        users_pq = data_dir / "users_wide.parquet"
        if users_pq.exists():
            cur.execute(_create_users_wide_ddl(users_pq))
            cur.execute(f"TRUNCATE TABLE {db}.users_wide")

    # Stream Load single-file tables
    for tbl in ("transactions", "noise_only", "users_wide"):
        pq_file = data_dir / f"{tbl}.parquet"
        if pq_file.exists():
            _stream_load_parquet(host, http_port, db, tbl, pq_file, user, password)

    # For partitioned events_daily, merge partitions into one temp parquet with dt column
    ev_dir = data_dir / "events_daily"
    if ev_dir.is_dir():
        import pyarrow as pa

        tables = []
        for p in sorted(ev_dir.rglob("*.parquet")):
            dt_val = p.parent.name.split("=", 1)[1]
            t = pq.read_table(p)
            t = t.append_column("dt", pa.array([dt_val] * t.num_rows, type=pa.string()))
            tables.append(t)
        combined = data_dir / "_events_daily_load.parquet"
        pq.write_table(pa.concat_tables(tables), combined)
        _stream_load_parquet(host, http_port, db, "events_daily", combined, user, password)
        combined.unlink(missing_ok=True)

    print("[load] Doris Stream Load complete.")


if __name__ == "__main__":
    main()

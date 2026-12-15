"""Giai đoạn 1 & phân rã tập con: làm sạch theo lô, đối chiếu toàn vẹn SQLite/SHA-256 và xuất Parquet.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import importlib.metadata
import json
import platform
import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

UNKNOWN = "Không xác định"
NO_IDENTITY = "Không có bản ghi identity"
MISSING_IDENTITY_FIELD = "Thiếu trong bản ghi identity"
MISSING_LABELS = [UNKNOWN, NO_IDENTITY, MISSING_IDENTITY_FIELD]

KAGGLE_URL = "https://www.kaggle.com/c/ieee-fraud-detection/data"
DETAIL_URL = "https://www.kaggle.com/competitions/ieee-fraud-detection/discussion/101203"
DEFAULT_CHUNK_SIZE = 1000

COLS_MANAGER = [
    "TransactionID",
    "isFraud",
    "TransactionDT",
    "TransactionDayIndex",
    "ProductCD",
]
COLS_INVESTIGATOR = [
    "TransactionID",
    "isFraud",
    "TransactionAmt",
    "card4",
    "card6",
    "ProductCD",
    "HasIdentity",
]


def categorical(name: str) -> bool:
    """Xác định cột phân loại theo quy ước IEEE-CIS và cột dẫn xuất IdentityStatus."""
    return name in {
        "ProductCD",
        "P_emaildomain",
        "R_emaildomain",
        "DeviceType",
        "DeviceInfo",
        "IdentityStatus",
    } or bool(re.fullmatch(r"card[1-6]|addr[12]|M[1-9]|id_(?:1[2-9]|2[0-9]|3[0-8])", name))


def read_policy(columns: list[str]) -> dict[str, str]:
    """Chính sách ép kiểu khi đọc CSV; giữ nguyên float64 để tránh sai số làm tròn."""
    return {
        c: (
            "string"
            if categorical(c)
            else "int64"
            if c in {"TransactionID", "isFraud", "TransactionDT"}
            else "float64"
        )
        for c in columns
    }


def csv_options(columns: list[str]) -> dict:
    """Tham số đọc CSV chuẩn: chỉ coi chuỗi rỗng '' là missing."""
    return {
        "dtype": read_policy(columns),
        "keep_default_na": False,
        "na_values": [""],
        "float_precision": "round_trip",
    }


def file_hash(path: Path | str) -> str:
    """Tính SHA-256 theo từng khối 1 MiB để kiểm chứng tính bất biến của file lớn."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def save_csv(frame: pd.DataFrame, path: Path | str) -> None:
    """Lưu DataFrame ra CSV chuẩn UTF-8 BOM phục vụ đọc tiếng Việt trên Excel."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out, index=False, encoding="utf-8-sig")


def open_audit_db(path: Path | str) -> sqlite3.Connection:
    """Mở kết nối SQLite tạm trên đĩa với bộ đệm cache giới hạn ~8 MiB."""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.execute("PRAGMA cache_size=-8192")
    db.execute("PRAGMA temp_store=FILE")
    return db


def full_row_hash(row: list[str] | tuple[str, ...]) -> bytes:
    """Băm SHA-256 toàn dòng CSV để lọc ứng viên trùng lặp trước khi đối chiếu từng trường."""
    payload = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).digest()


def duplicate_stats(
    db: sqlite3.Connection,
    table: str,
    path: Path | str | None = None,
    parquet_path: Path | str | None = None,
) -> dict:
    """Thống kê trùng theo khóa ID và trùng toàn dòng (không tự động xóa)."""
    groups, involved, excess = db.execute(
        f"SELECT COUNT(*), COALESCE(SUM(n),0), COALESCE(SUM(n-1),0) "
        f"FROM (SELECT COUNT(*) n FROM {table} WHERE id IS NOT NULL GROUP BY id HAVING COUNT(*)>1)"
    ).fetchone()
    full_groups = full_involved = full_excess = 0

    if path is not None:
        candidates = {
            r[0]
            for r in db.execute(
                f"SELECT row_hash FROM {table} GROUP BY row_hash HAVING COUNT(*)>1"
            )
        }
        exact: Counter = Counter()
        if candidates:
            with Path(path).open(encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader)
                for row in reader:
                    if full_row_hash(row) in candidates:
                        exact[tuple(row)] += 1
            counts = [n for n in exact.values() if n > 1]
            full_groups = len(counts)
            full_involved = sum(counts)
            full_excess = sum(n - 1 for n in counts)
        method = "SHA256 các trường CSV + đối chiếu toàn dòng cho nhóm hash trùng; gồm TransactionID"
    else:
        candidate_ids = {
            r[0]
            for r in db.execute(
                f"SELECT id FROM {table} GROUP BY id HAVING COUNT(*)>1"
            )
        }
        method = "Kiểm tra ID toàn cục; nếu có ID trùng, đối chiếu đủ cột Parquet của các dòng ứng viên"
        if candidate_ids and parquet_path is not None:
            exact = Counter()
            for batch in pq.ParquetFile(parquet_path).iter_batches(batch_size=1000):
                frame = batch.to_pandas()
                frame = frame[
                    frame.TransactionID.isin(candidate_ids) | frame.TransactionID.isna()
                ]
                for row in frame.itertuples(index=False, name=None):
                    key = tuple(None if pd.isna(v) else v for v in row)
                    exact[key] += 1
            counts = [n for n in exact.values() if n > 1]
            full_groups = len(counts)
            full_involved = sum(counts)
            full_excess = sum(n - 1 for n in counts)

    return {
        "dataset": table,
        "duplicate_id_groups": groups,
        "duplicate_id_rows_involved": involved,
        "duplicate_id_extra_rows": excess,
        "duplicate_full_row_groups": full_groups,
        "duplicate_full_rows_involved": full_involved,
        "duplicate_full_extra_rows": full_excess,
        "full_row_definition": method,
        "action": "Giữ nguyên; nếu khóa trùng thì dừng để xem xét, không tự xóa",
    }


def audit_source(
    path: Path | str,
    table: str,
    db: sqlite3.Connection,
    batch_size: int = 5000,
) -> dict:
    """Đọc CSV nguồn độc lập bằng `csv.reader` và nạp chỉ mục kiểm tra vào SQLite."""
    db.execute(f"DROP TABLE IF EXISTS {table}")
    db.execute(
        f"CREATE TABLE {table}(id INTEGER, fraud INTEGER, amount REAL, dt INTEGER, row_hash BLOB)"
    )
    empty: Counter = Counter()
    normalized: Counter = Counter()
    collision: Counter = Counter()
    invalid_id = missing_id = invalid_label = 0
    rows = 0
    pending: list[tuple] = []

    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        columns = next(reader)
        key = columns.index("TransactionID")
        label = columns.index("isFraud") if "isFraud" in columns else None
        amount = columns.index("TransactionAmt") if "TransactionAmt" in columns else None
        dt = columns.index("TransactionDT") if "TransactionDT" in columns else None
        cat_indices = [i for i, c in enumerate(columns) if categorical(c)]

        for row in reader:
            if len(row) != len(columns):
                raise ValueError(f"{path}: dòng {rows + 2} không đủ/sai số trường")
            rows += 1
            for i, value in enumerate(row):
                if value == "":
                    empty[columns[i]] += 1
                    normalized[columns[i]] += 1
            for i in cat_indices:
                if row[i] != "" and row[i].strip() == "":
                    normalized[columns[i]] += 1
                if row[i].strip() in MISSING_LABELS:
                    collision[columns[i]] += 1
            try:
                transaction_id: int | None = int(row[key])
            except ValueError:
                transaction_id = None
                missing_id += int(row[key].strip() == "")
                invalid_id += int(row[key].strip() != "")

            fraud: int | None = None
            if label is not None:
                if row[label] in {"0", "1"}:
                    fraud = int(row[label])
                else:
                    invalid_label += 1

            pending.append(
                (
                    transaction_id,
                    fraud,
                    float(row[amount]) if amount is not None and row[amount] else None,
                    int(row[dt]) if dt is not None and row[dt] else None,
                    full_row_hash(row),
                )
            )
            if len(pending) >= batch_size:
                db.executemany(f"INSERT INTO {table} VALUES(?,?,?,?,?)", pending)
                pending.clear()
            if rows % 100000 == 0:
                print(f"Kiểm tra nguồn {table}: {rows:,} dòng", flush=True)

    if pending:
        db.executemany(f"INSERT INTO {table} VALUES(?,?,?,?,?)", pending)
    db.execute(f"CREATE INDEX {table}_id_idx ON {table}(id)")
    db.execute(f"CREATE INDEX {table}_hash_idx ON {table}(row_hash)")
    db.commit()

    observed_rows, distinct_ids, frauds = db.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT id), SUM(fraud=1) FROM {table}"
    ).fetchone()
    return {
        "path": str(path),
        "columns": columns,
        "rows": observed_rows,
        "distinct_ids": distinct_ids,
        "frauds": frauds,
        "missing_id": missing_id,
        "invalid_id": invalid_id,
        "invalid_label": invalid_label,
        "empty": dict(empty),
        "normalized_missing": dict(normalized),
        "reserved_label_collisions": sum(collision.values()),
        "sha256": file_hash(path),
        "duplicates": duplicate_stats(db, table, path=path),
    }


def validate_sources(transaction: dict, identity: dict) -> None:
    """Dừng quy trình nếu phát hiện lỗi khóa chính, nhãn hoặc va chạm nhãn thiếu."""
    issues: list[str] = []
    for name, audit in [("transaction", transaction), ("identity", identity)]:
        for key in ["missing_id", "invalid_id", "invalid_label", "reserved_label_collisions"]:
            if audit[key]:
                issues.append(f"{name}: {key}={audit[key]}")
        if audit["duplicates"]["duplicate_id_extra_rows"]:
            issues.append(f"{name}: TransactionID trùng")
    if issues:
        raise ValueError("Đã lưu báo cáo; không xóa dòng. Cần xem xét: " + "; ".join(issues))


def source_join_expectations(
    db: sqlite3.Connection,
    tx_audit: dict,
    id_audit: dict,
    identity_path: Path | str,
) -> dict:
    """Tính kỳ vọng độ phủ identity và số ô thiếu trước/sau chuẩn hóa từ bảng nguồn."""
    matched = {
        r[0]
        for r in db.execute(
            "SELECT i.id FROM source_identity i INNER JOIN source_transaction t ON t.id=i.id"
        )
    }
    no_identity = tx_audit["rows"] - len(matched)
    within_empty: Counter = Counter()
    within_normalized: Counter = Counter()

    with Path(identity_path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if int(row["TransactionID"]) in matched:
                for c, value in row.items():
                    if c != "TransactionID":
                        within_empty[c] += int(value == "")
                        within_normalized[c] += int(
                            value == "" or (categorical(c) and value.strip() == "")
                        )

    before = Counter(tx_audit["empty"])
    unknown = Counter(tx_audit["normalized_missing"])
    for c in id_audit["columns"]:
        if c != "TransactionID":
            before[c] = within_empty[c] + no_identity
            unknown[c] = within_normalized[c] + no_identity

    return {
        "matched": len(matched),
        "absent": no_identity,
        "orphan_identity": id_audit["rows"] - len(matched),
        "before": dict(before),
        "unknown": dict(unknown),
        "within_empty": dict(within_empty),
        "within_normalized": dict(within_normalized),
    }


def transform_chunks(
    transaction_path: Path | str,
    identity_path: Path | str,
    parquet_path: Path | str,
    tx_columns: list[str],
    id_columns: list[str],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> int:
    """Đọc CSV transaction theo lô, Left Join 1-1 với identity và ghi streaming ra Parquet."""
    out_path = Path(parquet_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    identity = pd.read_csv(identity_path, **csv_options(id_columns)).set_index("TransactionID")
    id_fields = [c for c in id_columns if c != "TransactionID"]
    writer: pq.ParquetWriter | None = None
    processed = 0

    try:
        for chunk in pd.read_csv(transaction_path, chunksize=chunk_size, **csv_options(tx_columns)):
            present = chunk.TransactionID.isin(identity.index)
            merged = chunk.join(identity, on="TransactionID", how="left", validate="one_to_one")
            derived = pd.DataFrame(
                {
                    "HasIdentity": present.astype(bool),
                    "IdentityStatus": pd.Series(
                        np.where(present, "Có bản ghi identity", NO_IDENTITY),
                        index=chunk.index,
                        dtype="string",
                    ),
                    "TransactionDayIndex": (chunk.TransactionDT // 86400).astype("int64"),
                },
                index=chunk.index,
            )
            merged = pd.concat([merged, derived], axis=1)
            for c in merged.columns:
                if categorical(c):
                    values = merged[c].astype("string").str.strip().replace("", pd.NA)
                    if c in id_fields:
                        values = values.mask(~present, NO_IDENTITY).fillna(MISSING_IDENTITY_FIELD)
                    elif c != "IdentityStatus":
                        values = values.fillna(UNKNOWN)
                    merged[c] = values
            merged["isFraud"] = merged["isFraud"].astype("int8")
            table = pa.Table.from_pandas(merged, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(out_path, table.schema, compression="snappy")
            writer.write_table(table)
            processed += len(chunk)
            if processed % 50000 == 0:
                print(f"Làm sạch và ghi Parquet: {processed:,} dòng", flush=True)
    finally:
        if writer is not None:
            writer.close()

    if processed == 0:
        raise ValueError("File transaction rỗng")
    print(f"Hoàn thành ghi {processed:,} dòng. Chưa kết luận chất lượng trước bước kiểm tra độc lập.")
    del identity
    gc.collect()
    return processed


def audit_parquet(path: Path | str, db: sqlite3.Connection, chunk_size: int = DEFAULT_CHUNK_SIZE) -> dict:
    """Đọc lại từng batch Parquet đã đóng writer để thu thập số liệu kiểm chứng độc lập."""
    db.execute("DROP TABLE IF EXISTS parquet_output")
    db.execute(
        "CREATE TABLE parquet_output("
        "id INTEGER, fraud INTEGER, amount REAL, dt INTEGER, has_identity INTEGER, day_index INTEGER)"
    )
    nulls: Counter = Counter()
    labels: Counter = Counter()
    no_record: Counter = Counter()
    within_missing: Counter = Counter()
    min_values: dict[str, float] = {}
    max_values: dict[str, float] = {}
    dtypes: dict[str, str] = {}
    dtype_changes = invalid_label = invalid_id = infinity = rows = 0
    negative_amount = missing_amount = missing_dt = negative_dt = status_mismatch = 0

    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=chunk_size, use_threads=False):
        frame = batch.to_pandas()
        current_types = {c: str(t) for c, t in frame.dtypes.items()}
        if dtypes:
            dtype_changes += int(current_types != dtypes)
        else:
            dtypes = current_types

        nulls.update(frame.isna().sum().to_dict())
        invalid_label += int((~frame.isFraud.isin([0, 1])).sum())
        invalid_id += int(frame.TransactionID.isna().sum())
        negative_amount += int(frame.TransactionAmt.lt(0).sum())
        missing_amount += int(frame.TransactionAmt.isna().sum())
        missing_dt += int(frame.TransactionDT.isna().sum())
        negative_dt += int(frame.TransactionDT.lt(0).sum())
        status_mismatch += int(
            (frame.IdentityStatus != np.where(frame.HasIdentity, "Có bản ghi identity", NO_IDENTITY)).sum()
        )

        numeric = frame.select_dtypes(include="number")
        infinity += int(np.isinf(numeric.to_numpy(dtype="float64")).sum())
        for c, v in numeric.min().items():
            if pd.notna(v):
                min_values[c] = min(min_values.get(c, v), v)
        for c, v in numeric.max().items():
            if pd.notna(v):
                max_values[c] = max(max_values.get(c, v), v)

        for c in frame.columns:
            if categorical(c):
                labels[c] += int(frame[c].isin(MISSING_LABELS).sum())
                no_record[c] += int(frame[c].eq(NO_IDENTITY).sum())
                within_missing[c] += int(frame[c].eq(MISSING_IDENTITY_FIELD).sum())

        records = frame[
            ["TransactionID", "isFraud", "TransactionAmt", "TransactionDT", "HasIdentity", "TransactionDayIndex"]
        ]
        db.executemany("INSERT INTO parquet_output VALUES(?,?,?,?,?,?)", records.itertuples(index=False, name=None))
        rows += len(frame)
        if rows % 100000 == 0:
            print(f"Đọc lại Parquet độc lập: {rows:,} dòng", flush=True)

    db.execute("CREATE INDEX parquet_output_id_idx ON parquet_output(id)")
    db.commit()
    n, unique, fraud, matched = db.execute(
        "SELECT COUNT(*), COUNT(DISTINCT id), SUM(fraud=1), SUM(has_identity) FROM parquet_output"
    ).fetchone()

    return {
        "rows": n,
        "distinct_ids": unique,
        "frauds": fraud,
        "matched": matched,
        "nulls": dict(nulls),
        "labels": dict(labels),
        "no_record": dict(no_record),
        "within_missing": dict(within_missing),
        "pandas_dtypes": dtypes,
        "arrow_dtypes": {f.name: str(f.type) for f in pf.schema_arrow},
        "dtype_changes": dtype_changes,
        "invalid_label": invalid_label,
        "invalid_id": invalid_id,
        "infinity": infinity,
        "negative_amount": negative_amount,
        "missing_amount": missing_amount,
        "missing_dt": missing_dt,
        "negative_dt": negative_dt,
        "status_mismatch": status_mismatch,
        "min": min_values,
        "max": max_values,
        "metadata_rows": pf.metadata.num_rows,
        "duplicates": duplicate_stats(db, "parquet_output", parquet_path=path),
    }


def independent_checks(
    db: sqlite3.Connection,
    tx: dict,
    identity: dict,
    expected: dict,
    output: dict,
    original_columns: list[str],
    id_columns: list[str],
) -> pd.DataFrame:
    """Chạy 36 phép kiểm tra SQL & thống kê (cộng 2 kiểm tra SHA-256 ở ngoài thành 38)."""
    checks: list[dict] = []

    def add(name: str, expected_value, observed_value, explanation: str) -> None:
        checks.append(
            {
                "check": name,
                "expected": expected_value,
                "observed": observed_value,
                "passed": bool(expected_value == observed_value),
                "explanation": explanation,
            }
        )

    add("row_count_preserved", tx["rows"], output["rows"], "csv.reader nguồn vs iter_batches Parquet")
    add(
        "unique_transaction_ids_preserved",
        tx["distinct_ids"],
        output["distinct_ids"],
        "COUNT DISTINCT ở hai bảng kiểm tra riêng",
    )
    add("fraud_count_preserved", tx["frauds"], output["frauds"], "Đếm nhãn bằng 1 độc lập từ nguồn và Parquet")

    sql_checks = [
        (
            "missing_source_ids",
            "SELECT COUNT(*) FROM source_transaction t WHERE NOT EXISTS (SELECT 1 FROM parquet_output p WHERE p.id=t.id)",
        ),
        (
            "unexpected_output_ids",
            "SELECT COUNT(*) FROM parquet_output p WHERE NOT EXISTS (SELECT 1 FROM source_transaction t WHERE t.id=p.id)",
        ),
        (
            "fraud_label_mismatches_by_id",
            "SELECT COUNT(*) FROM source_transaction t JOIN parquet_output p ON t.id=p.id WHERE t.fraud IS NOT p.fraud",
        ),
        (
            "amount_mismatches_by_id",
            "SELECT COUNT(*) FROM source_transaction t JOIN parquet_output p ON t.id=p.id WHERE t.amount IS NOT p.amount",
        ),
        (
            "time_mismatches_by_id",
            "SELECT COUNT(*) FROM source_transaction t JOIN parquet_output p ON t.id=p.id WHERE t.dt IS NOT p.dt",
        ),
        (
            "identity_flag_mismatches_by_id",
            "SELECT COUNT(*) FROM parquet_output p WHERE p.has_identity != EXISTS(SELECT 1 FROM source_identity i WHERE i.id=p.id)",
        ),
        (
            "relative_day_mismatches",
            "SELECT COUNT(*) FROM parquet_output p JOIN source_transaction t ON t.id=p.id WHERE p.day_index != CAST(t.dt/86400 AS INTEGER)",
        ),
    ]
    for title, clause in sql_checks:
        add(title, 0, db.execute(clause).fetchone()[0], "Đối chiếu khóa/giá trị bằng SQL trên dữ liệu đọc riêng")

    add("identity_coverage_preserved", expected["matched"], output["matched"], "Giao khóa nguồn vs cờ HasIdentity đầu ra")
    add("parquet_metadata_rows_match_scan", output["metadata_rows"], output["rows"], "Metadata vs số dòng đọc thực tế")
    add("column_count", len(original_columns) + 3, len(output["arrow_dtypes"]), "Cột nguồn sau join + 3 cột dẫn xuất")

    for tag, audit in [("source_transaction", tx), ("source_identity", identity)]:
        source_fields = ["missing_id", "invalid_id", "reserved_label_collisions"]
        if "isFraud" in audit["columns"]:
            source_fields.append("invalid_label")
        for field in source_fields:
            add(f"{tag}_{field}", 0, audit[field], "Đo trực tiếp trong lượt đọc nguồn")
        add(
            f"{tag}_duplicate_id_extra_rows",
            0,
            audit["duplicates"]["duplicate_id_extra_rows"],
            "Trùng khóa toàn file, kể cả khác lô",
        )

    for field in [
        "dtype_changes",
        "invalid_label",
        "invalid_id",
        "infinity",
        "negative_amount",
        "missing_amount",
        "missing_dt",
        "negative_dt",
        "status_mismatch",
    ]:
        add(f"output_{field}", 0, output[field], "Đo khi đọc lại Parquet")
    add(
        "output_duplicate_id_extra_rows",
        0,
        output["duplicates"]["duplicate_id_extra_rows"],
        "Không trùng khóa sau join",
    )

    null_mismatch = label_mismatch = identity_reason_mismatch = 0
    for c in original_columns:
        wanted_nulls = 0 if categorical(c) else expected["before"].get(c, 0)
        null_mismatch += int(output["nulls"].get(c, 0) != wanted_nulls)
        if categorical(c):
            label_mismatch += int(output["labels"].get(c, 0) != expected["unknown"].get(c, 0))
            if c in id_columns and c != "TransactionID":
                identity_reason_mismatch += int(output["no_record"].get(c, 0) != expected["absent"])
                identity_reason_mismatch += int(
                    output["within_missing"].get(c, 0) != expected["within_normalized"].get(c, 0)
                )

    add("columns_with_wrong_null_counts", 0, null_mismatch, "Theo từng cột: số giữ NaN; categorical chuyển nhãn")
    add("columns_with_wrong_missing_label_counts", 0, label_mismatch, "Nhãn thiếu phải bằng số ô thiếu nguồn sau chuẩn hóa")
    add(
        "identity_missing_reason_count_mismatches",
        0,
        identity_reason_mismatch,
        "Tách không có record và thiếu trường trong record",
    )
    add(
        "derived_columns_null_count",
        0,
        sum(output["nulls"].get(c, 0) for c in ["HasIdentity", "IdentityStatus", "TransactionDayIndex"]),
        "Cột dẫn xuất phải có giá trị đầy đủ",
    )
    return pd.DataFrame(checks)


def stevens_metadata(name: str) -> dict[str, str]:
    """Gắn phân loại thang đo Stevens (1946) một cách bảo thủ cho từng cột dữ liệu."""
    base = {
        "stevens_scale": "",
        "candidate_scale": "",
        "scale_status": "Chưa đủ thông tin",
        "confidence": "Thấp",
        "basis": "Tên/giá trị số không đủ chứng minh ý nghĩa phép đo.",
        "limitation": "Không diễn giải ý nghĩa nghiệp vụ khi chưa có codebook.",
        "source_reference": KAGGLE_URL,
    }
    if name in {"TransactionID", "isFraud", "HasIdentity", "IdentityStatus"}:
        return base | {
            "stevens_scale": "Danh nghĩa",
            "scale_status": "Có căn cứ",
            "confidence": "Cao",
            "basis": "Mã định danh hoặc nhãn nhóm; 0/1 không làm biến trở thành thang tỷ lệ.",
            "limitation": "Dùng đếm/tỷ lệ; không lấy trung bình TransactionID.",
        }
    if categorical(name):
        return base | {
            "stevens_scale": "Danh nghĩa",
            "scale_status": "Quy ước phân tích bảo thủ",
            "confidence": "Trung bình",
            "basis": "Nguồn liệt kê categorical; chưa có thứ tự mức được xác nhận nên xử lý như danh nghĩa.",
            "limitation": "Categorical không tự chứng minh nominal; cần codebook để xác nhận/bổ sung thứ tự cho từng biến ẩn nghĩa.",
        }
    if name == "TransactionAmt":
        return base | {
            "stevens_scale": "Tỷ lệ",
            "scale_status": "Có căn cứ",
            "confidence": "Cao",
            "basis": "Số tiền thanh toán: gốc 0 mang nghĩa không có số tiền.",
            "limitation": "So sánh tỷ lệ trong cùng đơn vị; tổng tiền giao dịch fraud không phải thiệt hại đã xác nhận.",
            "source_reference": DETAIL_URL,
        }
    if name in {"TransactionDT", "TransactionDayIndex"}:
        return base | {
            "stevens_scale": "Khoảng",
            "scale_status": "Có căn cứ theo cách sử dụng",
            "confidence": "Trung bình",
            "basis": "Vị trí trên trục thời gian tính từ mốc tùy ý; DayIndex=floor(TransactionDT/86400).",
            "limitation": "Không suy ra ngày lịch/giờ địa phương; tỷ lệ hai tọa độ thời gian không có ý nghĩa. Chênh lệch thời lượng là khái niệm khác.",
        }
    if re.fullmatch(r"C(?:[1-9]|1[0-4])", name) or name in {"dist1", "dist2"}:
        return base | {
            "candidate_scale": "Tỷ lệ",
            "scale_status": "Đề xuất có điều kiện",
            "confidence": "Trung bình",
            "basis": "Mô tả nhóm là đếm/khoảng cách; chưa xác nhận biến cụ thể là đại lượng gốc chưa biến đổi.",
            "limitation": "Chỉ chốt tỷ lệ khi xác nhận ý nghĩa gốc 0, đơn vị và phép biến đổi; không tự gán tên nghiệp vụ.",
            "source_reference": DETAIL_URL,
        }
    if re.fullmatch(r"D(?:[1-9]|1[0-5])", name):
        return base | {
            "candidate_scale": "Khoảng hoặc tỷ lệ",
            "basis": "Nhóm timedelta; thiếu mốc và phép biến đổi cụ thể.",
            "limitation": "Giá trị âm không tự phủ định thang tỷ lệ. D9 có phân bố rời rạc cũng không đủ chứng minh chu kỳ.",
            "source_reference": DETAIL_URL,
        }
    return base | {
        "basis": "V là đặc trưng được tạo; id_01–id_11 ẩn nghĩa. Kiểu float không xác định thang Stevens."
    }


def build_reports(
    tx: dict,
    identity: dict,
    expected: dict,
    output: dict,
    checks: pd.DataFrame,
    report_dir: Path | str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Xuất 5 bảng CSV kiểm chứng (summary, checks, duplicates, missing, data_dictionary)."""
    out_dir = Path(report_dir)
    originals = tx["columns"] + [c for c in identity["columns"] if c != "TransactionID"]
    n = output["rows"]
    id_fields = set(identity["columns"]) - {"TransactionID"}
    missing_rows, dictionary = [], []

    for c in output["arrow_dtypes"]:
        source = "transaction" if c in tx["columns"] else "identity" if c in id_fields else "derived"
        before = expected["before"].get(c, 0)
        normalized = expected["unknown"].get(c, 0)
        is_original = c in originals
        missing_rows.append(
            {
                "column": c,
                "source": source,
                "comparison_scope": "original" if is_original else "derived",
                "denominator_rows": n,
                "missing_after_join_before_clean": before,
                "missing_before_pct": 100 * before / n,
                "missing_after_normalizing_blanks": normalized,
                "output_null_count": output["nulls"].get(c, 0),
                "output_null_pct": 100 * output["nulls"].get(c, 0) / n,
                "structural_missing_no_identity": expected["absent"] if c in id_fields else 0,
                "missing_within_matched_identity": expected["within_normalized"].get(c, 0) if c in id_fields else None,
                "within_identity_denominator": expected["matched"] if c in id_fields else None,
                "missing_within_identity_pct": (
                    100 * expected["within_normalized"].get(c, 0) / expected["matched"]
                    if c in id_fields and expected["matched"]
                    else None
                ),
                "explicit_missing_labels": output["labels"].get(c, 0) if is_original else 0,
                "unknown_after_null_plus_label": output["nulls"].get(c, 0)
                + (output["labels"].get(c, 0) if is_original else 0),
                "note": "Nhãn thay thế không khôi phục thông tin; không tính cột derived vào tỷ lệ missing so sánh toàn bảng.",
            }
        )
        dictionary.append(
            {
                "column": c,
                "source": source,
                "dtype_csv_read_policy": read_policy([c])[c] if is_original else "derived",
                "dtype_after_pandas": output["pandas_dtypes"][c],
                "dtype_after_parquet": output["arrow_dtypes"][c],
                "null_count_after": output["nulls"].get(c, 0),
                "observed_min": output["min"].get(c),
                "observed_max": output["max"].get(c),
                "missing_treatment": (
                    "Nhãn phân biệt nguyên nhân"
                    if categorical(c)
                    else "Giữ null; không điền số giả"
                    if is_original
                    else "Tính từ nguồn"
                ),
                **stevens_metadata(c),
            }
        )

    missing = pd.DataFrame(missing_rows)
    dictionary_df = pd.DataFrame(dictionary)

    def stat(stage, rows, columns, unique, fraud, matched, null_count, unknown_count):
        return {
            "stage": stage,
            "rows": rows,
            "columns": columns,
            "unique_transaction_ids": unique,
            "fraud_count": fraud,
            "fraud_pct": 100 * fraud / rows if fraud is not None else None,
            "matched_identity_rows": matched,
            "identity_coverage_pct": 100 * matched / rows if matched is not None else None,
            "missing_cells": null_count,
            "missing_denominator_cells": rows * columns,
            "missing_pct": 100 * null_count / (rows * columns),
            "unknown_cells_after_normalization": unknown_count,
        }

    final_null = sum(output["nulls"].get(c, 0) for c in originals)
    final_unknown = final_null + sum(output["labels"].get(c, 0) for c in originals)
    summary = pd.DataFrame(
        [
            stat(
                "Nguồn transaction",
                tx["rows"],
                len(tx["columns"]),
                tx["distinct_ids"],
                tx["frauds"],
                expected["matched"],
                sum(tx["empty"].values()),
                sum(tx["normalized_missing"].values()),
            ),
            stat(
                "Nguồn identity (không có nhãn fraud)",
                identity["rows"],
                len(identity["columns"]),
                identity["distinct_ids"],
                None,
                None,
                sum(identity["empty"].values()),
                sum(identity["normalized_missing"].values()),
            ),
            stat(
                "Sau left join, trước làm sạch (cột gốc)",
                tx["rows"],
                len(originals),
                tx["distinct_ids"],
                tx["frauds"],
                expected["matched"],
                sum(expected["before"].values()),
                sum(expected["unknown"].values()),
            ),
            stat(
                "Parquet sau làm sạch (chỉ cột gốc để so sánh)",
                n,
                len(originals),
                output["distinct_ids"],
                output["frauds"],
                output["matched"],
                final_null,
                final_unknown,
            ),
            stat(
                "Parquet đầy đủ (gồm 3 cột dẫn xuất)",
                n,
                len(output["arrow_dtypes"]),
                output["distinct_ids"],
                output["frauds"],
                output["matched"],
                sum(output["nulls"].values()),
                final_unknown,
            ),
        ]
    )
    duplicates = pd.DataFrame([tx["duplicates"], identity["duplicates"], output["duplicates"]])
    for name, frame in [
        ("summary_before_after", summary),
        ("quality_checks", checks),
        ("duplicates", duplicates),
        ("missing_before_after", missing),
        ("data_dictionary", dictionary_df),
    ]:
        save_csv(frame, out_dir / f"{name}.csv")
    return summary, duplicates, missing, dictionary_df


def split_role_subsets(
    source_parquet: Path | str,
    processed_dir: Path | str,
) -> tuple[Path, Path]:
    """Phân rã dọc `fraud_train_clean.parquet` thành 2 tập con cho Manager và Investigator."""
    src = Path(source_parquet)
    out_dir = Path(processed_dir)
    if not src.is_file():
        raise FileNotFoundError(f"Không tìm thấy file nguồn: {src}")
    out_dir.mkdir(parents=True, exist_ok=True)

    df_manager = pd.read_parquet(src, columns=COLS_MANAGER)
    mgr_path = out_dir / "manager_subset.parquet"
    df_manager.to_parquet(mgr_path, compression="snappy", index=False)

    df_investigator = pd.read_parquet(src, columns=COLS_INVESTIGATOR)
    inv_path = out_dir / "investigator_subset.parquet"
    df_investigator.to_parquet(inv_path, compression="snappy", index=False)

    if len(df_manager) != len(df_investigator):
        raise AssertionError("Sai lệch số dòng giữa manager_subset và investigator_subset!")
    return mgr_path, inv_path


def run_preprocessing(
    raw_dir: Path | str,
    processed_dir: Path | str,
    report_dir: Path | str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    split_subsets: bool = True,
) -> dict:
    """Chạy trọn vẹn Giai đoạn 1: kiểm nguồn, chunk join, ghi Parquet, 38 checks và tách tập con."""
    raw = Path(raw_dir)
    processed = Path(processed_dir)
    reports = Path(report_dir)
    processed.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)

    tx_path = raw / "train_transaction.csv"
    id_path = raw / "train_identity.csv"
    parquet_path = processed / "fraud_train_clean.parquet"

    for p in (tx_path, id_path):
        if not p.is_file():
            raise FileNotFoundError(f"Thiếu file nguồn: {p}")

    started_at = datetime.now(timezone.utc).isoformat()
    start_timer = time.perf_counter()
    sqlite_path = reports / "audit_work.sqlite"
    db = open_audit_db(sqlite_path)

    try:
        tx_audit = audit_source(tx_path, "source_transaction", db)
        id_audit = audit_source(id_path, "source_identity", db)
        source_duplicates = pd.DataFrame([tx_audit["duplicates"], id_audit["duplicates"]])
        save_csv(source_duplicates, reports / "duplicates.csv")
        validate_sources(tx_audit, id_audit)

        join_expected = source_join_expectations(db, tx_audit, id_audit, id_path)
        original_columns = tx_audit["columns"] + [
            c for c in id_audit["columns"] if c != "TransactionID"
        ]

        transform_chunks(
            tx_path,
            id_path,
            parquet_path,
            tx_audit["columns"],
            id_audit["columns"],
            chunk_size=chunk_size,
        )

        output_audit = audit_parquet(parquet_path, db, chunk_size=chunk_size)
        checks = independent_checks(
            db,
            tx_audit,
            id_audit,
            join_expected,
            output_audit,
            original_columns,
            id_audit["columns"],
        )

        hash_checks = []
        for label, p, source in [("transaction", tx_path, tx_audit), ("identity", id_path, id_audit)]:
            actual_hash = file_hash(p)
            hash_checks.append(
                {
                    "check": f"{label}_source_hash_unchanged",
                    "expected": source["sha256"],
                    "observed": actual_hash,
                    "passed": actual_hash == source["sha256"],
                    "explanation": "SHA256 trước và sau xử lý",
                }
            )
        checks = pd.concat([checks, pd.DataFrame(hash_checks)], ignore_index=True)

        summary, _, _, dictionary = build_reports(
            tx_audit, id_audit, join_expected, output_audit, checks, reports
        )
        uncertain = dictionary[
            dictionary.scale_status.isin(["Chưa đủ thông tin", "Đề xuất có điều kiện"])
        ]

        versions = {}
        for pkg in ["pandas", "numpy", "pyarrow", "ipykernel"]:
            try:
                versions[pkg] = importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                versions[pkg] = "not-installed"

        run_summary = {
            "started_utc": started_at,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
            "elapsed_seconds_to_report": round(time.perf_counter() - start_timer, 3),
            "python_version": platform.python_version(),
            "chunk_size": chunk_size,
            "input_rows": {"transaction": tx_audit["rows"], "identity": id_audit["rows"]},
            "output_rows": output_audit["rows"],
            "output_columns": len(dictionary),
            "fraud_rows": output_audit["frauds"],
            "fraud_pct": 100 * output_audit["frauds"] / output_audit["rows"],
            "matched_identity_rows": output_audit["matched"],
            "orphan_identity_rows": join_expected["orphan_identity"],
            "source_sha256": {tx_path.name: tx_audit["sha256"], id_path.name: id_audit["sha256"]},
            "parquet_sha256": file_hash(parquet_path),
            "quality_checks": {str(r.check): bool(r.passed) for r in checks.itertuples()},
            "all_checks_passed": bool(checks.passed.all()),
            "scope_limit": "Đối chiếu ID/label/amount/time/identity và missing từng cột; không so từng giá trị của mọi đặc trưng ẩn nghĩa.",
            "stevens_unresolved_including_conditional": len(uncertain),
            "numeric_policy": "float64; giữ null; categorical dùng nhãn nguồn gốc missing",
            "versions": versions,
        }
        (reports / "run_summary.json").write_text(
            json.dumps(run_summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if not checks.passed.all():
            raise AssertionError("Có kiểm tra không đạt. Đã lưu bằng chứng trong quality_checks.csv.")

        subsets = split_role_subsets(parquet_path, processed) if split_subsets else None
        return {
            "parquet_path": parquet_path,
            "checks_passed": int(checks.passed.sum()),
            "checks_total": len(checks),
            "summary_rows": len(summary),
            "subsets": subsets,
        }
    finally:
        db.close()
        sqlite_path.unlink(missing_ok=True)


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Chạy Giai đoạn 1: làm sạch theo lô và kiểm tra độc lập")
    parser.add_argument("--raw-dir", type=Path, default=project_root / "data" / "raw")
    parser.add_argument("--processed-dir", type=Path, default=project_root / "data" / "processed")
    parser.add_argument("--report-dir", type=Path, default=project_root / "review_results")
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--no-split", action="store_true", help="Không tách manager/investigator subset")
    args = parser.parse_args()

    result = run_preprocessing(
        raw_dir=args.raw_dir,
        processed_dir=args.processed_dir,
        report_dir=args.report_dir,
        chunk_size=args.chunk_size,
        split_subsets=not args.no_split,
    )
    print(
        f"Hoàn tất preprocessing: {result['checks_passed']}/{result['checks_total']} checks đạt -> {result['parquet_path']}"
    )


if __name__ == "__main__":
    main()

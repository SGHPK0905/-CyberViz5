"""Phân tích dữ liệu khám phá (EDA) toàn tập bằng PyArrow streaming và thống kê mô tả.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scr.preprocessing import MISSING_LABELS, save_csv
from scr.statistics import compute_amount_eda_stats

EDA_ORDER = ["Legitimate", "Fraud"]
EDA_COLS = ["TransactionID", "isFraud", "TransactionAmt", "ProductCD", "HasIdentity"]
DERIVED_COLS = {"HasIdentity", "IdentityStatus", "TransactionDayIndex"}


def load_eda_frame(parquet_path: Path | str) -> tuple[pd.DataFrame, pq.ParquetFile]:
    """Đọc chọn lọc 5 cột phục vụ EDA và kiểm chứng các bất biến bắt buộc."""
    path = Path(parquet_path)
    pf = pq.ParquetFile(path)
    df = pd.read_parquet(path, columns=EDA_COLS)

    assert len(df) == pf.metadata.num_rows
    assert df["isFraud"].notna().all() and df["isFraud"].isin([0, 1]).all()
    assert df["TransactionID"].is_unique, "Có trùng TransactionID: cần xem xét trước khi EDA."
    assert df["HasIdentity"].notna().all()
    assert df["ProductCD"].notna().all()
    assert df["TransactionAmt"].notna().all(), "Cần báo cáo missing số tiền trước khi vẽ."
    assert np.isfinite(df["TransactionAmt"]).all() and df["TransactionAmt"].gt(0).all(), (
        "Biểu đồ log yêu cầu số tiền hữu hạn và dương; không tự loại dòng."
    )

    df["Nhom"] = df["isFraud"].map({0: "Legitimate", 1: "Fraud"})
    return df, pf


def scan_missing_values_streaming(
    parquet_path: Path | str,
    eda_df: pd.DataFrame,
    batch_size: int = 10000,
) -> dict:
    """Quét toàn bộ 434 cột gốc theo batch PyArrow bằng `pyarrow.compute` không tốn RAM."""
    pf = pq.ParquetFile(parquet_path)
    n_rows = len(eda_df)
    original_cols = [f.name for f in pf.schema_arrow if f.name not in DERIVED_COLS]
    label_set = pa.array(MISSING_LABELS, type=pa.large_string())
    n_cols = len(original_cols)

    null_counts = np.zeros(n_cols, dtype=np.int64)
    label_counts = np.zeros(n_cols, dtype=np.int64)
    structural_counts = np.zeros(n_cols, dtype=np.int64)
    missing_by_class = np.zeros((2, n_cols), dtype=np.int64)
    class_n = np.zeros(2, dtype=np.int64)
    row_missing = np.empty(n_rows, dtype=np.int32)
    offset = 0

    for batch in pf.iter_batches(
        batch_size=batch_size,
        columns=original_cols + ["HasIdentity"],
        use_threads=False,
    ):
        y = batch.column(batch.schema.get_field_index("isFraud")).to_numpy(zero_copy_only=False)
        has_id = batch.column(batch.schema.get_field_index("HasIdentity")).to_numpy(zero_copy_only=False)
        row_count = np.zeros(batch.num_rows, dtype=np.int32)
        class_n += np.bincount(y.astype(int), minlength=2)

        for j, name in enumerate(original_cols):
            arr = batch.column(batch.schema.get_field_index(name))
            null_mask = pc.is_null(arr).to_numpy(zero_copy_only=False)
            is_text = pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type)
            if is_text:
                labels = pc.fill_null(
                    pc.is_in(pc.cast(arr, pa.large_string()), value_set=label_set),
                    False,
                )
                label_mask = labels.to_numpy(zero_copy_only=False) & ~null_mask
            else:
                label_mask = np.zeros(batch.num_rows, dtype=bool)

            missing_mask = null_mask | label_mask
            null_counts[j] += null_mask.sum()
            label_counts[j] += label_mask.sum()
            if re.fullmatch(r"id_\d+", name) or name in {"DeviceType", "DeviceInfo"}:
                structural_counts[j] += (missing_mask & ~has_id).sum()
            for k in (0, 1):
                missing_by_class[k, j] += (missing_mask & (y == k)).sum()
            row_count += missing_mask

        row_missing[offset : offset + batch.num_rows] = row_count
        offset += batch.num_rows

    assert offset == n_rows and class_n.sum() == n_rows
    missing_df = pd.DataFrame(
        {
            "column": original_cols,
            "null_n": null_counts,
            "missing_label_n": label_counts,
            "missing_information_n": null_counts + label_counts,
            "structural_no_identity_n": structural_counts,
        }
    )
    missing_df["other_missing_n"] = missing_df["missing_information_n"] - missing_df["structural_no_identity_n"]
    for prefix in ["null", "missing_label", "missing_information"]:
        missing_df[f"{prefix}_pct"] = 100 * missing_df[f"{prefix}_n"] / n_rows
    missing_df["legitimate_missing_pct"] = 100 * missing_by_class[0] / class_n[0]
    missing_df["fraud_missing_pct"] = 100 * missing_by_class[1] / class_n[1]
    missing_df["delta_fraud_minus_legit_pp"] = (
        missing_df["fraud_missing_pct"] - missing_df["legitimate_missing_pct"]
    )

    assert (missing_df["missing_information_n"] <= n_rows).all()
    assert int(row_missing.sum()) == int(missing_df["missing_information_n"].sum())
    assert np.array_equal(missing_by_class.sum(axis=0), null_counts + label_counts)

    missing_summary = pd.DataFrame(
        [
            {
                "Nhom": label,
                "n": int((eda_df["Nhom"] == label).sum()),
                "mean_missing_columns": float(row_missing[eda_df["Nhom"].eq(label)].mean()),
                "mean_missing_information_pct": float(
                    100 * row_missing[eda_df["Nhom"].eq(label)].mean() / n_cols
                ),
            }
            for label in EDA_ORDER
        ]
    )

    return {
        "missing_df": missing_df,
        "missing_summary": missing_summary,
        "raw_null_pct": 100 * null_counts.sum() / (n_rows * n_cols),
        "information_pct": 100 * (null_counts.sum() + label_counts.sum()) / (n_rows * n_cols),
        "n_original_cols": n_cols,
    }


def run_eda(
    parquet_path: Path | str,
    output_dir: Path | str,
    batch_size: int = 10000,
) -> dict:
    """Thực thi toàn bộ bảng thống kê EDA (phân phối tiền, missing 434 cột, ProductCD x nhãn)."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    eda_df, _ = load_eda_frame(parquet_path)
    n_rows = len(eda_df)
    amount = eda_df["TransactionAmt"]
    q1, _, q3 = amount.quantile([0.25, 0.5, 0.75])
    iqr = q3 - q1
    fence_low, fence_high = q1 - 1.5 * iqr, q3 + 1.5 * iqr

    summary_df = (
        compute_amount_eda_stats(amount, fence_low, fence_high)
        .to_frame("Gia_tri")
        .rename_axis("Chi_so")
        .reset_index()
    )
    save_csv(summary_df, out_dir / "01_thong_ke_toan_bo.csv")

    group_stats = pd.DataFrame(
        [
            {
                "Nhom": label,
                **compute_amount_eda_stats(
                    eda_df.loc[eda_df["Nhom"].eq(label), "TransactionAmt"],
                    fence_low,
                    fence_high,
                ).to_dict(),
            }
            for label in EDA_ORDER
        ]
    )
    group_stats["share_all_pct"] = 100 * group_stats["n"] / n_rows
    save_csv(group_stats, out_dir / "02_thong_ke_fraud_legitimate.csv")

    missing_res = scan_missing_values_streaming(parquet_path, eda_df, batch_size=batch_size)
    save_csv(missing_res["missing_df"], out_dir / "03_missing_toan_bo_cot.csv")
    save_csv(missing_res["missing_summary"], out_dir / "03_missing_theo_nhom.csv")

    identity_impact = (
        eda_df.groupby("HasIdentity", observed=True)
        .agg(n=("isFraud", "size"), fraud_n=("isFraud", "sum"))
        .reset_index()
    )
    identity_impact["fraud_rate_pct"] = 100 * identity_impact["fraud_n"] / identity_impact["n"]
    save_csv(identity_impact, out_dir / "03_identity_va_ty_le_fraud.csv")

    product_rows = []
    for product in sorted(eda_df["ProductCD"].unique()):
        for label in EDA_ORDER:
            vals = eda_df.loc[
                eda_df["ProductCD"].eq(product) & eda_df["Nhom"].eq(label),
                "TransactionAmt",
            ]
            if len(vals):
                product_rows.append(
                    {
                        "ProductCD": product,
                        "Nhom": label,
                        **compute_amount_eda_stats(vals, fence_low, fence_high).to_dict(),
                    }
                )
    product_stats = pd.DataFrame(product_rows)
    save_csv(product_stats, out_dir / "04_bien_thien_product_fraud.csv")

    return {
        "eda_df": eda_df,
        "summary": summary_df,
        "group_stats": group_stats,
        "missing": missing_res,
        "identity_impact": identity_impact,
        "product_stats": product_stats,
        "fence_low": fence_low,
        "fence_high": fence_high,
    }


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Chạy EDA mô tả & quét missing 434 cột bằng PyArrow")
    parser.add_argument(
        "--source",
        type=Path,
        default=project_root / "data" / "processed" / "fraud_train_clean.parquet",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project_root / "reports" / "eda",
    )
    parser.add_argument("--batch-size", type=int, default=10000)
    args = parser.parse_args()

    res = run_eda(args.source.resolve(), args.output_dir.resolve(), batch_size=args.batch_size)
    print(
        f"Hoàn tất EDA: {len(res['eda_df']):,} dòng | "
        f"Null thực {res['missing']['raw_null_pct']:.2f}% | "
        f"Thiếu gồm nhãn {res['missing']['information_pct']:.2f}% -> {args.output_dir}"
    )


if __name__ == "__main__":
    main()

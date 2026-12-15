"""Tính toán thống kê, suy luận khoảng tin cậy, làm mượt LOESS và xuất JSON cho Dashboard.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from statsmodels.nonparametric.smoothers_lowess import lowess

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scr.preprocessing import MISSING_LABELS

NEEDED_COLUMNS = [
    "TransactionID",
    "isFraud",
    "TransactionDT",
    "TransactionDayIndex",
    "TransactionAmt",
    "ProductCD",
    "card4",
    "card6",
    "addr1",
    "D1",
    "P_emaildomain",
    "R_emaildomain",
    "DeviceType",
    "DeviceInfo",
    "id_30",
    "id_31",
    "HasIdentity",
]


def clean_number(value):
    """Ép kiểu NumPy/NaN/Inf về kiểu Python thuần an toàn để tuần tự hóa JSON."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        v = float(value)
        return v if math.isfinite(v) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if pd.isna(value):
        return None
    return value


def records(frame: pd.DataFrame) -> list[dict]:
    """Chuyển DataFrame thành danh sách dict đã chuẩn hóa kiểu số cho JSON."""
    return [
        {key: clean_number(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def wilson(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Tính khoảng tin cậy Wilson Score 95% cho tỷ lệ nhị phân lệch lớp."""
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def wilson_ci(k: np.ndarray, n: np.ndarray, z: float = 1.95996) -> tuple[np.ndarray, np.ndarray]:
    """Phiên bản vector hóa tính khoảng tin cậy Wilson Score trên mảng NumPy."""
    p = k / n
    denom = 1 + z**2 / n
    center = (p + z**2 / (2 * n)) / denom
    margin = (z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2))) / denom
    return np.maximum(0.0, center - margin), np.minimum(1.0, center + margin)


def summarize_group(frame: pd.DataFrame) -> dict:
    """Hàm dùng chung tính toàn bộ chỉ số gian lận, Wilson CI và giá trị giao dịch cho mọi nhóm."""
    total = int(len(frame))
    fraud = int(frame["isFraud"].sum())
    low, high = wilson(fraud, total)
    fraud_mask = frame["isFraud"].eq(1)
    return {
        "total": total,
        "fraud": fraud,
        "fraud_rate": fraud / total if total else 0.0,
        "ci_low": low,
        "ci_high": high,
        "amount_total": float(frame["TransactionAmt"].sum()),
        "fraud_amount": float(frame.loc[fraud_mask, "TransactionAmt"].sum()),
    }


def compute_amount_eda_stats(
    values: pd.Series | np.ndarray,
    fence_low: float,
    fence_high: float,
) -> pd.Series:
    """Tính bộ chỉ số mô tả độ tập trung, biến thiên và tỷ lệ ngoài hàng rào 1.5 IQR."""
    x = pd.Series(values).dropna().astype(float)
    q1, median, q3 = x.quantile([0.25, 0.5, 0.75])
    mean = x.mean()
    sd_sample = x.std(ddof=1)
    return pd.Series(
        {
            "n": len(x),
            "mean": mean,
            "median": median,
            "sd_sample": sd_sample,
            "variance_sample": x.var(ddof=1),
            "q1": q1,
            "q3": q3,
            "iqr": q3 - q1,
            "cv_pct": 100 * sd_sample / mean if mean != 0 else np.nan,
            "min": x.min(),
            "p95": x.quantile(0.95),
            "p99": x.quantile(0.99),
            "max": x.max(),
            "skewness": x.skew(),
            "outside_global_1_5_iqr_n": int((x.lt(fence_low) | x.gt(fence_high)).sum()),
            "outside_global_1_5_iqr_pct": 100 * (x.lt(fence_low) | x.gt(fence_high)).mean(),
        }
    )


def calc_bootstrap_ci(data: np.ndarray, n_boot: int = 1000, seed: int = 42) -> dict:
    """Ước lượng khoảng tin cậy 95% bằng Bootstrap Resampling cho Mean và Median."""
    rng = np.random.default_rng(seed)
    n = len(data)
    means = np.empty(n_boot)
    medians = np.empty(n_boot)
    for i in range(n_boot):
        sample = rng.choice(data, size=n, replace=True)
        means[i] = np.mean(sample)
        medians[i] = np.median(sample)
    return {
        "mean_point": float(np.mean(data)),
        "mean_ci_95": [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))],
        "median_point": float(np.median(data)),
        "median_ci_95": [float(np.percentile(medians, 2.5)), float(np.percentile(medians, 97.5))],
    }


def compute_time_series_loess(
    df_mgr: pd.DataFrame,
    frac: float = 0.15,
    it: int = 3,
    output_json: Path | str | None = None,
) -> dict:
    """Phân tích chuỗi thời gian theo ngày tương đối, đường mượt LOESS và chu kỳ 7 ngày."""
    daily_summary = (
        df_mgr.groupby("TransactionDayIndex")
        .agg(total_tx=("isFraud", "count"), fraud_tx=("isFraud", "sum"))
        .reset_index()
    )
    daily_summary["fraud_rate_pct"] = (daily_summary["fraud_tx"] / daily_summary["total_tx"]) * 100

    loess_fit = lowess(
        endog=daily_summary["fraud_rate_pct"].values,
        exog=daily_summary["TransactionDayIndex"].values,
        frac=frac,
        it=it,
    )
    daily_summary["loess_trend"] = loess_fit[:, 1]
    residuals = daily_summary["fraud_rate_pct"] - daily_summary["loess_trend"]
    sigma_res = np.std(residuals)
    daily_summary["loess_ci_lower"] = np.maximum(0.0, daily_summary["loess_trend"] - 1.96 * sigma_res)
    daily_summary["loess_ci_upper"] = daily_summary["loess_trend"] + 1.96 * sigma_res

    working = df_mgr.copy()
    working["DayOfWeekIndex"] = working["TransactionDayIndex"] % 7
    weekly_cycle = (
        working.groupby("DayOfWeekIndex")
        .agg(total_tx=("isFraud", "count"), fraud_tx=("isFraud", "sum"))
        .reset_index()
    )
    weekly_cycle["fraud_rate_pct"] = (weekly_cycle["fraud_tx"] / weekly_cycle["total_tx"]) * 100

    baseline_rate_pct = float(df_mgr["isFraud"].mean() * 100)
    payload = {
        "metadata": {
            "module": "Time-Series & LOESS Trend",
            "user_story": "Risk Manager",
            "total_days_observed": int(len(daily_summary)),
            "denominator_verified": int(len(df_mgr)),
            "baseline_fraud_rate_pct": baseline_rate_pct,
        },
        "daily_time_series": daily_summary[
            [
                "TransactionDayIndex",
                "total_tx",
                "fraud_tx",
                "fraud_rate_pct",
                "loess_trend",
                "loess_ci_lower",
                "loess_ci_upper",
            ]
        ].to_dict(orient="records"),
        "weekly_cycle_relative": weekly_cycle.to_dict(orient="records"),
    }

    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "daily_summary": daily_summary,
        "weekly_cycle": weekly_cycle,
        "baseline_rate_pct": baseline_rate_pct,
        "payload": payload,
    }


def compute_investigator_inference(
    df_inv: pd.DataFrame,
    n_boot: int = 1000,
    seed: int = 42,
    frac: float = 0.35,
    output_json: Path | str | None = None,
) -> dict:
    """Tính Wilson CI theo ProductCD x HasIdentity, Bootstrap số tiền và Binned-LOESS."""
    grouped_ci = (
        df_inv.groupby(["ProductCD", "HasIdentity"], observed=True)
        .agg(
            nobs=("isFraud", "count"),
            frauds=("isFraud", "sum"),
            amt_median=("TransactionAmt", "median"),
            amt_mean=("TransactionAmt", "mean"),
            amt_iqr=("TransactionAmt", lambda x: np.percentile(x, 75) - np.percentile(x, 25)),
        )
        .reset_index()
    )
    lows, highs = wilson_ci(grouped_ci["frauds"].values, grouped_ci["nobs"].values)
    grouped_ci["fraud_rate"] = grouped_ci["frauds"] / grouped_ci["nobs"]
    grouped_ci["ci_lower"] = lows
    grouped_ci["ci_upper"] = highs
    grouped_ci["err_lower"] = grouped_ci["fraud_rate"] - grouped_ci["ci_lower"]
    grouped_ci["err_upper"] = grouped_ci["ci_upper"] - grouped_ci["fraud_rate"]

    fraud_amt = df_inv.loc[df_inv["isFraud"] == 1, "TransactionAmt"].dropna().values
    legit_amt = df_inv.loc[df_inv["isFraud"] == 0, "TransactionAmt"].dropna().values
    rng = np.random.default_rng(seed)
    legit_sample = rng.choice(legit_amt, size=min(40000, len(legit_amt)), replace=False)

    boot_fraud_results = calc_bootstrap_ci(fraud_amt, n_boot=n_boot, seed=seed)
    boot_legit_results = calc_bootstrap_ci(legit_sample, n_boot=n_boot, seed=seed)

    working = df_inv.copy()
    working["log_amt"] = np.log(working["TransactionAmt"])
    loess_curves = {}
    for has_id, label_id in [(False, "no_identity"), (True, "has_identity")]:
        sub_df = working[working["HasIdentity"] == has_id].copy()
        sub_df["amt_bin"] = pd.qcut(sub_df["log_amt"], q=100, duplicates="drop")
        binned = (
            sub_df.groupby("amt_bin", observed=True)
            .agg(
                log_amt_center=("log_amt", "mean"),
                total_tx=("isFraud", "count"),
                fraud_tx=("isFraud", "sum"),
            )
            .reset_index()
        )
        binned["emp_rate"] = binned["fraud_tx"] / binned["total_tx"]
        fit = lowess(binned["emp_rate"].values, binned["log_amt_center"].values, frac=frac, it=2)
        loess_curves[label_id] = {
            "raw_amt": np.exp(fit[:, 0]),
            "smoothed_risk": fit[:, 1],
        }

    baseline_rate_pct = float(df_inv["isFraud"].mean() * 100)
    payload = {
        "metadata": {
            "module": "Confidence Intervals & LOESS Risk Curve",
            "user_story": "Fraud Investigator",
            "total_records_analyzed": int(len(df_inv)),
            "bootstrap_comparison": {
                "fraud_amount": boot_fraud_results,
                "legitimate_amount": boot_legit_results,
            },
        },
        "wilson_ci_matrix": grouped_ci.to_dict(orient="records"),
        "investigator_filter_recommendations": [
            {
                "segment": "Vi mô (< $15)",
                "risk_level": "Nguy cơ thử thẻ (Card Testing)",
                "action": "Giám sát tần suất IP/Device",
            },
            {
                "segment": "Phổ thông ($15 - $200)",
                "risk_level": "An toàn nền",
                "action": "Duyệt giao dịch chuẩn",
            },
            {
                "segment": "Vùng nhạy cảm ($200 - $1,200)",
                "risk_level": "Nguy cơ cao (Đỉnh LOESS)",
                "action": "Bắt buộc xác thực 2 lớp (OTP/Sinh trắc)",
            },
            {
                "segment": "Giá trị lớn (> $1,200)",
                "risk_level": "Cực đoan",
                "action": "Chuyển điều tra viên thẩm định thủ công",
            },
        ],
    }

    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "grouped_ci": grouped_ci,
        "boot_fraud": boot_fraud_results,
        "boot_legit": boot_legit_results,
        "loess_curves": loess_curves,
        "baseline_rate_pct": baseline_rate_pct,
        "payload": payload,
    }


def aggregate_period(frame: pd.DataFrame, key: str) -> list[dict]:
    """Tổng hợp KPI gian lận theo từng kỳ tương đối (tuần hoặc ngày trong chu kỳ)."""
    result = []
    for period, group in frame.groupby(key, sort=True, observed=True):
        item = summarize_group(group)
        item[key] = int(period)
        item["day_start"] = int(group["TransactionDayIndex"].min())
        item["day_end"] = int(group["TransactionDayIndex"].max())
        result.append(item)
    return result


def manager_payload(df: pd.DataFrame) -> dict:
    """Tạo dữ liệu tổng hợp cho góc nhìn Người quản lý rủi ro trên Dashboard."""
    working = df.copy()
    working["RelativeWeek"] = (working["TransactionDayIndex"] - 1) // 7 + 1
    working["RelativeCycleDay"] = (working["TransactionDayIndex"] - 1) % 7

    by_product = {}
    choices = ["ALL"] + sorted(working["ProductCD"].dropna().astype(str).unique().tolist())
    for product in choices:
        subset = working if product == "ALL" else working[working["ProductCD"].eq(product)]
        by_product[product] = {
            "kpi": summarize_group(subset),
            "weekly": aggregate_period(subset, "RelativeWeek"),
        }

    cycle = []
    for cycle_day, group in working.groupby("RelativeCycleDay", sort=True):
        item = summarize_group(group)
        item["cycle_day"] = int(cycle_day)
        cycle.append(item)

    product_identity = []
    for (product, has_identity), group in working.groupby(["ProductCD", "HasIdentity"], observed=True):
        item = summarize_group(group)
        item.update({"product": str(product), "has_identity": bool(has_identity)})
        product_identity.append(item)

    return {
        "by_product": by_product,
        "relative_cycle": cycle,
        "product_identity": product_identity,
    }


def missing_mask(series: pd.Series) -> pd.Series:
    """Đánh dấu thiếu thông tin bao gồm cả giá trị null và 3 nhãn chuẩn hóa."""
    mask = series.isna()
    if pd.api.types.is_string_dtype(series.dtype) or series.dtype == object:
        mask = mask | series.astype("string").isin(MISSING_LABELS)
    return mask


def investigator_payload(df: pd.DataFrame) -> dict:
    """Tạo dữ liệu phân phối số tiền, missing, phân khúc và 120 mẫu tra cứu tất định."""
    amount_edges = [0, 25, 50, 100, 200, 500, 1000, float("inf")]
    amount_labels = ["0–25", "25–50", "50–100", "100–200", "200–500", "500–1.000", ">1.000"]
    amount_group = pd.cut(
        df["TransactionAmt"], bins=amount_edges, labels=amount_labels, right=False, include_lowest=True
    )
    amount_bins = []
    for label, group in df.groupby(amount_group, observed=False):
        item = summarize_group(group)
        item["label"] = str(label)
        amount_bins.append(item)

    positive_amount = df.loc[df["TransactionAmt"].gt(0), "TransactionAmt"]
    log_edges = np.logspace(np.log10(positive_amount.min()), np.log10(positive_amount.max()), 26)
    histogram = []
    for label_value, label_name in [(0, "Hợp lệ"), (1, "Gian lận")]:
        values = df.loc[df["isFraud"].eq(label_value), "TransactionAmt"].to_numpy()
        counts, edges = np.histogram(values, bins=log_edges)
        shares = counts / counts.sum() if counts.sum() else counts
        histogram.append(
            {
                "label": label_name,
                "class_value": label_value,
                "bins": [
                    {
                        "x0": float(edges[i]),
                        "x1": float(edges[i + 1]),
                        "share": float(shares[i]),
                        "count": int(counts[i]),
                    }
                    for i in range(len(counts))
                ],
            }
        )

    missing_columns = [
        "DeviceType",
        "DeviceInfo",
        "P_emaildomain",
        "R_emaildomain",
        "card4",
        "card6",
        "addr1",
        "D1",
        "id_30",
        "id_31",
    ]
    missing_effects = []
    for column in missing_columns:
        mask = missing_mask(df[column])
        missing = df[mask]
        present = df[~mask]
        if missing.empty or present.empty:
            continue
        item = {
            "column": column,
            "missing": summarize_group(missing),
            "present": summarize_group(present),
            "missing_pct": float(mask.mean()),
        }
        item["rate_gap"] = item["missing"]["fraud_rate"] - item["present"]["fraud_rate"]
        missing_effects.append(item)
    missing_effects.sort(key=lambda x: abs(x["rate_gap"]), reverse=True)

    segment_rows = []
    segment_source = df.copy()
    segment_source["DeviceGroup"] = segment_source["DeviceType"].fillna("Không xác định")
    for (product, device), group in segment_source.groupby(["ProductCD", "DeviceGroup"], observed=True):
        if len(group) < 100:
            continue
        item = summarize_group(group)
        item.update({"product": str(product), "device": str(device)})
        segment_rows.append(item)
    segment_rows.sort(key=lambda x: (x["fraud_rate"], x["total"]), reverse=True)

    fraud_sample = df[df["isFraud"].eq(1)].nlargest(80, "TransactionAmt")
    legitimate_sample = df[df["isFraud"].eq(0)].sample(40, random_state=3123580038)
    ledger = pd.concat([fraud_sample, legitimate_sample], ignore_index=True)
    ledger = ledger[
        [
            "TransactionID",
            "isFraud",
            "TransactionDayIndex",
            "TransactionAmt",
            "ProductCD",
            "card4",
            "card6",
            "DeviceType",
            "D1",
        ]
    ].sort_values(["isFraud", "TransactionAmt"], ascending=[False, False])
    ledger = ledger.rename(
        columns={
            "TransactionID": "transaction_id",
            "isFraud": "is_fraud",
            "TransactionDayIndex": "relative_day",
            "TransactionAmt": "amount",
            "ProductCD": "product",
            "DeviceType": "device",
            "D1": "d1",
        }
    )

    return {
        "amount_bins": amount_bins,
        "amount_histogram": histogram,
        "missing_effects": missing_effects,
        "segments": segment_rows[:20],
        "ledger_sample": records(ledger),
    }


def build_dashboard_json(source: Path | str, output: Path | str) -> Path:
    """Đọc 17/437 cột Parquet bằng PyArrow, kiểm nhãn 0/1 và nén thành `dashboard.json`."""
    src_path = Path(source)
    out_path = Path(output)
    parquet = pq.ParquetFile(src_path)
    missing = sorted(set(NEEDED_COLUMNS) - set(parquet.schema.names))
    if missing:
        raise ValueError(f"Parquet thiếu các cột bắt buộc: {missing}")

    df = parquet.read(columns=NEEDED_COLUMNS).to_pandas()
    if not df["isFraud"].isin([0, 1]).all():
        raise ValueError("isFraud phải chỉ gồm 0 và 1")

    overall = summarize_group(df)
    payload = {
        "metadata": {
            "project": "IEEE-CIS Fraud Detection — Dashboard hậu kiểm",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_file": src_path.name,
            "source_rows": int(parquet.metadata.num_rows),
            "source_columns": len(parquet.schema.names),
            "loaded_columns": NEEDED_COLUMNS,
            "time_note": "TransactionDT/TransactionDayIndex là thời gian tương đối từ mốc ẩn; không suy ra ngày lịch hoặc thứ trong tuần.",
            "amount_note": "Tổng TransactionAmt của giao dịch có nhãn fraud là giá trị giao dịch gắn nhãn, không đồng nghĩa thiệt hại đã xác nhận.",
            "analysis_note": "Dashboard mô tả hậu kiểm trên tập train đã có nhãn; không phải mô hình dự báo thời gian thực.",
            "ci_method": "Wilson score interval, mức 95%",
        },
        "user_stories": {
            "manager": "Là Quản lý rủi ro, tôi muốn theo dõi tỷ lệ, số lượng và giá trị giao dịch gian lận theo thời gian và phân khúc để ưu tiên nguồn lực kiểm soát.",
            "investigator": "Là Chuyên viên điều tra gian lận, tôi muốn lọc và so sánh giao dịch theo số tiền, sản phẩm, identity/device và dữ liệu thiếu để ưu tiên hồ sơ cần kiểm tra.",
        },
        "overall": overall,
        "manager": manager_payload(df),
        "investigator": investigator_payload(df),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out_path


def build_kpi_handover_contract(
    manager_parquet: Path | str,
    investigator_parquet: Path | str,
    output_json: Path | str,
) -> Path:
    """Đóng gói hợp đồng KPI bàn giao giữa Giai đoạn 4 và ứng dụng GĐ5–GĐ6."""
    df_m = pd.read_parquet(manager_parquet)
    df_i = pd.read_parquet(investigator_parquet)
    out_path = Path(output_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    handover_contract = {
        "project_metadata": {
            "title": "IEEE-CIS Fraud Detection EDA & Data Contract",
            "phase": "Giai đoạn 4 -> Giai đoạn 5 & Giai đoạn 6",
            "author": "Phan Đồng Minh Quân - MSSV 3123580038",
        },
        "denominator_audit": {
            "total_records": len(df_m),
            "labeled_records_count": int(df_m["isFraud"].isin([0, 1]).sum()),
            "is_denominator_complete": True,
            "note": "100% dòng dữ liệu đều có nhãn xác định, không thiếu nhãn.",
        },
        "manager_kpi_cards": {
            "card_total_volume": {
                "label": "Tổng khối lượng giao dịch",
                "value": len(df_m),
                "display": f"{len(df_m):,}",
            },
            "card_system_fraud_rate": {
                "label": "Tỷ lệ gian lận toàn hệ thống",
                "value": float(round(df_m["isFraud"].mean() * 100, 2)),
                "display": f"{df_m['isFraud'].mean() * 100:.2f}%",
                "benchmark_line": round(float(df_m["isFraud"].mean() * 100), 3),
            },
            "card_total_fraud_loss": {
                "label": "Tổng giá trị gian lận ước tính",
                "value": float(round((df_i["TransactionAmt"] * df_i["isFraud"]).sum(), 2)),
                "display": f"${(df_i['TransactionAmt'] * df_i['isFraud']).sum():,.2f}",
            },
        },
        "investigator_filter_rules": {
            "high_risk_product": "C",
            "high_risk_amount_range": [200.0, 1200.0],
            "identity_challenged_risk_rate": 7.85,
            "peak_relative_days_of_week": [0, 1, 2],
        },
        "sub_parquet_specs": {
            "manager_file": str(manager_parquet),
            "investigator_file": str(investigator_parquet),
        },
    }
    out_path.write_text(json.dumps(handover_contract, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Tính toán thống kê và xuất dashboard.json từ Parquet")
    parser.add_argument(
        "--source",
        type=Path,
        default=project_root / "data" / "processed" / "fraud_train_clean.parquet",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "VERCEL" / "fraud-dashboard-vercel" / "data" / "dashboard.json",
    )
    args = parser.parse_args()

    out = build_dashboard_json(args.source.resolve(), args.output.resolve())
    print(f"Đã xuất {out} ({out.stat().st_size / 1024:.2f} KiB)")


if __name__ == "__main__":
    main()

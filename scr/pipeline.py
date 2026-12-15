"""Pipeline tổng hợp chạy toàn bộ quy trình Python: Tiền xử lý -> Thống kê -> EDA -> Trực quan hóa -> JSON Web."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scr.eda import run_eda
from scr.preprocessing import DEFAULT_CHUNK_SIZE, run_preprocessing, split_role_subsets
from scr.statistics import (
    build_dashboard_json,
    build_kpi_handover_contract,
    compute_investigator_inference,
    compute_time_series_loess,
)
from scr.visualization import run_visualization


def run_pipeline(
    project_root: Path,
    skip_raw: bool = False,
    skip_charts: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    dashboard_output: Path | None = None,
) -> dict:
    """Điều phối luồng chạy khép kín của toàn bộ đồ án Python."""
    raw_dir = project_root / "data" / "raw"
    processed_dir = project_root / "data" / "processed"
    review_dir = project_root / "review_results"
    reports_dir = project_root / "reports"
    charts_dir = reports_dir / "charts"
    eda_dir = reports_dir / "eda"
    contracts_dir = reports_dir / "contracts"

    clean_parquet = processed_dir / "fraud_train_clean.parquet"
    mgr_parquet = processed_dir / "manager_subset.parquet"
    inv_parquet = processed_dir / "investigator_subset.parquet"

    if not skip_raw:
        print("[1/5] Chạy Giai đoạn 1: kiểm tra nguồn CSV, Left Join theo chunk và 38 checks...")
        run_preprocessing(
            raw_dir=raw_dir,
            processed_dir=processed_dir,
            report_dir=review_dir,
            chunk_size=chunk_size,
            split_subsets=True,
        )
    else:
        print("[1/5] Bỏ qua đọc CSV thô (--skip-raw), dùng Parquet đã làm sạch.")
        if not mgr_parquet.is_file() or not inv_parquet.is_file():
            split_role_subsets(clean_parquet, processed_dir)

    print("[2/5] Tính toán chuỗi thời gian LOESS, Wilson CI, Bootstrap và Binned-LOESS...")
    df_mgr = pd.read_parquet(mgr_parquet)
    df_inv = pd.read_parquet(inv_parquet)
    ts_res = compute_time_series_loess(
        df_mgr, output_json=contracts_dir / "manager_time_series_component.json"
    )
    inv_res = compute_investigator_inference(
        df_inv, output_json=contracts_dir / "investigator_inference_component.json"
    )
    contract_path = build_kpi_handover_contract(
        mgr_parquet,
        inv_parquet,
        contracts_dir / "kpi_contract_handover_gd5_gd6.json",
    )

    print("[3/5] Chạy EDA mô tả & quét missing toàn bộ 434 cột gốc bằng PyArrow...")
    eda_res = run_eda(clean_parquet, eda_dir)

    charts: list[Path] = []
    if not skip_charts:
        print("[4/5] Xuất toàn bộ 7 biểu đồ PNG chuẩn báo cáo...")
        charts = run_visualization(
            processed_dir=processed_dir,
            charts_dir=charts_dir,
            eda_output_dir=eda_dir,
            eda_results=eda_res,
            ts_results=ts_res,
            inv_results=inv_res,
        )
    else:
        print("[4/5] Bỏ qua xuất PNG (--skip-charts).")

    target_json = dashboard_output or (
        project_root / "VERCEL" / "fraud-dashboard-vercel" / "data" / "dashboard.json"
    )
    print(f"[5/5] Đóng gói JSON tĩnh cho Web Dashboard -> {target_json}...")
    built_json = build_dashboard_json(clean_parquet, target_json)

    return {
        "parquet": clean_parquet,
        "contract": contract_path,
        "charts_count": len(charts),
        "dashboard_json": built_json,
    }


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Pipeline tổng hợp Python (preprocessing -> statistics -> eda -> visualization -> dashboard.json)"
    )
    parser.add_argument("--root", type=Path, default=project_root, help="Thư mục gốc project/")
    parser.add_argument(
        "--skip-raw",
        action="store_true",
        help="Bỏ qua bước CSV -> Parquet (dùng sẵn data/processed/fraud_train_clean.parquet)",
    )
    parser.add_argument("--skip-charts", action="store_true", help="Không xuất lại 7 file PNG")
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--dashboard-output", type=Path, default=None)
    args = parser.parse_args()

    out = run_pipeline(
        project_root=args.root.resolve(),
        skip_raw=args.skip_raw,
        skip_charts=args.skip_charts,
        chunk_size=args.chunk_size,
        dashboard_output=args.dashboard_output.resolve() if args.dashboard_output else None,
    )
    print(
        f"Hoàn tất pipeline! JSON: {out['dashboard_json']} "
        f"({out['dashboard_json'].stat().st_size / 1024:.2f} KiB) | Biểu đồ: {out['charts_count']}"
    )


if __name__ == "__main__":
    main()

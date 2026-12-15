"""Sinh toàn bộ 7 biểu đồ phân tích và suy luận thống kê chuẩn xuất bản bằng Matplotlib.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

if "matplotlib.pyplot" not in sys.modules:
    matplotlib.use("Agg")

import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scr.eda import EDA_ORDER, run_eda
from scr.statistics import compute_investigator_inference, compute_time_series_loess

EDA_COLORS = {"Legitimate": "#245A8D", "Fraud": "#C07916"}


def apply_report_rcparams() -> None:
    """Áp dụng chuẩn đồ họa báo cáo Tufte (ẩn viền trên/phải, lưới mảnh)."""
    plt.rcParams.update(
        {
            "font.sans-serif": "DejaVu Sans",
            "axes.edgecolor": "#64748B",
            "axes.linewidth": 0.8,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "grid.color": "#E2E8F0",
            "grid.linestyle": ":",
            "grid.linewidth": 0.6,
            "figure.autolayout": True,
        }
    )


def apply_eda_rcparams() -> None:
    """Áp dụng chuẩn đồ họa cho 4 biểu đồ EDA bổ sung toàn tập."""
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10,
            "axes.titlesize": 12,
            "axes.labelsize": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#8A929B",
            "axes.linewidth": 0.7,
            "grid.color": "#E3E7EB",
            "grid.linewidth": 0.6,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
            "figure.autolayout": False,
        }
    )


def format_money_axis(ax: plt.Axes, which: str = "x") -> None:
    """Thiết lập thang log10 và định dạng nhãn số tiền dễ đọc."""
    axis = ax.xaxis if which == "x" else ax.yaxis
    (ax.set_xscale if which == "x" else ax.set_yscale)("log")
    axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
    axis.set_minor_formatter(plt.NullFormatter())


def save_eda_figure(fig: plt.Figure, out_path: Path, title: str, note: str) -> Path:
    """Thêm tiêu đề, chú thích nguồn và lưu PNG EDA rồi giải phóng figure."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.suptitle(title, x=0.07, ha="left", y=0.99, fontsize=16, fontweight="bold", color="#182C3D")
    fig.text(0.07, 0.025, note, fontsize=9, color="#485662", va="bottom")
    fig.subplots_adjust(left=0.07, right=0.98, top=0.82, bottom=0.19, wspace=0.32)
    fig.savefig(out_path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    return out_path


def plot_timeseries_loess_ribbon(
    daily_summary: pd.DataFrame,
    weekly_cycle: pd.DataFrame,
    baseline_rate_pct: float,
    output_path: Path | str,
    frac: float = 0.15,
) -> Path:
    """Vẽ biểu đồ chuỗi thời gian LOESS kèm dải băng bất định 95% và chu kỳ 7 ngày."""
    apply_report_rcparams()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11.5, 7.8), gridspec_kw={"height_ratios": [2.2, 1]})
    ax1.plot(
        daily_summary["TransactionDayIndex"],
        daily_summary["fraud_rate_pct"],
        color="#94A3B8",
        linestyle=":",
        linewidth=1.1,
        alpha=0.75,
        label="Tỷ lệ thực nghiệm theo ngày (Dữ liệu quan sát)",
    )
    ax1.plot(
        daily_summary["TransactionDayIndex"],
        daily_summary["loess_trend"],
        color="#DC2626",
        linestyle="-",
        linewidth=2.4,
        label=f"Xu hướng làm mượt LOESS (frac={frac})",
    )
    ax1.fill_between(
        daily_summary["TransactionDayIndex"],
        daily_summary["loess_ci_lower"],
        daily_summary["loess_ci_upper"],
        color="#FEE2E2",
        alpha=0.6,
        label="Dải băng bất định 95% (LOESS Uncertainty Ribbon)",
    )
    ax1.axhline(
        baseline_rate_pct,
        color="#0F172A",
        linestyle="--",
        linewidth=1.2,
        label=f"Mức nền hệ thống ({baseline_rate_pct:.2f}%)",
    )
    ax1.set_title(
        "Biểu đồ 1.1: Chuỗi thời gian Tỷ lệ gian lận theo Ngày tương đối kết hợp Đường xu hướng LOESS\n"
        "[User Story: Manager — Nhận diện chu kỳ bùng phát dài hạn thoát khỏi nhiễu ngắn hạn]",
        fontsize=11,
        fontweight="bold",
        loc="left",
        color="#0F172A",
    )
    ax1.set_ylabel("Tỷ lệ gian lận (%)", fontsize=10)
    ax1.set_xlabel("Chỉ số ngày tương đối (TransactionDayIndex = TransactionDT // 86400)", fontsize=10)
    ax1.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=8.5, ncol=2)
    ax1.grid(True, axis="y")

    ax2.plot(
        weekly_cycle["DayOfWeekIndex"],
        weekly_cycle["fraud_rate_pct"],
        color="#1E3A8A",
        linestyle="-",
        marker="s",
        markersize=6,
        linewidth=1.8,
        label="Tỷ lệ gian lận theo chu kỳ 7 ngày",
    )
    ax2.axhline(baseline_rate_pct, color="#0F172A", linestyle="--", linewidth=1.0, alpha=0.7)
    ax2.set_title(
        "Biểu đồ 1.2: Chu kỳ tuần hoàn 7 ngày tương đối (DayOfWeekIndex = DayIndex % 7)\n"
        "[User Story: Manager — Phát hiện nhịp rủi ro định kỳ theo tuần tương đối]",
        fontsize=10.5,
        fontweight="bold",
        loc="left",
        color="#0F172A",
    )
    ax2.set_xlabel("Chỉ số ngày trong chu kỳ tuần tương đối (0 – 6)", fontsize=10)
    ax2.set_ylabel("Tỷ lệ fraud (%)", fontsize=10)
    ax2.set_xticks(range(7))
    ax2.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=8.5)
    ax2.grid(True, axis="y")

    plt.tight_layout()
    plt.savefig(out, dpi=300)
    plt.close(fig)
    return out


def plot_wilson_ci(
    grouped_ci: pd.DataFrame,
    baseline_rate_pct: float,
    output_path: Path | str,
) -> Path:
    """Vẽ khoảng tin cậy Wilson Score 95% theo ProductCD và HasIdentity."""
    apply_report_rcparams()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(10, 5.2))
    products = sorted(grouped_ci["ProductCD"].unique())
    x_pos = np.arange(len(products))
    width = 0.22

    no_id = grouped_ci[grouped_ci["HasIdentity"] == False].set_index("ProductCD").reindex(products)
    yes_id = grouped_ci[grouped_ci["HasIdentity"] == True].set_index("ProductCD").reindex(products)

    ax.errorbar(
        x_pos - width / 2,
        no_id["fraud_rate"] * 100,
        yerr=[no_id["err_lower"] * 100, no_id["err_upper"] * 100],
        fmt="s",
        color="#D97706",
        ecolor="#D97706",
        elinewidth=2,
        capsize=4,
        capthick=1.2,
        markersize=6,
        label="Không có Identity [Thiếu] (95% Wilson CI)",
    )
    ax.errorbar(
        x_pos + width / 2,
        yes_id["fraud_rate"] * 100,
        yerr=[yes_id["err_lower"] * 100, yes_id["err_upper"] * 100],
        fmt="o",
        color="#1E3A8A",
        ecolor="#1E3A8A",
        elinewidth=2,
        capsize=4,
        capthick=1.2,
        markersize=6,
        label="Có Identity [Đầy đủ] (95% Wilson CI)",
    )
    ax.axhline(
        baseline_rate_pct,
        color="#64748B",
        linestyle=":",
        linewidth=1.3,
        label=f"Mức nền hệ thống ({baseline_rate_pct:.2f}%)",
    )
    ax.set_xticks(x_pos)
    ax.set_xticklabels(products, fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Tỷ lệ gian lận ước lượng (%)", fontsize=10)
    ax.set_xlabel("Mã dòng sản phẩm (ProductCD)", fontsize=10)
    ax.set_title(
        "Biểu đồ 2: Khoảng tin cậy 95% Wilson Score cho Tỷ lệ Gian lận theo ProductCD và Identity\n"
        "[User Story: Manager & Investigator — Phân định rõ ràng sự khác biệt có ý nghĩa thống kê]",
        fontsize=11,
        fontweight="bold",
        loc="left",
        color="#0F172A",
    )
    ax.legend(frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=9)
    ax.grid(True, axis="y")
    plt.tight_layout()
    plt.savefig(out, dpi=300)
    plt.close(fig)
    return out


def plot_loess_identity_stratified(
    loess_curves: dict,
    baseline_rate_pct: float,
    output_path: Path | str,
) -> Path:
    """Vẽ đường hồi quy phi tuyến LOESS giữa số tiền và rủi ro phân tầng theo Identity."""
    apply_report_rcparams()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(10.5, 5.5))
    ax.plot(
        loess_curves["no_identity"]["raw_amt"],
        loess_curves["no_identity"]["smoothed_risk"] * 100,
        color="#DC2626",
        linestyle="-",
        linewidth=2.5,
        label="Không có Identity (Thiếu) — Đường mượt LOESS",
    )
    ax.plot(
        loess_curves["has_identity"]["raw_amt"],
        loess_curves["has_identity"]["smoothed_risk"] * 100,
        color="#1E3A8A",
        linestyle="--",
        linewidth=2.2,
        label="Có Identity (Đầy đủ) — Đường mượt LOESS",
    )
    ax.axhline(
        baseline_rate_pct,
        color="#0F172A",
        linestyle=":",
        linewidth=1.2,
        label=f"Mức nền hệ thống ({baseline_rate_pct:.2f}%)",
    )
    ax.axvspan(200, 1200, color="#FEE2E2", alpha=0.5, label="Vùng số tiền nhạy cảm cao ($200 – $1,200)")
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(lambda y, _: f"${int(y):,}"))
    ax.set_xlabel("Số tiền giao dịch TransactionAmt (USD, thang Logarithm)", fontsize=10)
    ax.set_ylabel("Xác suất gian lận làm mượt (%)", fontsize=10)
    ax.set_title(
        "Biểu đồ 3: Hồi quy cục bộ LOESS khảo sát Quan hệ Phi tuyến giữa Số tiền và Rủi ro phân tầng theo Identity\n"
        "[User Story: Investigator — Căn cứ thực nghiệm thiết lập ngưỡng cảnh báo giao dịch]",
        fontsize=11,
        fontweight="bold",
        loc="left",
        color="#0F172A",
    )
    ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=9)
    ax.grid(True, which="both", axis="x", alpha=0.25)
    ax.grid(True, axis="y")
    plt.tight_layout()
    plt.savefig(out, dpi=300)
    plt.close(fig)
    return out


def plot_amount_distribution(eda_df: pd.DataFrame, output_path: Path | str) -> Path:
    """Vẽ Histogram log10 + Boxplot phân phối số tiền toàn tập dữ liệu."""
    apply_eda_rcparams()
    n_rows = len(eda_df)
    amount = eda_df["TransactionAmt"]
    q1, med, q3 = amount.quantile([0.25, 0.5, 0.75])
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    outlier = amount.lt(lo) | amount.gt(hi)
    bins = np.geomspace(amount.min(), amount.max(), 56)
    bins[-1] = np.nextafter(amount.max(), np.inf)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.2), gridspec_kw={"width_ratios": [1.35, 1]})
    ax1.hist(
        amount,
        bins=bins,
        weights=np.full(n_rows, 100 / n_rows),
        color=EDA_COLORS["Legitimate"],
        edgecolor="white",
        linewidth=0.35,
    )
    format_money_axis(ax1)
    ax1.axvline(med, color="#182C3D", ls="--", lw=1.4, label=f"Median = {med:,.2f}")
    ax1.axvline(amount.mean(), color=EDA_COLORS["Fraud"], ls=":", lw=1.8, label=f"Mean = {amount.mean():,.2f}")
    ax1.set(xlabel="Số tiền giao dịch (trục log10)", ylabel="Tỷ trọng mỗi khoảng (%)", title="Histogram · toàn bộ giao dịch")
    ax1.legend(frameon=False, fontsize=9)
    ax1.grid(axis="y")
    ax1.set_axisbelow(True)

    ax2.boxplot(
        [amount.to_numpy()],
        vert=False,
        widths=0.38,
        patch_artist=True,
        tick_labels=["Toàn bộ"],
        whis=1.5,
        showfliers=True,
        boxprops={"facecolor": "#DCE7F0", "edgecolor": "#245A8D"},
        medianprops={"color": "#182C3D", "linewidth": 2},
        flierprops={"marker": ".", "markersize": 2, "alpha": 0.16, "markeredgecolor": "#C07916"},
    )
    format_money_axis(ax2)
    ax2.set(xlabel="Số tiền giao dịch (trục log10)", title="Boxplot · giữ các điểm ngoài 1,5 IQR")
    ax2.grid(axis="x")
    ax2.set_axisbelow(True)
    ax2.text(
        0.02,
        0.98,
        f"Q1 = {q1:,.2f}  |  Q3 = {q3:,.2f}\n"
        f"Hàng rào trên = {hi:,.2f}\n"
        f"Ngoài hàng rào: {outlier.sum():,} ({outlier.mean():.2%})",
        transform=ax2.transAxes,
        va="top",
        fontsize=9,
    )
    return save_eda_figure(
        fig,
        Path(output_path),
        "1. Phân phối số tiền giao dịch",
        f"Nguồn: fraud_train_clean.parquet · n = {n_rows:,} · Toàn bộ số tiền dương; không lấy mẫu hoặc bỏ outlier.\n"
        "Điểm ngoài 1,5 IQR là cờ thống kê, không phải nhãn gian lận.",
    )


def plot_fraud_vs_legitimate(
    eda_df: pd.DataFrame,
    group_stats: pd.DataFrame,
    output_path: Path | str,
) -> Path:
    """Vẽ so sánh quy mô lớp, histogram chuẩn hóa theo lớp và boxplot Fraud vs Legitimate."""
    apply_eda_rcparams()
    n_rows = len(eda_df)
    amount = eda_df["TransactionAmt"]
    bins = np.geomspace(amount.min(), amount.max(), 56)
    bins[-1] = np.nextafter(amount.max(), np.inf)

    fig, axes = plt.subplots(1, 3, figsize=(15, 5.5), gridspec_kw={"width_ratios": [0.85, 1.35, 1.05]})
    counts = group_stats.set_index("Nhom").loc[EDA_ORDER, "n"]
    bars = axes[0].bar(EDA_ORDER, counts, color=[EDA_COLORS[k] for k in EDA_ORDER], width=0.6)
    axes[0].set_ylim(0, counts.max() * 1.2)
    for b, count in zip(bars, counts):
        axes[0].text(
            b.get_x() + b.get_width() / 2,
            count + counts.max() * 0.025,
            f"{count:,.0f}\n({count / n_rows:.2%})",
            ha="center",
            fontsize=9,
        )
    axes[0].yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:,.0f}k"))
    axes[0].set(title="Quy mô hai lớp", ylabel="Số giao dịch")

    for label, style in zip(EDA_ORDER, ["-", "--"]):
        values = eda_df.loc[eda_df["Nhom"].eq(label), "TransactionAmt"]
        axes[1].hist(
            values,
            bins=bins,
            weights=np.full(len(values), 100 / len(values)),
            histtype="step",
            linewidth=1.9,
            color=EDA_COLORS[label],
            linestyle=style,
            label=label,
        )
    format_money_axis(axes[1])
    axes[1].legend(frameon=False)
    axes[1].set(title="Hình dạng phân phối theo lớp", xlabel="Số tiền (trục log10)", ylabel="Tỷ trọng trong từng lớp (%)")

    bp = axes[2].boxplot(
        [eda_df.loc[eda_df["Nhom"].eq(k), "TransactionAmt"].to_numpy() for k in EDA_ORDER],
        vert=False,
        tick_labels=EDA_ORDER,
        widths=0.5,
        patch_artist=True,
        showfliers=True,
        medianprops={"color": "#182C3D", "linewidth": 1.8},
        flierprops={"marker": ".", "markersize": 1.7, "alpha": 0.10, "markeredgecolor": "#667682"},
    )
    for patch, label in zip(bp["boxes"], EDA_ORDER):
        patch.set_facecolor(EDA_COLORS[label])
        patch.set_alpha(0.5)
    format_money_axis(axes[2])
    axes[2].set(title="Median và độ phân tán", xlabel="Số tiền (trục log10)")
    for ax in axes:
        ax.grid(axis="y" if ax is not axes[2] else "x")
        ax.set_axisbelow(True)

    return save_eda_figure(
        fig,
        Path(output_path),
        "2. So sánh fraud và legitimate",
        f"Nguồn: toàn bộ {n_rows:,} giao dịch · Histogram chuẩn hóa theo lớp, không theo tổng dữ liệu.\n"
        "Boxplot tính trên số tiền gốc, hiển thị log10 và giữ outlier; màu kết hợp nét liền / nét đứt.",
    )


def plot_missing_values(
    missing_df: pd.DataFrame,
    n_rows: int,
    n_cols: int,
    output_path: Path | str,
) -> Path:
    """Vẽ biểu đồ 15 cột thiếu nhiều nhất (null vs nhãn) và 10 cột chênh lệch lớp lớn nhất."""
    apply_eda_rcparams()
    top_missing = missing_df.sort_values(["missing_information_pct", "column"], ascending=[False, True]).head(15).iloc[::-1]
    gap_missing = (
        missing_df.assign(abs_gap=missing_df["delta_fraud_minus_legit_pp"].abs())
        .sort_values(["abs_gap", "column"], ascending=[False, True])
        .head(10)
        .sort_values("delta_fraud_minus_legit_pp")
    )

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 8))
    ax1.barh(top_missing["column"], top_missing["null_pct"], color="#245A8D", label="Null trong Parquet")
    ax1.barh(
        top_missing["column"],
        top_missing["missing_label_pct"],
        left=top_missing["null_pct"],
        color="#C07916",
        hatch="///",
        label="Nhãn thay missing",
    )
    for i, v in enumerate(top_missing["missing_information_pct"]):
        ax1.text(v + 0.7, i, f"{v:.1f}%", va="center", fontsize=9)
    ax1.set(xlim=(0, 105), xlabel="Tỷ lệ trên toàn bộ giao dịch (%)", title="15 cột thiếu thông tin nhiều nhất")
    ax1.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.01), fontsize=9, ncol=2)

    y = np.arange(len(gap_missing))
    ax2.hlines(y, gap_missing["legitimate_missing_pct"], gap_missing["fraud_missing_pct"], color="#A6AFB6", lw=1.6)
    ax2.scatter(
        gap_missing["legitimate_missing_pct"],
        y,
        color=EDA_COLORS["Legitimate"],
        marker="o",
        s=38,
        label="Legitimate",
        zorder=3,
    )
    ax2.scatter(
        gap_missing["fraud_missing_pct"],
        y,
        color=EDA_COLORS["Fraud"],
        marker="s",
        s=38,
        label="Fraud",
        zorder=3,
    )
    ax2.set_yticks(y, labels=gap_missing["column"])
    ax2.set(xlim=(-2, 102), xlabel="Tỷ lệ thiếu trong từng lớp (%)", title="10 cột chênh lệch tỷ lệ thiếu lớn nhất")
    ax2.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.01), fontsize=9, ncol=2)

    for ax in (ax1, ax2):
        ax.grid(axis="x")
        ax.set_axisbelow(True)
        ax.set_title(ax.get_title(), pad=40)

    return save_eda_figure(
        fig,
        Path(output_path),
        "3. Missing values: null và thông tin chưa biết",
        f"Nguồn: toàn bộ {n_rows:,} dòng × {n_cols} cột gốc; loại 3 cột dẫn xuất khỏi mẫu số.\n"
        "Thiếu thông tin = null hoặc nhãn quy ước; đồ thị phải chọn cột theo độ lớn chênh lệch, không theo kiểm định.",
    )


def plot_product_dispersion(
    eda_df: pd.DataFrame,
    product_stats: pd.DataFrame,
    output_path: Path | str,
) -> Path:
    """Vẽ Boxplot phân phối số tiền và biểu đồ chấm IQR theo ProductCD x nhãn."""
    apply_eda_rcparams()
    products = sorted(eda_df["ProductCD"].unique())
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 7.3), gridspec_kw={"width_ratios": [1.3, 1]})
    offsets = {"Legitimate": -0.17, "Fraud": 0.17}

    for label in EDA_ORDER:
        arrays = [
            eda_df.loc[eda_df["ProductCD"].eq(p) & eda_df["Nhom"].eq(label), "TransactionAmt"].to_numpy()
            for p in products
        ]
        positions = np.arange(len(products)) + offsets[label]
        bp = ax1.boxplot(
            arrays,
            positions=positions,
            vert=False,
            widths=0.27,
            patch_artist=True,
            manage_ticks=False,
            showfliers=True,
            medianprops={"color": "#182C3D", "linewidth": 1.4},
            flierprops={"marker": ".", "markersize": 1.5, "alpha": 0.10, "markeredgecolor": EDA_COLORS[label]},
            whiskerprops={"color": EDA_COLORS[label]},
            capprops={"color": EDA_COLORS[label]},
        )
        for box in bp["boxes"]:
            box.set_facecolor(EDA_COLORS[label])
            box.set_alpha(0.45)
            if label == "Fraud":
                box.set_hatch("///")

        sub = product_stats[product_stats["Nhom"].eq(label)].set_index("ProductCD").reindex(products)
        ax2.scatter(
            sub["iqr"],
            positions,
            color=EDA_COLORS[label],
            marker="o" if label == "Legitimate" else "s",
            s=48,
            label=label,
            zorder=3,
        )
        for pos, val in zip(positions, sub["iqr"]):
            ax2.annotate(f"{val:,.1f}", (val, pos), xytext=(7, 0), textcoords="offset points", va="center", fontsize=9)

    format_money_axis(ax1)
    ax1.set(xlabel="Số tiền giao dịch (trục log10)", title="Phân phối số tiền theo ProductCD × nhãn", ylabel="ProductCD")
    ax2.set(
        xlim=(0, product_stats["iqr"].max() * 1.25),
        xlabel="IQR = Q3 − Q1 (đơn vị số tiền gốc)",
        title="Độ phân tán của 50% giao dịch giữa",
    )
    ax2.legend(frameon=False, loc="lower right")
    for ax in (ax1, ax2):
        ax.set_yticks(range(len(products)), labels=products)
        ax.grid(axis="x")
        ax.set_axisbelow(True)

    return save_eda_figure(
        fig,
        Path(output_path),
        "4. Biến thiên số tiền giữa các nhóm",
        "Nguồn: toàn bộ giao dịch trong từng ProductCD × nhãn; số dòng mỗi nhóm có trong bảng thống kê.\n"
        "Fraud: ô có gạch / marker vuông; Legitimate: ô đặc / marker tròn. Các điểm ngoài 1,5 IQR được giữ.",
    )


def run_visualization(
    processed_dir: Path | str,
    charts_dir: Path | str,
    eda_output_dir: Path | str,
    eda_results: dict | None = None,
    ts_results: dict | None = None,
    inv_results: dict | None = None,
) -> list[Path]:
    """Sinh toàn bộ biểu đồ Giai đoạn 4 (3 biểu đồ suy luận + 4 biểu đồ EDA bổ sung)."""
    proc = Path(processed_dir)
    out_charts = Path(charts_dir)
    out_eda = Path(eda_output_dir)
    out_charts.mkdir(parents=True, exist_ok=True)
    out_eda.mkdir(parents=True, exist_ok=True)

    if ts_results is None:
        df_mgr = pd.read_parquet(proc / "manager_subset.parquet")
        ts_results = compute_time_series_loess(df_mgr)
    if inv_results is None:
        df_inv = pd.read_parquet(proc / "investigator_subset.parquet")
        inv_results = compute_investigator_inference(df_inv)
    if eda_results is None:
        eda_results = run_eda(proc / "fraud_train_clean.parquet", out_eda)

    paths = [
        plot_timeseries_loess_ribbon(
            ts_results["daily_summary"],
            ts_results["weekly_cycle"],
            ts_results["baseline_rate_pct"],
            out_charts / "chart_1_timeseries_loess_ribbon.png",
        ),
        plot_wilson_ci(
            inv_results["grouped_ci"],
            inv_results["baseline_rate_pct"],
            out_charts / "chart_2_confidence_intervals_final.png",
        ),
        plot_loess_identity_stratified(
            inv_results["loess_curves"],
            inv_results["baseline_rate_pct"],
            out_charts / "chart_3_loess_identity_stratified.png",
        ),
        plot_amount_distribution(eda_results["eda_df"], out_eda / "01_phan_phoi_so_tien.png"),
        plot_fraud_vs_legitimate(
            eda_results["eda_df"],
            eda_results["group_stats"],
            out_eda / "02_so_sanh_fraud_legitimate.png",
        ),
        plot_missing_values(
            eda_results["missing"]["missing_df"],
            len(eda_results["eda_df"]),
            eda_results["missing"]["n_original_cols"],
            out_eda / "03_missing_values.png",
        ),
        plot_product_dispersion(
            eda_results["eda_df"],
            eda_results["product_stats"],
            out_eda / "04_do_phan_tan_theo_nhom.png",
        ),
    ]
    return paths


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Xuất toàn bộ 7 biểu đồ PNG cho Giai đoạn 4")
    parser.add_argument("--processed-dir", type=Path, default=project_root / "data" / "processed")
    parser.add_argument("--charts-dir", type=Path, default=project_root / "reports" / "charts")
    parser.add_argument("--eda-dir", type=Path, default=project_root / "reports" / "eda")
    args = parser.parse_args()

    generated = run_visualization(
        processed_dir=args.processed_dir.resolve(),
        charts_dir=args.charts_dir.resolve(),
        eda_output_dir=args.eda_dir.resolve(),
    )
    print(f"Đã xuất {len(generated)} biểu đồ PNG:")
    for p in generated:
        print(f" - {p}")


if __name__ == "__main__":
    main()

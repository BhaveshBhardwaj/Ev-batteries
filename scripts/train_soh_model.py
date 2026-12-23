"""Fits the State-of-Health (SoH) regression and writes it to trained_model.hpp.

The data is four NASA PCoE cells (B0005, B0006, B0007, B0018), 15 charge cycles in total. The
features are the size and the position of the dQ/dV peak, compared with cycle 10 of the same cell.

The reported errors are for cells that the model did not see: each cell is predicted by a model
fitted on the other three.
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import r2_score

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "reference" / "nasa"
HEADER = ROOT / "include" / "ev" / "battery" / "estimation" / "trained_model.hpp"

CELLS = ["B0005", "B0006", "B0007", "B0018"]
BASE_CYCLE = 10
CYCLES = [10, 50, 100, 150]
RATED_CAPACITY_AH = 2.0


def extract_features_from_csv(csv_path):
    """Peak area, height and voltage of the dQ/dV curve, or None if there is too little charging."""
    df = pd.read_csv(csv_path)
    col_map = {}
    for c in df.columns:
        cl = c.lower()
        if "time" in cl: col_map["t"] = c
        elif "volt" in cl: col_map["v"] = c
        elif "curr" in cl: col_map["i"] = c

    if "v" not in col_map or "i" not in col_map or "t" not in col_map:
        return None

    t = df[col_map["t"]].values
    v = df[col_map["v"]].values
    i = df[col_map["i"]].values

    # Filter CC charge segment
    cc_mask = (i > 0.8)
    if np.sum(cc_mask) < 25:
        return None

    t_cc = t[cc_mask]
    v_cc = v[cc_mask]
    i_cc = i[cc_mask]

    sort_idx = np.argsort(v_cc)
    v_s = v_cc[sort_idx]
    t_s = t_cc[sort_idx]
    i_s = i_cc[sort_idx]

    v_unique, uniq_idx = np.unique(np.round(v_s, 4), return_index=True)
    if len(v_unique) < 20:
        return None
    t_unique = t_s[uniq_idx]
    i_unique = i_s[uniq_idx]

    dt = np.diff(t_unique, prepend=t_unique[0])
    dt[dt < 0] = 0
    dt[dt > 60] = 1.0
    q = np.cumsum(i_unique * dt) / 3600.0

    v_grid = np.linspace(v_unique.min() + 0.02, v_unique.max() - 0.02, 100)
    q_interp = np.interp(v_grid, v_unique, q)

    dq = np.gradient(q_interp)
    dv = np.gradient(v_grid)
    dq_dv = dq / np.maximum(dv, 1e-4)

    peak_idx = np.argmax(dq_dv)
    v_peak = v_grid[peak_idx]
    h_peak = dq_dv[peak_idx]
    area_peak = np.sum((dq_dv[1:] + dq_dv[:-1]) / 2 * dv[1:])

    return np.array([area_peak, h_peak, v_peak])


def load_dataset():
    """Features, SoH in percent, and the cell of each cycle."""
    features, soh, cells = [], [], []
    for cell in CELLS:
        fade = pd.read_csv(DATA_DIR / f"{cell}_capacity_fade.csv")
        base = extract_features_from_csv(DATA_DIR / f"{cell}_charge_cycle_{BASE_CYCLE:03d}.csv")
        for cycle in CYCLES:
            path = DATA_DIR / f"{cell}_charge_cycle_{cycle:03d}.csv"
            peak = extract_features_from_csv(path) if path.exists() else None
            if peak is None:
                continue
            nearest = (fade["discharge_cycle"] - cycle).abs().idxmin()
            features.append([
                np.clip(peak[0] / base[0], 0.35, 1.05),
                np.clip(peak[1] / base[1], 0.35, 1.05),
                np.clip(peak[2] - base[2], 0.0, 0.15),
            ])
            soh.append(fade["capacity_ah"][nearest] / RATED_CAPACITY_AH * 100.0)
            cells.append(cell)
    return np.array(features), np.array(soh), np.array(cells)


def fit(features, soh):
    mean, scale = features.mean(axis=0), features.std(axis=0)
    model = Ridge(alpha=0.5).fit((features - mean) / scale, soh)
    return mean, scale, model.coef_, model.intercept_


def predict(weights, features):
    mean, scale, coefficients, intercept = weights
    return intercept + (features - mean) / scale @ coefficients


def predict_unseen_cells(features, soh, cells):
    predictions = np.empty_like(soh)
    for cell in np.unique(cells):
        test = cells == cell
        predictions[test] = predict(fit(features[~test], soh[~test]), features[test])
    return predictions


def render_header(weights, soh, predictions):
    errors = np.sort(np.abs(soh - predictions))
    mean, scale, coefficients, intercept = weights

    def join(values, digits):
        return ", ".join(f"{value:.{digits}f}" for value in values)

    return f"""#pragma once

/// @file trained_model.hpp
/// @brief State-of-Health regression. Written by scripts/train_soh_model.py, do not edit.
///
/// Fitted on {len(soh)} charge cycles of 4 NASA PCoE cells (18650, 2 Ah). Errors on cells left out of the
/// fit: MAE {errors.mean():.2f}, largest {errors[-1]:.2f} percentage points, R^2 {r2_score(soh, predictions):.2f}. Not validated on LFP cells or packs.

#include <algorithm>
#include <array>
#include <cstddef>

namespace ev::battery::estimation {{

struct ModelWeights {{
    static constexpr std::array<double, 3> feature_means = {{{join(mean, 6)}}};
    static constexpr std::array<double, 3> feature_scales = {{{join(scale, 6)}}};
    static constexpr std::array<double, 3> coefficients = {{{join(coefficients, 6)}}};
    static constexpr double intercept = {intercept:.6f};
}};

/**
 * @brief Predicts State-of-Health from the dQ/dV peak.
 *
 * @param r_area Peak area ratio (A / A_0)
 * @param r_height Peak height ratio (h / h_0)
 * @param v_shift Peak potential shift in V (V_p - V_{{p0}})
 * @return Estimated SoH in percentage [10.0, 100.0]
 */
[[nodiscard]] inline double predictSoHPct(double r_area, double r_height, double v_shift) noexcept {{
    const std::array<double, 3> x = {{
        std::clamp(r_area, 0.20, 1.10),
        std::clamp(r_height, 0.20, 1.10),
        std::clamp(v_shift, 0.0, 0.25)
    }};
    double y = ModelWeights::intercept;
    for (std::size_t i = 0; i < x.size(); ++i) {{
        y += ModelWeights::coefficients[i] * (x[i] - ModelWeights::feature_means[i]) / ModelWeights::feature_scales[i];
    }}
    return std::clamp(y, 10.0, 100.0);
}}

/// Sorted absolute errors on cells that were left out of the fit, in percentage points.
inline constexpr std::array<double, {len(errors)}> kHeldOutResiduals = {{
    {join(errors, 4)}
}};

}} // namespace ev::battery::estimation
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if trained_model.hpp is out of date")
    args = parser.parse_args()

    features, soh, cells = load_dataset()
    predictions = predict_unseen_cells(features, soh, cells)
    errors = np.abs(soh - predictions)
    print(f"{len(soh)} cycles of {len(CELLS)} cells. On cells left out of the fit:")
    print(f"MAE {errors.mean():.2f}, largest {errors.max():.2f}, R2 {r2_score(soh, predictions):.3f}")
    print(f"MAE when always guessing the mean: {np.abs(soh - soh.mean()).mean():.2f}")

    header = render_header(fit(features, soh), soh, predictions)
    if args.check:
        if HEADER.read_text(encoding="utf-8") != header:
            raise SystemExit(f"{HEADER.name} is out of date, run this script without --check")
    else:
        HEADER.write_text(header, encoding="utf-8", newline="\n")
        print(f"Wrote {HEADER}")


if __name__ == "__main__":
    main()

#pragma once

/// @file trained_model.hpp
/// @brief State-of-Health regression. Written by scripts/train_soh_model.py, do not edit.
///
/// Fitted on 15 charge cycles of 4 NASA PCoE cells (18650, 2 Ah). Errors on cells left out of the
/// fit: MAE 3.27, largest 7.28 percentage points, R^2 0.86. Not validated on LFP cells or packs.

#include <algorithm>
#include <array>
#include <cstddef>

namespace ev::battery::estimation {

struct ModelWeights {
    static constexpr std::array<double, 3> feature_means = {0.779922, 0.830557, 0.034410};
    static constexpr std::array<double, 3> feature_scales = {0.215320, 0.209856, 0.034468};
    static constexpr std::array<double, 3> coefficients = {5.689443, 2.943340, -2.138298};
    static constexpr double intercept = 81.213634;
};

/**
 * @brief Predicts State-of-Health from the dQ/dV peak.
 *
 * @param r_area Peak area ratio (A / A_0)
 * @param r_height Peak height ratio (h / h_0)
 * @param v_shift Peak potential shift in V (V_p - V_{p0})
 * @return Estimated SoH in percentage [10.0, 100.0]
 */
[[nodiscard]] inline double predictSoHPct(double r_area, double r_height, double v_shift) noexcept {
    const std::array<double, 3> x = {
        std::clamp(r_area, 0.20, 1.10),
        std::clamp(r_height, 0.20, 1.10),
        std::clamp(v_shift, 0.0, 0.25)
    };
    double y = ModelWeights::intercept;
    for (std::size_t i = 0; i < x.size(); ++i) {
        y += ModelWeights::coefficients[i] * (x[i] - ModelWeights::feature_means[i]) / ModelWeights::feature_scales[i];
    }
    return std::clamp(y, 10.0, 100.0);
}

/// Sorted absolute errors on cells that were left out of the fit, in percentage points.
inline constexpr std::array<double, 15> kHeldOutResiduals = {
    0.0784, 0.5017, 0.7594, 0.8503, 1.4717, 1.8809, 2.5322, 2.7378, 3.4410, 4.1413, 4.5438, 6.0411, 6.0430, 6.6787, 7.2810
};

} // namespace ev::battery::estimation

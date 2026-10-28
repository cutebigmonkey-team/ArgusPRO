#pragma once

#include <emscripten/val.h>
#include <string>
#include <vector>

namespace argus::components {

struct ChartSlice
{
    std::string label;
    double value = 0;
    std::string color;  // CSS color, e.g. "#2563eb"
};

// SVG donut (stroke-dasharray technique) + a color-key legend list to its
// right, each row showing label/value/percentage.
emscripten::val donutChart(const std::vector<ChartSlice> &slices, int size = 148);

// Horizontal progress-bar rows, one per item, scaled to the largest value
// (or `maxValue` if given) — used for "Топ тем"/"Географія постів"-style
// breakdowns.
emscripten::val barList(const std::vector<ChartSlice> &items, double maxValue = -1);

struct AreaSeries
{
    std::string label;
    std::string color;
    std::vector<double> values;  // one per xLabels entry
    bool filled = true;
};

// Recharts-style AreaChart replacement: SVG line(s)/area(s) over `xLabels`,
// light dashed gridlines, slate axis labels, and an interactive hover
// tooltip (vertical guide + per-series dot, floating value box) driven
// entirely from C++ via a mousemove listener on the plot wrapper. When
// `stacked` is true, series are drawn as a stacked area (in call order,
// matching the reference's stackId groups); otherwise each series is drawn
// independently overlaid (single-series case gets a gradient fill).
emscripten::val areaChart(const std::vector<std::string> &xLabels,
                           const std::vector<AreaSeries> &series, bool stacked = false,
                           int height = 260);

}  // namespace argus::components

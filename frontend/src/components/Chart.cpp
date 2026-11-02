#include "Chart.h"

#include "components/QueryState.h"
#include "core/Dom.h"

#include <algorithm>
#include <cmath>
#include <cstdio>

using emscripten::val;

namespace argus::components {

namespace {

std::string fmtNum(double v)
{
    char buf[32];
    if (std::abs(v - std::round(v)) < 0.001)
    {
        std::snprintf(buf, sizeof(buf), "%.0f", v);
    }
    else
    {
        std::snprintf(buf, sizeof(buf), "%.1f", v);
    }
    return std::string(buf);
}

std::string fmtPercent(double v)
{
    char buf[16];
    std::snprintf(buf, sizeof(buf), "%.0f%%", v);
    return std::string(buf);
}

std::string fmtAxisValue(double v)
{
    if (v >= 1000.0)
    {
        char buf[24];
        const double k = v / 1000.0;
        if (std::abs(k - std::round(k)) < 0.05)
            std::snprintf(buf, sizeof(buf), "%.0fK", k);
        else
            std::snprintf(buf, sizeof(buf), "%.1fK", k);
        return std::string(buf);
    }
    return fmtNum(v);
}

int g_areaChartGradientSeq = 0;

}  // namespace

val donutChart(const std::vector<ChartSlice> &slices, int size)
{
    val wrap = dom::createEl("div", "donut-chart");

    double total = 0;
    for (const auto &s : slices) total += s.value;

    const double strokeWidth = 18.0;
    const double r = size / 2.0 - strokeWidth / 2.0;
    const double circumference = 2.0 * 3.14159265358979323846 * r;

    std::string svg =
        "<svg viewBox=\"0 0 " + std::to_string(size) + " " + std::to_string(size) +
        "\" width=\"" + std::to_string(size) + "\" height=\"" + std::to_string(size) + "\">";
    svg += "<g transform=\"rotate(-90 " + std::to_string(size / 2.0) + " " + std::to_string(size / 2.0) + ")\">";

    if (total <= 0)
    {
        svg += "<circle cx=\"" + std::to_string(size / 2.0) + "\" cy=\"" + std::to_string(size / 2.0) +
               "\" r=\"" + std::to_string(r) + "\" fill=\"none\" stroke=\"#e2e8f0\" stroke-width=\"" +
               std::to_string(strokeWidth) + "\" />";
    }
    else
    {
        double cumulative = 0;
        for (const auto &s : slices)
        {
            if (s.value <= 0) continue;
            const double frac = s.value / total;
            const double dash = frac * circumference;
            char offsetBuf[32];
            std::snprintf(offsetBuf, sizeof(offsetBuf), "%.3f", -cumulative);
            svg += "<circle cx=\"" + std::to_string(size / 2.0) + "\" cy=\"" + std::to_string(size / 2.0) +
                   "\" r=\"" + std::to_string(r) + "\" fill=\"none\" stroke=\"" + s.color +
                   "\" stroke-width=\"" + std::to_string(strokeWidth) + "\" stroke-dasharray=\"" +
                   fmtNum(dash) + " " + fmtNum(circumference - dash) + "\" stroke-dashoffset=\"" +
                   offsetBuf + "\" />";
            cumulative += dash;
        }
    }
    svg += "</g></svg>";

    val svgWrap = dom::createEl("div", "donut-chart__svg");
    dom::setHtml(svgWrap, svg);
    dom::appendChild(wrap, svgWrap);

    val legend = dom::createEl("div", "donut-chart__legend");
    for (const auto &s : slices)
    {
        val row = dom::createEl("div", "donut-chart__legend-row");
        val dot = dom::createEl("span", "donut-chart__legend-dot");
        dom::setStyle(dot, "background-color", s.color);
        dom::appendChild(row, dot);
        val label = dom::createEl("span", "donut-chart__legend-label");
        dom::setText(label, s.label);
        dom::appendChild(row, label);
        val value = dom::createEl("span", "donut-chart__legend-value");
        dom::setText(value, fmtNum(s.value) + (total > 0 ? " (" + fmtPercent(s.value / total * 100.0) + ")" : ""));
        dom::appendChild(row, value);
        dom::appendChild(legend, row);
    }
    dom::appendChild(wrap, legend);

    return wrap;
}

val barList(const std::vector<ChartSlice> &items, double maxValue)
{
    val wrap = dom::createEl("div", "bar-list");

    double maxV = maxValue;
    if (maxV < 0)
    {
        for (const auto &it : items) maxV = std::max(maxV, it.value);
    }
    if (maxV <= 0) maxV = 1;

    for (const auto &it : items)
    {
        val row = dom::createEl("div", "bar-list__row");
        val label = dom::createEl("div", "bar-list__label");
        dom::setText(label, it.label);
        dom::appendChild(row, label);

        val track = dom::createEl("div", "bar-list__track");
        val fill = dom::createEl("div", "bar-list__fill");
        const double pct = std::min(100.0, std::max(0.0, it.value / maxV * 100.0));
        dom::setStyle(fill, "width", fmtNum(pct) + "%");
        dom::setStyle(fill, "background-color", it.color.empty() ? "#2563eb" : it.color);
        dom::appendChild(track, fill);
        dom::appendChild(row, track);

        val value = dom::createEl("div", "bar-list__value");
        dom::setText(value, fmtNum(it.value));
        dom::appendChild(row, value);

        dom::appendChild(wrap, row);
    }
    return wrap;
}

val areaChart(const std::vector<std::string> &xLabels, const std::vector<AreaSeries> &series,
              bool stacked, int height)
{
    val wrap = dom::createEl("div", "area-chart");

    const int W = 640;
    const int H = height;
    const double padLeft = 38, padRight = 8, padTop = 10, padBottom = 22;
    const double plotX0 = padLeft, plotTop = padTop;
    const double plotW = W - padLeft - padRight;
    const double plotH = H - padTop - padBottom;
    const int n = static_cast<int>(xLabels.size());
    const double step = n > 1 ? plotW / (n - 1) : 0;

    auto xAt = [=](int i) { return plotX0 + i * step; };

    double maxVal = 0;
    for (int i = 0; i < n; ++i)
    {
        double sum = 0;
        for (const auto &s : series)
        {
            const double v = i < static_cast<int>(s.values.size()) ? s.values[i] : 0;
            sum = stacked ? sum + v : std::max(sum, v);
        }
        maxVal = std::max(maxVal, sum);
    }
    // These charts count publications: integer ticks, with readable 1/2/5 steps.
    const double rawStep = std::max(1.0, maxVal / 4.0);
    const double magnitude = std::pow(10.0, std::floor(std::log10(rawStep)));
    const double normalized = rawStep / magnitude;
    const double tick = (normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10) * magnitude;
    maxVal = tick * 4;
    auto yAt = [=](double v) { return plotTop + plotH - (v / maxVal * plotH); };

    if (n == 0 || series.empty())
    {
        return components::emptyState("Даних поки немає", "Немає даних для побудови графіка");
    }

    std::string svg = "<svg viewBox=\"0 0 " + std::to_string(W) + " " + std::to_string(H) +
                       "\" preserveAspectRatio=\"none\" width=\"100%\" height=\"" + std::to_string(H) + "\">";

    std::string defs;
    std::vector<std::string> fillRefs(series.size());
    const bool singleGradient = !stacked && series.size() == 1 && series[0].filled;
    if (singleGradient)
    {
        const std::string gid = "areaGrad" + std::to_string(++g_areaChartGradientSeq);
        defs += "<linearGradient id=\"" + gid + "\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\">";
        defs += "<stop offset=\"0%\" stop-color=\"" + series[0].color + "\" stop-opacity=\"0.25\" />";
        defs += "<stop offset=\"100%\" stop-color=\"" + series[0].color + "\" stop-opacity=\"0\" />";
        defs += "</linearGradient>";
        fillRefs[0] = "url(#" + gid + ")";
    }
    if (!defs.empty()) svg += "<defs>" + defs + "</defs>";

    // Horizontal gridlines + Y-axis value labels (4 bands, matching the
    // reference's CartesianGrid + YAxis tick look).
    for (int g = 0; g <= 4; ++g)
    {
        const double v = maxVal * g / 4.0;
        const double y = yAt(v);
        svg += "<line x1=\"" + fmtNum(plotX0) + "\" y1=\"" + fmtNum(y) + "\" x2=\"" +
               fmtNum(plotX0 + plotW) + "\" y2=\"" + fmtNum(y) +
               "\" stroke=\"#EEF2F7\" stroke-dasharray=\"3 3\" />";
        svg += "<text x=\"" + fmtNum(plotX0 - 6) + "\" y=\"" + fmtNum(y + 3) +
               "\" text-anchor=\"end\" font-size=\"10\" fill=\"#94A3B8\">" + fmtAxisValue(v) + "</text>";
    }

    // X-axis labels — thinned out so they don't collide when there are many
    // points (still always show the first/last, matching the reference's
    // "one tick per data point" look for small datasets). The stride loop
    // alone doesn't guarantee landing on n-1 (e.g. n=366 with stride 46 last
    // hits index 322, ~6 weeks short of "today"), so the last point gets an
    // explicit label whenever the loop didn't already produce one for it.
    const int labelStride = n <= 10 ? 1 : (n + 7) / 8;
    int lastLabeledIndex = -1;
    for (int i = 0; i < n; i += labelStride)
    {
        if (i > 0 && i != n - 1 && n - 1 - i < labelStride) continue;
        svg += "<text x=\"" + fmtNum(xAt(i)) + "\" y=\"" + fmtNum(H - 6) +
               "\" text-anchor=\"" + (i == 0 ? std::string("start") : i == n - 1 ? std::string("end") : std::string("middle")) +
               "\" font-size=\"10\" fill=\"#94A3B8\">" + xLabels[i] + "</text>";
        lastLabeledIndex = i;
    }
    if (lastLabeledIndex != n - 1)
    {
        svg += "<text x=\"" + fmtNum(xAt(n - 1)) + "\" y=\"" + fmtNum(H - 6) +
               "\" text-anchor=\"end\" font-size=\"10\" fill=\"#94A3B8\">" + xLabels[n - 1] + "</text>";
    }

    // Series paths — stacked bands accumulate a running baseline; overlaid
    // (non-stacked) series each draw their own area from the zero baseline.
    std::vector<double> baseline(n, 0.0);
    for (size_t s = 0; s < series.size(); ++s)
    {
        const AreaSeries &ser = series[s];
        if (std::none_of(ser.values.begin(), ser.values.end(), [](double v) { return v > 0; })) continue;
        std::string linePath, areaPath;
        for (int i = 0; i < n; ++i)
        {
            const double v = i < static_cast<int>(ser.values.size()) ? ser.values[i] : 0;
            const double top = stacked ? baseline[i] + v : v;
            const double x = xAt(i), y = yAt(top);
            linePath += (i == 0 ? "M " : "L ") + fmtNum(x) + "," + fmtNum(y) + " ";
        }
        if (ser.filled)
        {
            areaPath = linePath;
            if (stacked)
            {
                for (int i = n - 1; i >= 0; --i)
                    areaPath += "L " + fmtNum(xAt(i)) + "," + fmtNum(yAt(baseline[i])) + " ";
            }
            else
            {
                areaPath += "L " + fmtNum(xAt(n - 1)) + "," + fmtNum(plotTop + plotH) + " L " +
                            fmtNum(xAt(0)) + "," + fmtNum(plotTop + plotH) + " ";
            }
            areaPath += "Z";
            const std::string fill = !fillRefs[s].empty() ? fillRefs[s] : ser.color;
            const double opacity = !fillRefs[s].empty() ? 1.0 : (stacked ? 0.6 : 0.15);
            svg += "<path d=\"" + areaPath + "\" fill=\"" + fill + "\" fill-opacity=\"" + fmtNum(opacity) +
                   "\" stroke=\"none\" />";
        }
        svg += "<path d=\"" + linePath + "\" fill=\"none\" stroke=\"" + ser.color +
               "\" stroke-width=\"2\" />";
        if (n == 1 && !ser.values.empty())
            svg += "<circle cx=\"" + fmtNum(xAt(0)) + "\" cy=\"" + fmtNum(yAt(stacked ? baseline[0] + ser.values[0] : ser.values[0])) +
                   "\" r=\"3\" fill=\"" + ser.color + "\" />";
        if (stacked)
            for (int i = 0; i < n; ++i) baseline[i] += (i < static_cast<int>(ser.values.size()) ? ser.values[i] : 0);
    }

    // Hover layer: transparent capture rect, a vertical guide line, and one
    // marker dot per series — all start hidden (opacity 0) and are driven by
    // the mousemove/mouseleave handlers registered below.
    svg += "<line class=\"area-chart__guide\" x1=\"0\" y1=\"" + fmtNum(plotTop) + "\" x2=\"0\" y2=\"" +
           fmtNum(plotTop + plotH) + "\" stroke=\"#94A3B8\" stroke-dasharray=\"3 3\" opacity=\"0\" />";
    for (size_t s = 0; s < series.size(); ++s)
    {
        svg += "<circle class=\"area-chart__dot\" data-series=\"" + std::to_string(s) +
               "\" cx=\"0\" cy=\"0\" r=\"3.5\" fill=\"" + series[s].color +
               "\" stroke=\"var(--bg-surface)\" stroke-width=\"1.5\" opacity=\"0\" />";
    }
    svg += "<rect class=\"area-chart__capture\" x=\"" + fmtNum(plotX0) + "\" y=\"" + fmtNum(plotTop) +
           "\" width=\"" + fmtNum(plotW) + "\" height=\"" + fmtNum(plotH) +
           "\" fill=\"transparent\" style=\"cursor:crosshair\" />";
    svg += "</svg>";

    val svgWrap = dom::createEl("div", "area-chart__svg");
    dom::setHtml(svgWrap, svg);
    dom::appendChild(wrap, svgWrap);

    val tooltip = dom::createEl("div", "area-chart__tooltip");
    val tooltipTitle = dom::createEl("div", "area-chart__tooltip-title");
    dom::appendChild(tooltip, tooltipTitle);
    val tooltipRows = dom::createEl("div", "area-chart__tooltip-rows");
    dom::appendChild(tooltip, tooltipRows);
    dom::appendChild(wrap, tooltip);

    val capture = dom::query(svgWrap, ".area-chart__capture");
    val guide = dom::query(svgWrap, ".area-chart__guide");
    std::vector<val> dots;
    for (size_t s = 0; s < series.size(); ++s)
        dots.push_back(dom::query(svgWrap, ".area-chart__dot[data-series=\"" + std::to_string(s) + "\"]"));

    if (!capture.isNull() && !capture.isUndefined())
    {
        auto updateAt = [=](double clientX) mutable {
            val rect = capture.call<val>("getBoundingClientRect");
            const double left = rect["left"].as<double>();
            const double width = rect["width"].as<double>();
            if (width <= 0) return;
            double frac = (clientX - left) / width;
            frac = std::min(1.0, std::max(0.0, frac));
            int idx = n > 1 ? static_cast<int>(std::round(frac * (n - 1))) : 0;
            idx = std::min(n - 1, std::max(0, idx));

            const double x = xAt(idx);
            dom::setAttr(guide, "x1", fmtNum(x));
            dom::setAttr(guide, "x2", fmtNum(x));
            dom::setStyle(guide, "opacity", "1");

            dom::empty(tooltipRows);
            double base = 0;
            for (size_t s = 0; s < series.size(); ++s)
            {
                const double v = idx < static_cast<int>(series[s].values.size()) ? series[s].values[idx] : 0;
                const double top = stacked ? base + v : v;
                dom::setAttr(dots[s], "cx", fmtNum(x));
                dom::setAttr(dots[s], "cy", fmtNum(yAt(top)));
                dom::setStyle(dots[s], "opacity", "1");
                if (stacked) base += v;

                val row = dom::createEl("div", "area-chart__tooltip-row");
                val dot = dom::createEl("span", "area-chart__tooltip-dot");
                dom::setStyle(dot, "background-color", series[s].color);
                dom::appendChild(row, dot);
                val label = dom::createEl("span", "area-chart__tooltip-label");
                dom::setText(label, series[s].label);
                dom::appendChild(row, label);
                val valueEl = dom::createEl("span", "area-chart__tooltip-value");
                dom::setText(valueEl, fmtNum(v));
                dom::appendChild(row, valueEl);
                dom::appendChild(tooltipRows, row);
            }
            dom::setText(tooltipTitle, xLabels[idx]);
            dom::setStyle(tooltip, "opacity", "1");

            val wrapRect = svgWrap.call<val>("getBoundingClientRect");
            double leftPx = clientX - wrapRect["left"].as<double>() + 14;
            const double wrapWidth = wrapRect["width"].as<double>();
            if (leftPx > wrapWidth - 150) leftPx = clientX - wrapRect["left"].as<double>() - 154;
            dom::setStyle(tooltip, "left", fmtNum(std::max(0.0, leftPx)) + "px");
            dom::setStyle(tooltip, "top", "6px");
        };

        dom::on(capture, "mousemove", [=](val event) mutable { updateAt(event["clientX"].as<double>()); });
        dom::on(capture, "mouseleave", [=](val) mutable {
            dom::setStyle(guide, "opacity", "0");
            for (auto &d : dots) dom::setStyle(d, "opacity", "0");
            dom::setStyle(tooltip, "opacity", "0");
        });
    }

    return wrap;
}

}  // namespace argus::components

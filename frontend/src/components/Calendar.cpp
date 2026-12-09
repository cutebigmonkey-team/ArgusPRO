#include "Calendar.h"

#include "core/Dom.h"

#include <array>
#include <cstdio>
#include <emscripten/val.h>

using emscripten::val;

namespace argus::components {

namespace {

bool g_open = false;
int g_token = 0;
int g_viewYear = 0;
int g_viewMonth = 0;  // 0-based
std::string g_selFrom;
std::string g_selTo;
std::function<void(std::string, std::string)> g_onApply;
val g_popover = val::undefined();
val g_dialog = val::undefined();

const std::array<const char *, 12> kMonthNames = {
    "Січень", "Лютий",  "Березень", "Квітень", "Травень",  "Червень",
    "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень",
};
const std::array<const char *, 7> kWeekdayNames = {"Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"};

std::string iso(int y, int m0, int d)
{
    char buf[16];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02d", y, m0 + 1, d);
    return std::string(buf);
}

struct YMD
{
    int y, m0, d;
    bool ok;
};

YMD parseIso(const std::string &s)
{
    if (s.size() != 10) return {0, 0, 0, false};
    int y, m, d;
    if (std::sscanf(s.c_str(), "%d-%d-%d", &y, &m, &d) != 3) return {0, 0, 0, false};
    return {y, m - 1, d, true};
}

int daysInMonth(int y, int m0)
{
    val d = val::global("Date").new_(y, m0 + 1, 0);
    return d.call<int>("getDate");
}

// Monday-first weekday index (0=Mon..6=Sun) for the 1st of (y, m0).
int firstWeekdayMondayFirst(int y, int m0)
{
    val d = val::global("Date").new_(y, m0, 1);
    int jsDay = d.call<int>("getDay");  // 0=Sun..6=Sat
    return (jsDay + 6) % 7;
}

std::string todayIso()
{
    val d = val::global("Date").new_();
    return iso(d.call<int>("getFullYear"), d.call<int>("getMonth"), d.call<int>("getDate"));
}

void close()
{
    if (!g_popover.isUndefined() && !g_popover.isNull())
    {
        dom::removeEl(g_popover);
    }
    if (!g_dialog.isUndefined())
    {
        g_dialog.call<void>("close");
        dom::removeEl(g_dialog);
        g_dialog = val::undefined();
    }
    g_popover = val::undefined();
    g_open = false;
    ++g_token;
}

void rebuild();

void onDayClick(const std::string &dateIso)
{
    if (dateIso > todayIso())
    {
        return;  // future dates disabled, matching the reference calendar
    }
    if (g_selFrom.empty() || !g_selTo.empty())
    {
        g_selFrom = dateIso;
        g_selTo.clear();
    }
    else
    {
        if (dateIso < g_selFrom)
        {
            g_selTo = g_selFrom;
            g_selFrom = dateIso;
        }
        else
        {
            g_selTo = dateIso;
        }
    }
    rebuild();
}

void rebuild()
{
    if (g_popover.isUndefined() || g_popover.isNull()) return;
    dom::empty(g_popover);

    val header = dom::createEl("div", "calendar__header");
    val prevBtn = dom::createEl("button", "calendar__nav-btn");
    dom::setAttr(prevBtn, "aria-label", "Попередній місяць");
    dom::appendChild(prevBtn, dom::icon("chevron-left", 16));
    val label = dom::createEl("div", "calendar__month-label");
    dom::setText(label, std::string(kMonthNames[g_viewMonth]) + " " + std::to_string(g_viewYear));
    val nextBtn = dom::createEl("button", "calendar__nav-btn");
    dom::setAttr(nextBtn, "aria-label", "Наступний місяць");
    dom::appendChild(nextBtn, dom::icon("chevron-right", 16));
    dom::appendChild(header, prevBtn);
    dom::appendChild(header, label);
    dom::appendChild(header, nextBtn);
    dom::appendChild(g_popover, header);

    const int token = g_token;
    dom::on(prevBtn, "click", [token](val) {
        if (token != g_token) return;
        if (--g_viewMonth < 0) { g_viewMonth = 11; --g_viewYear; }
        rebuild();
    });
    dom::on(nextBtn, "click", [token](val) {
        if (token != g_token) return;
        if (++g_viewMonth > 11) { g_viewMonth = 0; ++g_viewYear; }
        rebuild();
    });

    val grid = dom::createEl("div", "calendar__grid");
    for (const char *wd : kWeekdayNames)
    {
        val cell = dom::createEl("div", "calendar__weekday");
        dom::setText(cell, wd);
        dom::appendChild(grid, cell);
    }

    const int offset = firstWeekdayMondayFirst(g_viewYear, g_viewMonth);
    const int total = daysInMonth(g_viewYear, g_viewMonth);
    const std::string today = todayIso();

    for (int i = 0; i < offset; ++i)
    {
        dom::appendChild(grid, dom::createEl("div", "calendar__day calendar__day--empty"));
    }
    for (int d = 1; d <= total; ++d)
    {
        const std::string dateStr = iso(g_viewYear, g_viewMonth, d);
        std::string cls = "calendar__day";
        if (dateStr == today) cls += " calendar__day--today";
        if (dateStr > today) cls += " calendar__day--disabled";
        if (!g_selFrom.empty() && dateStr == g_selFrom) cls += " calendar__day--range-start";
        if (!g_selTo.empty() && dateStr == g_selTo) cls += " calendar__day--range-end";
        if (!g_selFrom.empty() && !g_selTo.empty() && dateStr > g_selFrom && dateStr < g_selTo)
        {
            cls += " calendar__day--in-range";
        }
        val cell = dom::createEl("button", cls);
        dom::setText(cell, std::to_string(d));
        dom::setAttr(cell, "aria-label", dateStr);
        dom::setAttr(cell, "aria-pressed", !g_selFrom.empty() && dateStr >= g_selFrom &&
                     dateStr <= (g_selTo.empty() ? g_selFrom : g_selTo) ? "true" : "false");
        if (dateStr > today) cell.set("disabled", true);
        if (dateStr <= today)
        {
            dom::on(cell, "click", [dateStr, token](val) {
                if (token != g_token) return;
                onDayClick(dateStr);
            });
        }
        dom::appendChild(grid, cell);
    }
    dom::appendChild(g_popover, grid);

    val footer = dom::createEl("div", "calendar__footer");
    val resetBtn = dom::createEl("button", "btn btn--ghost btn--sm");
    dom::setText(resetBtn, "Скинути");
    val applyBtn = dom::createEl("button", "btn btn--primary btn--sm");
    dom::setText(applyBtn, "Застосувати");
    dom::appendChild(footer, resetBtn);
    dom::appendChild(footer, applyBtn);
    dom::appendChild(g_popover, footer);

    dom::on(resetBtn, "click", [token](val) {
        if (token != g_token) return;
        auto cb = g_onApply;
        close();
        if (cb) cb("", "");
    });
    dom::on(applyBtn, "click", [token](val) {
        if (token != g_token) return;
        std::string from = g_selFrom;
        std::string to = g_selTo.empty() ? g_selFrom : g_selTo;
        auto cb = g_onApply;
        close();
        if (cb) cb(from, to);
    });
}

}  // namespace

void openDateRangePopover(val anchorEl, const std::string &initialFrom,
                           const std::string &initialTo,
                           std::function<void(std::string, std::string)> onApply)
{
    if (g_open)
    {
        close();
        return;
    }

    g_selFrom = initialFrom;
    g_selTo = initialTo;
    g_onApply = std::move(onApply);

    YMD base = parseIso(initialFrom.empty() ? todayIso() : initialFrom);
    g_viewYear = base.y;
    g_viewMonth = base.m0;

    g_popover = dom::createEl("div", "popover popover--calendar");
    const bool mobileFeed = dom::val2str(anchorEl["id"]) == "feed-period" &&
        !dom::query(".argus-filter-fab").isNull() &&
        dom::windowVal().call<val>("matchMedia", std::string("(max-width: 800px)"))["matches"].as<bool>();
    if (mobileFeed)
    {
        g_dialog = dom::createEl("dialog", "feed-period-dialog");
        dom::setAttr(g_dialog, "aria-labelledby", "feed-period-title");
        val header = dom::createEl("header");
        val title = dom::createEl("h2");
        dom::setAttr(title, "id", "feed-period-title");
        dom::setText(title, "Період публікації");
        val dismiss = dom::createEl("button", "btn btn--ghost");
        dom::setText(dismiss, "Закрити");
        dom::on(dismiss, "click", [](val) { close(); });
        dom::appendChild(header, title);
        dom::appendChild(header, dismiss);
        dom::appendChild(g_dialog, header);
        dom::appendChild(g_dialog, g_popover);
        dom::appendChild(dom::body(), g_dialog);
        dom::on(g_dialog, "cancel", [](val event) { event.call<void>("preventDefault"); close(); });
        dom::on(g_dialog, "click", [](val event) {
            if (event["target"].strictlyEquals(g_dialog)) close();
        });
    }
    else
    {
        val rect = anchorEl.call<val>("getBoundingClientRect");
        const double top = rect["bottom"].as<double>() + 8.0;
        const double left = rect["left"].as<double>();
        dom::setStyle(g_popover, "position", "fixed");
        dom::setStyle(g_popover, "top", std::to_string(top) + "px");
        dom::setStyle(g_popover, "left", std::to_string(left) + "px");
        dom::appendChild(dom::body(), g_popover);
    }
    g_open = true;
    ++g_token;
    const int myToken = g_token;

    rebuild();

    if (mobileFeed)
    {
        g_dialog.call<void>("showModal");
        return;
    }

    // Close on outside click / Escape. Registered fresh each open; guarded
    // by `myToken` so a stale listener from a previous popover is a no-op.
    dom::on(dom::body(), "mousedown", [myToken](val event) {
        if (myToken != g_token || !g_open) return;
        val target = event["target"];
        val popover = g_popover;
        bool inside = popover.call<bool>("contains", target);
        if (!inside)
        {
            close();
        }
    });
    dom::on(dom::body(), "keydown", [myToken](val event) {
        if (myToken != g_token || !g_open) return;
        if (dom::val2str(event["key"]) == "Escape")
        {
            close();
        }
    });
}

}  // namespace argus::components

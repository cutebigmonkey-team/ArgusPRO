#include "Topbar.h"

#include "components/Calendar.h"
#include "core/Dom.h"
#include "core/Routes.h"
#include "core/Toast.h"

#include <emscripten/html5.h>

using emscripten::val;

namespace argus::layout {

namespace {

std::string g_query;
std::string g_dateFrom;
std::string g_dateTo;
std::function<void()> g_onChange = [] {};
int g_debounceToken = 0;

void fireChange()
{
    if (g_onChange) g_onChange();
}

std::string formatDateRangeLabel()
{
    if (g_dateFrom.empty()) return "Оберіть період";
    if (g_dateTo.empty() || g_dateTo == g_dateFrom) return g_dateFrom;
    return g_dateFrom + " — " + g_dateTo;
}

void buildBar(val parent, bool home)
{
    val bar = dom::createEl("div", "topbar");

    val searchWrap = dom::createEl("div", "topbar__search");
    dom::appendChild(searchWrap, dom::icon("search", 18, "topbar__search-icon"));
    val input = dom::createEl("input", "topbar__search-input");
    dom::setAttr(input, "type", "text");
    dom::setAttr(input, "placeholder", "Пошук за текстом публікації...");
    dom::setAttr(input, "value", g_query);
    dom::appendChild(searchWrap, input);
    dom::appendChild(bar, searchWrap);

    dom::on(input, "input", [](val event) {
        const std::string value = dom::val2str(event["target"]["value"]);
        const int myToken = ++g_debounceToken;
        emscripten_set_timeout(
            [](void *userData) {
                auto *ctx = static_cast<std::pair<int, std::string> *>(userData);
                if (ctx->first == g_debounceToken)
                {
                    g_query = ctx->second;
                    fireChange();
                }
                delete ctx;
            },
            300, new std::pair<int, std::string>(myToken, value));
    });

    val dateBtn = dom::createEl("button", "topbar__date-btn");
    if (home) dom::setAttr(dateBtn, "id", "feed-period");
    dom::appendChild(dateBtn, dom::icon("calendar", 16));
    val dateLabel = dom::createEl("span");
    dom::setText(dateLabel, formatDateRangeLabel());
    dom::appendChild(dateBtn, dateLabel);
    dom::appendChild(bar, dateBtn);
    dom::on(dateBtn, "click", [dateBtn, dateLabel](val) {
        components::openDateRangePopover(dateBtn, g_dateFrom, g_dateTo,
                                          [dateLabel, dateBtn](std::string from, std::string to) {
                                              g_dateFrom = std::move(from);
                                              g_dateTo = std::move(to);
                                              dom::setText(dateLabel, formatDateRangeLabel());
                                              dom::setAttr(dateBtn, "data-period", g_dateFrom.empty() ? "" : formatDateRangeLabel());
                                              fireChange();
                                          });
    });

    val refreshBtn = dom::createEl("button", "topbar__refresh-btn");
    dom::appendChild(refreshBtn, dom::icon("refresh-cw", 18));
    dom::on(refreshBtn, "click", [](val) { fireChange(); });
    dom::appendChild(bar, refreshBtn);

    dom::appendChild(parent, bar);
}

}  // namespace

void Topbar::mount(val parent, const std::string &path)
{
    if (path != routes::kHome && path != routes::kDsns)
    {
        return;
    }
    g_query.clear();
    g_dateFrom.clear();
    g_dateTo.clear();
    g_onChange = [] {};
    buildBar(parent, path == routes::kHome);
}

std::string Topbar::currentQuery() { return g_query; }
std::string Topbar::currentDateFrom() { return g_dateFrom; }
std::string Topbar::currentDateTo() { return g_dateTo; }

void Topbar::setOnChange(std::function<void()> cb) { g_onChange = std::move(cb); }

}  // namespace argus::layout

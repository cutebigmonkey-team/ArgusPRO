#include "DateRangeButton.h"

#include "components/Calendar.h"
#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

namespace {

std::string dmy(const std::string &ymd)
{
    if (ymd.size() < 10) return ymd;
    return ymd.substr(8, 2) + "." + ymd.substr(5, 2) + "." + ymd.substr(0, 4);
}

}  // namespace

val dateRangeButton(const std::string &from, const std::string &to,
                     std::function<void(std::string, std::string)> onApply, std::function<void()> onClear)
{
    val btn = dom::createEl("button",
                             std::string("date-range-btn") + (from.empty() ? "" : " date-range-btn--active"));
    dom::setAttr(btn, "type", "button");
    dom::appendChild(btn, dom::icon("calendar", 14));
    val label = dom::createEl("span");
    dom::setText(label, from.empty() ? "Обрати дати"
                                      : (to.empty() || to == from ? dmy(from) : dmy(from) + " – " + dmy(to)));
    dom::appendChild(btn, label);
    if (!from.empty())
    {
        val clearBtn = dom::createEl("span");
        dom::setStyle(clearBtn, "display", "inline-flex");
        dom::appendChild(clearBtn, dom::icon("x", 12));
        dom::on(clearBtn, "click", [onClear](val event) {
            event.call<void>("stopPropagation");
            onClear();
        });
        dom::appendChild(btn, clearBtn);
    }
    else
    {
        dom::appendChild(btn, dom::icon("chevron-down", 14));
    }
    dom::on(btn, "click", [btn, from, to, onApply](val) {
        components::openDateRangePopover(btn, from, to, onApply);
    });
    return btn;
}

}  // namespace argus::components

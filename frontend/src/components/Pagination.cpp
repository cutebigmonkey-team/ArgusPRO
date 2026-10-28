#include "Pagination.h"

#include "core/Dom.h"

#include <set>
#include <vector>

using emscripten::val;

namespace argus::components {

namespace {

std::vector<int> buildPageList(int current, int total)
{
    std::set<int> keep = {1, total, current};
    if (current - 1 >= 1) keep.insert(current - 1);
    if (current + 1 <= total) keep.insert(current + 1);
    return std::vector<int>(keep.begin(), keep.end());
}

}  // namespace

val pagination(int currentPage, int totalPages, std::function<void(int)> onChange)
{
    val wrap = dom::createEl("div", "pagination");
    if (totalPages <= 1)
    {
        return wrap;
    }

    val prev = dom::createEl("button", "pagination__btn pagination__btn--arrow");
    dom::appendChild(prev, dom::icon("chevron-left", 16));
    if (currentPage <= 1)
    {
        dom::setAttr(prev, "disabled", "true");
        dom::addClass(prev, "pagination__btn--disabled");
    }
    else
    {
        dom::on(prev, "click", [currentPage, onChange](val) { onChange(currentPage - 1); });
    }
    dom::appendChild(wrap, prev);

    const std::vector<int> pages = buildPageList(currentPage, totalPages);
    int lastShown = 0;
    for (int p : pages)
    {
        if (lastShown != 0 && p - lastShown > 1)
        {
            val ellipsis = dom::createEl("span", "pagination__ellipsis");
            dom::setText(ellipsis, "...");
            dom::appendChild(wrap, ellipsis);
        }
        val btn = dom::createEl(
            "button", std::string("pagination__btn") + (p == currentPage ? " pagination__btn--active" : ""));
        dom::setText(btn, std::to_string(p));
        dom::on(btn, "click", [p, onChange](val) { onChange(p); });
        dom::appendChild(wrap, btn);
        lastShown = p;
    }

    val next = dom::createEl("button", "pagination__btn pagination__btn--arrow");
    dom::appendChild(next, dom::icon("chevron-right", 16));
    if (currentPage >= totalPages)
    {
        dom::setAttr(next, "disabled", "true");
        dom::addClass(next, "pagination__btn--disabled");
    }
    else
    {
        dom::on(next, "click", [currentPage, onChange](val) { onChange(currentPage + 1); });
    }
    dom::appendChild(wrap, next);

    return wrap;
}

}  // namespace argus::components

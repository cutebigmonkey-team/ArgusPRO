#include "QueryState.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

val loadingState(const std::string &label)
{
    val wrap = dom::createEl("div", "query-state query-state--loading");
    val spinner = dom::createEl("div", "spinner");
    dom::appendChild(wrap, spinner);
    val text = dom::createEl("div", "query-state__label");
    dom::setText(text, label);
    dom::appendChild(wrap, text);
    return wrap;
}

val emptyState(const std::string &title, const std::string &subtitle)
{
    val wrap = dom::createEl("div", "query-state query-state--empty");
    dom::appendChild(wrap, dom::icon("inbox", 32, "query-state__icon"));
    val titleEl = dom::createEl("div", "query-state__title");
    dom::setText(titleEl, title);
    dom::appendChild(wrap, titleEl);
    if (!subtitle.empty())
    {
        val subtitleEl = dom::createEl("div", "query-state__subtitle");
        dom::setText(subtitleEl, subtitle);
        dom::appendChild(wrap, subtitleEl);
    }
    return wrap;
}

val errorState(const std::string &title, const std::string &subtitle)
{
    val wrap = dom::createEl("div", "query-state query-state--error");
    dom::appendChild(wrap, dom::icon("alert-triangle", 28, "query-state__icon"));
    val titleEl = dom::createEl("div", "query-state__title");
    dom::setText(titleEl, title);
    dom::appendChild(wrap, titleEl);
    if (!subtitle.empty())
    {
        val subtitleEl = dom::createEl("div", "query-state__subtitle");
        dom::setText(subtitleEl, subtitle);
        dom::appendChild(wrap, subtitleEl);
    }
    return wrap;
}

}  // namespace argus::components

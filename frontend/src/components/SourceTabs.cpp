#include "SourceTabs.h"

#include "core/Dom.h"
#include "core/Deployment.h"

using emscripten::val;

namespace argus::components {

val sourceTabs(const std::vector<models::Platform> &platforms, const std::string &active,
               std::function<void(const std::string &)> onChange)
{
    val wrap = dom::createEl("div", "source-tabs");
    if (deployment::cloud)
    {
        dom::setAttr(wrap, "role", "group");
        dom::setAttr(wrap, "aria-label", "Платформа");
    }
    for (const auto &p : platforms)
    {
        if (p.id == "whatsapp") continue;
        val tab = dom::createEl(
            "button",
            std::string("source-tabs__pill") + (p.id == active ? " source-tabs__pill--active" : ""));
        dom::setText(tab, p.label);
        if (deployment::cloud)
        {
            dom::setAttr(tab, "type", "button");
            dom::setAttr(tab, "data-platform", p.id);
            if (p.id == "all") dom::appendChild(tab, dom::icon("globe", 14));
            dom::setAttr(tab, "aria-pressed", p.id == active ? "true" : "false");
        }
        if (p.id == "yandex")
            dom::setAttr(tab, "title", "Публікації медіа та авторів з відкритих каналів на платформі Дзен.");
        dom::on(tab, "click", [id = p.id, onChange](val) { onChange(id); });
        dom::appendChild(wrap, tab);
    }
    return wrap;
}

}  // namespace argus::components

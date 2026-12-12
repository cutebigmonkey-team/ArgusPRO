#include "SourceTabs.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

val sourceTabs(const std::vector<models::Platform> &platforms, const std::string &active,
               std::function<void(const std::string &)> onChange)
{
    val wrap = dom::createEl("div", "source-tabs");
    for (const auto &p : platforms)
    {
        if (p.id == "whatsapp") continue;
        val tab = dom::createEl(
            "button",
            std::string("source-tabs__pill") + (p.id == active ? " source-tabs__pill--active" : ""));
        dom::setText(tab, p.label);
        if (p.id == "yandex")
            dom::setAttr(tab, "title", "Публікації медіа та авторів з відкритих каналів на платформі Дзен.");
        dom::on(tab, "click", [id = p.id, onChange](val) { onChange(id); });
        dom::appendChild(wrap, tab);
    }
    return wrap;
}

}  // namespace argus::components

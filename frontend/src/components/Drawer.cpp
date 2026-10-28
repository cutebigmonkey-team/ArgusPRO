#include "Drawer.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

void closeDrawer(val overlay)
{
    dom::removeEl(overlay);
}

DrawerHandle openDrawer(const std::string &title, const std::string &widthClass)
{
    val overlay = dom::createEl("div", "drawer-overlay");
    dom::on(overlay, "click", [overlay](val event) mutable {
        if (event["target"].call<bool>("isSameNode", overlay))
        {
            closeDrawer(overlay);
        }
    });

    val panel = dom::createEl("div", std::string("drawer-panel") + (widthClass.empty() ? "" : " " + widthClass));
    dom::appendChild(overlay, panel);

    val header = dom::createEl("div", "drawer-panel__header");
    val titleEl = dom::createEl("h2", "drawer-panel__title");
    dom::setText(titleEl, title);
    dom::appendChild(header, titleEl);
    val closeBtn = dom::createEl("button", "modal-card__close");
    dom::appendChild(closeBtn, dom::icon("x", 18));
    dom::on(closeBtn, "click", [overlay](val) mutable { closeDrawer(overlay); });
    dom::appendChild(header, closeBtn);
    dom::appendChild(panel, header);

    val body = dom::createEl("div", "drawer-panel__body");
    dom::appendChild(panel, body);

    val footer = dom::createEl("div", "drawer-panel__footer");
    dom::appendChild(panel, footer);

    dom::appendChild(dom::body(), overlay);
    return DrawerHandle{overlay, body, footer};
}

}  // namespace argus::components

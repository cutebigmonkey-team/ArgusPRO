#include "Modal.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

void closeModal(val overlay)
{
    dom::removeEl(overlay);
}

ModalHandle openModal(const std::string &title, const std::string &subtitle, const std::string &sizeClass)
{
    val overlay = dom::createEl("div", "modal-overlay");
    val card = dom::createEl("div", std::string("modal-card") + (sizeClass.empty() ? "" : " " + sizeClass));
    dom::appendChild(overlay, card);

    dom::on(overlay, "click", [overlay](val event) mutable {
        if (event["target"].call<bool>("isSameNode", overlay))
        {
            closeModal(overlay);
        }
    });

    val header = dom::createEl("div", "modal-card__header");
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h2", "modal-card__title");
    dom::setText(titleEl, title);
    dom::appendChild(headerText, titleEl);
    if (!subtitle.empty())
    {
        val subtitleEl = dom::createEl("p", "modal-card__subtitle");
        dom::setText(subtitleEl, subtitle);
        dom::appendChild(headerText, subtitleEl);
    }
    dom::appendChild(header, headerText);

    val closeBtn = dom::createEl("button", "modal-card__close");
    dom::appendChild(closeBtn, dom::icon("x", 18));
    dom::on(closeBtn, "click", [overlay](val) mutable { closeModal(overlay); });
    dom::appendChild(header, closeBtn);
    dom::appendChild(card, header);

    val body = dom::createEl("div", "modal-card__body-grid");
    dom::appendChild(card, body);

    val footer = dom::createEl("div", "modal-card__footer");
    dom::appendChild(card, footer);

    dom::appendChild(dom::body(), overlay);

    return ModalHandle{overlay, body, footer};
}

}  // namespace argus::components

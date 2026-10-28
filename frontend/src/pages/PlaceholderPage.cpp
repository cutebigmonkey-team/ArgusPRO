#include "PlaceholderPage.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::pages::PlaceholderPage {

void mount(val main, const std::string &title, const std::string &note)
{
    dom::empty(main);

    val header = dom::createEl("div", "page-header");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, title);
    dom::appendChild(header, titleEl);
    dom::appendChild(main, header);

    val card = dom::createEl("div", "placeholder-card");
    dom::appendChild(card, dom::icon("sparkles", 28, "placeholder-card__icon"));
    val heading = dom::createEl("div", "placeholder-card__title");
    dom::setText(heading, "Розділ «" + title + "» у розробці");
    dom::appendChild(card, heading);
    val body = dom::createEl("div", "placeholder-card__body");
    dom::setText(body, note);
    dom::appendChild(card, body);
    dom::appendChild(main, card);
}

}  // namespace argus::pages::PlaceholderPage

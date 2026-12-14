#include "PlaceholderPage.h"

#include "core/Dom.h"
#ifdef ARGUS_CLOUD_APP
#include "core/Routes.h"
#endif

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

#ifdef ARGUS_CLOUD_APP
    if (title == "Фільтри" && val::global("location")["hash"].as<std::string>() == "#/filters")
    {
        val nav = dom::createEl("nav");
        dom::setAttr(nav, "aria-label", "Розділи з фільтрами");
        dom::setStyle(nav, "display", "grid");
        dom::setStyle(nav, "gap", "12px");
        dom::setStyle(nav, "maxWidth", "52rem");
        const auto section = [&](const char *route, const char *label, const char *hint) {
            val row = dom::createEl("section", "settings-card");
            val link = dom::createEl("a", "btn btn--secondary");
            dom::setText(link, label);
            dom::setAttr(link, "href", std::string("#") + route);
            dom::setStyle(link, "minHeight", "44px");
            val description = dom::createEl("p");
            dom::setText(description, hint);
            dom::setStyle(description, "marginTop", "10px");
            dom::setStyle(description, "lineHeight", "1.5");
            dom::appendChild(row, link);
            dom::appendChild(row, description);
            dom::appendChild(nav, row);
        };
        section(routes::kHome, "Усі пости", "Виберіть платформу, період публікації або ключове слово у стрічці.");
        section(routes::kDsns, "ДСНС ресурси", "Знайдіть публікації офіційних сторінок за текстом і датою.");
        section(routes::kComments, "Коментарі", "Відберіть реакції за платформою, періодом чи згадками ДСНС.");
        section(routes::kKeywords, "Ключові слова", "Знайдіть або збережіть слова й фрази для відбору публікацій.");
        dom::appendChild(main, nav);
        return;
    }
#endif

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

#include "StatusBadge.h"

#include "core/Dom.h"

using emscripten::val;

namespace argus::components {

namespace {

const char *toneClass(BadgeTone tone)
{
    switch (tone)
    {
        case BadgeTone::Blue: return "badge--blue";
        case BadgeTone::Emerald: return "badge--emerald";
        case BadgeTone::Rose: return "badge--rose";
        case BadgeTone::Amber: return "badge--amber";
        case BadgeTone::Purple: return "badge--purple";
        case BadgeTone::Indigo: return "badge--indigo";
        case BadgeTone::Orange: return "badge--orange";
        case BadgeTone::Cyan: return "badge--cyan";
        case BadgeTone::Teal: return "badge--teal";
        case BadgeTone::Pink: return "badge--pink";
        case BadgeTone::Slate:
        default: return "badge--slate";
    }
}

}  // namespace

val statusBadge(const std::string &label, BadgeTone tone, bool withDot)
{
    val badge = dom::createEl("span", std::string("badge ") + toneClass(tone));
    if (withDot)
    {
        dom::appendChild(badge, dom::createEl("span", "badge__dot"));
    }
    val text = dom::createEl("span");
    dom::setText(text, label);
    dom::appendChild(badge, text);
    return badge;
}

}  // namespace argus::components

#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::components {

enum class BadgeTone
{
    Slate,
    Blue,
    Emerald,
    Rose,
    Amber,
    Purple,
    Indigo,
    Orange,
    Cyan,
    Teal,
    Pink,
};

// Small colored pill, optionally with a leading status dot — used for
// platform/status/category/group labels across Sources, Keywords, Reports.
emscripten::val statusBadge(const std::string &label, BadgeTone tone, bool withDot = false);

}  // namespace argus::components

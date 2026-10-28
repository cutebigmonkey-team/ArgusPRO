#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::components {

struct DrawerHandle
{
    emscripten::val overlay;
    emscripten::val body;
    emscripten::val footer;
};

// Right-side full-height sliding panel shell (backdrop + header w/ close ×
// + scrollable body + footer). Used by Keywords' edit panel and ArgusAI's
// sources drawer.
DrawerHandle openDrawer(const std::string &title, const std::string &widthClass = "");
void closeDrawer(emscripten::val overlay);

}  // namespace argus::components

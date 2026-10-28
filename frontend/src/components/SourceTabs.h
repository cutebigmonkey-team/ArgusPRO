#pragma once

#include "core/Models.h"

#include <emscripten/val.h>
#include <functional>
#include <string>
#include <vector>

namespace argus::components {

// Renders the platform pill row (13 tabs incl. "Усі джерела"). `active` is
// the currently selected platform id ("all" for the first tab).
emscripten::val sourceTabs(const std::vector<models::Platform> &platforms,
                           const std::string &active,
                           std::function<void(const std::string &)> onChange);

}  // namespace argus::components

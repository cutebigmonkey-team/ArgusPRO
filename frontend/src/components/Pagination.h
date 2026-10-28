#pragma once

#include <emscripten/val.h>
#include <functional>

namespace argus::components {

// 1-indexed pagination: prev/next arrows + numbered buttons with ellipsis.
// No-op (returns an empty div) when totalPages <= 1.
emscripten::val pagination(int currentPage, int totalPages, std::function<void(int)> onChange);

}  // namespace argus::components

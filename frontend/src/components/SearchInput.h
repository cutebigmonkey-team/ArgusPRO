#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::components {

// Icon + text input, debounced 300ms before calling onInput. `variantClass`
// selects a page-specific look (e.g. "search-input--tv", "search-input--sources")
// since the reference app doesn't use one uniform search-box style.
emscripten::val searchInput(const std::string &placeholder, const std::string &initialValue,
                             std::function<void(const std::string &)> onDebouncedInput,
                             const std::string &variantClass = "");

}  // namespace argus::components

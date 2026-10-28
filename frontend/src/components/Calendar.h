#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::components {

// Opens a single-month range-picker popover anchored under `anchorEl`.
// `initialFrom`/`initialTo` and the values passed to `onApply` are
// "YYYY-MM-DD" strings, empty meaning unset. Closes itself on outside click,
// Escape, or after "Застосувати"/"Скинути".
void openDateRangePopover(emscripten::val anchorEl, const std::string &initialFrom,
                           const std::string &initialTo,
                           std::function<void(std::string from, std::string to)> onApply);

}  // namespace argus::components

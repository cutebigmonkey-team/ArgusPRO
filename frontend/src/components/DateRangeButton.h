#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::components {

// Button that opens components::openDateRangePopover and displays the
// selected "YYYY-MM-DD" from/to as "DD.MM – DD.MM.YYYY" (or "Обрати дати"
// when unset), with an inline × to clear once a range is picked. Shared by
// Analytics/DSNS-resources/Comments' date filters — the same widget the
// reference app's own date-range popovers all use.
emscripten::val dateRangeButton(const std::string &from, const std::string &to,
                                 std::function<void(std::string, std::string)> onApply,
                                 std::function<void()> onClear);

}  // namespace argus::components

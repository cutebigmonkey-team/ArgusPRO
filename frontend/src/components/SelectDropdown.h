#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>
#include <vector>

namespace argus::components {

struct SelectOption
{
    std::string value;
    std::string label;
};

// Custom button+popover dropdown (not a native <select>) — matches the
// SelectDropdown pattern used for toolbar filters in the reference Sources/
// Keywords pages. Closes on selecting an option or clicking outside.
emscripten::val selectDropdown(const std::string &currentValue, const std::vector<SelectOption> &options,
                                std::function<void(const std::string &)> onChange,
                                const std::string &placeholder = "");

}  // namespace argus::components

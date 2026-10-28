#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::components {

emscripten::val loadingState(const std::string &label = "Завантаження...");
emscripten::val emptyState(const std::string &title, const std::string &subtitle);
emscripten::val errorState(const std::string &title, const std::string &subtitle);

}  // namespace argus::components

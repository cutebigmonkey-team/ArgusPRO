#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::layout {

class DashboardLayout
{
public:
    static void mount(emscripten::val root, const std::string &path,
                       std::function<void(emscripten::val)> pageMount);
};

}  // namespace argus::layout

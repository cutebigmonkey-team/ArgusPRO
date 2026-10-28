#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::layout {

class Sidebar
{
public:
    static void mount(emscripten::val parent, const std::string &currentPath);
};

}  // namespace argus::layout

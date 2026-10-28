#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::layout {

// Route-dependent top bar: search + date-range + refresh on Home ("/") and
// DSNS ("/dsns"), nothing on every other route — matching the reference
// app's TopbarGeneral / TopbarDsns / (none) split.
class Topbar
{
public:
    static void mount(emscripten::val parent, const std::string &path);

    static std::string currentQuery();
    static std::string currentDateFrom();
    static std::string currentDateTo();

    // The mounted page (e.g. HomePage) registers what "changed" means for
    // it; DashboardLayout resets this to a no-op before every page mount so
    // a stale page's callback can never fire against new DOM.
    static void setOnChange(std::function<void()> cb);
};

}  // namespace argus::layout

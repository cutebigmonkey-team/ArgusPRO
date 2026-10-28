#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::pages::PlaceholderPage {

// Renders inside the real DashboardLayout (sidebar/topbar/active-nav all
// work) for routes not yet ported in this phase — see docs/ui-inventory.md
// migration status. Never a dead end: still a real page inside the real
// shell, just without page-specific content yet.
void mount(emscripten::val main, const std::string &title, const std::string &note);

}  // namespace argus::pages::PlaceholderPage

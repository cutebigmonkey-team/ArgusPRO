#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>
#include <unordered_map>

namespace argus {

// Minimal SPA router: History API pushState/popstate, an exact-match route
// table over the 14 real ARGUS paths, and a fake-auth guard mirroring the
// reference app's client-only AuthGuard (localStorage flag, no real
// credential check). Every navigation does a full teardown+remount of the
// content area — simple and fast enough at this app's scale.
class Router
{
public:
    using PageMount = std::function<void(emscripten::val contentEl)>;

    static Router &instance();

    void addRoute(const std::string &path, PageMount mount);
    void start(emscripten::val rootEl);
    void navigate(const std::string &path, bool replace = false);
    std::string currentPath() const;

    // Wires an <a> element to client-side navigation: sets href for
    // right-click/middle-click/hover affordance, intercepts plain left
    // clicks to go through pushState instead of a full page load.
    void linkify(emscripten::val anchorEl, const std::string &href);

private:
    Router() = default;
    void renderCurrent();

    emscripten::val root_ = emscripten::val::undefined();
    std::unordered_map<std::string, PageMount> routes_;
    bool started_ = false;
};

}  // namespace argus

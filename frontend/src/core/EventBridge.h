#pragma once

#include <emscripten/val.h>
#include <functional>
#include <unordered_map>

namespace argus {

// Global registry mapping small integer ids to C++ event handlers, so DOM
// event callbacks can be dispatched entirely from C++. See Dom::on() for how
// ids get attached to elements and EMSCRIPTEN_BINDINGS in EventBridge.cpp
// for the single exposed dispatcher function this relies on.
class EventBridge {
public:
    static EventBridge &instance();

    int registerHandler(std::function<void(emscripten::val)> handler);
    void dispatch(int id, emscripten::val event);

    // window doesn't support getAttribute/setAttribute like an Element, so
    // popstate (and any other single, page-independent, whole-window
    // listener) is dispatched through this dedicated slot instead of the
    // per-element data-attribute registry Dom::on() uses.
    void setPopStateHandler(std::function<void(emscripten::val)> handler);
    void dispatchPopState(emscripten::val event);

    // Bumped on every route change; pages capture the epoch active when a
    // deferred/timer callback was scheduled and should skip work if it has
    // since changed, so navigating away cancels in-flight debounce/interval
    // effects instead of touching detached DOM.
    int epoch() const { return epoch_; }
    void beginNewPage();

    // Registered by whichever page is currently mounted, for resources a
    // plain DOM teardown wouldn't stop on its own (e.g. an embedded video
    // player still decoding/networking after its iframe is detached).
    // Router::renderCurrent() fires + clears this right before tearing down
    // the outgoing page's content area for a new navigation. Most pages
    // never call this — it's a no-op unless something registered a handler.
    void setPageUnmountHandler(std::function<void()> handler);
    void firePageUnmount();

private:
    EventBridge() = default;
    std::unordered_map<int, std::function<void(emscripten::val)>> handlers_;
    std::function<void(emscripten::val)> popStateHandler_;
    std::function<void()> pageUnmountHandler_;
    int nextId_ = 1;
    int epoch_ = 0;
};

}  // namespace argus

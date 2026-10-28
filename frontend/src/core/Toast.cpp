#include "Toast.h"

#include "Dom.h"

#include <emscripten/html5.h>
#include <emscripten/val.h>

using emscripten::val;

namespace argus::toast {

namespace {

val container()
{
    val existing = dom::byId("argus-toast-container");
    if (!existing.isNull() && !existing.isUndefined())
    {
        return existing;
    }
    val el = dom::createEl("div", "toast-container");
    dom::setAttr(el, "id", "argus-toast-container");
    dom::appendChild(dom::body(), el);
    return el;
}

void removeToast(void *userData)
{
    auto *elPtr = static_cast<val *>(userData);
    dom::addClass(*elPtr, "toast--leaving");
    // Give the leave transition a moment before detaching.
    emscripten_set_timeout(
        [](void *innerData) {
            auto *inner = static_cast<val *>(innerData);
            dom::removeEl(*inner);
            delete inner;
        },
        200, new val(*elPtr));
    delete elPtr;
}

}  // namespace

void show(const std::string &message, Kind kind, int durationMs)
{
    val toastEl = dom::createEl("div", "toast");
    switch (kind)
    {
        case Kind::Success:
            dom::addClass(toastEl, "toast--success");
            break;
        case Kind::Error:
            dom::addClass(toastEl, "toast--error");
            break;
        case Kind::Info:
        default:
            dom::addClass(toastEl, "toast--info");
            break;
    }
    dom::setText(toastEl, message);
    dom::appendChild(container(), toastEl);

    emscripten_set_timeout(&removeToast, durationMs, new val(toastEl));
}

void showComingSoon()
{
    show("Функція буде підключена на етапі інтеграції з API", Kind::Info, 4000);
}

}  // namespace argus::toast

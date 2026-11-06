#include "Dom.h"

#include "EventBridge.h"
#include "Deployment.h"
#include "IconPaths.h"

#include <emscripten/val.h>

using emscripten::val;

namespace argus::dom {

val document()
{
    return val::global("document");
}

val windowVal()
{
    return val::global("window");
}

val body()
{
    return document()["body"];
}

val byId(const std::string &id)
{
    return document().call<val>("getElementById", id);
}

val create(const std::string &tag)
{
    return document().call<val>("createElement", tag);
}

val createEl(const std::string &tag, const std::string &className)
{
    val el = create(tag);
    if (!className.empty())
    {
        el.set("className", className);
    }
    return el;
}

val icon(const std::string &name, int sizePx, const std::string &extraClass)
{
    val wrapper = createEl("span", "argus-icon" + (extraClass.empty() ? "" : " " + extraClass));
    setStyle(wrapper, "display", "inline-flex");
    setStyle(wrapper, "width", std::to_string(sizePx) + "px");
    setStyle(wrapper, "height", std::to_string(sizePx) + "px");

    const auto &paths = icons::paths();
    auto it = paths.find(name);
    const char *inner = (it != paths.end()) ? it->second : "";
    std::string svg =
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"" + std::to_string(sizePx) +
        "\" height=\"" + std::to_string(sizePx) +
        "\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" "
        "stroke-linecap=\"round\" stroke-linejoin=\"round\">" +
        std::string(inner) + "</svg>";
    setHtml(wrapper, svg);
    return wrapper;
}

val appendChild(val parent, val child)
{
    parent.call<void>("appendChild", child);
    return child;
}

val appendText(val parent, const std::string &text)
{
    val node = document().call<val>("createTextNode", text);
    parent.call<void>("appendChild", node);
    return node;
}

void setText(val el, const std::string &text)
{
    if (deployment::cloud) {
        el.set("textContent", val::global("ArgusCloud")["control"].call<std::string>("translate", text));
        return;
    }
    el.set("textContent", text);
}

void setHtml(val el, const std::string &html)
{
    el.set("innerHTML", html);
}

void setAttr(val el, const std::string &name, const std::string &value)
{
    if (deployment::cloud && (name == "placeholder" || name == "aria-label" || name == "title")) {
        el.call<void>("setAttribute", name, val::global("ArgusCloud")["control"].call<std::string>("translate", value));
        return;
    }
    el.call<void>("setAttribute", name, value);
}

void removeAttr(val el, const std::string &name)
{
    el.call<void>("removeAttribute", name);
}

void addClass(val el, const std::string &cls)
{
    if (cls.empty()) return;
    el["classList"].call<void>("add", cls);
}

void removeClass(val el, const std::string &cls)
{
    if (cls.empty()) return;
    el["classList"].call<void>("remove", cls);
}

void toggleClass(val el, const std::string &cls, bool on)
{
    el["classList"].call<void>("toggle", cls, on);
}

bool hasClass(val el, const std::string &cls)
{
    return el["classList"].call<bool>("contains", cls);
}

void setStyle(val el, const std::string &prop, const std::string &value)
{
    el["style"].call<void>("setProperty", prop, value);
}

void removeEl(val el)
{
    val parent = el["parentNode"];
    if (!parent.isNull() && !parent.isUndefined())
    {
        parent.call<void>("removeChild", el);
    }
}

void empty(val el)
{
    el.set("innerHTML", std::string(""));
}

val query(const std::string &selector)
{
    return document().call<val>("querySelector", selector);
}

val query(val root, const std::string &selector)
{
    return root.call<val>("querySelector", selector);
}

void on(val el, const std::string &type, EventHandler handler)
{
    const int id = EventBridge::instance().registerHandler(std::move(handler));
    setAttr(el, "data-argus-on-" + type, std::to_string(id));
    el.call<void>("addEventListener", type, val::module_property("argusDispatchEvent"));
}

std::string val2str(val v)
{
    if (v.isNull() || v.isUndefined())
    {
        return "";
    }
    return v.as<std::string>();
}

}  // namespace argus::dom

#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>

namespace argus::dom {

using EventHandler = std::function<void(emscripten::val event)>;

emscripten::val document();
emscripten::val windowVal();
emscripten::val body();
emscripten::val byId(const std::string &id);

// Creates a bare element (no attributes set yet).
emscripten::val create(const std::string &tag);

// Convenience: create + set className in one call.
emscripten::val createEl(const std::string &tag, const std::string &className = "");

// Inline SVG icon (from the vendored lucide path data), colored via CSS
// `color` (stroke="currentColor") so it themes for free with its container.
emscripten::val icon(const std::string &name, int sizePx = 18, const std::string &extraClass = "");

emscripten::val appendChild(emscripten::val parent, emscripten::val child);
emscripten::val appendText(emscripten::val parent, const std::string &text);
void setText(emscripten::val el, const std::string &text);
void setHtml(emscripten::val el, const std::string &html);
void setAttr(emscripten::val el, const std::string &name, const std::string &value);
void removeAttr(emscripten::val el, const std::string &name);
void addClass(emscripten::val el, const std::string &cls);
void removeClass(emscripten::val el, const std::string &cls);
void toggleClass(emscripten::val el, const std::string &cls, bool on);
bool hasClass(emscripten::val el, const std::string &cls);
void setStyle(emscripten::val el, const std::string &prop, const std::string &value);
void removeEl(emscripten::val el);
void empty(emscripten::val el);
emscripten::val query(const std::string &selector);
emscripten::val query(emscripten::val root, const std::string &selector);

// Registers `handler` for `type` on `el`. Internally stores the handler in
// the global EventBridge registry and stamps a data-argus-on-<type>
// attribute on the element so the single embind-exposed dispatcher can find
// it again when the browser fires the event. All dispatch logic stays in
// C++; no hand-written JS is involved beyond Emscripten's own glue.
void on(emscripten::val el, const std::string &type, EventHandler handler);

// String helpers used throughout the UI.
std::string val2str(emscripten::val v);

}  // namespace argus::dom

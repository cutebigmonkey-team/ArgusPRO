#include "Store.h"

#include "Dom.h"

#include <emscripten/val.h>

using emscripten::val;

namespace argus::store {

std::string localStorageGet(const std::string &key)
{
    val ls = val::global("window")["localStorage"];
    val v = ls.call<val>("getItem", key);
    if (v.isNull() || v.isUndefined())
    {
        return "";
    }
    return v.as<std::string>();
}

void localStorageSet(const std::string &key, const std::string &value)
{
    val::global("window")["localStorage"].call<void>("setItem", key, value);
}

void localStorageRemove(const std::string &key)
{
    val::global("window")["localStorage"].call<void>("removeItem", key);
}

bool isAuthed()
{
    return localStorageGet("argus_authed") == "1";
}

void setAuthed(bool authed)
{
    if (authed)
    {
        localStorageSet("argus_authed", "1");
    }
    else
    {
        localStorageRemove("argus_authed");
    }
}

std::string theme()
{
    const std::string t = localStorageGet("argus-theme");
    return t.empty() ? "light" : t;
}

void setTheme(const std::string &newTheme)
{
    localStorageSet("argus-theme", newTheme);
    applyThemeToDocument();
}

void toggleTheme()
{
    setTheme(theme() == "dark" ? "light" : "dark");
}

void applyThemeToDocument()
{
    val html = val::global("document")["documentElement"];
    dom::toggleClass(html, "dark", theme() == "dark");
}

}  // namespace argus::store

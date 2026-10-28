#include "SearchInput.h"

#include "core/Dom.h"

#include <emscripten/html5.h>
#include <utility>

using emscripten::val;

namespace argus::components {

namespace {
int g_debounceToken = 0;
}

val searchInput(const std::string &placeholder, const std::string &initialValue,
                 std::function<void(const std::string &)> onDebouncedInput, const std::string &variantClass)
{
    val wrap = dom::createEl("div", std::string("search-input ") + variantClass);
    dom::appendChild(wrap, dom::icon("search", 16, "search-input__icon"));
    val input = dom::createEl("input", "search-input__field");
    dom::setAttr(input, "type", "text");
    dom::setAttr(input, "placeholder", placeholder);
    dom::setAttr(input, "value", initialValue);
    dom::appendChild(wrap, input);

    dom::on(input, "input", [onDebouncedInput](val event) {
        const std::string value = dom::val2str(event["target"]["value"]);
        const int myToken = ++g_debounceToken;

        struct Ctx { int token; std::string value; std::function<void(const std::string&)> cb; };
        auto *ctx = new Ctx{myToken, value, onDebouncedInput};
        emscripten_set_timeout(
            [](void *userData) {
                auto *c = static_cast<Ctx *>(userData);
                if (c->token == g_debounceToken)
                {
                    c->cb(c->value);
                }
                delete c;
            },
            300, ctx);
    });

    return wrap;
}

}  // namespace argus::components

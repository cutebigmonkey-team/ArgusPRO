#include "SelectDropdown.h"

#include "core/Dom.h"

#include <memory>

using emscripten::val;

namespace argus::components {

val selectDropdown(const std::string &currentValue, const std::vector<SelectOption> &options,
                    std::function<void(const std::string &)> onChange, const std::string &placeholder)
{
    std::string currentLabel = placeholder;
    for (const auto &o : options)
    {
        if (o.value == currentValue)
        {
            currentLabel = o.label;
            break;
        }
    }

    val wrapper = dom::createEl("div", "select-dropdown");

    val btn = dom::createEl("button", "select-dropdown__button");
    dom::setAttr(btn, "type", "button");
    val labelSpan = dom::createEl("span", "select-dropdown__label");
    dom::setText(labelSpan, currentLabel);
    dom::appendChild(btn, labelSpan);
    dom::appendChild(btn, dom::icon("chevron-down", 16, "select-dropdown__chevron"));
    dom::appendChild(wrapper, btn);

    val panel = dom::createEl("div", "select-dropdown__panel select-dropdown__panel--hidden");
    dom::appendChild(wrapper, panel);

    // Shared mutable scrim handle so both the toggle button and each option
    // (and the scrim's own click-outside handler) agree on how to close.
    auto scrimHolder = std::make_shared<val>(val::undefined());

    std::function<void()> closePanel = [panel, scrimHolder]() {
        dom::addClass(panel, "select-dropdown__panel--hidden");
        if (!scrimHolder->isUndefined() && !scrimHolder->isNull())
        {
            dom::removeEl(*scrimHolder);
            *scrimHolder = val::undefined();
        }
    };
    std::function<void()> openPanel = [panel, scrimHolder, closePanel]() {
        dom::removeClass(panel, "select-dropdown__panel--hidden");
        val scrim = dom::createEl("div", "dropdown-scrim");
        dom::appendChild(dom::body(), scrim);
        *scrimHolder = scrim;
        dom::on(scrim, "click", [closePanel](val) { closePanel(); });
    };

    for (const auto &o : options)
    {
        val opt = dom::createEl(
            "button", std::string("select-dropdown__option") +
                          (o.value == currentValue ? " select-dropdown__option--active" : ""));
        dom::setAttr(opt, "type", "button");
        dom::setText(opt, o.label);
        dom::on(opt, "click", [value = o.value, onChange, closePanel](val) {
            closePanel();
            onChange(value);
        });
        dom::appendChild(panel, opt);
    }

    dom::on(btn, "click", [panel, openPanel, closePanel](val event) {
        event.call<void>("stopPropagation");
        if (dom::hasClass(panel, "select-dropdown__panel--hidden"))
        {
            openPanel();
        }
        else
        {
            closePanel();
        }
    });

    return wrapper;
}

}  // namespace argus::components

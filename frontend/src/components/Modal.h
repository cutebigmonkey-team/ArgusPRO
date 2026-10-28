#pragma once

#include <emscripten/val.h>
#include <string>

namespace argus::components {

struct ModalHandle
{
    emscripten::val overlay;
    emscripten::val body;    // fill with form fields / content
    emscripten::val footer;  // fill with action buttons
};

// Builds the overlay + card + header (title/subtitle + close ×) shell and
// appends it to <body>. Clicking the backdrop or the × closes it. `sizeClass`
// is one of "" (default ~420px), "modal-card--md" (~560px), or
// "modal-card--lg" (~640px).
ModalHandle openModal(const std::string &title, const std::string &subtitle = "",
                       const std::string &sizeClass = "");

void closeModal(emscripten::val overlay);

}  // namespace argus::components

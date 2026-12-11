#pragma once

#include "core/Models.h"

#include <emscripten/val.h>

namespace argus::components {

emscripten::val postCard(const models::Post &post);
void attachPostReader(emscripten::val card, emscripten::val stats, const models::Post &post);

}  // namespace argus::components

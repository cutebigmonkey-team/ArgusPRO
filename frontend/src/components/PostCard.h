#pragma once

#include "core/Models.h"

#include <emscripten/val.h>

namespace argus::components {

emscripten::val postCard(const models::Post &post);

}  // namespace argus::components

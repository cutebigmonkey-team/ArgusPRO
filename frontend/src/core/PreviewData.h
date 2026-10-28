#pragma once

#include <nlohmann/json.hpp>
#include <string>

namespace argus::preview {
std::string fixtureUrl(const std::string &url);
nlohmann::json response(const std::string &url, nlohmann::json body);
}  // namespace argus::preview

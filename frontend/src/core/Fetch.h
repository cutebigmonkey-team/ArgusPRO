#pragma once

#include <functional>
#include <string>

#include <nlohmann/json.hpp>

namespace argus::fetch {

// GETs `url` (always same-origin — the Drogon backend at /fixtures/*.json)
// and parses the body as JSON via emscripten_fetch (Emscripten's native
// async HTTP API, no hand-written JS involved). `callback` receives
// (ok, parsedBody, httpStatus); on network error or JSON-parse failure `ok`
// is false and parsedBody is an empty object.
void getJson(const std::string &url,
             std::function<void(bool ok, nlohmann::json body, int status)> callback);

// POST/PUT/DELETE `url` with a JSON request body (Content-Type: application/json)
// and parses the response the same way getJson does. `method` is "POST", "PUT",
// or "DELETE"; `jsonBody` may be empty (e.g. for DELETE).
void sendJson(const std::string &method, const std::string &url, const std::string &jsonBody,
              std::function<void(bool ok, nlohmann::json body, int status)> callback);

}  // namespace argus::fetch

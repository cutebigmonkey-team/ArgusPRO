#include "Fetch.h"
#include "Deployment.h"
#include "PreviewData.h"
#include "Toast.h"

#include <emscripten/fetch.h>
#include <emscripten/val.h>

#include <cstring>

namespace argus::fetch {

namespace {

struct FetchContext
{
    std::function<void(bool, nlohmann::json, int)> callback;
    std::string url;
};

void handleDone(emscripten_fetch_t *fetchHandle, bool networkOk)
{
    auto *ctx = static_cast<FetchContext *>(fetchHandle->userData);
    nlohmann::json body;
    bool ok = networkOk && fetchHandle->status >= 200 && fetchHandle->status < 300;
    if (ok)
    {
        try
        {
            body = nlohmann::json::parse(fetchHandle->data,
                                          fetchHandle->data + fetchHandle->numBytes);
            if (deployment::preview) body = preview::response(ctx->url, std::move(body));
        }
        catch (const std::exception &)
        {
            ok = false;
        }
    }
    ctx->callback(ok, std::move(body), fetchHandle->status);
    delete ctx;
    emscripten_fetch_close(fetchHandle);
}

void onSuccess(emscripten_fetch_t *fetchHandle)
{
    handleDone(fetchHandle, /*networkOk=*/true);
}

void onError(emscripten_fetch_t *fetchHandle)
{
    handleDone(fetchHandle, /*networkOk=*/false);
}

}  // namespace

void getJson(const std::string &url,
             std::function<void(bool, nlohmann::json, int)> callback)
{
    if (deployment::cloud)
    {
        auto response = emscripten::val::global("ArgusCloud").call<std::string>("response", url);
        auto result = nlohmann::json::parse(response);
        const int status = result.value("status", 503);
        callback(status == 200, result["body"], status);
        return;
    }
    const auto resolved = deployment::preview ? preview::fixtureUrl(url) : url;
    if (resolved.empty())
    {
        callback(false, {{"error", "API is not connected in the Pages preview"}}, 503);
        return;
    }
    auto *ctx = new FetchContext{std::move(callback), url};

    emscripten_fetch_attr_t attr;
    emscripten_fetch_attr_init(&attr);
    std::strcpy(attr.requestMethod, "GET");
    attr.attributes = EMSCRIPTEN_FETCH_LOAD_TO_MEMORY;
    attr.onsuccess = onSuccess;
    attr.onerror = onError;
    attr.userData = ctx;
    emscripten_fetch(&attr, resolved.c_str());
}

void sendJson(const std::string &method, const std::string &url, const std::string &jsonBody,
              std::function<void(bool, nlohmann::json, int)> callback)
{
    if (deployment::cloud)
    {
        toast::show("Зміни в цьому розділі ще не підключені до хмарного сховища.", toast::Kind::Info);
        callback(false, {{"error", "Cloud writing is unavailable"}}, 503);
        return;
    }
    if (deployment::preview)
    {
        toast::show("Збереження недоступне в демоверсії: сервер ще не підключено.", toast::Kind::Info);
        callback(false, {{"error", "Read-only Pages preview"}}, 503);
        return;
    }
    auto *ctx = new FetchContext{std::move(callback)};

    emscripten_fetch_attr_t attr;
    emscripten_fetch_attr_init(&attr);
    std::strncpy(attr.requestMethod, method.c_str(), sizeof(attr.requestMethod) - 1);
    attr.attributes = EMSCRIPTEN_FETCH_LOAD_TO_MEMORY;
    attr.onsuccess = onSuccess;
    attr.onerror = onError;
    attr.userData = ctx;
    static const char *kHeaders[] = {"Content-Type", "application/json", nullptr};
    attr.requestHeaders = kHeaders;
    attr.requestData = jsonBody.c_str();
    attr.requestDataSize = jsonBody.size();
    emscripten_fetch(&attr, url.c_str());
}

}  // namespace argus::fetch

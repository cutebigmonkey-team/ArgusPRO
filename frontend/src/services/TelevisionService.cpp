#include "TelevisionService.h"

#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"

#include <emscripten/bind.h>
#include <emscripten/html5.h>

#include <utility>

using emscripten::val;
using argus::models::jsonLong;
using argus::models::jsonStr;

namespace argus::services::television {

namespace {

std::vector<Channel> g_channels;
LoadState g_channelsState = LoadState::Loading;
bool g_channelsRequested = false;
// {pageEpoch, callback} — a channels fetch is only ever started once for
// the app's lifetime (the roster is static), but the page can be mounted
// (navigated to) multiple times, so every mount's loadChannels() call needs
// its own onChange to fire, whether the fetch is still in flight, already
// resolved, or hasn't started yet.
std::vector<std::pair<int, std::function<void()>>> g_channelWaiters;

std::vector<Video> g_videos;
int g_videosTotal = 0;
LoadState g_videosState = LoadState::Loading;
int g_videoFetchEpoch = 0;  // bumped per loadVideos() call — guards against a slow, superseded fetch applying stale data

constexpr const char *kYtApiScriptId = "argus-tv-youtube-iframe-api";

// ---------------------------------------------------------------- YT bridge
//
// window.onYouTubeIframeAPIReady and a YT.Player's `events.onReady`/
// `onError` all expect JS function *values*. Rather than any hand-written
// JS, these three free functions are embind-exposed (EMSCRIPTEN_BINDINGS
// below) and handed to the JS side via val::module_property — the same
// technique core/Router.cpp already uses for `popstate`
// (val::module_property("argusOnPopState")). Only one live attempt is ever
// active, so a single pending-callback slot per event is enough (no id
// registry needed, unlike core/EventBridge's per-DOM-element handlers).

std::function<void()> g_pendingApiReady;
std::function<void()> g_pendingPlayerReady;
std::function<void()> g_pendingPlayerError;

void argusTvYtApiReady()
{
    if (g_pendingApiReady)
    {
        auto cb = std::move(g_pendingApiReady);
        g_pendingApiReady = nullptr;
        cb();
    }
}

void argusTvYtPlayerReady()
{
    if (g_pendingPlayerReady) g_pendingPlayerReady();
}

void argusTvYtPlayerError()
{
    if (g_pendingPlayerError) g_pendingPlayerError();
}

val g_currentPlayer = val::undefined();
int g_liveEpoch = 0;
int g_readyTimeoutHandle = -1;

bool youTubeApiReady()
{
    val YT = val::global("window")["YT"];
    return !YT.isUndefined() && !YT.isNull() && !YT["Player"].isUndefined() && !YT["Player"].isNull();
}

void ensureYouTubeApiLoaded(std::function<void()> onReady)
{
    if (youTubeApiReady())
    {
        onReady();
        return;
    }
    g_pendingApiReady = std::move(onReady);
    if (!dom::query("#" + std::string(kYtApiScriptId)).isNull())
    {
        return;  // script tag already present; onReady will fire once it loads
    }
    val::global("window").set("onYouTubeIframeAPIReady", val::module_property("argusTvYtApiReady"));
    val script = dom::createEl("script");
    dom::setAttr(script, "id", kYtApiScriptId);
    dom::setAttr(script, "src", "https://www.youtube.com/iframe_api");
    dom::appendChild(dom::body(), script);
}

struct AttachContext
{
    std::string iframeElementId;
    std::function<void(bool)> onResult;
    int epoch;
};

void clearReadyTimeout()
{
    if (g_readyTimeoutHandle >= 0)
    {
        emscripten_clear_timeout(g_readyTimeoutHandle);
        g_readyTimeoutHandle = -1;
    }
}

void attachPlayer(AttachContext ctx)
{
    val iframeEl = dom::byId(ctx.iframeElementId);
    if (iframeEl.isNull() || iframeEl.isUndefined())
    {
        ctx.onResult(false);
        return;
    }

    const int myEpoch = ctx.epoch;
    auto onResult = ctx.onResult;

    g_pendingPlayerReady = [myEpoch]() {
        if (myEpoch != g_liveEpoch) return;
        clearReadyTimeout();
    };
    g_pendingPlayerError = [myEpoch, onResult]() {
        if (myEpoch != g_liveEpoch) return;
        onResult(false);
    };

    val events = val::object();
    events.set("onReady", val::module_property("argusTvYtPlayerReady"));
    events.set("onError", val::module_property("argusTvYtPlayerError"));
    val opts = val::object();
    opts.set("events", events);

    try
    {
        val playerCtor = val::global("window")["YT"]["Player"];
        g_currentPlayer = playerCtor.new_(val(ctx.iframeElementId), opts);
    }
    catch (...)
    {
        onResult(false);
        return;
    }

    // 7s: observed reference-app timeout for the "Помилка 153" case, where
    // the embed loads but the player never fires onReady at all.
    auto *timeoutCtx = new std::pair<int, std::function<void(bool)>>(myEpoch, onResult);
    g_readyTimeoutHandle = emscripten_set_timeout(
        [](void *userData) {
            auto *ctx = static_cast<std::pair<int, std::function<void(bool)>> *>(userData);
            if (ctx->first == g_liveEpoch) ctx->second(false);
            delete ctx;
        },
        7000, timeoutCtx);
}

}  // namespace

void loadChannels(std::function<void()> onChange)
{
    const int myEpoch = EventBridge::instance().epoch();

    // Already resolved from an earlier mount (the roster never changes) —
    // report back on this mount's own turn instead of silently doing
    // nothing, so revisiting /tv doesn't get stuck on "Завантаження...".
    if (g_channelsState != LoadState::Loading)
    {
        onChange();
        return;
    }

    g_channelWaiters.emplace_back(myEpoch, std::move(onChange));
    if (g_channelsRequested) return;  // a fetch is already in flight; this waiter will be notified when it resolves
    g_channelsRequested = true;

    fetch::getJson("/api/tv/channels", [](bool ok, nlohmann::json body, int) {
        if (!ok || !body.contains("channels"))
        {
            g_channelsState = LoadState::Error;
        }
        else
        {
            g_channels.clear();
            for (const auto &c : body["channels"])
            {
                g_channels.push_back(Channel{jsonStr(c, "channelId"), jsonStr(c, "name"), jsonStr(c, "shortLabel"),
                                              jsonStr(c, "logoColor", "#64748b")});
            }
            g_channelsState = LoadState::Loaded;
        }
        auto waiters = std::move(g_channelWaiters);
        g_channelWaiters.clear();
        for (auto &w : waiters)
        {
            if (EventBridge::instance().epoch() == w.first) w.second();
        }
    });
}

const std::vector<Channel> &channels() { return g_channels; }
LoadState channelsState() { return g_channelsState; }

void loadVideos(const std::string &channelId, int limit, std::function<void()> onChange)
{
    const int myFetchEpoch = ++g_videoFetchEpoch;
    g_videosState = LoadState::Loading;

    const int myPageEpoch = EventBridge::instance().epoch();
    const std::string url =
        "/api/tv/videos?channelId=" + channelId + "&limit=" + std::to_string(limit);
    fetch::getJson(url, [myFetchEpoch, myPageEpoch, onChange](bool ok, nlohmann::json body, int status) {
        if (EventBridge::instance().epoch() != myPageEpoch) return;   // navigated away
        if (myFetchEpoch != g_videoFetchEpoch) return;                // superseded by a newer channel switch
        if (!ok || status >= 400 || !body.contains("videos"))
        {
            g_videosState = LoadState::Error;
            g_videos.clear();
            g_videosTotal = 0;
            onChange();
            return;
        }
        g_videos.clear();
        for (const auto &v : body["videos"])
        {
            g_videos.push_back(Video{jsonStr(v, "videoId"), jsonStr(v, "title"), jsonStr(v, "publishedAt"),
                                      jsonStr(v, "url"), jsonStr(v, "thumbnailUrl")});
        }
        g_videosTotal = static_cast<int>(jsonLong(body, "total", static_cast<long>(g_videos.size())));
        g_videosState = LoadState::Loaded;
        onChange();
    });
}

const std::vector<Video> &videos() { return g_videos; }
int videosTotal() { return g_videosTotal; }
LoadState videosState() { return g_videosState; }

void startLive(const std::string &iframeElementId, std::function<void(bool)> onResult)
{
    stopLive();
    const int myEpoch = ++g_liveEpoch;

    ensureYouTubeApiLoaded([iframeElementId, onResult, myEpoch]() {
        if (myEpoch != g_liveEpoch) return;  // stopLive()/a newer startLive() already superseded this

        // Mirrors the reference's 50ms setTimeout before constructing the
        // Player — gives the freshly-appended <iframe> a tick before
        // YT.Player looks it up by id.
        auto *ctx = new AttachContext{iframeElementId, onResult, myEpoch};
        emscripten_set_timeout(
            [](void *userData) {
                auto *ctx = static_cast<AttachContext *>(userData);
                if (ctx->epoch == g_liveEpoch) attachPlayer(*ctx);
                delete ctx;
            },
            50, ctx);
    });
}

void stopLive()
{
    ++g_liveEpoch;  // invalidate any pending timeout/onReady/onError from a previous attempt
    clearReadyTimeout();
    if (!g_currentPlayer.isUndefined() && !g_currentPlayer.isNull())
    {
        try
        {
            val destroyFn = g_currentPlayer["destroy"];
            if (!destroyFn.isUndefined()) g_currentPlayer.call<void>("destroy");
        }
        catch (...)
        {
            // player already gone (e.g. its iframe was removed first) — nothing left to release
        }
    }
    g_currentPlayer = val::undefined();
    g_pendingPlayerReady = nullptr;
    g_pendingPlayerError = nullptr;
}

}  // namespace argus::services::television

EMSCRIPTEN_BINDINGS(argus_television_youtube_bridge)
{
    emscripten::function("argusTvYtApiReady", &argus::services::television::argusTvYtApiReady);
    emscripten::function("argusTvYtPlayerReady", &argus::services::television::argusTvYtPlayerReady);
    emscripten::function("argusTvYtPlayerError", &argus::services::television::argusTvYtPlayerError);
}

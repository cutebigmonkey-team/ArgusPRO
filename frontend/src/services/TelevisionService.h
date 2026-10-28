#pragma once

#include <emscripten/val.h>
#include <functional>
#include <string>
#include <vector>

// C++ port of the reference app's Television.tsx application logic — real
// YouTube channel roster + video listing fetched from the local Drogon
// backend's /api/tv/* endpoints (backend/src/TelevisionController.cpp), and
// the same YouTube IFrame Player API integration the reference uses to
// detect a broken live embed and fall back to the video list. See
// docs/television.md.
//
// This file owns state/fetches/the YouTube player lifecycle only — no DOM
// building. TelevisionPage.cpp renders from what's exposed here.
namespace argus::services::television {

struct Channel
{
    std::string channelId, name, shortLabel, logoColor;
};

struct Video
{
    std::string videoId, title, publishedAt, url, thumbnailUrl;
};

enum class LoadState
{
    Loading,
    Loaded,
    Error,
};

// GET /api/tv/channels — fetched once per process; safe to call repeatedly
// (a no-op if already loaded/loading). `onChange` fires every time
// channelsState() transitions.
void loadChannels(std::function<void()> onChange);
const std::vector<Channel> &channels();
LoadState channelsState();

// GET /api/tv/videos?channelId=...&limit=... for one channel. Cancels any
// in-flight fetch for a previously-selected channel (epoch-guarded, same
// convention the rest of the app's fetch::getJson call sites use) so a fast
// double channel-switch can't apply a stale response.
void loadVideos(const std::string &channelId, int limit, std::function<void()> onChange);
const std::vector<Video> &videos();
int videosTotal();
LoadState videosState();

// Live-embed lifecycle. `iframeElementId` must already exist in the DOM
// (TelevisionPage builds it, then calls this) with
// src="https://www.youtube.com/embed/live_stream?channel=<id>&autoplay=1&enablejsapi=1".
// Loads the YouTube IFrame API once (idempotent across calls), attaches a
// YT.Player to that iframe, and reports success/failure via `onResult(ok)`:
// ok=false means either the API's onError fired, or onReady never fired
// within a 7s timeout (observed reference-app behavior: some channels
// return a broken embed — "Помилка 153" — that loads the iframe document
// fine but never becomes a working player).
//
// Only one live attempt is ever active — calling startLive() again (or
// stopLive()) first tears down whatever was previously attached, which is
// exactly the "switching channels stops the previous stream" requirement.
void startLive(const std::string &iframeElementId, std::function<void(bool ok)> onResult);
void stopLive();

}  // namespace argus::services::television

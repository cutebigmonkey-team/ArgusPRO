#pragma once

#include <nlohmann/json.hpp>
#include <string>

namespace argus::models {

// nlohmann::json's own .value(key, default) only falls back to `default`
// when the key is *missing* — if the key is present but JSON null (which
// our fixtures use for optional fields like imageUrl/region), .get<T>()
// throws a type_error, and Emscripten aborts the whole module on any
// uncaught C++ exception. These helpers treat missing-or-null the same way.
inline std::string jsonStr(const nlohmann::json &j, const char *key, const std::string &fallback = "")
{
    if (!j.contains(key) || j.at(key).is_null()) return fallback;
    return j.at(key).is_string() ? j.at(key).get<std::string>() : fallback;
}

inline long jsonLong(const nlohmann::json &j, const char *key, long fallback = 0)
{
    if (!j.contains(key) || j.at(key).is_null() || !j.at(key).is_number()) return fallback;
    return j.at(key).get<long>();
}

struct Post
{
    std::string id;
    std::string platform;
    std::string origin;
    std::string sourceId;
    std::string sourceName;
    std::string region;
    std::string publishedAt;
    std::string discoveredAt;
    std::string publicationDay;
    std::string text;
    std::string title;
    std::string imageUrl;  // empty = none
    std::string videoUrl;
    std::string mediaDriveId;
    std::string mediaSha;
    std::string mediaName;
    long mediaSize = 0;
    std::string url;
    std::string provider;  // native / oracle / apify
    std::string mentionTone;  // praise / criticism / other for DSNS-related posts
    long likes = 0;
    bool engagementKnown = false;
    long commentsCount = 0;
    long views = 0;
    long shares = 0;
    bool likesKnown = false, commentsKnown = false, viewsKnown = false, sharesKnown = false;
};

inline Post parsePost(const nlohmann::json &j)
{
    Post p;
    p.id = jsonStr(j, "id");
    p.platform = jsonStr(j, "platform");
    p.origin = jsonStr(j, "origin");
    p.sourceId = jsonStr(j, "sourceId");
    p.sourceName = jsonStr(j, "sourceName");
    p.region = jsonStr(j, "region");
    p.publishedAt = jsonStr(j, "publishedAt");
    p.discoveredAt = jsonStr(j, "discoveredAt");
    p.publicationDay = jsonStr(j, "publicationDay", p.publishedAt.substr(0, 10));
    p.text = jsonStr(j, "text");
    p.title = jsonStr(j, "title");
    p.imageUrl = jsonStr(j, "imageUrl");
    p.videoUrl = jsonStr(j, "videoUrl");
    p.mediaDriveId = jsonStr(j, "mediaDriveId");
    p.mediaSha = jsonStr(j, "mediaSha");
    p.mediaName = jsonStr(j, "mediaName");
    p.mediaSize = jsonLong(j, "mediaSize");
    p.url = jsonStr(j, "url");
    p.provider = jsonStr(j, "provider", "native");
    p.mentionTone = jsonStr(j, "mentionTone");
    p.likes = jsonLong(j, "likes");
    p.engagementKnown = j.value("engagementKnown", false);
    p.commentsCount = jsonLong(j, "commentsCount");
    p.views = jsonLong(j, "views");
    p.shares = jsonLong(j, "shares");
    p.likesKnown = j.value("likesKnown", j.contains("likes") && j["likes"].is_number());
    p.commentsKnown = j.value("commentsKnown", j.contains("commentsCount") && j["commentsCount"].is_number());
    p.viewsKnown = j.value("viewsKnown", j.contains("views") && j["views"].is_number());
    p.sharesKnown = j.value("sharesKnown", j.contains("shares") && j["shares"].is_number());
    return p;
}

struct Platform
{
    std::string id;
    std::string label;
};

inline Platform parsePlatform(const nlohmann::json &j)
{
    return Platform{jsonStr(j, "id"), jsonStr(j, "label")};
}

}  // namespace argus::models

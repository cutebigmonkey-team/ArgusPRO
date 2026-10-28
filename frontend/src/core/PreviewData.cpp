#include "PreviewData.h"
#include "Deployment.h"

#include <emscripten/val.h>
#include <map>
#include <set>

namespace argus::preview {
using nlohmann::json;
using emscripten::val;

std::string fixtureUrl(const std::string &url)
{
    const auto path = url.substr(0, url.find('?'));
    if (path == "/api/posts" || path == "/api/analytics/summary")
        return "./fixtures/posts.json";
    if (path == "/api/comments") return "./fixtures/comments-with-posts.json";
    if (path == "/api/platforms") return "./fixtures/platforms.json";
    if (path == "/api/sources") return "./fixtures/sources.json";
    if (path == "/api/keywords") return "./fixtures/keywords.json";
    // Unknown API endpoints fail explicitly; never fall back to a real API.
    if (path.starts_with("/api/")) return "";
    return deployment::assetUrl(url);
}

json response(const std::string &url, json body)
{
    if (!url.starts_with("/api/posts") && !url.starts_with("/api/analytics/summary"))
        return body;

    const auto pos = url.find('?');
    const auto params = val::global("URLSearchParams").new_(pos == std::string::npos ? "" : url.substr(pos));
    const auto param = [&params](const char *name) {
        const auto value = params.call<val>("get", std::string(name));
        return value.isNull() ? std::string{} : value.as<std::string>();
    };
    const auto origin = param("origin"), platform = param("platform"), region = param("region");
    const auto from = param("from"), to = param("to");
    const auto date = val::global("Date");
    const double fromMs = from.empty() ? 0 : date.call<double>("parse", from);
    const double toMs = to.empty() ? 0 : date.call<double>("parse", to);
    json posts = json::array();
    for (const auto &p : body.at("posts"))
    {
        const auto postOrigin = p.value("origin", "all");
        if (origin == "dsns" && postOrigin != "dsns") continue;
        if (origin == "general" && postOrigin == "dsns") continue;
        if (!platform.empty() && platform != "all" && p.value("platform", "") != platform) continue;
        if (!region.empty() && (!p.contains("region") || p["region"] != region)) continue;
        const double published = date.call<double>("parse", p.value("publishedAt", ""));
        if ((!from.empty() && published < fromMs) || (!to.empty() && published > toMs)) continue;
        posts.push_back(p);
    }
    if (url.starts_with("/api/posts")) return json{{"posts", posts}};

    json result = {{"totalPosts", posts.size()}, {"totalViews", 0L}, {"totalInteractions", 0L},
                   {"totalComments", 0L}, {"sentiment", {{"positive", 0}, {"neutral", 0}, {"negative", 0}}},
                   {"postsByDay", json::array()}, {"platformBreakdown", json::array()},
                   {"regionBreakdown", json::array()}};
    std::set<std::string> sources;
    std::map<std::string, long> days, platforms, regions;
    for (const auto &p : posts)
    {
        sources.insert(p.value("sourceId", ""));
        ++days[p.value("publishedAt", "").substr(0, 10)];
        ++platforms[p.value("platform", "")];
        if (p.contains("region") && p["region"].is_string()) ++regions[p["region"].get<std::string>()];
        result["totalViews"] = result["totalViews"].get<long>() + p.value("views", 0L);
        result["totalComments"] = result["totalComments"].get<long>() + p.value("commentsCount", 0L);
        result["totalInteractions"] = result["totalInteractions"].get<long>() +
            p.value("likes", 0L) + p.value("commentsCount", 0L) + p.value("shares", 0L);
    }
    // The fixture has no reliable per-post tone: leave it unclassified.
    result["uniqueSources"] = sources.size();
    for (const auto &[day, count] : days) result["postsByDay"].push_back({{"date", day}, {"posts", count}});
    for (const auto &[name, count] : platforms) result["platformBreakdown"].push_back({{"platform", name}, {"count", count}});
    for (const auto &[name, count] : regions) result["regionBreakdown"].push_back({{"region", name}, {"count", count}});
    return result;
}
}  // namespace argus::preview

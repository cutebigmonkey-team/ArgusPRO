#include "PostCard.h"

#include "core/DateUtil.h"
#include "core/Dom.h"

#include <cstdio>
#include <unordered_map>

using emscripten::val;

namespace argus::components {

namespace {

struct PlatformMeta
{
    const char *label;
    const char *color;
};

const PlatformMeta &platformMeta(const std::string &id)
{
    static const std::unordered_map<std::string, PlatformMeta> kMeta = {
        {"telegram", {"Telegram", "#229ED9"}},
        {"youtube", {"YouTube", "#FF0000"}},
        {"x", {"X", "#0F1419"}},
        {"facebook", {"Facebook", "#1877F2"}},
        {"instagram", {"Instagram", "#C13584"}},
        {"rss", {"RSS", "#F26522"}},
        {"tiktok", {"TikTok", "#111111"}},
        {"threads", {"Threads", "#000000"}},
        {"vk", {"VK", "#4C75A3"}},
        {"ok", {"OK", "#EE8208"}},
        {"max", {"MAX", "#7C3AED"}},
        {"reddit", {"Reddit", "#FF4500"}},
    };
    static const PlatformMeta kFallback{"Джерело", "#64748B"};
    auto it = kMeta.find(id);
    return it != kMeta.end() ? it->second : kFallback;
}

std::string formatCount(long n)
{
    if (n >= 1000)
    {
        char buf[16];
        std::snprintf(buf, sizeof(buf), "%.1fK", n / 1000.0);
        return std::string(buf);
    }
    return std::to_string(n);
}

}  // namespace

val postCard(const models::Post &post)
{
    val card = dom::createEl("div", "post-card");

    const bool hasVideo = !post.videoUrl.empty();
    const bool hasImage = !post.imageUrl.empty();
    const bool hasArchive = !post.mediaDriveId.empty() && post.mediaSize > 0 && post.mediaSize <= 8L * 1024L * 1024L;
    if (hasVideo || hasImage || hasArchive)
    {
        val thumbWrap = dom::createEl("div", "post-card__thumb");
        if (hasVideo)
        {
            val video = dom::createEl("video", "post-card__thumb-video");
            video.set("controls", true);
            video.set("preload", std::string("none"));
            video.set("playsInline", true);
            if (hasImage) dom::setAttr(video, "poster", post.imageUrl);
            dom::setAttr(video, "src", post.videoUrl);
            dom::appendChild(thumbWrap, video);
        }
        else
        {
            val img = dom::createEl("img", "post-card__thumb-img");
            dom::setAttr(img, "alt", "");
            dom::setAttr(img, "decoding", "async");
            if (hasImage)
            {
                dom::setAttr(img, "src", post.imageUrl);
                dom::setAttr(img, "loading", "lazy");
                dom::on(img, "error", [thumbWrap](val) mutable {
                    dom::addClass(thumbWrap, "post-card__thumb--fallback");
                    dom::empty(thumbWrap);
                    dom::appendChild(thumbWrap, dom::icon("image", 22));
                });
            }
            else
            {
                dom::setAttr(img, "data-argus-drive-id", post.mediaDriveId);
                dom::setAttr(img, "data-argus-sha", post.mediaSha);
                dom::setAttr(img, "data-argus-size", std::to_string(post.mediaSize));
                dom::setAttr(img, "data-argus-name", post.mediaName);
            }
            dom::appendChild(thumbWrap, img);
        }
        dom::appendChild(card, thumbWrap);
    }

    val body = dom::createEl("div", "post-card__body");

    val meta = dom::createEl("div", "post-card__meta");
    const PlatformMeta &pm = platformMeta(post.platform);
    val badge = dom::createEl("span", "post-card__platform-badge");
    dom::setStyle(badge, "background-color", pm.color);
    dom::setText(badge, pm.label);
    dom::appendChild(meta, badge);

    if (!post.mentionTone.empty())
    {
        val tone = dom::createEl(
            "span", "post-card__mention-tone post-card__mention-tone--" + post.mentionTone);
        if (post.mentionTone == "praise") dom::setText(tone, "Хвалять / дякують");
        else if (post.mentionTone == "criticism") dom::setText(tone, "Критикують / скаржаться");
        else dom::setText(tone, "Згадка про ДСНС");
        dom::appendChild(meta, tone);
    }

    val source = dom::createEl("span", "post-card__source");
    dom::setText(source, post.sourceName.empty() ? "Невідоме джерело" : post.sourceName);
    dom::appendChild(meta, source);

    val provider = dom::createEl("span", "post-card__provider");
    {
        std::string label = "native";
        if (post.provider == "apify") label = "apify";
        else if (post.provider == "oracle" || post.provider == "crawlee_cloud") label = "oracle";
        else if (!post.provider.empty()) label = post.provider;
        dom::setText(provider, label);
        dom::setAttr(provider, "title", "Провайдер збору: " + label);
    }
    dom::appendChild(meta, provider);

    val dot = dom::createEl("span", "post-card__meta-dot");
    dom::setText(dot, "·");
    dom::appendChild(meta, dot);

    val time = dom::createEl("span", "post-card__time");
    dom::setText(time, post.publishedAt.empty() ? "Дата публікації невідома" : dateutil::relativeFromNow(post.publishedAt));
    if (!post.discoveredAt.empty()) dom::appendText(time, " · Виявлено " + dateutil::relativeFromNow(post.discoveredAt));
    dom::appendChild(meta, time);
    dom::appendChild(body, meta);

    std::string caption = post.text;
    if (caption.find_first_not_of(" \t\n\r") == std::string::npos)
        caption = hasVideo ? "Відео" : ((hasImage || hasArchive) ? "Фото" : "");
    if (!caption.empty())
    {
        val text = dom::createEl("div", "post-card__text");
        dom::setText(text, caption);
        dom::appendChild(body, text);
    }

    val stats = dom::createEl("div", "post-card__stats");

    auto addStat = [&](const char *icon, long value, bool known, const std::string &label) {
        if (!known) return;
        val stat = dom::createEl("span", "post-card__stat");
        dom::appendChild(stat, dom::icon(icon, 14));
        dom::appendText(stat, formatCount(value));
        dom::setAttr(stat, "title", label + ": " + std::to_string(value));
        dom::appendChild(stats, stat);
    };
    addStat("thumbs-up", post.likes, post.likesKnown, "Реакції");
    addStat("message-circle", post.commentsCount, post.commentsKnown, "Коментарі");
    addStat("eye", post.views, post.viewsKnown, "Перегляди");

    if (!post.url.empty())
    {
        val link = dom::createEl("a", "post-card__external-link");
        dom::setAttr(link, "href", post.url);
        dom::setAttr(link, "target", "_blank");
        dom::setAttr(link, "rel", "noopener noreferrer");
        dom::appendChild(link, dom::icon("external-link", 14));
        dom::appendChild(stats, link);
    }

    dom::appendChild(body, stats);
    dom::appendChild(card, body);

    return card;
}

}  // namespace argus::components

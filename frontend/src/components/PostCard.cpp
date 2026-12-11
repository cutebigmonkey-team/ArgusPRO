#include "PostCard.h"

#include "core/DateUtil.h"
#include "core/Deployment.h"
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
        {"rutube", {"RuTube", "#16385D"}},
        {"yandex", {"Yandex", "#C73519"}},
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

void attachPostReader(val card, val stats, const models::Post &post)
{
    // A fast feed page can precede the full archive. Keep its exact record
    // with the DOM node, without registering one permanent WASM callback per row.
    val data = val::object();
    data.set("id", post.id);
    data.set("platform", post.platform);
    data.set("sourceName", post.sourceName);
    data.set("title", post.title);
    data.set("text", post.text);
    data.set("url", post.url);
    data.set("publishedAt", post.publishedAt);
    data.set("discoveredAt", post.discoveredAt);
    data.set("textMayBeTruncated", post.textMayBeTruncated);
    if (post.likesKnown) data.set("likes", post.likes);
    if (post.commentsKnown) data.set("commentsCount", post.commentsCount);
    if (post.sharesKnown) data.set("shares", post.shares);
    if (post.viewsKnown) data.set("views", post.views);
    card.set("argusPost", data);
    dom::addClass(card, "post-readable");
    val button = dom::createEl("button", "post-reader-open");
    dom::setAttr(button, "type", "button");
    dom::setAttr(button, "aria-haspopup", "dialog");
    dom::setText(button, "Відкрити пост");
    dom::appendChild(button, dom::icon("chevron-right", 15));
    dom::appendChild(stats, button);
}

val postCard(const models::Post &post)
{
    val card = dom::createEl("div", "post-card");

    if (!post.imageUrl.empty())
    {
        val thumbWrap = dom::createEl("div", "post-card__thumb");
        val img = dom::createEl("img", "post-card__thumb-img");
        dom::setAttr(img, "src", post.imageUrl);
        dom::setAttr(img, "alt", "");
        dom::on(img, "error", [thumbWrap](val) mutable {
            dom::addClass(thumbWrap, "post-card__thumb--fallback");
            dom::empty(thumbWrap);
            dom::appendChild(thumbWrap, dom::icon("image", 22));
        });
        dom::appendChild(thumbWrap, img);
        dom::appendChild(card, thumbWrap);
    }
    else
    {
        val thumbWrap = dom::createEl("div", "post-card__thumb post-card__thumb--fallback");
        dom::appendChild(thumbWrap, dom::icon("image", 22));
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

    val text = dom::createEl("div", "post-card__text");
    dom::setText(text, post.text.empty() ? (post.sourceName + " — пост без тексту (фото/відео)")
                                          : post.text);
    dom::appendChild(body, text);

    val stats = dom::createEl("div", "post-card__stats");

    val likes = dom::createEl("span", "post-card__stat");
    dom::appendChild(likes, dom::icon("thumbs-up", 14));
    dom::appendText(likes, post.likesKnown ? formatCount(post.likes) : "—");
    dom::setAttr(likes,"title",post.likesKnown ? "Реакції: " + std::to_string(post.likes) : "Джерело не надало кількість реакцій");
    dom::appendChild(stats, likes);

    val comments = dom::createEl("span", "post-card__stat");
    dom::appendChild(comments, dom::icon("message-circle", 14));
    dom::appendText(comments, post.commentsKnown ? formatCount(post.commentsCount) : "—");
    dom::setAttr(comments,"title",post.commentsKnown ? "Коментарі: " + std::to_string(post.commentsCount) : "Джерело не надало кількість коментарів");
    dom::appendChild(stats, comments);

    val views = dom::createEl("span", "post-card__stat");
    dom::appendChild(views, dom::icon("eye", 14));
    dom::appendText(views, post.viewsKnown ? formatCount(post.views) : "—");
    dom::setAttr(views,"title",post.viewsKnown ? "Перегляди: " + std::to_string(post.views) : "Джерело не надало кількість переглядів");
    dom::appendChild(stats, views);

    if (deployment::cloud)
        attachPostReader(card, stats, post);
    else if (!post.url.empty())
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

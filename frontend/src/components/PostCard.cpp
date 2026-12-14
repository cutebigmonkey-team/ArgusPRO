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
        if (deployment::cloud && dom::val2str(dom::document()["documentElement"]["lang"]) != "en")
        {
            const bool million = n >= 1000000;
            std::snprintf(buf, sizeof(buf), "%.1f", n / (million ? 1000000.0 : 1000.0));
            std::string formatted(buf);
            const auto dot = formatted.find('.');
            if (dot != std::string::npos) formatted[dot] = ',';
            return formatted + (million ? " млн" : " тис.");
        }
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
    if (!post.sourceName.empty()) dom::setAttr(button, "aria-description", post.sourceName);
    dom::setText(button, "Відкрити пост");
    dom::appendChild(button, dom::icon("chevron-right", 15));
    dom::appendChild(stats, button);
}

val postCard(const models::Post &post)
{
    val card = dom::createEl(deployment::cloud ? "article" : "div", "post-card");

    if (!post.imageUrl.empty())
    {
        val thumbWrap = dom::createEl("div", "post-card__thumb");
        val img = dom::createEl("img", "post-card__thumb-img");
        if (deployment::cloud)
        {
            dom::setAttr(img, "loading", "lazy");
            dom::setAttr(img, "decoding", "async");
            dom::setAttr(img, "referrerpolicy", "no-referrer");
        }
        dom::setAttr(img, "src", post.imageUrl);
        dom::setAttr(img, "alt", "");
        dom::on(img, "error", [](val event) {
            const auto thumbWrap = event["currentTarget"]["parentElement"];
            if (thumbWrap.isNull()) return;
            dom::addClass(thumbWrap, "post-card__thumb--fallback");
            dom::empty(thumbWrap);
            dom::appendChild(thumbWrap, dom::icon("image", 22));
        });
        dom::appendChild(thumbWrap, img);
        dom::appendChild(card, thumbWrap);
    }
    else if (!deployment::cloud)
    {
        val thumbWrap = dom::createEl("div", "post-card__thumb post-card__thumb--fallback");
        dom::appendChild(thumbWrap, dom::icon("image", 22));
        dom::appendChild(card, thumbWrap);
    }

    val body = dom::createEl("div", "post-card__body");

    val meta = dom::createEl("div", "post-card__meta");
    const PlatformMeta &pm = platformMeta(post.platform);
    val badge = dom::createEl("span", "post-card__platform-badge");
    dom::setStyle(badge, deployment::cloud ? "--feed-channel" : "background-color", pm.color);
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
    if (post.sourceName.empty()) dom::setText(source, "Невідоме джерело");
    else source.set("textContent", post.sourceName);
    dom::appendChild(meta, source);

    val provider = dom::createEl("span", "post-card__provider");
    {
        std::string label = "native";
        if (post.provider == "apify") label = "apify";
        else if (post.provider == "oracle" || post.provider == "crawlee_cloud") label = "oracle";
        else if (!post.provider.empty()) label = post.provider;
        if (deployment::cloud)
        {
            const bool english = dom::val2str(dom::document()["documentElement"]["lang"]) == "en";
            if (label == "native") label = english ? "Direct" : "Прямий збір";
            else if (label == "apify") label = "Apify";
            else if (post.provider == "crawlee_cloud") label = "Crawlee Cloud";
            else if (label == "oracle") label = "Oracle";
        }
        dom::setText(provider, label);
        dom::setAttr(provider, "title", "Провайдер збору: " + label);
    }
    dom::appendChild(meta, provider);

    if (!deployment::cloud)
    {
        val dot = dom::createEl("span", "post-card__meta-dot");
        dom::setText(dot, "·");
        dom::appendChild(meta, dot);
    }

    val time = dom::createEl("span", "post-card__time");
    dom::setText(time, post.publishedAt.empty() ? "Дата публікації невідома" : dateutil::relativeFromNow(post.publishedAt));
    if (!post.discoveredAt.empty()) dom::appendText(time, " · Виявлено " + dateutil::relativeFromNow(post.discoveredAt));
    dom::appendChild(meta, time);
    dom::appendChild(body, meta);

    val text = dom::createEl("div", "post-card__text");
    if (deployment::cloud)
    {
        dom::setAttr(text, "dir", "auto");
        if (!post.text.empty()) text.set("textContent", post.text);
        else if (!post.title.empty()) text.set("textContent", post.title);
        else dom::setText(text, "Немає збереженого тексту");
    }
    else dom::setText(text, post.text.empty() ? (post.sourceName + " — пост без тексту (фото/відео)") : post.text);
    dom::appendChild(body, text);

    val stats = dom::createEl("div", "post-card__stats");

    auto addStat = [&](const char *icon, long count, bool known, const char *label, const char *missing) {
        val stat = dom::createEl("span", "post-card__stat");
        dom::appendChild(stat, dom::icon(icon, 14));
        dom::appendText(stat, known ? formatCount(count) : "—");
        dom::setAttr(stat, "title", known ? std::string(label) + ": " + std::to_string(count) : missing);
        if (deployment::cloud) dom::setAttr(stat, "role", "img");
        dom::appendChild(stats, stat);
    };
    addStat("thumbs-up", post.likes, post.likesKnown, "Реакції", "Джерело не надало кількість реакцій");
    addStat("message-circle", post.commentsCount, post.commentsKnown, "Коментарі", "Джерело не надало кількість коментарів");
    if (deployment::cloud && post.sharesKnown) addStat("upload", post.shares, true, "Поширення", "");
    addStat("eye", post.views, post.viewsKnown, "Перегляди", "Джерело не надало кількість переглядів");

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

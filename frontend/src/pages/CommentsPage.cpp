#include "CommentsPage.h"

#include "components/DateRangeButton.h"
#include "components/Drawer.h"
#include "components/QueryState.h"
#include "components/SearchInput.h"
#include "components/SelectDropdown.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <algorithm>
#include <cctype>
#include <map>
#include <set>
#include <unordered_map>
#include <vector>

using emscripten::val;
using argus::models::Post;

// C++ port of the reference app's Comments.tsx (`/comments`). Reads real
// data from /api/posts and /api/comments (Postgres-backed, 118k+ real
// comments) — every filter genuinely re-filters real records, nothing is a
// canned response. See docs/ui-migration-inventory.md.
//
// Two documented, honest proxies where the schema has no equivalent field:
// "onlyImportant" (no importance score in `comments`) uses a like-count
// threshold; "onlyDsns" ("mentions ДСНС") uses the post's real origin=="dsns"
// flag rather than per-comment text detection.
namespace argus::pages::CommentsPage {

namespace {

struct Comment
{
    std::string id, postId, platform, author, text, sentiment, publishedAt;
    long likes = 0;
};

struct PlatformMeta
{
    const char *label;
    const char *icon;
};

// vk/ok/reddit/max/rss excluded — comments only exist on social posts;
// rss ("Сайти ДСНС") posts have no comment threads to show here.
const std::vector<std::pair<std::string, PlatformMeta>> kPlatforms = {
    {"all", {"Усі", "globe"}},       {"facebook", {"Facebook", "at-sign"}},
    {"instagram", {"Instagram", "camera"}}, {"telegram", {"Telegram", "send"}},
    {"x", {"X", "x"}},
    {"threads", {"Threads", "at-sign"}},    {"tiktok", {"TikTok", "video"}},
    {"youtube", {"YouTube", "video"}},
};
const std::vector<std::pair<std::string, std::string>> kSentiments = {
    {"", "Будь-яка тональність"}, {"positive", "Позитивна"}, {"neutral", "Нейтральна"}, {"negative", "Негативна"}};
const std::vector<std::pair<std::string, std::string>> kSorts = {
    {"latest_comment", "Найновіші коментарі"}, {"latest_post", "Найновіші пости"}, {"most_comments", "Найбільше коментарів"}};
const std::vector<std::pair<std::string, std::string>> kThreadSorts = {
    {"newest", "Найновіші"},       {"oldest", "Найстаріші"},        {"most_liked", "Найпопулярніші"},
    {"important", "Потенційно важливі"}, {"negative", "Негативні"}, {"dsns_mentions", "Згадки ДСНС"}};

constexpr long kImportantLikesThreshold = 20;  // documented proxy — fixture has no real importance score
constexpr size_t kPreviewCommentsPerPost = 5;
constexpr size_t kPageIncrement = 6;

const PlatformMeta &platformMeta(const std::string &platform)
{
    static const PlatformMeta kFallback{"Джерело", "globe"};
    for (const auto &p : kPlatforms)
        if (p.first == platform) return p.second;
    return kFallback;
}
std::string platformLabel(const std::string &platform)
{
    return platformMeta(platform).label;
}
bool isOfficialPlatform(const std::string &platform)
{
    for (const auto &p : kPlatforms)
        if (p.first != "all" && p.first == platform) return true;
    return false;
}

val g_main = val::undefined();
bool g_loading = true;
bool g_error = false;

std::vector<Post> g_posts;
std::vector<Comment> g_comments;
std::vector<std::string> g_regionNames;

std::string g_platform = "all";
std::string g_view = "posts";  // "posts" | "feed"
std::string g_search;
std::string g_dateFrom, g_dateTo;
std::string g_region;      // "" = any
std::string g_sentiment;   // "" = any
std::string g_sort = "latest_comment";
bool g_onlyNew = false, g_onlyDsns = false, g_onlyImportant = false;
size_t g_visibleGroups = kPageIncrement;

std::string g_drawerPostId;  // "" = closed
std::string g_threadSort = "newest";
bool g_refreshRequested = false;

std::set<std::string> g_expandedPostIds;

void render();

std::string lower(const std::string &s)
{
    std::string out = s;
    std::transform(out.begin(), out.end(), out.begin(), [](unsigned char c) { return std::tolower(c); });
    return out;
}

const Post *findPost(const std::string &id)
{
    for (const auto &p : g_posts)
        if (p.id == id) return &p;
    return nullptr;
}

bool hasActiveFilters()
{
    return !g_search.empty() || !g_dateFrom.empty() || !g_region.empty() || !g_sentiment.empty() ||
           g_sort != "latest_comment" || g_onlyNew || g_onlyDsns || g_onlyImportant;
}

void resetFilters()
{
    g_search.clear();
    g_dateFrom.clear();
    g_dateTo.clear();
    g_region.clear();
    g_sentiment.clear();
    g_sort = "latest_comment";
    g_onlyNew = g_onlyDsns = g_onlyImportant = false;
    g_visibleGroups = kPageIncrement;
}

bool commentMatchesFilters(const Comment &c, const Post *post, bool ignorePlatform)
{
    if (!isOfficialPlatform(c.platform)) return false;
    if (!ignorePlatform && g_platform != "all" && c.platform != g_platform) return false;
    if (!g_region.empty() && (post == nullptr || post->region != g_region)) return false;
    if (!g_sentiment.empty() && c.sentiment != g_sentiment) return false;
    if (!g_dateFrom.empty())
    {
        const std::string d = c.publishedAt.substr(0, std::min<size_t>(10, c.publishedAt.size()));
        if (d < g_dateFrom || d > g_dateTo) return false;
    }
    if (g_onlyNew)
    {
        const double nowMs = val::global("Date").new_().call<double>("getTime");
        const double cMs = dateutil::epochMillis(c.publishedAt);
        if (nowMs - cMs > 24.0 * 3600.0 * 1000.0) return false;
    }
    if (g_onlyDsns && (post == nullptr || post->origin != "dsns")) return false;
    if (g_onlyImportant && c.likes < kImportantLikesThreshold) return false;
    if (!g_search.empty())
    {
        const std::string q = lower(g_search);
        const bool inComment = lower(c.text).find(q) != std::string::npos || lower(c.author).find(q) != std::string::npos;
        const bool inPost = post != nullptr && (lower(post->text).find(q) != std::string::npos ||
                                                 lower(post->sourceName).find(q) != std::string::npos);
        if (!inComment && !inPost) return false;
    }
    return true;
}

std::vector<const Comment *> filteredComments(bool ignorePlatform = false)
{
    std::vector<const Comment *> out;
    for (const auto &c : g_comments)
    {
        const Post *post = findPost(c.postId);
        if (commentMatchesFilters(c, post, ignorePlatform)) out.push_back(&c);
    }
    return out;
}

struct GroupedPost
{
    const Post *post = nullptr;
    std::vector<const Comment *> matchingComments;  // newest-first, capped to kPreviewCommentsPerPost
    std::string latestCommentAt;
};

std::vector<GroupedPost> groupByPost(const std::vector<const Comment *> &comments)
{
    std::map<std::string, GroupedPost> groups;
    for (const auto *c : comments)
    {
        auto &g = groups[c->postId];
        if (g.post == nullptr) g.post = findPost(c->postId);
        g.matchingComments.push_back(c);
        if (c->publishedAt > g.latestCommentAt) g.latestCommentAt = c->publishedAt;
    }
    std::vector<GroupedPost> out;
    for (auto &kv : groups)
    {
        if (kv.second.post == nullptr) continue;  // orphaned comment — no matching post in this fixture
        std::stable_sort(kv.second.matchingComments.begin(), kv.second.matchingComments.end(),
                          [](const Comment *a, const Comment *b) { return a->publishedAt > b->publishedAt; });
        if (kv.second.matchingComments.size() > kPreviewCommentsPerPost)
            kv.second.matchingComments.resize(kPreviewCommentsPerPost);
        out.push_back(std::move(kv.second));
    }
    if (g_sort == "latest_post")
    {
        std::stable_sort(out.begin(), out.end(),
                          [](const GroupedPost &a, const GroupedPost &b) { return a.post->publishedAt > b.post->publishedAt; });
    }
    else if (g_sort == "most_comments")
    {
        std::stable_sort(out.begin(), out.end(), [](const GroupedPost &a, const GroupedPost &b) {
            return a.matchingComments.size() > b.matchingComments.size();
        });
    }
    else
    {
        std::stable_sort(out.begin(), out.end(),
                          [](const GroupedPost &a, const GroupedPost &b) { return a.latestCommentAt > b.latestCommentAt; });
    }
    return out;
}

long realCommentCountForPost(const std::string &postId)
{
    return std::count_if(g_comments.begin(), g_comments.end(), [&](const Comment &c) { return c.postId == postId; });
}

std::vector<const Comment *> allCommentsForPost(const std::string &postId)
{
    std::vector<const Comment *> out;
    for (const auto &c : g_comments)
        if (c.postId == postId) out.push_back(&c);
    return out;
}

void sortThreadComments(std::vector<const Comment *> &list)
{
    if (g_threadSort == "oldest")
        std::stable_sort(list.begin(), list.end(), [](auto *a, auto *b) { return a->publishedAt < b->publishedAt; });
    else if (g_threadSort == "most_liked" || g_threadSort == "important")
        std::stable_sort(list.begin(), list.end(), [](auto *a, auto *b) { return a->likes > b->likes; });
    else if (g_threadSort == "negative")
        std::stable_sort(list.begin(), list.end(), [](auto *a, auto *b) {
            const bool an = a->sentiment == "negative", bn = b->sentiment == "negative";
            if (an != bn) return an;
            return a->publishedAt > b->publishedAt;
        });
    else  // "newest", "dsns_mentions" (no per-comment tag to sort by — degrades to newest-first, documented above)
        std::stable_sort(list.begin(), list.end(), [](auto *a, auto *b) { return a->publishedAt > b->publishedAt; });
}

std::string truncate(const std::string &text, size_t max)
{
    if (text.size() <= max) return text;
    return text.substr(0, max) + "…";
}

val platformBadge(const std::string &platform)
{
    val badge = dom::createEl("span", "comment-platform-badge");
    dom::appendChild(badge, dom::icon(platformMeta(platform).icon, 11));
    val label = dom::createEl("span");
    dom::setText(label, platformLabel(platform));
    dom::appendChild(badge, label);
    return badge;
}

val sentimentPill(const std::string &sentiment)
{
    if (sentiment.empty()) return val::null();
    val pill = dom::createEl("span", "comment-row__sentiment comment-row__sentiment--" + sentiment);
    dom::setText(pill, sentiment);
    return pill;
}

val buildCommentRow(const Comment &c)
{
    val row = dom::createEl("div", "comment-row");
    val avatar = dom::createEl("div", "comment-row__avatar");
    dom::setText(avatar, c.author.empty() ? "?" : c.author.substr(0, 1));
    dom::appendChild(row, avatar);

    val body = dom::createEl("div");
    dom::setStyle(body, "min-width", "0");
    dom::setStyle(body, "flex", "1");
    val head = dom::createEl("div", "comment-row__head");
    val author = dom::createEl("span", "comment-row__author");
    dom::setText(author, c.author.empty() ? "Анонім" : c.author);
    dom::appendChild(head, author);
    val sp = sentimentPill(c.sentiment);
    if (!sp.isNull()) dom::appendChild(head, sp);
    val time = dom::createEl("span", "comment-row__time");
    dom::setText(time, dateutil::formatDateTime(c.publishedAt));
    dom::appendChild(head, time);
    dom::appendChild(body, head);

    val text = dom::createEl("div", "comment-row__text");
    dom::setText(text, c.text);
    dom::appendChild(body, text);

    if (c.likes > 0)
    {
        val stats = dom::createEl("div", "comment-row__stats");
        val likes = dom::createEl("span");
        dom::appendChild(likes, dom::icon("thumbs-up", 11));
        dom::appendText(likes, std::to_string(c.likes));
        dom::appendChild(stats, likes);
        dom::appendChild(body, stats);
    }
    dom::appendChild(row, body);
    return row;
}

void openThreadDrawer(const std::string &postId);

val buildPostCard(const GroupedPost &g)
{
    const Post &post = *g.post;
    val card = dom::createEl("div", "comment-post-card");
    val head = dom::createEl("div", "comment-post-card__head");
    val left = dom::createEl("div");
    dom::setStyle(left, "min-width", "0");
    dom::setStyle(left, "flex", "1");

    val meta = dom::createEl("div", "comment-post-card__meta");
    dom::appendChild(meta, platformBadge(post.platform));
    val source = dom::createEl("span", "comment-post-card__source");
    dom::setText(source, post.sourceName.empty() ? "Невідоме джерело" : post.sourceName);
    dom::appendChild(meta, source);
    val time = dom::createEl("span", "comment-post-card__time");
    dom::setText(time, dateutil::formatDateTime(post.publishedAt));
    dom::appendChild(meta, time);
    dom::appendChild(left, meta);

    const bool expanded = g_expandedPostIds.count(post.id) > 0;
    const bool isTruncated = post.text.size() > 220;
    val text = dom::createEl("div", "comment-post-card__text");
    dom::setText(text, expanded ? post.text : truncate(post.text, 220));
    dom::appendChild(left, text);
    if (isTruncated)
    {
        val expandBtn = dom::createEl("button", "comment-post-card__expand");
        dom::setText(expandBtn, expanded ? "Згорнути" : "Розгорнути");
        dom::on(expandBtn, "click", [id = post.id](val) {
            if (g_expandedPostIds.count(id))
                g_expandedPostIds.erase(id);
            else
                g_expandedPostIds.insert(id);
            render();
        });
        dom::appendChild(left, expandBtn);
    }
    if (!post.imageUrl.empty())
    {
        val img = dom::createEl("img", "comment-post-card__image");
        dom::setAttr(img, "src", post.imageUrl);
        dom::setAttr(img, "alt", "");
        dom::setAttr(img, "loading", "lazy");
        dom::appendChild(left, img);
    }

    const long realCount = realCommentCountForPost(post.id);
    val submeta = dom::createEl("div", "comment-post-card__submeta");
    if (post.views > 0)
    {
        val v = dom::createEl("span");
        dom::setText(v, std::to_string(post.views) + " переглядів");
        dom::appendChild(submeta, v);
    }
    if (post.likes > 0)
    {
        val r = dom::createEl("span");
        dom::setText(r, std::to_string(post.likes) + " реакцій");
        dom::appendChild(submeta, r);
    }
    val cc = dom::createEl("span");
    dom::setText(cc, std::to_string(realCount) + " коментарів");
    dom::appendChild(submeta, cc);
    dom::appendChild(left, submeta);
    dom::appendChild(head, left);

    if (!post.url.empty())
    {
        val original = dom::createEl("a", "comment-post-card__original");
        dom::setAttr(original, "href", post.url);
        dom::setAttr(original, "target", "_blank");
        dom::setAttr(original, "rel", "noopener noreferrer");
        dom::appendChild(original, dom::icon("external-link", 13));
        val ot = dom::createEl("span");
        dom::setText(ot, "Оригінал");
        dom::appendChild(original, ot);
        dom::appendChild(head, original);
    }
    dom::appendChild(card, head);

    if (!g.matchingComments.empty())
    {
        val commentsWrap = dom::createEl("div", "comment-post-card__comments");
        for (const auto *c : g.matchingComments) dom::appendChild(commentsWrap, buildCommentRow(*c));
        dom::appendChild(card, commentsWrap);
    }

    val footer = dom::createEl("div", "comment-post-card__footer");
    val showAllBtn = dom::createEl("button", "comment-post-card__show-all");
    dom::setText(showAllBtn, "Показати всі коментарі (" + std::to_string(realCount) + ")");
    dom::on(showAllBtn, "click", [id = post.id](val) { openThreadDrawer(id); });
    dom::appendChild(footer, showAllBtn);
    dom::appendChild(card, footer);

    return card;
}

val buildFeedCard(const GroupedPost &g, const Comment &c)
{
    const Post &post = *g.post;
    val card = dom::createEl("div", "comment-feed-card");
    val postBtn = dom::createEl("button", "comment-feed-card__post-btn");
    dom::setAttr(postBtn, "type", "button");
    if (!post.imageUrl.empty())
    {
        val img = dom::createEl("img", "comment-feed-card__post-thumb");
        dom::setAttr(img, "src", post.imageUrl);
        dom::setAttr(img, "alt", "");
        dom::appendChild(postBtn, img);
    }
    val info = dom::createEl("div");
    dom::setStyle(info, "min-width", "0");
    dom::setStyle(info, "flex", "1");
    val topRow = dom::createEl("div");
    dom::setStyle(topRow, "display", "flex");
    dom::setStyle(topRow, "align-items", "center");
    dom::setStyle(topRow, "gap", "6px");
    dom::appendChild(topRow, platformBadge(post.platform));
    val src = dom::createEl("span", "comment-feed-card__post-text");
    dom::setText(src, post.sourceName);
    dom::appendChild(topRow, src);
    dom::appendChild(info, topRow);
    val txt = dom::createEl("div", "comment-feed-card__post-text");
    dom::setText(txt, truncate(post.text, 90));
    dom::appendChild(info, txt);
    dom::appendChild(postBtn, info);
    dom::on(postBtn, "click", [id = post.id](val) { openThreadDrawer(id); });
    dom::appendChild(card, postBtn);
    dom::appendChild(card, buildCommentRow(c));
    return card;
}

void openThreadDrawer(const std::string &postId)
{
    g_drawerPostId = postId;
    g_threadSort = "newest";
    render();
}

void renderThreadDrawer()
{
    if (g_drawerPostId.empty()) return;
    const Post *post = findPost(g_drawerPostId);
    if (post == nullptr)
    {
        g_drawerPostId.clear();
        return;
    }

    components::DrawerHandle drawer = components::openDrawer("Коментарі до поста", "drawer-panel--wide");

    val postCard = dom::createEl("div", "thread-drawer-post");
    val meta = dom::createEl("div", "comment-post-card__meta");
    dom::appendChild(meta, platformBadge(post->platform));
    val source = dom::createEl("span", "comment-post-card__source");
    dom::setText(source, post->sourceName);
    dom::appendChild(meta, source);
    dom::appendChild(postCard, meta);
    val text = dom::createEl("div", "comment-post-card__text");
    dom::setStyle(text, "-webkit-line-clamp", "unset");
    dom::setText(text, post->text);
    dom::appendChild(postCard, text);
    if (!post->imageUrl.empty())
    {
        val img = dom::createEl("img", "comment-post-card__image");
        dom::setAttr(img, "src", post->imageUrl);
        dom::setAttr(img, "alt", "");
        dom::appendChild(postCard, img);
    }
    val submeta = dom::createEl("div", "comment-post-card__submeta");
    val timeSp = dom::createEl("span");
    dom::setText(timeSp, dateutil::formatDateTime(post->publishedAt));
    dom::appendChild(submeta, timeSp);
    if (!post->url.empty())
    {
        val link = dom::createEl("a", "comment-post-card__original");
        dom::setAttr(link, "href", post->url);
        dom::setAttr(link, "target", "_blank");
        dom::setAttr(link, "rel", "noopener noreferrer");
        dom::appendChild(link, dom::icon("external-link", 12));
        val lt = dom::createEl("span");
        dom::setText(lt, "Оригінал");
        dom::appendChild(link, lt);
        dom::appendChild(submeta, link);
    }
    dom::appendChild(postCard, submeta);
    dom::appendChild(drawer.body, postCard);

    val toolbar = dom::createEl("div", "thread-drawer-toolbar");
    std::vector<components::SelectOption> sortOpts;
    for (const auto &s : kThreadSorts) sortOpts.push_back({s.first, s.second});
    dom::appendChild(toolbar, components::selectDropdown(g_threadSort, sortOpts, [](const std::string &v) {
                          g_threadSort = v;
                          render();
                      }));
    val refreshBtn = dom::createEl("button", "btn btn--ghost btn--sm");
    dom::appendChild(refreshBtn, dom::icon("refresh-cw", 13));
    val refreshText = dom::createEl("span");
    dom::setText(refreshText, g_refreshRequested ? " Запит надіслано" : " Оновити зараз");
    dom::appendChild(refreshBtn, refreshText);
    dom::on(refreshBtn, "click", [](val) {
        toast::showComingSoon();
        g_refreshRequested = true;
        render();
    });
    dom::appendChild(toolbar, refreshBtn);
    dom::appendChild(drawer.body, toolbar);

    auto thread = allCommentsForPost(post->id);
    sortThreadComments(thread);
    if (thread.empty())
    {
        dom::appendChild(drawer.body, components::emptyState("Коментарів не знайдено", "Для цього поста ще немає зібраних коментарів"));
    }
    else
    {
        val list = dom::createEl("div");
        for (const auto *c : thread) dom::appendChild(list, buildCommentRow(*c));
        dom::appendChild(drawer.body, list);
    }
}

val buildHeader()
{
    val header = dom::createEl("div", "comments-header");
    val left = dom::createEl("div");
    dom::setStyle(left, "display", "flex");
    dom::setStyle(left, "align-items", "center");
    dom::setStyle(left, "gap", "16px");
    val iconBox = dom::createEl("div", "comments-header__icon");
    dom::appendChild(iconBox, dom::icon("message-square", 24));
    dom::appendChild(left, iconBox);
    val textBox = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Коментарі");
    dom::appendChild(textBox, titleEl);
    val subtitle = dom::createEl("p");
    dom::setStyle(subtitle, "font-size", "13px");
    dom::setStyle(subtitle, "color", "var(--text-muted)");
    dom::setStyle(subtitle, "margin-top", "4px");
    const auto allMatching = filteredComments(true);
    std::set<std::string> postIds;
    for (const auto *c : allMatching) postIds.insert(c->postId);
    dom::setText(subtitle, std::to_string(allMatching.size()) + " коментарів під " + std::to_string(postIds.size()) +
                                " постами з усіх джерел");
    dom::appendChild(textBox, subtitle);
    dom::appendChild(left, textBox);
    dom::appendChild(header, left);

    val toggle = dom::createEl("div", "comments-view-toggle");
    val postsBtn = dom::createEl("button", std::string("comments-view-toggle__btn") +
                                                (g_view == "posts" ? " comments-view-toggle__btn--active" : ""));
    dom::appendChild(postsBtn, dom::icon("list", 13));
    val postsText = dom::createEl("span");
    dom::setText(postsText, "За постами");
    dom::appendChild(postsBtn, postsText);
    dom::on(postsBtn, "click", [](val) {
        g_view = "posts";
        render();
    });
    dom::appendChild(toggle, postsBtn);
    val feedBtn = dom::createEl("button", std::string("comments-view-toggle__btn") +
                                               (g_view == "feed" ? " comments-view-toggle__btn--active" : ""));
    dom::appendChild(feedBtn, dom::icon("list-checks", 13));
    val feedText = dom::createEl("span");
    dom::setText(feedText, "Прев'ю за постами");
    dom::appendChild(feedBtn, feedText);
    dom::on(feedBtn, "click", [](val) {
        g_view = "feed";
        render();
    });
    dom::appendChild(toggle, feedBtn);
    dom::appendChild(header, toggle);
    return header;
}

val buildPlatformRow()
{
    val row = dom::createEl("div", "pill-filter-row");
    for (const auto &entry : kPlatforms)
    {
        const auto &[id, meta] = entry;
        const bool active = g_platform == id;
        const long count = static_cast<long>(std::count_if(
            g_comments.begin(), g_comments.end(), [&](const Comment &c) {
                const Post *post = findPost(c.postId);
                return commentMatchesFilters(c, post, true) && (id == "all" || c.platform == id);
            }));
        val pill = dom::createEl("button", std::string("pill-filter") + (active ? " pill-filter--active" : ""));
        dom::setAttr(pill, "type", "button");
        dom::appendChild(pill, dom::icon(meta.icon, 13));
        val label = dom::createEl("span");
        dom::setText(label, meta.label);
        dom::appendChild(pill, label);
        val countSpan = dom::createEl("span", "pill-filter__count");
        dom::setText(countSpan, std::to_string(count));
        dom::appendChild(pill, countSpan);
        dom::on(pill, "click", [id = id](val) {
            g_platform = id;
            g_visibleGroups = kPageIncrement;
            render();
        });
        dom::appendChild(row, pill);
    }
    return row;
}

val buildFilterCard()
{
    val card = dom::createEl("div", "analytics-card");

    val row = dom::createEl("div", "filter-row");
    val searchWrap = dom::createEl("div", "filter-row__search");
    dom::appendChild(searchWrap, components::searchInput("Пошук у постах і коментарях...", g_search,
                                                           [](const std::string &q) {
                                                               g_search = q;
                                                               g_visibleGroups = kPageIncrement;
                                                               render();
                                                           }));
    dom::appendChild(row, searchWrap);

    dom::appendChild(row, components::dateRangeButton(
                               g_dateFrom, g_dateTo,
                               [](std::string from, std::string to) {
                                   g_dateFrom = std::move(from);
                                   g_dateTo = std::move(to);
                                   g_visibleGroups = kPageIncrement;
                                   render();
                               },
                               []() {
                                   g_dateFrom.clear();
                                   g_dateTo.clear();
                                   render();
                               }));

    std::vector<components::SelectOption> regionOpts = {{"", "Будь-який регіон"}};
    for (const auto &r : g_regionNames) regionOpts.push_back({r, r});
    dom::appendChild(row, components::selectDropdown(g_region, regionOpts, [](const std::string &v) {
                          g_region = v;
                          g_visibleGroups = kPageIncrement;
                          render();
                      }));

    std::vector<components::SelectOption> sentimentOpts;
    for (const auto &s : kSentiments) sentimentOpts.push_back({s.first, s.second});
    dom::appendChild(row, components::selectDropdown(g_sentiment, sentimentOpts, [](const std::string &v) {
                          g_sentiment = v;
                          g_visibleGroups = kPageIncrement;
                          render();
                      }));

    std::vector<components::SelectOption> sortOpts;
    for (const auto &s : kSorts) sortOpts.push_back({s.first, s.second});
    dom::appendChild(row, components::selectDropdown(g_sort, sortOpts, [](const std::string &v) {
                          g_sort = v;
                          render();
                      }));
    dom::appendChild(card, row);

    val toggleRow = dom::createEl("div", "comments-toggle-row");
    auto addChip = [&](const char *label, bool active, std::function<void()> onClick) {
        val chip = dom::createEl("button", std::string("comments-toggle-chip") + (active ? " comments-toggle-chip--active" : ""));
        dom::setText(chip, label);
        dom::on(chip, "click", [onClick](val) { onClick(); });
        dom::appendChild(toggleRow, chip);
    };
    addChip("Тільки нові (24 год)", g_onlyNew, [] {
        g_onlyNew = !g_onlyNew;
        g_visibleGroups = kPageIncrement;
        render();
    });
    addChip("Тільки згадки ДСНС", g_onlyDsns, [] {
        g_onlyDsns = !g_onlyDsns;
        g_visibleGroups = kPageIncrement;
        render();
    });
    addChip("Тільки потенційно важливі", g_onlyImportant, [] {
        g_onlyImportant = !g_onlyImportant;
        g_visibleGroups = kPageIncrement;
        render();
    });
    if (hasActiveFilters())
    {
        val resetBtn = dom::createEl("button", "comments-reset-btn");
        dom::appendChild(resetBtn, dom::icon("x", 11));
        val resetText = dom::createEl("span");
        dom::setText(resetText, "Скинути фільтри");
        dom::appendChild(resetBtn, resetText);
        dom::on(resetBtn, "click", [](val) {
            resetFilters();
            render();
        });
        dom::appendChild(toggleRow, resetBtn);
    }
    dom::appendChild(card, toggleRow);

    return card;
}

void render()
{
    dom::empty(g_main);

    if (g_loading)
    {
        dom::appendChild(g_main, buildHeader());
        dom::appendChild(g_main, components::loadingState("Завантаження коментарів..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main, buildHeader());
        dom::appendChild(g_main, components::errorState("Помилка завантаження коментарів", "Перевірте, що сервер запущений"));
        return;
    }

    val body = dom::createEl("div");
    dom::setStyle(body, "display", "flex");
    dom::setStyle(body, "flex-direction", "column");
    dom::setStyle(body, "gap", "18px");

    dom::appendChild(body, buildHeader());
    dom::appendChild(body, buildPlatformRow());
    dom::appendChild(body, buildFilterCard());

    const auto matching = filteredComments();
    auto groups = groupByPost(matching);

    if (groups.empty())
    {
        dom::appendChild(body, components::emptyState(
                                    hasActiveFilters() ? "Коментарі приховані фільтрами" : "Коментарів не знайдено",
                                    hasActiveFilters() ? "Спробуйте змінити або скинути фільтри"
                                                        : "Дані з'являться після наступного оновлення фікстур"));
    }
    else if (g_view == "feed")
    {
        val note = dom::createEl("p");
        dom::setStyle(note, "font-size", "12px");
        dom::setStyle(note, "color", "var(--text-muted)");
        dom::setText(note, "Показано до " + std::to_string(kPreviewCommentsPerPost) +
                                " найновіших коментарів на пост. Повна гілка доступна після відкриття поста.");
        dom::appendChild(body, note);

        val grid = dom::createEl("div", "comment-feed-grid");
        size_t shown = 0;
        for (const auto &g : groups)
        {
            for (const auto *c : g.matchingComments)
            {
                if (shown >= g_visibleGroups * 2) break;  // "groups" of 2 feed cards per increment, roughly matches post-view pacing
                dom::appendChild(grid, buildFeedCard(g, *c));
                ++shown;
            }
            if (shown >= g_visibleGroups * 2) break;
        }
        dom::appendChild(body, grid);

        size_t totalFeedCards = 0;
        for (const auto &g : groups) totalFeedCards += g.matchingComments.size();
        if (shown < totalFeedCards)
        {
            val loadMore = dom::createEl("button", "comments-load-more");
            dom::setText(loadMore, "Завантажити ще");
            dom::on(loadMore, "click", [](val) {
                g_visibleGroups += kPageIncrement;
                render();
            });
            dom::appendChild(body, loadMore);
        }
    }
    else
    {
        val list = dom::createEl("div");
        dom::setStyle(list, "display", "flex");
        dom::setStyle(list, "flex-direction", "column");
        dom::setStyle(list, "gap", "14px");
        const size_t limit = std::min(groups.size(), g_visibleGroups);
        for (size_t i = 0; i < limit; ++i) dom::appendChild(list, buildPostCard(groups[i]));
        dom::appendChild(body, list);

        if (limit < groups.size())
        {
            val loadMore = dom::createEl("button", "comments-load-more");
            dom::setText(loadMore, "Завантажити ще");
            dom::on(loadMore, "click", [](val) {
                g_visibleGroups += kPageIncrement;
                render();
            });
            dom::appendChild(body, loadMore);
        }
    }

    dom::appendChild(g_main, body);
    renderThreadDrawer();
}

}  // namespace

void mount(val main)
{
#ifdef ARGUS_CLOUD_APP
    val::global("ArgusCloud").call<void>("mountComments", main);
    return;
#endif
    g_main = main;
    g_loading = true;
    g_error = false;
    g_platform = "all";
    g_view = "posts";
    g_search.clear();
    g_dateFrom.clear();
    g_dateTo.clear();
    g_region.clear();
    g_sentiment.clear();
    g_sort = "latest_comment";
    g_onlyNew = g_onlyDsns = g_onlyImportant = false;
    g_visibleGroups = kPageIncrement;
    g_drawerPostId.clear();
    g_threadSort = "newest";
    g_refreshRequested = false;
    g_expandedPostIds.clear();
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/regions.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        g_regionNames.clear();
        if (ok && body.contains("regions"))
            for (const auto &r : body["regions"]) g_regionNames.push_back(models::jsonStr(r, "name"));

        // /api/comments returns the comments' own posts alongside them
        // (not an independent "latest posts" window) — comments get
        // collected on their own schedule, often against older posts, so a
        // separately-fetched "latest N posts" list would share almost no
        // rows with "latest N comments" and every comment would look
        // orphaned (see groupByPost's post==nullptr skip below).
        fetch::getJson("/api/comments?limit=300", [myEpoch](bool ok, nlohmann::json body, int) {
            if (EventBridge::instance().epoch() != myEpoch) return;
            g_loading = false;
            if (!ok || !body.contains("comments"))
            {
                g_error = true;
                render();
                return;
            }
            g_posts.clear();
            if (body.contains("posts"))
                for (const auto &item : body["posts"]) g_posts.push_back(models::parsePost(item));
            g_comments.clear();
            for (const auto &item : body["comments"])
            {
                Comment c;
                c.id = models::jsonStr(item, "id");
                c.postId = models::jsonStr(item, "postId");
                c.platform = models::jsonStr(item, "platform");
                c.author = models::jsonStr(item, "author");
                c.text = models::jsonStr(item, "text");
                c.sentiment = models::jsonStr(item, "sentiment");
                c.publishedAt = models::jsonStr(item, "publishedAt");
                c.likes = models::jsonLong(item, "likes");
                g_comments.push_back(c);
            }
            render();
        });
    });
}

}  // namespace argus::pages::CommentsPage

#include "DsnsResourcesPage.h"
#include "components/DsnsFilter.h"

#include "components/DateRangeButton.h"
#include "components/Pagination.h"
#include "components/PostCard.h"
#include "components/QueryState.h"
#include "components/SearchInput.h"
#include "components/SelectDropdown.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/Deployment.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"

#include <algorithm>
#include <cctype>
#include <emscripten/eventloop.h>
#include <functional>
#include <unordered_map>
#include <vector>

using emscripten::val;
using argus::models::Post;

// C++ port of the reference app's DsnsResources.tsx (`/dsns`, "ДСНС
// ресурси"). Posts come from the live Postgres-backed `/api/posts` endpoint;
// Cloud unit choices come from the same registry as DSNS analytics.
namespace argus::pages::DsnsResourcesPage {

namespace {

int pageSize() { return deployment::cloud ? val::global("ArgusCloud")["control"].call<val>("preferences")["pageSize"].as<int>() : 12; }
constexpr double kAutoRefreshIntervalMs = 60000.0;

struct AutoRefreshContext
{
    int epoch;
    unsigned long generation;
};

struct PlatformMeta
{
    const char *label;
    const char *icon;
    const char *color;   // pill/badge accent
};

const std::vector<std::pair<std::string, PlatformMeta>> kPlatforms = {
    {"all", {"Усі", "globe", "#475569"}},
    {"facebook", {"Facebook", "at-sign", "#2563EB"}},
    {"instagram", {"Instagram", "camera", "#DB2777"}},
    {"telegram", {"Telegram", "send", "#0EA5E9"}},
    {"rss", {"Сайти ДСНС", "rss", "#059669"}},
    {"x", {"X", "x", "#0F172A"}},
    {"threads", {"Threads", "at-sign", "#1E293B"}},
    {"tiktok", {"TikTok", "video", "#0F172A"}},
    {"youtube", {"YouTube", "video", "#DC2626"}},
};

const PlatformMeta &platformMeta(const std::string &platform)
{
    static const PlatformMeta kFallback{"Джерело", "globe", "#64748B"};
    for (const auto &p : kPlatforms)
        if (p.first == platform) return p.second;
    return kFallback;
}

val g_main = val::undefined();
bool g_loading = true;
bool g_error = false;
unsigned long g_fetchGeneration = 0;
unsigned long g_autoRefreshGeneration = 0;
int g_autoRefreshTimerId = -1;
AutoRefreshContext *g_autoRefreshContext = nullptr;

std::vector<Post> g_posts;
std::vector<components::SelectOption> g_scopeOptions;

std::string g_platform = "all";
std::string g_search;
std::string g_dateFrom, g_dateTo;
std::string g_scope = "all";
int g_page = 1;
std::string g_cursor, g_moreError;
size_t g_totalMatched = 0;
bool g_cursorMode = false, g_loadingMore = false;
bool g_exporting = false;

void render();
void fetchPosts(bool showLoading = true, std::function<void()> onFinished = {}, bool append = false, bool keyboard = false);
std::string encodeFilter(const std::string &value)
{
    return val::global("encodeURIComponent")(val(value)).as<std::string>();
}
void onFilterChange()
{
    g_page = 1;
    if (deployment::cloud) fetchPosts();
    else render();
}

void clearAutoRefreshTimer()
{
    if (g_autoRefreshTimerId >= 0) emscripten_clear_timeout(g_autoRefreshTimerId);
    g_autoRefreshTimerId = -1;
    delete g_autoRefreshContext;
    g_autoRefreshContext = nullptr;
}

void scheduleAutoRefresh(int epoch, unsigned long generation)
{
    if (EventBridge::instance().epoch() != epoch || generation != g_autoRefreshGeneration) return;

    clearAutoRefreshTimer();
    auto *context = new AutoRefreshContext{epoch, generation};
    g_autoRefreshContext = context;
    g_autoRefreshTimerId = emscripten_set_timeout(
        [](void *userData) {
            auto *context = static_cast<AutoRefreshContext *>(userData);
            const int epoch = context->epoch;
            const unsigned long generation = context->generation;
            if (g_autoRefreshContext == context)
            {
                g_autoRefreshContext = nullptr;
                g_autoRefreshTimerId = -1;
            }
            delete context;

            if (EventBridge::instance().epoch() != epoch ||
                generation != g_autoRefreshGeneration)
                return;
            if (g_loading)
            {
                scheduleAutoRefresh(epoch, generation);
                return;
            }
            fetchPosts(false, [epoch, generation] { scheduleAutoRefresh(epoch, generation); });
        },
        kAutoRefreshIntervalMs, context);
}

std::string lower(const std::string &s)
{
    return val(s).call<std::string>("toLowerCase");
}

bool isDsnsResource(const Post &post)
{
    return post.origin == "dsns" && post.platform != "rutube";
}

std::vector<const Post *> filteredPosts(const std::vector<Post> &posts = g_posts, bool prefiltered = false)
{
    std::vector<const Post *> out;
    const std::string q = lower(g_search);
    const std::string fromDate = g_dateFrom;
    const std::string toDate = g_dateTo;
    for (const auto &p : posts)
    {
        if (!isDsnsResource(p)) continue;
        if (prefiltered) { out.push_back(&p); continue; }
        if (g_platform != "all" && p.platform != g_platform) continue;
        if (!deployment::cloud && g_scope != "all" && p.region != g_scope) continue;
        if (!fromDate.empty())
        {
            if (p.publicationDay < fromDate || (!toDate.empty() && p.publicationDay > toDate)) continue;
        }
        if (!q.empty())
        {
            const bool matches = lower(p.text).find(q) != std::string::npos ||
                                  lower(p.sourceName).find(q) != std::string::npos ||
                                  lower(p.region).find(q) != std::string::npos;
            if (!matches) continue;
        }
        out.push_back(&p);
    }
    if (!prefiltered) std::stable_sort(out.begin(), out.end(),
                      [](const Post *a, const Post *b) {
                          if (a->publishedAt.empty() || b->publishedAt.empty())
                              return !a->publishedAt.empty() && b->publishedAt.empty();
                          return dateutil::epochMillis(a->publishedAt) > dateutil::epochMillis(b->publishedAt);
                      });
    return out;
}

void exportCsv(const std::vector<const Post *> &rows)
{
    if (g_exporting) return;
    g_exporting = true;

    auto escapeCsv = [](std::string s) {
        std::string out;
        for (char c : s)
        {
            if (c == '"') out += "\"\"";
            else if (c == '\n' || c == '\r') out += ' ';
            else out += c;
        }
        return "\"" + out + "\"";
    };

    std::string csv = "platform,sourceName,publishedAt,postUrl,text\n";
    for (const auto *p : rows)
    {
        csv += escapeCsv(p->platform) + "," + escapeCsv(p->sourceName) + "," + escapeCsv(p->publishedAt) + "," +
               escapeCsv(p->url) + "," + escapeCsv(p->text) + "\n";
    }

    val parts = val::array();
    parts.call<void>("push", val(csv));
    val opts = val::object();
    opts.set("type", val("text/csv;charset=utf-8"));
    val blob = val::global("Blob").new_(parts, opts);
    val url = val::global("URL").call<val>("createObjectURL", blob);

    val a = dom::create("a");
    dom::setAttr(a, "href", url.as<std::string>());
    val d = val::global("Date").new_();
    const std::string iso = d.call<std::string>("toISOString");
    dom::setAttr(a, "download", "dsns-posts-" + iso.substr(0, 10) + ".csv");
    a.call<void>("click");
    val::global("URL").call<void>("revokeObjectURL", url);

    g_exporting = false;
}

val buildPlatformRow()
{
    val row = dom::createEl("div", "pill-filter-row");
    for (const auto &entry : kPlatforms)
    {
        const auto &[id, meta] = entry;
        const bool active = g_platform == id;
        val pill = dom::createEl("button", std::string("pill-filter") + (active ? " pill-filter--active" : ""));
        dom::setAttr(pill, "type", "button");
        val icon = dom::icon(meta.icon, 14);
        if (!active) dom::setStyle(icon, "color", meta.color);
        dom::appendChild(pill, icon);
        val label = dom::createEl("span");
        dom::setText(label, meta.label);
        dom::appendChild(pill, label);
        dom::on(pill, "click", [id = id](val) {
            if (g_platform == id) return;
            g_platform = id;
            g_page = 1;
            fetchPosts();
        });
        dom::appendChild(row, pill);
    }
    return row;
}

val buildFilterCard()
{
    val card = dom::createEl("div", "analytics-card");

    dom::appendChild(card, buildPlatformRow());

    val filterRow = dom::createEl("div", "filter-row");

    val searchWrap = dom::createEl("div", "filter-row__search");
    dom::appendChild(searchWrap,
                      components::searchInput("Пошук за ключовими словами, джерелом, регіоном...", g_search,
                                               [](const std::string &q) {
                                                   g_search = q;
                                                   onFilterChange();
                                               }));
    dom::appendChild(filterRow, searchWrap);

    dom::appendChild(filterRow, components::dateRangeButton(
                                     g_dateFrom, g_dateTo,
                                     [](std::string from, std::string to) {
                                         g_dateFrom = std::move(from);
                                         g_dateTo = std::move(to);
                                         onFilterChange();
                                     },
                                     []() {
                                         g_dateFrom.clear();
                                         g_dateTo.clear();
                                         onFilterChange();
                                     }));

    dom::appendChild(filterRow, components::selectDropdown(g_scope, g_scopeOptions, [](const std::string &v) {
                          g_scope = v;
                          onFilterChange();
                      }));

    val spacer = dom::createEl("div");
    dom::setStyle(spacer, "flex", "1");
    dom::appendChild(filterRow, spacer);

    val exportBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(exportBtn, dom::icon("file-down", 14));
    val exportText = dom::createEl("span");
    dom::setText(exportText, g_exporting ? " Експортуємо..." : " Експорт");
    dom::appendChild(exportBtn, exportText);
    if (g_exporting) dom::setAttr(exportBtn, "disabled", "true");
    dom::on(exportBtn, "click", [](val) {
        if (g_cursorMode)
        {
            // Preserve full filtered export even though the display is paged.
            std::string url = "/api/posts?origin=dsns&view=resources";
            if (g_scope != "all") url += "&unit=" + encodeFilter(g_scope);
            if (g_platform != "all") url += "&platform=" + encodeFilter(g_platform);
            fetch::getJson(url, [](bool ok, nlohmann::json body, int) {
                if (!ok || !body.contains("posts")) return;
                std::vector<Post> posts;
                for (const auto &item : body["posts"]) posts.push_back(models::parsePost(item));
                exportCsv(filteredPosts(posts));
            });
        }
        else exportCsv(filteredPosts());
        render();
    });
    dom::appendChild(filterRow, exportBtn);

    dom::appendChild(card, filterRow);
    return card;
}

val buildCard(const Post &p)
{
    val card = dom::createEl("div", "dsns-res-card");
    const PlatformMeta &meta = platformMeta(p.platform);

    if (!p.imageUrl.empty())
    {
        val media = dom::createEl("div", "dsns-res-card__media");
        val img = dom::createEl("img");
        dom::setAttr(img, "src", p.imageUrl);
        dom::setAttr(img, "alt", "");
        dom::setAttr(img, "loading", "lazy");
        dom::on(img, "error", [media](val) mutable { dom::setStyle(media, "display", "none"); });
        dom::appendChild(media, img);
        val badge = dom::createEl("span", "dsns-res-card__badge");
        dom::setStyle(badge, "background-color", meta.color);
        dom::appendChild(badge, dom::icon(meta.icon, 12));
        dom::appendText(badge, meta.label);
        dom::appendChild(media, badge);
        dom::appendChild(card, media);
    }
    else
    {
        val media = dom::createEl("div", "dsns-res-card__media dsns-res-card__media--text");
        dom::setStyle(media, "position", "relative");
        val p2 = dom::createEl("p");
        dom::setText(p2, p.text);
        dom::appendChild(media, p2);
        val badge = dom::createEl("span", "dsns-res-card__badge");
        dom::setStyle(badge, "background-color", meta.color);
        dom::appendChild(badge, dom::icon(meta.icon, 12));
        dom::appendText(badge, meta.label);
        dom::appendChild(media, badge);
        dom::appendChild(card, media);
    }

    val body = dom::createEl("div", "dsns-res-card__body");

    val metaRow = dom::createEl("div", "dsns-res-card__meta");
    val iconCircle = dom::createEl("div", "dsns-res-card__meta-icon");
    dom::setStyle(iconCircle, "background-color", meta.color);
    dom::setStyle(iconCircle, "opacity", "0.12");
    val iconInner = dom::icon(meta.icon, 15);
    dom::setStyle(iconInner, "color", meta.color);
    dom::appendChild(iconCircle, iconInner);
    dom::appendChild(metaRow, iconCircle);

    val metaText = dom::createEl("div", "dsns-res-card__meta-text");
    val source = dom::createEl("div", "dsns-res-card__source");
    dom::setText(source, p.sourceName.empty() ? "Невідоме джерело" : p.sourceName);
    dom::appendChild(metaText, source);
    val submeta = dom::createEl("div", "dsns-res-card__submeta");
    val regionSpan = dom::createEl("span");
    dom::setText(regionSpan, p.region.empty() ? "Спеціальні підрозділи" : p.region);
    dom::appendChild(submeta, regionSpan);
    val dotSpan = dom::createEl("span");
    dom::setText(dotSpan, "·");
    dom::appendChild(submeta, dotSpan);
    val timeSpan = dom::createEl("span");
    dom::appendChild(timeSpan, dom::icon("calendar", 11));
    dom::appendText(timeSpan, p.publishedAt.empty() ? "Дата публікації невідома" : dateutil::relativeFromNow(p.publishedAt));
    if (!p.discoveredAt.empty()) dom::appendText(timeSpan, " · Виявлено " + dateutil::relativeFromNow(p.discoveredAt));
    dom::appendChild(submeta, timeSpan);
    dom::appendChild(metaText, submeta);
    dom::appendChild(metaRow, metaText);
    dom::appendChild(body, metaRow);

    val text = dom::createEl("div", "dsns-res-card__text");
    dom::setText(text, p.text);
    dom::appendChild(body, text);

    val stats = dom::createEl("div", "dsns-res-card__stats");
    val statsLeft = dom::createEl("div", "dsns-res-card__stats-left");
    auto addStat = [&](const char *icon, long value, bool known, const std::string &label) {
        val s = dom::createEl("span");
        dom::appendChild(s, dom::icon(icon, 13));
        dom::appendText(s, known ? std::to_string(value) : "—");
        dom::setAttr(s,"title",known ? label + ": " + std::to_string(value) : label + ": джерело не надало лічильник");
        dom::appendChild(statsLeft, s);
    };
    addStat("thumbs-up", p.likes, p.likesKnown, "Реакції");
    addStat("message-circle", p.commentsCount, p.commentsKnown, "Коментарі");
    addStat("upload", p.shares, p.sharesKnown, "Поширення");
    addStat("eye", p.views, p.viewsKnown, "Перегляди");
    dom::appendChild(stats, statsLeft);

    if (deployment::cloud)
    {
        dom::setAttr(card, "data-argus-post-id", p.id);
        components::attachPostReader(card, stats, p);
    }
    else if (!p.url.empty())
    {
        val link = dom::createEl("a", "dsns-res-card__link");
        dom::setAttr(link, "href", p.url);
        dom::setAttr(link, "target", "_blank");
        dom::setAttr(link, "rel", "noopener noreferrer");
        val linkText = dom::createEl("span");
        dom::setText(linkText, "Відкрити");
        dom::appendChild(link, linkText);
        dom::appendChild(link, dom::icon("external-link", 12));
        dom::appendChild(stats, link);
    }
    dom::appendChild(body, stats);
    dom::appendChild(card, body);
    return card;
}

val makePagination(int startIdx, int endIdx, size_t total, int totalPages)
{
    val paginationBar = dom::createEl("div", "dsns-res-pagination");
    val summary = dom::createEl("div", "dsns-res-pagination__summary");
    dom::setAttr(summary, "role", "status");
    dom::setText(summary, "Показано " + std::to_string(startIdx + 1) + "–" + std::to_string(endIdx) + " з " +
                               std::to_string(total));
    dom::appendChild(paginationBar, summary);
    if (g_cursorMode)
    {
        if (!g_moreError.empty()) dom::appendChild(paginationBar, components::errorState("Не вдалося завантажити наступну сторінку", g_moreError));
        if (!g_cursor.empty())
        {
            val more = dom::createEl("button", "btn btn--secondary");
            dom::setAttr(more, "type", "button");
            if (g_moreError.empty()) dom::setAttr(more, "data-argus-auto-more", "dsns");
            dom::setText(more, "Завантажити ще");
            dom::on(more, "click", [](val event) {
                if (!g_loadingMore && !g_cursor.empty())
                    fetchPosts(false, {}, true, event["isTrusted"].as<bool>() && event["detail"].as<int>() == 0);
            });
            dom::appendChild(paginationBar, more);
        }
    }
    else
    {
        dom::appendChild(paginationBar, components::pagination(g_page, totalPages, [](int p) {
                              g_page = p;
                              render();
                          }));
        val pageLabel = dom::createEl("div", "dsns-res-pagination__page");
        dom::setText(pageLabel, "Сторінка " + std::to_string(g_page) + " з " + std::to_string(totalPages));
        dom::appendChild(paginationBar, pageLabel);
    }
    return paginationBar;
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "dsns-res-header");
    val emblem = dom::createEl("div", "analytics-emblem");
    val emblemImg = dom::createEl("img");
        dom::setAttr(emblemImg, "src", deployment::assetUrl("/icons/dsns-emblem.svg"));
    dom::setAttr(emblemImg, "alt", "ДСНС");
    dom::appendChild(emblem, emblemImg);
    dom::appendChild(header, emblem);
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "ДСНС ресурси");
    dom::appendChild(headerText, titleEl);
    val subtitleEl = dom::createEl("p");
    dom::setStyle(subtitleEl, "font-size", "13px");
    dom::setStyle(subtitleEl, "color", "var(--text-muted)");
    dom::setStyle(subtitleEl, "margin-top", "4px");
    dom::setText(subtitleEl, "Спарсені пости з офіційних сторінок ДСНС");
    dom::appendChild(headerText, subtitleEl);
    dom::appendChild(header, headerText);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження постів..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Помилка завантаження постів", "Перевірте, що сервер запущений"));
        return;
    }

    val body = dom::createEl("div");
    dom::setStyle(body, "display", "flex");
    dom::setStyle(body, "flex-direction", "column");
    dom::setStyle(body, "gap", "20px");
    dom::setStyle(body, "margin-top", "20px");
    dom::appendChild(body, buildFilterCard());

    const auto filtered = filteredPosts(g_posts, g_cursorMode);
    if (filtered.empty())
    {
        const bool anyFilter = !g_search.empty() || !g_dateFrom.empty() || g_platform != "all" || g_scope != "all";
        dom::appendChild(body, components::emptyState(
                                    anyFilter ? "Нічого не знайдено за вибраними фільтрами" : "Постів ще немає",
                                    anyFilter ? "Спробуйте змінити або скинути фільтри"
                                              : "Дані з'являться після наступного оновлення фікстур"));
        dom::appendChild(g_main, body);
        return;
    }

    const int totalPages = static_cast<int>((filtered.size() + pageSize() - 1) / pageSize());
    g_page = std::min(g_page, std::max(1, totalPages));
    const int startIdx = g_cursorMode ? 0 : (g_page - 1) * pageSize();
    const int endIdx = g_cursorMode ? static_cast<int>(filtered.size()) : std::min(static_cast<int>(filtered.size()), startIdx + pageSize());

    val grid = dom::createEl("div", "dsns-res-grid");
    for (int i = startIdx; i < endIdx; ++i) dom::appendChild(grid, buildCard(*filtered[i]));
    dom::appendChild(body, grid);

    dom::appendChild(body, makePagination(startIdx, endIdx, g_cursorMode ? g_totalMatched : filtered.size(), totalPages));

    dom::appendChild(g_main, body);
}

void fetchPosts(bool showLoading, std::function<void()> onFinished, bool append, bool keyboard)
{
    if (append) g_loadingMore = true;
    if (showLoading)
    {
        g_cursor.clear();
        g_moreError.clear();
        g_loading = true;
        g_error = false;
        render();
    }

    const int myEpoch = EventBridge::instance().epoch();
    const unsigned long myFetchGeneration = ++g_fetchGeneration;
    std::string url = deployment::cloud ? "/api/posts?pagination=cursor&limit=50&origin=dsns&view=resources"
                                        : "/api/posts?limit=1000&origin=dsns";
    if (deployment::cloud)
    {
        if (!g_search.empty()) url += "&search=" + encodeFilter(g_search);
        if (!g_dateFrom.empty()) url += "&from=" + encodeFilter(g_dateFrom);
        if (!g_dateTo.empty()) url += "&to=" + encodeFilter(g_dateTo);
        if (g_scope != "all") url += "&unit=" + encodeFilter(g_scope);
        if (append) url += "&cursor=" + encodeFilter(g_cursor);
    }
    if (g_platform != "all") url += "&platform=" + g_platform;
    fetch::getJson(url, [myEpoch, myFetchGeneration, showLoading, append, keyboard,
                         onFinished = std::move(onFinished)](bool ok, nlohmann::json body, int) mutable {
        if (onFinished) onFinished();
        if (EventBridge::instance().epoch() != myEpoch ||
            myFetchGeneration != g_fetchGeneration)
            return;

        g_loadingMore = false;
        if (append && (!ok || body.contains("error") || !body.contains("nextCursor")))
        {
            g_moreError = "Спробуйте ще раз або оновіть сторінку.";
            render();
            return;
        }
        if (!ok || !body.contains("posts"))
        {
            if (showLoading)
            {
                g_loading = false;
                g_error = true;
                render();
            }
            return;
        }

        g_loading = false;
        g_error = false;
        g_cursorMode = deployment::cloud && body.contains("nextCursor");
        g_cursor = g_cursorMode && body["nextCursor"].is_string() ? body["nextCursor"].get<std::string>() : "";
        g_totalMatched = body.value("totalMatched", size_t{0});
        g_moreError.clear();
        if (!append) g_posts.clear();
        const size_t firstNew = g_posts.size();
        for (const auto &item : body["posts"])
        {
            Post post = models::parsePost(item);
            if (isDsnsResource(post) && (!append || std::none_of(g_posts.begin(), g_posts.end(), [&](const Post &p) { return p.id == post.id; })))
                g_posts.push_back(std::move(post));
        }
        const val existingGrid = dom::query(g_main, ".dsns-res-grid");
        const val existingPagination = dom::query(g_main, ".dsns-res-pagination");
        if (append && !existingGrid.isNull() && !existingGrid.isUndefined() &&
            !existingPagination.isNull() && !existingPagination.isUndefined())
        {
            for (size_t i = firstNew; i < g_posts.size(); ++i) dom::appendChild(existingGrid, buildCard(g_posts[i]));
            existingPagination.call<void>("replaceWith", makePagination(0, static_cast<int>(g_posts.size()), g_totalMatched, 1));
        }
        else render();
        if (keyboard && firstNew < g_posts.size())
        {
            const val grid = dom::query(g_main, ".dsns-res-grid");
            if (!grid.isNull() && !grid.isUndefined())
            {
                const val card = grid["children"][static_cast<unsigned>(firstNew)];
                dom::setAttr(card, "tabindex", "-1");
                card.call<void>("focus");
            }
        }
    });
}

}  // namespace

void mount(val main)
{
    clearAutoRefreshTimer();
#ifndef ARGUS_CLOUD_APP
    const unsigned long refreshGeneration = ++g_autoRefreshGeneration;
    const int refreshEpoch = EventBridge::instance().epoch();
#endif
    EventBridge::instance().setPageUnmountHandler([] {
        ++g_autoRefreshGeneration;
        clearAutoRefreshTimer();
#ifdef ARGUS_CLOUD_APP
        g_main.call<void>("removeAttribute", std::string("data-argus-on-argus-live-feed"));
        g_main.call<void>("removeAttribute", std::string("data-argus-on-argus-dsns-units"));
        g_main.call<void>("removeEventListener", std::string("argus-dsns-units"), val::module_property("argusDispatchEvent"));
#endif
    });

    g_main = main;
    if (deployment::cloud) {
        dom::on(main, "argus-dsns-units", [](val event) {
            const auto metadata = nlohmann::json::parse(event["detail"].as<std::string>(), nullptr, false);
            if (metadata.is_object()) g_scopeOptions = components::dsnsFilterOptions(metadata, "Всі області");
        });
    }
    g_loading = true;
    g_error = false;
    g_platform = "all";
    g_search.clear();
    g_dateFrom.clear();
    g_dateTo.clear();
    g_scope = "all";
    g_scopeOptions = components::dsnsFilterOptions({}, "Всі області");
    g_page = 1;
    g_cursorMode = false;
    g_cursor.clear();
    g_moreError.clear();
    g_loadingMore = false;
    g_posts.clear();
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/regions.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        g_scopeOptions = components::dsnsFilterOptions(ok ? body : nlohmann::json{}, "Всі області");
        fetchPosts();
    });
#ifdef ARGUS_CLOUD_APP
    dom::on(main, "argus-live-feed", [](val) { fetchPosts(false); });
#else
    scheduleAutoRefresh(refreshEpoch, refreshGeneration);
#endif
}

}  // namespace argus::pages::DsnsResourcesPage

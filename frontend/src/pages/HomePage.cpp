#include "HomePage.h"

#include "components/PostCard.h"
#include "components/QueryState.h"
#include "components/SourceTabs.h"
#include "core/Dom.h"
#include "core/Deployment.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "layout/Topbar.h"

#include <algorithm>
#include <cctype>
#include <emscripten/eventloop.h>
#include <emscripten/val.h>
#include <functional>
#include <vector>

using emscripten::val;
using argus::models::Platform;
using argus::models::Post;

namespace argus::pages::HomePage {

namespace {

int pageSize() { return deployment::cloud ? val::global("ArgusCloud")["control"].call<val>("preferences")["pageSize"].as<int>() : 20; }
constexpr double kAutoRefreshIntervalMs = 60000.0;

struct AutoRefreshContext
{
    int epoch;
    unsigned long generation;
};

val g_main = val::undefined();
std::vector<Platform> g_platforms;
std::vector<Post> g_posts;
std::string g_selectedPlatform = "all";
int g_pageCount = 1;
std::string g_cursor, g_moreError;
size_t g_totalMatched = 0;
bool g_cursorMode = false, g_loadingMore = false;
std::string g_lastUpdatedAt;
bool g_loading = true;
bool g_grid = false;
bool g_error = false;
unsigned long g_fetchGeneration = 0;
unsigned long g_autoRefreshGeneration = 0;
int g_autoRefreshTimerId = -1;
AutoRefreshContext *g_autoRefreshContext = nullptr;

std::string lower(const std::string &s)
{
    return val(s).call<std::string>("toLowerCase");
}

std::string nowHms()
{
    val d = val::global("Date").new_();
    if (deployment::cloud)
    {
        const auto prefs = val::global("ArgusCloud")["control"].call<val>("preferences");
        const auto zone = dom::val2str(prefs["timezone"]);
        val options = val::object();
        options.set("timeZone", zone.empty() ? std::string("Europe/Kyiv") : zone);
        return d.call<std::string>("toLocaleTimeString", std::string("uk-UA"), options);
    }
    auto pad2 = [](int v) {
        std::string s = std::to_string(v);
        return s.size() < 2 ? "0" + s : s;
    };
    return pad2(d.call<int>("getHours")) + ":" + pad2(d.call<int>("getMinutes")) + ":" +
           pad2(d.call<int>("getSeconds"));
}

std::vector<Post> filteredPosts()
{
    const std::string query = lower(layout::Topbar::currentQuery());
    const std::string from = layout::Topbar::currentDateFrom();
    const std::string to = layout::Topbar::currentDateTo();

    std::vector<Post> out;
    for (const auto &p : g_posts)
    {
        if (g_selectedPlatform != "all" && p.platform != g_selectedPlatform) continue;
        if (!query.empty())
        {
            const bool matches = lower(p.text).find(query) != std::string::npos ||
                                  lower(p.title).find(query) != std::string::npos ||
                                  lower(p.sourceName).find(query) != std::string::npos;
            if (!matches) continue;
        }
        if (!from.empty())
        {
            const std::string &day = p.publicationDay;
            if (day < from) continue;
            if (!to.empty() && day > to) continue;
        }
        out.push_back(p);
    }
    return out;
}

val skeletonRow()
{
    val row = dom::createEl("div", "post-skeleton");
    dom::appendChild(row, dom::createEl("div", "post-skeleton__thumb"));
    val lines = dom::createEl("div", "post-skeleton__lines");
    dom::appendChild(lines, dom::createEl("div", "post-skeleton__line post-skeleton__line--w60"));
    dom::appendChild(lines, dom::createEl("div", "post-skeleton__line post-skeleton__line--w90"));
    dom::appendChild(lines, dom::createEl("div", "post-skeleton__line post-skeleton__line--w40"));
    dom::appendChild(row, lines);
    return row;
}

val loadingList()
{
    val list = dom::createEl("div", "post-list");
    dom::setAttr(list, "role", "status");
    dom::setAttr(list, "aria-label", "Завантаження…");
    for (int i = 0; i < 3; ++i) dom::appendChild(list, skeletonRow());
    return list;
}

// These rules live with the feed and disappear with it. The header, controls
// and list stay in normal document flow at narrow widths and large text sizes.
void styleFeed(val header)
{
    dom::addClass(header, "feed-heading");
    val style = dom::createEl("style");
    style.set("textContent", std::string(R"css(
      #app-root .page-header.feed-heading {margin-bottom:12px}
      #app-root .feed-heading .feed-title {display:flex;align-items:center;gap:12px}
      #app-root .feed-heading .feed-mark {display:grid;place-items:center;width:42px;height:42px;flex:none;border-radius:12px;background:var(--graphite-link);color:var(--graphite-raised)}
      #app-root .feed-heading .page-header__title {font-size:clamp(24px,2.2vw,32px);letter-spacing:-.035em}
      #app-root .feed-heading label.keyword-tools {font-size:13px;color:var(--text-secondary);font-weight:600}
      #app-root .feed-heading label.keyword-tools select {border-radius:9px}
      #app-root .feed-heading ~ .feed-sync-notice--background {margin:0 0 10px;border:0;border-left:3px solid var(--graphite-link);border-radius:3px 9px 9px 3px;padding:4px 10px 4px 12px;background:var(--graphite-selected);color:var(--text-secondary);font-size:13px}
      #app-root .feed-heading ~ .feed-sync-notice--background button:not(:hover) {background:transparent;border-color:transparent;color:var(--graphite-link);font-size:13px;font-weight:650}
      #app-root .feed-heading ~ .source-tabs {gap:6px;padding:0 0 12px}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill {display:inline-flex;align-items:center;justify-content:center;gap:6px;background:var(--graphite-raised);border-radius:8px;font-weight:550;min-height:36px}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill .argus-icon {order:-1}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill:hover {border-color:var(--graphite-focus);color:var(--graphite-link)}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill--active {background:var(--graphite-link);color:var(--graphite-raised);border-color:var(--graphite-link);font-weight:700}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill--active:hover {color:var(--graphite-raised)}
      #app-root .feed-heading ~ .source-tabs .source-tabs__pill:focus-visible {outline-offset:1px}
      #app-root .feed-heading ~ .feed-results {display:flex;gap:6px 14px;align-items:center;flex-wrap:wrap;margin-block:8px}
      #app-root .feed-results .page-summary {display:flex;gap:4px 16px;align-items:center;flex-wrap:wrap;margin:0;font-size:13px}
      #app-root .feed-results .page-summary strong {color:var(--text-primary);font-size:14px}
      #app-root .feed-view {display:flex;align-items:center;gap:2px;margin-inline-start:auto;border:1px solid var(--border-default);border-radius:9px;background:var(--graphite-raised);padding:3px}
      #app-root .feed-view label {display:flex;align-items:center;justify-content:center;gap:6px;position:relative;cursor:pointer;border-radius:6px;color:var(--text-secondary);font-size:13px;font-weight:600;min-height:32px;padding:4px 11px}
      #app-root .feed-view input {position:absolute;inset:0;margin:0;width:100%;height:100%;opacity:0;cursor:pointer}
      #app-root .feed-view label:hover {background:var(--graphite-hover)}
      #app-root .feed-view label:has(:checked) {background:var(--graphite-selected);color:var(--graphite-link)}
      #app-root .feed-view label:has(:focus-visible) {outline:2px solid var(--graphite-focus);outline-offset:1px}
      #app-root .feed-heading ~ .post-list .post-card {border-radius:12px;padding:13px 16px 10px;box-shadow:0 1px 2px rgb(20 42 64 / .04);gap:12px}
      #app-root .feed-heading ~ .post-list .post-card__body {gap:7px}
      #app-root .feed-heading ~ .post-list .post-card__source {font-size:15px;line-height:1.4;letter-spacing:-.01em}
      #app-root .feed-heading ~ .post-list .post-card__provider {font-size:12px;text-transform:none;letter-spacing:0;border:0;padding:0;font-weight:450;overflow-wrap:anywhere}
      #app-root .feed-heading ~ .post-list .post-card__time {margin-inline-start:auto;line-height:1.5}
      #app-root .feed-heading ~ .post-list .post-card__platform-badge {display:inline-flex;align-items:center;gap:5px;font-size:12px;padding:4px 8px;border-radius:6px;font-weight:700;line-height:1.3}
      #app-root .feed-heading ~ .post-list .post-card__platform-badge::before {content:"";width:7px;height:7px;border-radius:50%;background:var(--feed-channel,currentColor)}
      #app-root .feed-heading ~ .post-list .post-card__stats {margin-top:auto;gap:6px 15px}
      #app-root .feed-heading ~ .post-list .post-card__stat {font-variant-numeric:tabular-nums}
      #app-root .feed-heading ~ .post-list .post-card__text {white-space:pre-line;line-height:1.55;max-width:112ch}
      #app-root .feed-heading ~ .post-list .post-card:is(:hover,:focus-within) {border-color:var(--graphite-focus)}
      #app-root .feed-heading ~ .post-list .post-reader-open {background:var(--graphite-field);padding-inline:10px}
      #app-root .feed-heading ~ .post-list .post-reader-open:is(:hover,:focus-visible) {background:var(--graphite-selected)}
      #app-root .feed-heading ~ .post-list__footer .feed-retry {padding:8px 14px;min-height:44px;border-radius:8px}
      @media(min-width:1000px) {
        body.cloud-authenticated #app-root .page-header.feed-heading:has(>label.keyword-tools) {grid-template-columns:minmax(0,1fr) minmax(300px,28rem);align-items:center}
        #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list {display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));gap:12px}
        #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list .feed-read-divider {grid-column:1 / -1}
        #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list .post-card {flex-direction:column;min-width:0;contain-intrinsic-size:auto 220px}
        #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list .post-card__thumb {width:100%;height:156px}
        #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list .post-card__time {margin:0}
        html:not([data-density=compact]) #app-root .feed-results:has(.feed-grid-choice:checked) + .post-list .post-card__text {-webkit-line-clamp:5}
      }
      @media(max-width:999px) {
        #app-root .feed-view {display:none}
        #app-root .feed-heading ~ .feed-results {margin-block:12px}
      }
      @media(min-width:801px) {
        #app-root .feed-heading ~ .feed-sync-notice--background button {min-height:32px;padding-block:4px}
        html:not([data-density=compact]) #app-root .feed-heading ~ .post-list .post-card__text {-webkit-line-clamp:3}
      }
      @media(max-width:800px) {
        body.cloud-authenticated #app-root .page-header.feed-heading:has(>label.keyword-tools) {gap:8px;margin-bottom:8px}
        #app-root .feed-heading .feed-mark {width:34px;height:34px;border-radius:9px}
        #app-root .feed-heading .feed-title {gap:9px}
        body.cloud-authenticated #app-root .feed-heading label.keyword-tools {grid-template-columns:max-content minmax(0,1fr);gap:8px;font-size:12px}
        #app-root .feed-heading ~ .feed-sync-notice--background {gap:2px 6px;font-size:12px;padding:4px 8px}
        #app-root .feed-heading ~ .feed-sync-notice--background .feed-sync-copy {flex:1 1 125px}
        #app-root .feed-heading ~ .feed-sync-notice--background button {flex:0 1 145px;min-height:44px;white-space:normal;line-height:1.25;padding:4px}
        #app-root .feed-heading ~ .source-tabs .source-tabs__pill {min-height:44px;padding-inline:9px}
        #app-root .feed-heading ~ .post-list .post-card {padding:12px 13px 9px}
        #app-root .feed-heading ~ .post-list .post-card__time {margin:0}
        #app-root .feed-heading ~ .post-list .post-card__stats {gap:5px 10px}
        #app-root .feed-heading ~ .post-list .post-reader-open {min-height:44px}
      }
      @media(forced-colors:active) {
        #app-root .feed-view label:has(:checked) {outline:2px solid Highlight}
        #app-root .feed-view label:has(:focus-visible) {outline:2px dashed CanvasText}
      }
    )css"));
    dom::appendChild(header, style);
}

// Native radios change only the layout. Keep the same nodes, order and scroll
// position while switching views, without another request or a stored preference.
val viewChoice(bool grid)
{
    const bool english = dom::val2str(dom::document()["documentElement"]["lang"]) == "en";
    val choice = dom::createEl("div", "feed-view");
    dom::setAttr(choice, "role", "radiogroup");
    dom::setAttr(choice, "aria-label", english ? "Feed layout" : "Вигляд стрічки");
    for (bool cards : {false, true})
    {
        val label = dom::createEl("label");
        val input = dom::createEl("input", cards ? "feed-grid-choice" : "feed-list-choice");
        dom::setAttr(input, "name", "feed-layout");
        dom::setAttr(input, "type", "radio");
        input.set("checked", cards == grid);
        dom::appendChild(label, input);
        dom::appendChild(label, dom::icon(cards ? "layout-grid" : "list", 16));
        dom::appendText(label, cards ? (english ? "Cards" : "Картки") : (english ? "List" : "Список"));
        dom::appendChild(choice, label);
    }
    return choice;
}

void render();
void fetchPosts(bool showLoading = true, std::function<void()> onFinished = {}, bool append = false, bool keyboard = false);
std::string encodeFilter(const std::string &value)
{
    return val::global("encodeURIComponent")(val(value)).as<std::string>();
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

void loadMore(val event)
{
    if (g_cursorMode)
    {
        if (!g_cursor.empty() && !g_loadingMore)
            fetchPosts(false, {}, true, event["isTrusted"].as<bool>() && event["detail"].as<int>() == 0);
        return;
    }
    ++g_pageCount;
    render();
}

void onTabChange(const std::string &platformId)
{
    if (platformId == g_selectedPlatform) return;
    g_selectedPlatform = platformId;
    g_pageCount = 1;
    fetchPosts();
}

void onFiltersChanged()
{
    g_pageCount = 1;
    fetchPosts();
}

val makeFooter(size_t showCount, size_t total)
{
    val footer = dom::createEl("div", "post-list__footer");
    val shownText = dom::createEl("span", "post-list__shown");
    dom::setAttr(shownText, "role", "status");
    dom::setText(shownText, "Показано " + std::to_string(showCount) + " з " + std::to_string(total));
    dom::appendChild(footer, shownText);
    if (!g_moreError.empty()) dom::appendChild(footer, components::errorState("Не вдалося завантажити наступну сторінку", g_moreError));
    if (g_cursorMode ? !g_cursor.empty() : showCount < total)
    {
        // The mobile adapter auto-clicks .btn near the viewport. On failure
        // leave a manual retry button outside its automatic selector.
        const bool manualRetry = deployment::cloud && !g_moreError.empty();
        val moreBtn = dom::createEl("button", manualRetry ? "feed-retry btn--secondary" : "btn btn--secondary");
        dom::setAttr(moreBtn, "type", "button");
        if (g_cursorMode && g_moreError.empty()) dom::setAttr(moreBtn, "data-argus-auto-more", "general");
        dom::setText(moreBtn, manualRetry ? "Повторити" : "Завантажити ще");
        dom::on(moreBtn, "click", loadMore);
        dom::appendChild(footer, moreBtn);
    }
    return footer;
}

void renderControls()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "page-header");
    val headerLeft = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Усі пости");
    if (deployment::cloud)
    {
        dom::addClass(headerLeft, "feed-title");
        val mark = dom::createEl("span", "feed-mark");
        dom::setAttr(mark, "aria-hidden", "true");
        dom::appendChild(mark, dom::icon("list", 22));
        dom::appendChild(headerLeft, mark);
    }
    dom::appendChild(headerLeft, titleEl);
    dom::appendChild(header, headerLeft);
    if (deployment::cloud)
    {
        styleFeed(header);
        val label = dom::createEl("label", "keyword-tools");
        dom::setText(label, "Ключове слово");
        val select = dom::createEl("select", "form-input");
        val::global("ArgusCloud")["keywords"].call<void>("mountSelect", select);
        dom::on(select, "change", [](val) { onFiltersChanged(); });
        dom::appendChild(label, select);
        dom::appendChild(header, label);
    }
    dom::appendChild(g_main, header);

    dom::appendChild(g_main, components::sourceTabs(g_platforms, g_selectedPlatform, onTabChange));
}

// Filtering can render twice (loading and result). Keep controls mounted
// across both passes, including the focused keyword selector or platform.
void render()
{
    const val choice = dom::query(g_main, ".feed-grid-choice");
    if (!choice.isNull()) g_grid = choice["checked"].as<bool>();
    val tabs = dom::query(g_main, ".source-tabs");
    if (!deployment::cloud || tabs.isNull()) renderControls();
    else
    {
        for (auto row = tabs["nextElementSibling"]; !row.isNull(); row = tabs["nextElementSibling"])
            dom::removeEl(row);
        const auto buttons = tabs["children"];
        for (unsigned i = 0; i < buttons["length"].as<unsigned>(); ++i)
        {
            auto button = buttons[i];
            const bool selected = dom::val2str(button["dataset"]["platform"]) == g_selectedPlatform;
            dom::toggleClass(button, "source-tabs__pill--active", selected);
            dom::setAttr(button, "aria-pressed", selected ? "true" : "false");
        }
    }

    if (deployment::cloud)
    {
        const val archive = val::global("ArgusCloud").call<val>("archiveSnapshot");
        const auto phase = archive["phase"].as<std::string>();
        if (phase == "loading" && !g_loading)
        {
            dom::appendChild(g_main, loadingList());
            return;
        }
        if (phase == "error" && g_posts.empty())
        {
            dom::appendChild(g_main, components::errorState("Не вдалося прочитати архів",
                                                              archive["error"].as<std::string>()));
            return;
        }
    }

    if (g_loading)
    {
        dom::appendChild(g_main, loadingList());
        return;
    }

    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити пости",
                                                          "Перевірте з’єднання та оновіть стрічку."));
        return;
    }

    // The cursor page has already been filtered. Avoid cloning all post
    // strings (including full texts) on each redraw.
    const auto local = g_cursorMode ? std::vector<Post>{} : filteredPosts();
    const auto &filtered = g_cursorMode ? g_posts : local;

    val summary = dom::createEl("div", "page-summary");
    const bool english = dom::val2str(dom::document()["documentElement"]["lang"]) == "en";
    val total = dom::createEl("strong");
    dom::setText(total, "Публікацій");
    dom::appendText(total, " · " + std::to_string(g_cursorMode ? g_totalMatched : filtered.size()));
    dom::appendChild(summary, total);
    dom::appendText(summary, (english ? "Updated at " : "Оновлено о ") + g_lastUpdatedAt);
    dom::setAttr(summary, "role", "status");
    if (deployment::cloud)
    {
        auto results = dom::createEl("div", "feed-results");
        dom::appendChild(results, summary);
        dom::appendChild(results, viewChoice(g_grid));
        dom::appendChild(g_main, results);
    }
    else dom::appendChild(g_main, summary);

    if (filtered.empty())
    {
        const bool filtersActive = g_selectedPlatform != "all" ||
                                    (deployment::cloud && !val::global("ArgusCloud")["keywords"].call<std::string>("selectedWord").empty()) ||
                                    !layout::Topbar::currentQuery().empty() ||
                                    !layout::Topbar::currentDateFrom().empty();
        dom::appendChild(g_main,
                          components::emptyState(
                              filtersActive ? "Немає постів для обраних фільтрів"
                                            : "Немає постів",
                              filtersActive ? "Спробуйте змінити фільтри або пошуковий запит."
                                            : "Перевірте стрічку після наступного оновлення."));
        return;
    }

    const size_t showCount = g_cursorMode ? filtered.size() : std::min(filtered.size(), static_cast<size_t>(g_pageCount) * pageSize());
    val list = dom::createEl("div", "post-list");
    for (size_t i = 0; i < showCount; ++i)
    {
        val card = components::postCard(filtered[i]);
        if (deployment::cloud) dom::setAttr(card, "data-argus-post-id", filtered[i].id);
        dom::appendChild(list, card);
    }
    dom::appendChild(g_main, list);

    dom::appendChild(g_main, makeFooter(showCount, g_cursorMode ? g_totalMatched : filtered.size()));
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
    std::string url = deployment::cloud ? "/api/posts?pagination=cursor&limit=50&origin=all"
                                        : "/api/posts?limit=1000&origin=general&balance=platform&require_text=true";
    if (g_selectedPlatform != "all") url += "&platform=" + g_selectedPlatform;
    if (deployment::cloud)
    {
        if (!layout::Topbar::currentQuery().empty()) url += "&search=" + encodeFilter(layout::Topbar::currentQuery());
        if (!layout::Topbar::currentDateFrom().empty()) url += "&from=" + encodeFilter(layout::Topbar::currentDateFrom());
        if (!layout::Topbar::currentDateTo().empty()) url += "&to=" + encodeFilter(layout::Topbar::currentDateTo());
        if (append) url += "&cursor=" + encodeFilter(g_cursor);
        auto word = val::global("ArgusCloud")["keywords"].call<std::string>("selectedWord");
        if (!word.empty()) url += "&keyword=" + val::global("encodeURIComponent")(val(word)).as<std::string>();
    }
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
            if (!append || std::none_of(g_posts.begin(), g_posts.end(), [&](const Post &p) { return p.id == post.id; }))
                g_posts.push_back(std::move(post));
        }
        g_lastUpdatedAt = nowHms();
        const val existingList = dom::query(g_main, ".post-list");
        const val existingFooter = dom::query(g_main, ".post-list__footer");
        if (append && !existingList.isNull() && !existingList.isUndefined() &&
            !existingFooter.isNull() && !existingFooter.isUndefined())
        {
            for (size_t i = firstNew; i < g_posts.size(); ++i)
            {
                val card = components::postCard(g_posts[i]);
                dom::setAttr(card, "data-argus-post-id", g_posts[i].id);
                dom::appendChild(existingList, card);
            }
            existingFooter.call<void>("replaceWith", makeFooter(g_posts.size(), g_totalMatched));
        }
        else render();
        if (keyboard && firstNew < g_posts.size())
        {
            const val list = dom::query(g_main, ".post-list");
            if (!list.isNull() && !list.isUndefined())
            {
                // Unread section dividers are also list children.
                const val cards = list.call<val>("querySelectorAll", std::string(":scope > .post-card"));
                const val card = cards[static_cast<unsigned>(firstNew)];
                dom::setAttr(card, "tabindex", "-1");
                card.call<void>("focus");
            }
        }
    });
}

void fetchPlatformsThenPosts(bool showLoading = true)
{
    if (showLoading)
    {
        g_loading = true;
        g_error = false;
    }
    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/api/platforms", [myEpoch, showLoading](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (ok && body.contains("platforms"))
        {
            std::vector<Platform> next;
            for (const auto &item : body["platforms"]) next.push_back(models::parsePlatform(item));
            const bool changed = !std::equal(next.begin(), next.end(), g_platforms.begin(), g_platforms.end(),
                [](const Platform &a, const Platform &b) { return a.id == b.id && a.label == b.label; });
            g_platforms = std::move(next);
            if (deployment::cloud && changed)
            {
                auto tabs = dom::query(g_main, ".source-tabs");
                if (!tabs.isNull()) tabs.call<void>("replaceWith", components::sourceTabs(g_platforms, g_selectedPlatform, onTabChange));
            }
        }
        fetchPosts(showLoading);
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
#endif
    });

    g_main = main;
    g_grid = false;
    g_selectedPlatform = "all";
    g_pageCount = 1;
    g_cursorMode = false;
    g_cursor.clear();
    g_moreError.clear();
    g_loadingMore = false;
    g_posts.clear();
    layout::Topbar::setOnChange(onFiltersChanged);
    if (deployment::cloud)
    {
        const val search = dom::query(main["parentElement"], ".topbar__search-input");
        if (!search.isNull()) dom::setAttr(search, "aria-label", "Пошук");
    }
    fetchPlatformsThenPosts();
#ifdef ARGUS_CLOUD_APP
    dom::on(main, "argus-live-feed", [](val) { fetchPlatformsThenPosts(false); });
#else
    scheduleAutoRefresh(refreshEpoch, refreshGeneration);
#endif
}

}  // namespace argus::pages::HomePage

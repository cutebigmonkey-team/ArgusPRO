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
    auto pad2 = [](int v) {
        std::string s = std::to_string(v);
        return s.size() < 2 ? "0" + s : s;
    };
    return pad2(d.call<int>("getHours")) + ":" + pad2(d.call<int>("getMinutes")) + ":" +
           pad2(d.call<int>("getSeconds"));
}

std::vector<Post> filteredPosts()
{
    if (g_cursorMode) return g_posts;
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
    dom::setText(shownText, "Показано " + std::to_string(showCount) + " з " +
                                 std::to_string(total) + " постів");
    dom::appendChild(footer, shownText);
    if (!g_moreError.empty()) dom::appendChild(footer, components::errorState("Не вдалося завантажити наступну сторінку", g_moreError));
    if (g_cursorMode ? !g_cursor.empty() : showCount < total)
    {
        val moreBtn = dom::createEl("button", "btn btn--secondary");
        dom::setAttr(moreBtn, "type", "button");
        if (g_cursorMode && g_moreError.empty()) dom::setAttr(moreBtn, "data-argus-auto-more", "general");
        dom::setText(moreBtn, "Завантажити ще");
        dom::on(moreBtn, "click", loadMore);
        dom::appendChild(footer, moreBtn);
    }
    return footer;
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "page-header");
    val headerLeft = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Усі пости");
    dom::appendChild(headerLeft, titleEl);
    dom::appendChild(header, headerLeft);
    if (deployment::cloud)
    {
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

    if (deployment::cloud)
    {
        const val archive = val::global("ArgusCloud").call<val>("archiveSnapshot");
        const auto phase = archive["phase"].as<std::string>();
        if (phase == "loading" && !g_loading)
        {
            val list = dom::createEl("div", "post-list");
            for (int i = 0; i < 3; ++i) dom::appendChild(list, skeletonRow());
            dom::appendChild(g_main, list);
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
        val list = dom::createEl("div", "post-list");
        for (int i = 0; i < 3; ++i) dom::appendChild(list, skeletonRow());
        dom::appendChild(g_main, list);
        return;
    }

    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити пости",
                                                          "Перевірте, що сервер запущений"));
        return;
    }

    const std::vector<Post> filtered = filteredPosts();

    val summary = dom::createEl("div", "page-summary");
    dom::setText(summary, std::to_string(g_cursorMode ? g_totalMatched : filtered.size()) + " постів · оновлено о " + g_lastUpdatedAt);
    dom::appendChild(g_main, summary);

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
                              "Спробуйте змінити фільтри або запустити збір даних на сторінці "
                              "«Джерела»."));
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
    // The all-posts feed contains general news from external sources. The
    // backend balances platforms so high-volume RSS/Telegram sources do not
    // crowd the smaller networks out of the first 1,000 results.
    std::string url = deployment::cloud ? "/api/posts?pagination=cursor&limit=50&origin=general"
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
                const val card = list["children"][static_cast<unsigned>(firstNew)];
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
            g_platforms.clear();
            for (const auto &item : body["platforms"])
            {
                g_platforms.push_back(models::parsePlatform(item));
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
    g_selectedPlatform = "all";
    g_pageCount = 1;
    g_cursorMode = false;
    g_cursor.clear();
    g_moreError.clear();
    g_loadingMore = false;
    g_posts.clear();
    layout::Topbar::setOnChange(onFiltersChanged);
    fetchPlatformsThenPosts();
#ifdef ARGUS_CLOUD_APP
    dom::on(main, "argus-live-feed", [](val) { fetchPlatformsThenPosts(false); });
#else
    scheduleAutoRefresh(refreshEpoch, refreshGeneration);
#endif
}

}  // namespace argus::pages::HomePage

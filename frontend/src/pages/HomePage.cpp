#include "HomePage.h"

#include "components/PostCard.h"
#include "components/QueryState.h"
#include "components/SourceTabs.h"
#include "core/Dom.h"
#include "core/DateUtil.h"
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
        const bool hasText = p.text.find_first_not_of(" \t\n\r") != std::string::npos ||
                             p.title.find_first_not_of(" \t\n\r") != std::string::npos;
        const bool hasMedia = !p.imageUrl.empty() || !p.videoUrl.empty() || !p.mediaDriveId.empty();
        if (!hasText && !hasMedia) continue;
        out.push_back(p);
    }
    std::stable_sort(out.begin(), out.end(), [](const Post &a, const Post &b) {
        if (a.publishedAt.empty() || b.publishedAt.empty())
            return !a.publishedAt.empty() && b.publishedAt.empty();
        return dateutil::epochMillis(a.publishedAt) > dateutil::epochMillis(b.publishedAt);
    });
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
void fetchPosts(bool showLoading = true, std::function<void()> onFinished = {});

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

void loadMore(val)
{
    ++g_pageCount;
    render();
}

void onTabChange(const std::string &platformId)
{
    if (platformId == g_selectedPlatform) return;
    g_selectedPlatform = platformId;
    g_pageCount = 1;
    render();
}

void onFiltersChanged()
{
    g_pageCount = 1;
    fetchPosts();
}

void render()
{
    val scroller = val::global("document").call<val>("querySelector", std::string(".dashboard-shell__wrapper"));
    const bool keepScroll = !scroller.isUndefined() && !scroller.isNull();
    const double scrollTop = keepScroll ? scroller["scrollTop"].as<double>() : 0;
    auto restoreScroll = [&] {
        if (keepScroll) scroller.set("scrollTop", scrollTop);
    };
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

    if (g_loading)
    {
        val list = dom::createEl("div", "post-list");
        for (int i = 0; i < 3; ++i) dom::appendChild(list, skeletonRow());
        dom::appendChild(g_main, list);
        restoreScroll();
        return;
    }

    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити пости",
                                                          "Перевірте, що сервер запущений"));
        restoreScroll();
        return;
    }

    const std::vector<Post> filtered = filteredPosts();

    val summary = dom::createEl("div", "page-summary");
    dom::setText(summary, std::to_string(filtered.size()) + " постів · оновлено о " + g_lastUpdatedAt);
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
        restoreScroll();
        return;
    }

    const size_t showCount = std::min(filtered.size(), static_cast<size_t>(g_pageCount) * pageSize());
    val list = dom::createEl("div", "post-list");
    for (size_t i = 0; i < showCount; ++i)
    {
        dom::appendChild(list, components::postCard(filtered[i]));
    }
    dom::appendChild(g_main, list);

    val footer = dom::createEl("div", "post-list__footer");
    val shownText = dom::createEl("span", "post-list__shown");
    dom::setText(shownText, "Показано " + std::to_string(showCount) + " з " +
                                 std::to_string(filtered.size()) + " постів");
    dom::appendChild(footer, shownText);
    if (showCount < filtered.size())
    {
        val moreBtn = dom::createEl("button", "btn btn--secondary");
        dom::setText(moreBtn, "Завантажити ще");
        dom::on(moreBtn, "click", loadMore);
        dom::appendChild(footer, moreBtn);
    }
    dom::appendChild(g_main, footer);
    restoreScroll();
}

void fetchPosts(bool showLoading, std::function<void()> onFinished)
{
    if (showLoading)
    {
        g_loading = true;
        g_error = false;
        render();
    }

    const int myEpoch = EventBridge::instance().epoch();
    const unsigned long myFetchGeneration = ++g_fetchGeneration;
    // The all-posts feed contains general news from external sources. The
    // backend balances platforms so high-volume RSS/Telegram sources do not
    // crowd the smaller networks out of the first 1,000 results.
    // Platform tabs filter the cached page. Reloading the archive on every
    // pill click was the slow part of switching networks.
    std::string url = "/api/posts?limit=1000&origin=general&balance=platform&require_text=true";
    if (deployment::cloud)
    {
        auto word = val::global("ArgusCloud")["keywords"].call<std::string>("selectedWord");
        if (!word.empty()) url += "&keyword=" + val::global("encodeURIComponent")(val(word)).as<std::string>();
    }
    fetch::getJson(url, [myEpoch, myFetchGeneration, showLoading,
                         onFinished = std::move(onFinished)](bool ok, nlohmann::json body, int) mutable {
        if (onFinished) onFinished();
        if (EventBridge::instance().epoch() != myEpoch ||
            myFetchGeneration != g_fetchGeneration)
            return;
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
        g_posts.clear();
        for (const auto &item : body["posts"])
        {
            g_posts.push_back(models::parsePost(item));
        }
        g_lastUpdatedAt = nowHms();
        render();
    });
}

void fetchPlatformsThenPosts()
{
    g_loading = true;
    g_error = false;
    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/api/platforms", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (ok && body.contains("platforms"))
        {
            g_platforms.clear();
            for (const auto &item : body["platforms"])
            {
                g_platforms.push_back(models::parsePlatform(item));
            }
        }
        fetchPosts();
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
    layout::Topbar::setOnChange(onFiltersChanged);
    fetchPlatformsThenPosts();
#ifdef ARGUS_CLOUD_APP
    dom::on(main, "argus-live-feed", [](val) { fetchPosts(false); });
#else
    scheduleAutoRefresh(refreshEpoch, refreshGeneration);
#endif
}

}  // namespace argus::pages::HomePage

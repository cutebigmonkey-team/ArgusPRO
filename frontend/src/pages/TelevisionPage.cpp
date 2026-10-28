#include "TelevisionPage.h"

#include "components/QueryState.h"
#include "components/SearchInput.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "services/TelevisionService.h"

#include <algorithm>
#include <cctype>
#include <vector>

using emscripten::val;
namespace tv = argus::services::television;

// C++ port of the reference app's Television.tsx — real YouTube channels/
// videos (backend/src/TelevisionController.cpp), real iframe playback, and
// the same live-embed health check (YouTube IFrame Player API onReady/
// onError + a 7s timeout) the reference uses to fall back from a broken
// live stream to the video list. See docs/television.md.
namespace argus::pages::TelevisionPage {

namespace {

constexpr const char *kLiveIframeId = "argus-tv-live-iframe";
constexpr int kVideoLimit = 20;

val g_main = val::undefined();

// Persistent sub-containers, created once by renderShell() — each render*()
// below only ever touches its own box, so an unrelated update (e.g. the
// video list finishing its async load) never tears down and rebuilds the
// live <iframe>/YT.Player, which a full-page re-render would otherwise kill
// mid-flight.
bool g_shellBuilt = false;
val g_kpiBox = val::undefined();
val g_playerBox = val::undefined();
val g_videoListBox = val::undefined();
val g_channelBox = val::undefined();

std::string g_activeChannelId;
std::string g_selectedVideoId;  // empty => no explicit pick -> falls back to videos.front() when !showLive
bool g_showLive = true;
bool g_liveFailed = false;
std::string g_videoSearch;

std::string lower(const std::string &s)
{
    std::string out = s;
    std::transform(out.begin(), out.end(), out.begin(), [](unsigned char c) { return std::tolower(c); });
    return out;
}

const tv::Channel *findChannel(const std::string &channelId)
{
    for (const auto &c : tv::channels())
        if (c.channelId == channelId) return &c;
    return nullptr;
}

std::string titleFirstLine(const std::string &text)
{
    const auto pos = text.find('\n');
    return pos == std::string::npos ? text : text.substr(0, pos);
}

std::vector<const tv::Video *> filteredVideos()
{
    std::vector<const tv::Video *> out;
    const std::string needle = lower(g_videoSearch);
    for (const auto &v : tv::videos())
    {
        if (!needle.empty() && lower(titleFirstLine(v.title)).find(needle) == std::string::npos) continue;
        out.push_back(&v);
    }
    return out;
}

// Mirrors the reference's `current = videos.find(v => v.postUrl===selectedUrl) ?? videos[0] ?? null`.
const tv::Video *resolveCurrentVideo()
{
    const auto list = filteredVideos();
    if (!g_selectedVideoId.empty())
    {
        for (const auto *v : list)
            if (v->videoId == g_selectedVideoId) return v;
    }
    return list.empty() ? nullptr : list.front();
}

void renderKpi();
void renderPlayer();
void renderVideoList();
void renderChannelPanel();

void onLiveResult(bool ok)
{
    if (ok) return;
    g_liveFailed = true;
    g_showLive = false;
    tv::stopLive();
    renderPlayer();
}

void selectChannel(const std::string &channelId)
{
    if (channelId == g_activeChannelId) return;  // already the active channel — don't restart the stream
    tv::stopLive();  // explicit, even though startLive() below would also do this — stop the *previous*
                      // channel's stream before anything else so it never keeps running underneath the new one
    g_activeChannelId = channelId;
    g_selectedVideoId.clear();
    g_showLive = true;
    g_liveFailed = false;
    g_videoSearch.clear();

    renderChannelPanel();
    renderKpi();
    renderPlayer();
    renderVideoList();

    tv::loadVideos(channelId, kVideoLimit, [] {
        renderVideoList();
        renderKpi();
    });
}

void selectVideo(const std::string &videoId)
{
    g_selectedVideoId = videoId;
    g_showLive = false;
    tv::stopLive();
    renderPlayer();
    renderVideoList();
}

void retryLive(val)
{
    g_liveFailed = false;
    g_showLive = true;
    renderPlayer();
}

// -------------------------------------------------------------------- KPI

void renderKpi()
{
    dom::empty(g_kpiBox);
    const tv::Channel *active = findChannel(g_activeChannelId);
    const auto &vids = tv::videos();

    auto addKpi = [&](const std::string &label, const std::string &value, bool wide) {
        val card = dom::createEl("div", std::string("tv-kpi-card") + (wide ? " tv-kpi-card--wide" : ""));
        val l = dom::createEl("div", "tv-kpi-card__label");
        dom::setText(l, label);
        dom::appendChild(card, l);
        val v = dom::createEl("div", "tv-kpi-card__value");
        dom::setText(v, value);
        dom::appendChild(card, v);
        dom::appendChild(g_kpiBox, card);
    };
    addKpi("Каналів", std::to_string(tv::channels().size()), false);
    addKpi("Відео у " + (active ? active->name : ""),
           tv::videosState() == tv::LoadState::Loaded ? std::to_string(tv::videosTotal()) : "—", false);
    const std::string newest = vids.empty() ? "—" : dateutil::formatDateTime(vids.front().publishedAt);
    addKpi("Останнє відео", newest, true);
}

// ----------------------------------------------------------------- player

val buildLiveIframe(const tv::Channel &ch)
{
    val iframe = dom::createEl("iframe");
    dom::setAttr(iframe, "id", kLiveIframeId);
    dom::setAttr(iframe, "src", "https://www.youtube.com/embed/live_stream?channel=" + ch.channelId +
                                     "&autoplay=1&enablejsapi=1");
    dom::setAttr(iframe, "title", ch.name + " — пряма трансляція");
    dom::setAttr(iframe, "allow", "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; "
                                   "picture-in-picture");
    dom::setAttr(iframe, "allowfullscreen", "true");
    return iframe;
}

val buildVideoIframe(const tv::Video &v)
{
    val iframe = dom::createEl("iframe");
    dom::setAttr(iframe, "src", "https://www.youtube.com/embed/" + v.videoId);
    dom::setAttr(iframe, "title", titleFirstLine(v.title));
    dom::setAttr(iframe, "allow", "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; "
                                   "picture-in-picture");
    dom::setAttr(iframe, "allowfullscreen", "true");
    return iframe;
}

void renderPlayer()
{
    dom::empty(g_playerBox);
    dom::addClass(g_playerBox, "tv-player-card");

    const tv::Channel *ch = findChannel(g_activeChannelId);
    const tv::Video *current = resolveCurrentVideo();

    val videoBox = dom::createEl("div", "tv-player-video");
    if (g_showLive && ch != nullptr)
    {
        val iframe = buildLiveIframe(*ch);
        dom::appendChild(videoBox, iframe);
        dom::appendChild(g_playerBox, videoBox);
        // The iframe must already be in the document before the service
        // looks it up by id — append first, then attach the YT.Player.
        tv::startLive(kLiveIframeId, onLiveResult);
    }
    else if (current != nullptr)
    {
        dom::appendChild(videoBox, buildVideoIframe(*current));
        dom::appendChild(g_playerBox, videoBox);
    }
    else
    {
        val fallback = dom::createEl("div", "tv-player-video__fallback");
        if (tv::videosState() == tv::LoadState::Loading)
        {
            dom::setText(fallback, "Завантаження...");
        }
        else if (tv::videosState() == tv::LoadState::Error || g_liveFailed)
        {
            dom::setText(fallback, "Трансляція недоступна");
        }
        else
        {
            dom::setText(fallback, "Відео не знайдено");
        }
        dom::appendChild(videoBox, fallback);
        dom::appendChild(g_playerBox, videoBox);
    }

    val toolbar = dom::createEl("div", "tv-player-toolbar");
    if (g_showLive && ch != nullptr)
    {
        val badge = dom::createEl("span", "tv-live-badge");
        dom::appendChild(badge, dom::createEl("span", "tv-live-badge__dot"));
        val badgeText = dom::createEl("span");
        dom::setText(badgeText, "Наживо");
        dom::appendChild(badge, badgeText);
        dom::appendChild(toolbar, badge);
        val name = dom::createEl("span");
        dom::setStyle(name, "font-size", "13px");
        dom::setStyle(name, "font-weight", "600");
        dom::setStyle(name, "color", "var(--text-primary)");
        dom::setText(name, ch->name);
        dom::appendChild(toolbar, name);
    }
    else if (current != nullptr)
    {
        val info = dom::createEl("div");
        val titleEl = dom::createEl("div");
        dom::setStyle(titleEl, "font-size", "13px");
        dom::setStyle(titleEl, "font-weight", "600");
        dom::setStyle(titleEl, "color", "var(--text-primary)");
        dom::setText(titleEl, titleFirstLine(current->title));
        dom::appendChild(info, titleEl);
        val meta = dom::createEl("div");
        dom::setStyle(meta, "font-size", "11.5px");
        dom::setStyle(meta, "color", "var(--text-muted)");
        std::string metaText = (ch ? ch->name : "") + " · " + dateutil::relativeFromNow(current->publishedAt);
        if (g_liveFailed) metaText += " · пряма трансляція зараз недоступна";
        dom::setText(meta, metaText);
        dom::appendChild(info, meta);
        dom::appendChild(toolbar, info);
    }
    else
    {
        val info = dom::createEl("div");
        dom::setStyle(info, "font-size", "12.5px");
        dom::setStyle(info, "color", "var(--text-muted)");
        dom::setText(info, "Пряма трансляція зараз недоступна");
        dom::appendChild(toolbar, info);
    }

    val actions = dom::createEl("div");
    dom::setStyle(actions, "display", "flex");
    dom::setStyle(actions, "gap", "8px");
    if (!g_showLive)
    {
        val liveBtn = dom::createEl("button", "tv-toolbar-btn tv-toolbar-btn--accent");
        dom::appendChild(liveBtn, dom::icon("radio", 14));
        val liveBtnText = dom::createEl("span");
        dom::setText(liveBtnText, "До прямого ефіру");
        dom::appendChild(liveBtn, liveBtnText);
        dom::on(liveBtn, "click", retryLive);
        dom::appendChild(actions, liveBtn);

        if (current != nullptr)
        {
            val ytBtn = dom::createEl("a", "tv-toolbar-btn");
            dom::setAttr(ytBtn, "href", current->url);
            dom::setAttr(ytBtn, "target", "_blank");
            dom::setAttr(ytBtn, "rel", "noreferrer noopener");
            dom::appendChild(ytBtn, dom::icon("external-link", 14));
            val ytBtnText = dom::createEl("span");
            dom::setText(ytBtnText, "YouTube");
            dom::appendChild(ytBtn, ytBtnText);
            dom::appendChild(actions, ytBtn);
        }
    }
    dom::appendChild(toolbar, actions);
    dom::appendChild(g_playerBox, toolbar);
}

// --------------------------------------------------------------- video list

void renderVideoList()
{
    dom::empty(g_videoListBox);
    dom::addClass(g_videoListBox, "tv-video-list-card");

    const tv::Channel *ch = findChannel(g_activeChannelId);
    val title = dom::createEl("div", "tv-video-list-card__title");
    dom::setText(title, "Останні відео — " + (ch ? ch->name : ""));
    dom::appendChild(g_videoListBox, title);

    if (tv::videosState() == tv::LoadState::Loading)
    {
        dom::appendChild(g_videoListBox, components::loadingState("Завантаження відео..."));
        return;
    }
    if (tv::videosState() == tv::LoadState::Error)
    {
        dom::appendChild(g_videoListBox, components::errorState("Помилка завантаження відео",
                                                                  "Не вдалося отримати список відео каналу"));
        return;
    }

    const auto vids = filteredVideos();
    if (vids.empty())
    {
        dom::appendChild(g_videoListBox,
                          components::emptyState("Відео не знайдено", "Спробуйте інший канал або запит"));
        return;
    }

    const tv::Video *current = resolveCurrentVideo();
    val grid = dom::createEl("div", "tv-video-grid");
    for (const auto *v : vids)
    {
        val item = dom::createEl("button", std::string("tv-video-item") +
                                                (!g_showLive && current == v ? " tv-video-item--active" : ""));
        val thumbWrap = dom::createEl("div", "tv-video-item__thumb");
        val img = dom::createEl("img");
        dom::setAttr(img, "src", v->thumbnailUrl);
        dom::setAttr(img, "alt", "");
        dom::setAttr(img, "loading", "lazy");
        dom::appendChild(thumbWrap, img);
        val play = dom::createEl("div", "tv-video-item__play");
        dom::appendChild(play, dom::icon("play-circle", 22));
        dom::appendChild(thumbWrap, play);
        dom::appendChild(item, thumbWrap);

        val text = dom::createEl("div");
        val titleEl = dom::createEl("div", "tv-video-item__title");
        dom::setText(titleEl, titleFirstLine(v->title));
        dom::appendChild(text, titleEl);
        val dateEl = dom::createEl("div", "tv-video-item__date");
        dom::setText(dateEl, dateutil::relativeFromNow(v->publishedAt));
        dom::appendChild(text, dateEl);
        dom::appendChild(item, text);

        dom::on(item, "click", [id = v->videoId](val) { selectVideo(id); });
        dom::appendChild(grid, item);
    }
    dom::appendChild(g_videoListBox, grid);
}

// ------------------------------------------------------------- channel panel

void renderChannelPanel()
{
    dom::empty(g_channelBox);
    dom::addClass(g_channelBox, "tv-channel-card");

    val title = dom::createEl("div", "tv-channel-card__title");
    dom::setText(title, "Канали");
    dom::appendChild(g_channelBox, title);

    // Matches the reference exactly: this search box lives visually in the
    // channel panel but filters the *video* list below the player, not the
    // channel list — see Television.tsx's `q`/`setQ` (placeholder "Пошук у
    // назвах відео...").
    dom::appendChild(g_channelBox, components::searchInput("Пошук у назвах відео...", g_videoSearch,
                                                             [](const std::string &q) {
                                                                 g_videoSearch = q;
                                                                 renderVideoList();
                                                             },
                                                             "search-input--flat"));

    val list = dom::createEl("div", "tv-channel-list");
    dom::setStyle(list, "margin-top", "12px");
    for (const auto &ch : tv::channels())
    {
        val item = dom::createEl("button", std::string("tv-channel-item") +
                                                (ch.channelId == g_activeChannelId ? " tv-channel-item--active" : ""));
        val logo = dom::createEl("div", "tv-channel-item__logo");
        dom::setStyle(logo, "background-color", ch.logoColor);
        dom::setText(logo, ch.shortLabel);
        dom::appendChild(item, logo);
        val name = dom::createEl("span", "tv-channel-item__name");
        dom::setText(name, ch.name);
        dom::appendChild(item, name);
        dom::on(item, "click", [id = ch.channelId](val) { selectChannel(id); });
        dom::appendChild(list, item);
    }
    dom::appendChild(g_channelBox, list);
}

// --------------------------------------------------------------------- shell

void renderHeader(val parent)
{
    val header = dom::createEl("div", "tv-header");
    val iconBox = dom::createEl("div", "tv-header__icon");
    dom::appendChild(iconBox, dom::icon("tv", 22));
    dom::appendChild(header, iconBox);
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Телебачення");
    dom::appendChild(headerText, titleEl);
    val subtitleEl = dom::createEl("p");
    dom::setStyle(subtitleEl, "font-size", "13px");
    dom::setStyle(subtitleEl, "color", "var(--text-muted)");
    dom::setStyle(subtitleEl, "margin-top", "4px");
    dom::setText(subtitleEl, "Пряма трансляція та останні відео офіційних YouTube-каналів українських телеканалів");
    dom::appendChild(headerText, subtitleEl);
    dom::appendChild(header, headerText);
    dom::appendChild(parent, header);
}

void renderShell()
{
    dom::empty(g_main);
    renderHeader(g_main);

    g_kpiBox = dom::createEl("div", "tv-kpi-grid");
    dom::appendChild(g_main, g_kpiBox);

    val body = dom::createEl("div", "tv-body");
    val left = dom::createEl("div");
    g_playerBox = dom::createEl("div");
    dom::appendChild(left, g_playerBox);
    g_videoListBox = dom::createEl("div");
    dom::setStyle(g_videoListBox, "margin-top", "20px");
    dom::appendChild(left, g_videoListBox);
    dom::appendChild(body, left);

    g_channelBox = dom::createEl("div");
    dom::appendChild(body, g_channelBox);
    dom::appendChild(g_main, body);

    g_shellBuilt = true;
}

void renderLoadingOrError(val stateEl)
{
    dom::empty(g_main);
    renderHeader(g_main);
    dom::appendChild(g_main, stateEl);
}

}  // namespace

void mount(val main)
{
    g_main = main;
    g_shellBuilt = false;
    g_activeChannelId.clear();
    g_selectedVideoId.clear();
    g_showLive = true;
    g_liveFailed = false;
    g_videoSearch.clear();

    renderLoadingOrError(components::loadingState("Завантаження каналів..."));

    // Real external resource (an embedded YouTube player) — must be torn
    // down when the user navigates away, not just left to leak. Router
    // fires this right before wiping the content area for the next page.
    EventBridge::instance().setPageUnmountHandler([] { tv::stopLive(); });

    tv::loadChannels([] {
        if (tv::channelsState() == tv::LoadState::Error)
        {
            renderLoadingOrError(components::errorState("Не вдалося завантажити список каналів",
                                                          "Перевірте, що сервер запущений"));
            return;
        }
        if (!g_shellBuilt) renderShell();

        if (g_activeChannelId.empty() && !tv::channels().empty())
        {
            selectChannel(tv::channels().front().channelId);
        }
        else
        {
            renderChannelPanel();
            renderKpi();
        }
    });
}

}  // namespace argus::pages::TelevisionPage

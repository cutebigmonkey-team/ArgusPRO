#include "AnalyticsPage.h"
#include "components/DsnsFilter.h"

#include "components/Calendar.h"
#include "components/Chart.h"
#include "components/DateRangeButton.h"
#include "components/QueryState.h"
#include "components/SelectDropdown.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/Deployment.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <functional>
#include <map>
#include <unordered_map>
#include <vector>

using emscripten::val;
using argus::models::Post;

// Cloud summaries use a verified Analytics projection or a full archive.
// A bounded sample stays labeled throughout filtering. Text tone comes
// from the offline model, while DSNS sentiment comes from TypeSafe.
// Only the local backend loads a separate post list for DSNS rankings.
namespace argus::pages::AnalyticsPage {

namespace {

val g_main = val::undefined();
bool g_loading = true;
bool g_error = false;

struct DayBucket
{
    std::string date;
    long posts = 0, positive = 0, neutral = 0, negative = 0;
};
struct PlatformCount
{
    std::string platform;
    long count = 0;
};
struct RegionCount
{
    std::string region;
    long count = 0;
};
struct SourceCount
{
    std::string sourceId, sourceName, platform;
    long count = 0;
};
struct TopPost
{
    std::string title, imageUrl;
    long long interactions = 0;
};

struct AnalyticsSummary
{
    bool partial = false, overview = false;
    long totalPosts = 0, uniqueSources = 0;
    long long totalViews = 0, totalInteractions = 0, totalComments = 0;
    long positive = 0, neutral = 0, negative = 0;
    long undatedPosts = 0;
    nlohmann::json metricCoverage = nlohmann::json::object();
    std::vector<DayBucket> postsByDay;
    std::vector<PlatformCount> platformBreakdown;
    std::vector<RegionCount> regionBreakdown;
    std::vector<SourceCount> topSources;
    std::vector<TopPost> topPosts;
    nlohmann::json ai = nlohmann::json::object();
    nlohmann::json postTone = nlohmann::json::object();
    nlohmann::json topics = nlohmann::json::array();
    nlohmann::json topicSentiment = nlohmann::json::array();
};

AnalyticsSummary g_allSummary;   // Cloud uses the general feed, including legacy posts without an origin.
AnalyticsSummary g_dsnsSummary;  // /api/analytics/summary?origin=dsns
std::vector<Post> g_dsnsPosts;   // Local backend only.
std::vector<components::SelectOption> g_dsnsScopeOptions;
std::vector<components::SelectOption> g_platformOptions, g_categoryOptions;
std::string g_platform = "all", g_category = "all";

std::string g_tab = "all";  // "all" | "dsns"

struct TimeRange
{
    std::string key, label;
    int hours;
    bool isAll;
};
const std::vector<TimeRange> kTimeRanges = {
    {"1h", "1 година", 1, false},        {"5h", "5 годин", 5, false},
    {"12h", "12 годин", 12, false},      {"18h", "18 годин", 18, false},
    {"24h", "24 години", 24, false},     {"week", "Тиждень", 24 * 7, false},
    {"month", "Місяць", 24 * 30, false}, {"all", "Весь час", 0, true},
};
const TimeRange &rangeByKey(const std::string &key)
{
    for (const auto &r : kTimeRanges)
        if (r.key == key) return r;
    return kTimeRanges.back();
}

std::string g_allRangeKey = "all";
std::string g_allDateFrom, g_allDateTo;

std::string g_dsnsSection = "Огляд";
std::string g_dsnsScope = "all";
std::string g_dsnsRangeKey = "all";
std::string g_dsnsDateFrom, g_dsnsDateTo;

void render();
void fetchSummaries();

std::string urlEncode(const std::string &s)
{
    return val::global("encodeURIComponent")(val(s)).as<std::string>();
}

// "from"/"to" as ISO-8601 timestamps for /api/analytics/summary's SQL range
// filter — a custom date range is inclusive of both whole days; a preset
// range (1h/24h/week/...) is an open-ended "since now() - N hours" with no
// upper bound. "Весь час" includes the complete archive. Cloud custom dates
// are calendar days in Europe/Kyiv, interpreted by the snapshot adapter.
std::string summaryFromParam(const std::string &dateFrom, const std::string &rangeKey)
{
    if (!dateFrom.empty()) return deployment::cloud ? dateFrom : dateFrom + "T00:00:00.000Z";
    const TimeRange &r = rangeByKey(rangeKey);
    if (r.isAll) return "";
    const double hours = static_cast<double>(r.hours);
    const double ms = val::global("Date").new_().call<double>("getTime") - hours * 3600000.0;
    return val::global("Date").new_(ms).call<std::string>("toISOString");
}
std::string summaryToParam(const std::string &dateTo) { return dateTo.empty() ? "" : deployment::cloud ? dateTo : dateTo + "T23:59:59.999Z"; }

std::string summaryUrl(const std::string &origin, const std::string &scope, const std::string &from, const std::string &to)
{
    std::string url = "/api/analytics/summary?origin=" + urlEncode(origin);
    if (!scope.empty()) url += (deployment::cloud ? "&unit=" : "&region=") + urlEncode(scope);
    if (!from.empty()) url += "&from=" + urlEncode(from);
    if (!to.empty()) url += "&to=" + urlEncode(to);
    if (deployment::cloud) {
        url += "&platform=" + urlEncode(g_platform) + "&category=" + urlEncode(g_category);
        if (origin == "general") url += "&includeUnmarked=1";
    }
    return url;
}

// In WASM long has only 32 bits. Aggregate engagement can exceed that
// range even when every individual publisher counter fits.
long long metricValue(const nlohmann::json &object, const char *key)
{
    const auto it = object.find(key);
    return it != object.end() && it->is_number() ? it->get<long long>() : -1;
}

AnalyticsSummary parseSummary(const nlohmann::json &body)
{
    AnalyticsSummary s;
    s.partial = body.value("partial", false);
    s.overview = body.value("overview", false);
    if (body.contains("ai")) s.ai = body["ai"];
    if (body.contains("postTone") && body["postTone"].is_object()) s.postTone = body["postTone"];
    if (body.contains("topics") && body["topics"].is_array()) s.topics = body["topics"];
    if (body.contains("topicSentiment") && body["topicSentiment"].is_array()) s.topicSentiment = body["topicSentiment"];
    else s.topicSentiment = s.topics;
    s.totalPosts = models::jsonLong(body, "totalPosts");
    if (body.contains("metricCoverage") && body["metricCoverage"].is_object()) s.metricCoverage=body["metricCoverage"];
    s.undatedPosts = models::jsonLong(body, "undatedPosts");
    s.uniqueSources = models::jsonLong(body, "uniqueSources");
    s.totalViews = metricValue(body, "totalViews");
    s.totalInteractions = metricValue(body, "totalInteractions");
    s.totalComments = metricValue(body, "totalComments");
    if (body.contains("sentiment"))
    {
        const auto &sent = body["sentiment"];
        s.positive = models::jsonLong(sent, "positive");
        s.neutral = models::jsonLong(sent, "neutral");
        s.negative = models::jsonLong(sent, "negative");
    }
    if (body.contains("postsByDay"))
        for (const auto &d : body["postsByDay"])
            s.postsByDay.push_back({models::jsonStr(d, "date"), models::jsonLong(d, "posts"),
                                     models::jsonLong(d, "positive"), models::jsonLong(d, "neutral"),
                                     models::jsonLong(d, "negative")});
    if (body.contains("platformBreakdown"))
        for (const auto &p : body["platformBreakdown"])
            s.platformBreakdown.push_back({models::jsonStr(p, "platform"), models::jsonLong(p, "count")});
    if (body.contains("regionBreakdown"))
        for (const auto &r : body["regionBreakdown"])
            s.regionBreakdown.push_back({models::jsonStr(r, "region"), models::jsonLong(r, "count")});
    if (deployment::cloud && body.contains("topSources") && body["topSources"].is_array())
        for (const auto &r : body["topSources"]) {
            if (s.topSources.size() >= 8) break;
            s.topSources.push_back({models::jsonStr(r, "sourceId"), models::jsonStr(r, "sourceName"),
                                    models::jsonStr(r, "platform"), models::jsonLong(r, "count")});
        }
    if (deployment::cloud && body.contains("topPosts") && body["topPosts"].is_array())
        for (const auto &p : body["topPosts"]) {
            if (s.topPosts.size() >= 5) break;
            if (!p.is_object() || !p.value("engagementKnown", false)) continue;
            const auto likes = metricValue(p, "likes"), comments = metricValue(p, "commentsCount");
            if (likes < 0 || comments < 0) continue;
            auto title = models::jsonStr(p, "title");
            if (title.empty()) title = models::jsonStr(p, "text");
            if (title.empty()) title = models::jsonStr(p, "sourceName");
            s.topPosts.push_back({title, models::jsonStr(p, "imageUrl"), likes + comments});
        }
    return s;
}

unsigned long g_allSummaryGeneration = 0;
unsigned long g_dsnsSummaryGeneration = 0;

// Re-fetched whenever a period/date/region filter changes — see the
// selectDropdown/dateRangeButton callbacks below. No loading spinner on
// refetch (matches DsnsResourcesPage.cpp's soft-refresh convention): the
// previous numbers stay on screen until the new summary arrives.
void fetchAllSummary()
{
    const int myEpoch = EventBridge::instance().epoch();
    const unsigned long myGen = ++g_allSummaryGeneration;
    const std::string url = summaryUrl(deployment::cloud ? "general" : "", "", summaryFromParam(g_allDateFrom, g_allRangeKey), summaryToParam(g_allDateTo));
    fetch::getJson(url, [myEpoch, myGen](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch || myGen != g_allSummaryGeneration) return;
        g_error = !ok;
        if (ok) g_allSummary = parseSummary(body);
        render();
    });
}

void fetchDsnsSummary()
{
    const int myEpoch = EventBridge::instance().epoch();
    const unsigned long myGen = ++g_dsnsSummaryGeneration;
    const std::string scope = g_dsnsScope == "all" ? "" : g_dsnsScope;
    const std::string url =
        summaryUrl("dsns", scope, summaryFromParam(g_dsnsDateFrom, g_dsnsRangeKey), summaryToParam(g_dsnsDateTo));
    fetch::getJson(url, [myEpoch, myGen](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch || myGen != g_dsnsSummaryGeneration) return;
        g_error = !ok;
        if (ok) g_dsnsSummary = parseSummary(body);
        render();
    });
}

const std::unordered_map<std::string, std::string> kPlatformColors = {
    {"telegram", "#3B82F6"}, {"facebook", "#2563EB"}, {"youtube", "#EF4444"},
    {"instagram", "#EC4899"}, {"x", "#0F172A"}, {"tiktok", "#0F172A"},
    {"threads", "#334155"}, {"rss", "#F59E0B"}, {"vk", "#0EA5E9"},
    {"ok", "#F97316"}, {"max", "#8B5CF6"}, {"reddit", "#FB7185"},
    {"rutube", "#16385D"}, {"yandex", "#C73519"},
};
std::string platformColor(const std::string &p)
{
    auto it = kPlatformColors.find(p);
    return it != kPlatformColors.end() ? it->second : "#CBD5E1";
}

// "rss" posts in the ДСНС tab are DSNS's own site content, not a social
// platform — labeled the same as Sidebar's "ДСНС ресурси" page/
// DsnsResourcesPage.cpp's kPlatforms so the two stay consistent.
std::string platformLabel(const std::string &p)
{
    if (p == "max") return "MAX";
    if (p == "rutube") return "RuTube";
    if (p == "yandex") return "Yandex";
    return p == "rss" ? "Сайти ДСНС" : p;
}

long lround0(double v) { return static_cast<long>(std::lround(v)); }

std::string fmtInt(long long v)
{
    if (v < 0) return "—";
    std::string s = std::to_string(v);
    std::string out;
    int cnt = 0;
    for (int i = static_cast<int>(s.size()) - 1; i >= 0; --i)
    {
        out.push_back(s[i]);
        if (++cnt % 3 == 0 && i > 0) out.push_back(' ');
    }
    std::reverse(out.begin(), out.end());
    return out;
}

std::string dmy(const std::string &ymd)
{
    if (ymd.size() < 10) return ymd;
    return ymd.substr(8, 2) + "." + ymd.substr(5, 2) + "." + ymd.substr(0, 4);
}

val cardBegin(const std::string &title, const std::string &extraClass = "")
{
    val card = dom::createEl("div", "analytics-card " + extraClass);
    val head = dom::createEl("div", "analytics-card__head");
    val titleEl = dom::createEl("div", "analytics-card__title");
    dom::setText(titleEl, title);
    dom::appendChild(head, titleEl);
    dom::appendChild(card, head);
    return card;
}

val legendDotsRow(const std::vector<std::pair<std::string, std::string>> &items)
{
    val row = dom::createEl("div", "analytics-legend");
    for (const auto &it : items)
    {
        val d = dom::createEl("span", "analytics-legend__dot");
        dom::setStyle(d, "background-color", it.first);
        dom::appendChild(row, d);
        val t = dom::createEl("span");
        dom::setText(t, it.second);
        dom::appendChild(row, t);
    }
    return row;
}

std::string assessmentCoverage(const AnalyticsSummary &summary)
{
    if (!summary.ai.contains("assessed")) return "";
    const long classified = summary.positive + summary.neutral + summary.negative;
    const long unassessed = models::jsonLong(summary.ai, "unassessed");
    const long uncertain = models::jsonLong(summary.ai, "sentimentUncertain");
    const long notApplicable = models::jsonLong(summary.ai, "sentimentNotApplicable");
    return "Ставлення до ДСНС за TypeSafe. Оцінено дописів — " + fmtInt(models::jsonLong(summary.ai, "assessed")) +
        ". Тональність визначено для " + fmtInt(classified) + " із " + fmtInt(summary.totalPosts) +
        ". Без визначеної тональності — " + fmtInt(unassessed + uncertain + notApplicable) +
        " (не оцінено — " + fmtInt(unassessed) + ", невизначено — " + fmtInt(uncertain) +
        ", не застосовується до ДСНС — " + fmtInt(notApplicable) + ").";
}

// Report the local text estimate separately from the target-specific chart.
void appendPostTone(val card, const AnalyticsSummary &summary)
{
    const auto &tone = summary.postTone;
    if (tone.empty() || !summary.totalPosts) return;
    const long without = models::jsonLong(tone, "unclassified");
    val caption = dom::createEl("div", "analytics-legend");
    dom::setText(caption, "Загальний тон текстів (оцінка моделі). Визначено для " +
        fmtInt(summary.totalPosts - without) + " із " + fmtInt(summary.totalPosts) +
        ". Позитивних — " + fmtInt(models::jsonLong(tone, "positive")) +
        ", нейтральних — " + fmtInt(models::jsonLong(tone, "neutral")) +
        ", негативних — " + fmtInt(models::jsonLong(tone, "negative")) +
        ", без оцінки — " + fmtInt(without) + ".");
    dom::appendChild(card, caption);
}

void appendAssessmentCoverage(val card, const AnalyticsSummary &summary)
{
    const std::string text = assessmentCoverage(summary);
    if (text.empty()) return;
    val caption = dom::createEl("div", "analytics-legend");
    dom::setText(caption, text);
    dom::appendChild(card, caption);
}

val emptySentiment(const AnalyticsSummary &summary)
{
    if (summary.overview) return components::emptyState("Завантажуємо оцінки TypeSafe…", "");
    return components::emptyState(models::jsonLong(summary.ai,"assessed") > 0
        ? "Немає позитивних, нейтральних або негативних оцінок щодо ДСНС"
        : "Немає перевірених оцінок тональності щодо ДСНС", assessmentCoverage(summary));
}

std::string topicSentimentText(const nlohmann::json &topic)
{
    return models::jsonStr(topic,"label") + ": + " + fmtInt(models::jsonLong(topic,"positive")) +
        " / нейтральні " + fmtInt(models::jsonLong(topic,"neutral")) + " / − " + fmtInt(models::jsonLong(topic,"negative")) +
        (models::jsonLong(topic,"notApplicable") > 0 ? " / не застосовується до ДСНС " + fmtInt(models::jsonLong(topic,"notApplicable")) : "") +
        (models::jsonLong(topic,"unknown") > 0 ? " / невизначено " + fmtInt(models::jsonLong(topic,"unknown")) : "");
}

// Reuses components::donutChart's SVG-drawing math but swaps its built-in
// legend for the reference app's own "dot · name · pct% · (count)" layout.
val donutWithCustomLegend(const std::vector<components::ChartSlice> &slices, double total)
{
    val donut = components::donutChart(slices, 148);
    val svgOnly = dom::query(donut, ".donut-chart__svg");

    val legend = dom::createEl("div", "analytics-donut-row__legend");
    for (const auto &s : slices)
    {
        val row = dom::createEl("div", "analytics-donut-row__legend-row");
        val dot = dom::createEl("span", "analytics-donut-row__dot");
        dom::setStyle(dot, "background-color", s.color);
        dom::appendChild(row, dot);
        val label = dom::createEl("span", "analytics-donut-row__label");
        dom::setText(label, s.label);
        dom::appendChild(row, label);
        val pct = dom::createEl("span", "analytics-donut-row__pct");
        char buf[16];
        std::snprintf(buf, sizeof(buf), "%.1f%%", total > 0 ? s.value / total * 100.0 : 0.0);
        dom::setText(pct, buf);
        dom::appendChild(row, pct);
        val value = dom::createEl("span", "analytics-donut-row__value");
        dom::setText(value, "(" + fmtInt(lround0(s.value)) + ")");
        dom::appendChild(row, value);
        dom::appendChild(legend, row);
    }

    val wrap = dom::createEl("div", "analytics-donut-row");
    dom::appendChild(wrap, svgOnly);
    dom::appendChild(wrap, legend);
    return wrap;
}

// ---------------------------------------------------------------- "Всі пости"

void renderAllPostsTab(val container)
{
    val toolbar = dom::createEl("div", "analytics-toolbar");

    val periodGroup = dom::createEl("div", "analytics-toolbar__group");
    val periodLabel = dom::createEl("span", "analytics-toolbar__label");
    dom::setText(periodLabel, "Період:");
    dom::appendChild(periodGroup, periodLabel);
    std::vector<components::SelectOption> rangeOpts;
    for (const auto &r : kTimeRanges) rangeOpts.push_back({r.key, r.label});
    dom::appendChild(periodGroup, components::selectDropdown(g_allRangeKey, rangeOpts, [](const std::string &v) {
                          g_allRangeKey = v;
                          g_allDateFrom.clear();
                          g_allDateTo.clear();
                          fetchAllSummary();
                      }));
    dom::appendChild(toolbar, periodGroup);

    val dateGroup = dom::createEl("div", "analytics-toolbar__group");
    val dateLabel = dom::createEl("span", "analytics-toolbar__label");
    dom::setText(dateLabel, "Дати публікації:");
    dom::appendChild(dateGroup, dateLabel);
    dom::appendChild(dateGroup, components::dateRangeButton(
                                     g_allDateFrom, g_allDateTo,
                                     [](std::string from, std::string to) {
                                         g_allDateFrom = std::move(from);
                                         g_allDateTo = std::move(to);
                                         if (!g_allDateFrom.empty()) g_allRangeKey = "all";
                                         fetchAllSummary();
                                     },
                                     []() {
                                         g_allDateFrom.clear();
                                         g_allDateTo.clear();
                                         fetchAllSummary();
                                     }));
    dom::appendChild(toolbar, dateGroup);
    if (!g_allSummary.overview) dom::appendChild(container, toolbar);

    const std::string periodText = !g_allDateFrom.empty()
                                        ? (dmy(g_allDateFrom) + (g_allDateTo.empty() || g_allDateTo == g_allDateFrom
                                                                      ? ""
                                                                      : " – " + dmy(g_allDateTo)))
                                        : rangeByKey(g_allRangeKey).label;

    val kpiGrid = dom::createEl("div", "kpi-grid");
    auto addKpi = [&](const char *icon, const std::string &tone, const std::string &label, long long value, const std::string &metric = "") {
        val card = dom::createEl("div", std::string("kpi-card kpi-card--lift kpi-card--tint-") + tone);
        val iconBox = dom::createEl("div", std::string("kpi-card__icon kpi-card__icon--") + tone);
        dom::appendChild(iconBox, dom::icon(icon, 18));
        dom::appendChild(card, iconBox);
        val body = dom::createEl("div", "kpi-card__body");
        val labelEl = dom::createEl("div", "kpi-card__label");
        dom::setText(labelEl, label);
        dom::appendChild(body, labelEl);
        val valueEl = dom::createEl("div", "kpi-card__value");
        dom::setText(valueEl, fmtInt(value));
        dom::appendChild(body, valueEl);
        val subEl = dom::createEl("div", "kpi-card__sub");
        dom::setText(subEl, "Період: " + periodText);
        dom::appendChild(body, subEl);
        if (!metric.empty() && g_allSummary.metricCoverage.contains(metric)) {
            const auto &coverage=g_allSummary.metricCoverage[metric];
            const long known=models::jsonLong(coverage,"knownPosts"), total=models::jsonLong(coverage,"totalPosts");
            val detail=dom::createEl("div", "kpi-card__sub");
            dom::setText(detail,"Дані: " + fmtInt(known) + " із " + fmtInt(total) + " постів");
            dom::appendChild(body,detail);
            if (value < 0) dom::setText(valueEl,"Немає даних");
            else if (models::jsonLong(coverage,"completePosts") < total) dom::setText(valueEl,"≥ " + fmtInt(value));
        }
        dom::appendChild(card, body);
        dom::appendChild(kpiGrid, card);
    };
    addKpi("file-text", "blue", g_allSummary.partial ? "Постів у вибірці" : "Всього постів", g_allSummary.totalPosts);
    addKpi("line-chart", "emerald", "Унікальних джерел", g_allSummary.uniqueSources);
    addKpi("eye", "amber", "Перегляди", g_allSummary.totalViews, "views");
    addKpi("message-circle", "purple", "Взаємодії", g_allSummary.totalInteractions, "interactions");
    dom::appendChild(container, kpiGrid);

    val chartsRow = dom::createEl("div", "analytics-grid analytics-grid--main-2");
    val dynCard = cardBegin("Динаміка постів");
    dom::setAttr(dynCard, "title", "За датою публікації, час Києва. Без дати публікації: " + std::to_string(g_allSummary.undatedPosts));
    dom::appendChild(dynCard, legendDotsRow({{"#3B82F6", "Кількість постів"}}));
    if (g_allSummary.postsByDay.empty())
    {
        dom::appendChild(dynCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
    }
    else
    {
        std::vector<std::string> labels;
        std::vector<double> values;
        for (const auto &d : g_allSummary.postsByDay)
        {
            labels.push_back(dmy(d.date));
            values.push_back(static_cast<double>(d.posts));
        }
        dom::appendChild(dynCard, components::areaChart(labels, {{"Кількість постів", "#3B82F6", values, true}}, false, 260));
    }
    dom::appendChild(chartsRow, dynCard);

    val platCard = cardBegin("Розподіл постів за платформами");
    std::vector<components::ChartSlice> platSlices;
    long platTotal = 0;
    for (const auto &p : g_allSummary.platformBreakdown)
    {
        platSlices.push_back({p.platform == "rss" ? "Сайти / RSS" : platformLabel(p.platform), static_cast<double>(p.count), platformColor(p.platform)});
        platTotal += p.count;
    }
    if (platTotal <= 0)
    {
        dom::appendChild(platCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
    }
    else
    {
        dom::appendChild(platCard, donutWithCustomLegend(platSlices, static_cast<double>(platTotal)));
    }
    dom::appendChild(chartsRow, platCard);
    dom::appendChild(container, chartsRow);

    val sentRow = dom::createEl("div", "analytics-grid analytics-grid--main-2");
    val sentDynCard = cardBegin("Тональність постів у динаміці");
    dom::appendChild(sentDynCard, legendDotsRow({{"#22C55E", "Позитивні"}, {"#CBD5E1", "Нейтральні"}, {"#EF4444", "Негативні"}}));
    if (g_allSummary.postsByDay.empty() || g_allSummary.positive + g_allSummary.neutral + g_allSummary.negative == 0)
    {
        dom::appendChild(sentDynCard, emptySentiment(g_allSummary));
    }
    else
    {
        appendAssessmentCoverage(sentDynCard, g_allSummary);
        std::vector<std::string> labels;
        std::vector<double> pos, neu, neg;
        for (const auto &d : g_allSummary.postsByDay)
        {
            labels.push_back(dmy(d.date));
            pos.push_back(static_cast<double>(d.positive));
            neu.push_back(static_cast<double>(d.neutral));
            neg.push_back(static_cast<double>(d.negative));
        }
        dom::appendChild(sentDynCard, components::areaChart(labels,
                                                              {{"Позитивні", "#22C55E", pos, false},
                                                               {"Нейтральні", "#94A3B8", neu, false},
                                                               {"Негативні", "#EF4444", neg, false}},
                                                              false, 260));
    }
    dom::appendChild(sentRow, sentDynCard);

    val sentTotalCard = cardBegin("Тональність (загальна)");
    appendPostTone(sentTotalCard, g_allSummary);
    const long sentTotal = g_allSummary.positive + g_allSummary.neutral + g_allSummary.negative;
    if (sentTotal <= 0)
    {
        dom::appendChild(sentTotalCard, emptySentiment(g_allSummary));
    }
    else
    {
        appendAssessmentCoverage(sentTotalCard, g_allSummary);
        std::vector<components::ChartSlice> slices = {{"Позитивні", static_cast<double>(g_allSummary.positive), "#22C55E"},
                                                        {"Нейтральні", static_cast<double>(g_allSummary.neutral), "#CBD5E1"},
                                                        {"Негативні", static_cast<double>(g_allSummary.negative), "#EF4444"}};
        dom::appendChild(sentTotalCard, donutWithCustomLegend(slices, static_cast<double>(sentTotal)));
    }
    dom::appendChild(sentRow, sentTotalCard);
    dom::appendChild(container, sentRow);

    val topicsRow = dom::createEl("div", "analytics-grid analytics-grid--3");
    val topicsCard = cardBegin("Топ тем");
    std::vector<components::ChartSlice> topicSlices;
    for (const auto &t : g_allSummary.topics)
        topicSlices.push_back({models::jsonStr(t, "label"), static_cast<double>(models::jsonLong(t, "count")), "#3B82F6"});
    if (topicSlices.empty())
        dom::appendChild(topicsCard, components::emptyState(g_allSummary.overview ? "Завантажуємо теми TypeSafe…" : "Немає оцінених тем", ""));
    else dom::appendChild(topicsCard, components::barList(topicSlices));
    dom::appendChild(topicsRow, topicsCard);

    val topicSentCard = cardBegin("Тональність за темами");
    dom::appendChild(topicSentCard, legendDotsRow({{"#22C55E", "Позитивні"}, {"#CBD5E1", "Нейтральні"}, {"#EF4444", "Негативні"}}));
    appendAssessmentCoverage(topicSentCard, g_allSummary);
    if (g_allSummary.topicSentiment.empty())
        dom::appendChild(topicSentCard, components::emptyState(g_allSummary.overview ? "Завантажуємо теми TypeSafe…" : "Немає оцінених тем", ""));
    for (const auto &t : g_allSummary.topicSentiment)
    {
        val row = dom::createEl("div", "analytics-legend");
        dom::setText(row, topicSentimentText(t));
        dom::appendChild(topicSentCard, row);
    }
    dom::appendChild(topicsRow, topicSentCard);

    val geoCard = cardBegin("Географія постів (топ)");
    std::vector<components::ChartSlice> geoSlices;
    for (const auto &r : g_allSummary.regionBreakdown) geoSlices.push_back({r.region, static_cast<double>(r.count), "#3B82F6"});
    if (geoSlices.empty())
        dom::appendChild(geoCard, components::emptyState("Даних поки немає", "У відібраних публікаціях та реєстрі джерел немає даних про регіон"));
    else
        dom::appendChild(geoCard, components::barList(geoSlices));
    dom::appendChild(topicsRow, geoCard);
    dom::appendChild(container, topicsRow);
}

// -------------------------------------------------------------------- "ДСНС"

std::vector<const Post *> filteredDsnsPosts()
{
    std::vector<const Post *> out;
    double cutoffMs = -1;
    if (g_dsnsDateFrom.empty())
    {
        const TimeRange &r = rangeByKey(g_dsnsRangeKey);
        if (!r.isAll) cutoffMs = val::global("Date").new_().call<double>("getTime") - static_cast<double>(r.hours) * 3600000.0;
    }
    for (const auto &p : g_dsnsPosts)
    {
        if (g_dsnsScope != "all" && p.region != g_dsnsScope) continue;
        if (!g_dsnsDateFrom.empty())
        {
            const std::string d = p.publishedAt.substr(0, std::min<size_t>(10, p.publishedAt.size()));
            if (d < g_dsnsDateFrom || d > g_dsnsDateTo) continue;
        }
        else if (cutoffMs >= 0)
        {
            if (dateutil::epochMillis(p.publishedAt) < cutoffMs) continue;
        }
        out.push_back(&p);
    }
    return out;
}

// The cloud adapter already selected the official origin for every count.
std::vector<PlatformCount> excludeOsintPlatforms(const std::vector<PlatformCount> &in)
{
    if (deployment::cloud) return in;
    std::vector<PlatformCount> out;
    for (const auto &p : in)
        if (p.platform != "vk" && p.platform != "ok" && p.platform != "reddit") out.push_back(p);
    return out;
}

std::vector<SourceCount> groupBySource(const std::vector<const Post *> &posts)
{
    std::map<std::string, SourceCount> m;
    for (const auto *p : posts)
    {
        if (p->platform == "vk" || p->platform == "ok") continue;
        const std::string key = p->platform + ":" + (p->sourceId.empty() ? p->sourceName : p->sourceId);
        auto &e = m[key];
        e.sourceId = key;
        e.sourceName = p->sourceName;
        e.platform = p->platform;
        ++e.count;
    }
    std::vector<SourceCount> out;
    for (const auto &kv : m) out.push_back(kv.second);
    std::sort(out.begin(), out.end(), [](const auto &a, const auto &b) { return a.count > b.count; });
    return out;
}

void renderDsnsTab(val container)
{
    val header = dom::createEl("div", "analytics-header");
    val emblem = dom::createEl("div", "analytics-emblem");
    val emblemImg = dom::createEl("img");
        dom::setAttr(emblemImg, "src", deployment::assetUrl("/icons/dsns-emblem.svg"));
    dom::setAttr(emblemImg, "alt", "ДСНС");
    dom::appendChild(emblem, emblemImg);
    dom::appendChild(header, emblem);
    val headerText = dom::createEl("div");
    val h1 = dom::createEl("h1", "page-header__title");
    dom::setText(h1, "ДСНС аналітика");
    dom::appendChild(headerText, h1);
    val sub = dom::createEl("p");
    dom::setStyle(sub, "font-size", "13px");
    dom::setStyle(sub, "color", "var(--text-muted)");
    dom::setStyle(sub, "margin-top", "4px");
    dom::setText(sub, "Аналітичні дані з офіційних ресурсів ДСНС");
    dom::appendChild(headerText, sub);
    dom::appendChild(header, headerText);
    dom::appendChild(container, header);

    const std::string periodText = !g_dsnsDateFrom.empty()
                                        ? (dmy(g_dsnsDateFrom) + (g_dsnsDateTo.empty() || g_dsnsDateTo == g_dsnsDateFrom
                                                                       ? ""
                                                                       : " – " + dmy(g_dsnsDateTo)))
                                        : rangeByKey(g_dsnsRangeKey).label;

    val kpiGrid = dom::createEl("div", "kpi-grid");
    auto addKpi = [&](const char *icon, const std::string &tone, const std::string &label, long long value, const std::string &metric = "") {
        val card = dom::createEl("div", std::string("kpi-card kpi-card--lift kpi-card--tint-") + tone);
        val iconBox = dom::createEl("div", std::string("kpi-card__icon kpi-card__icon--") + tone);
        dom::appendChild(iconBox, dom::icon(icon, 18));
        dom::appendChild(card, iconBox);
        val body = dom::createEl("div", "kpi-card__body");
        val labelEl = dom::createEl("div", "kpi-card__label");
        dom::setText(labelEl, label);
        dom::appendChild(body, labelEl);
        val valueEl = dom::createEl("div", "kpi-card__value");
        dom::setText(valueEl, fmtInt(value));
        dom::appendChild(body, valueEl);
        val subEl = dom::createEl("div", "kpi-card__sub");
        dom::setText(subEl, "Період: " + periodText);
        dom::appendChild(body, subEl);
        if (!metric.empty() && g_dsnsSummary.metricCoverage.contains(metric)) {
            const auto &coverage=g_dsnsSummary.metricCoverage[metric];
            const long known=models::jsonLong(coverage,"knownPosts"), total=models::jsonLong(coverage,"totalPosts");
            val detail=dom::createEl("div", "kpi-card__sub");
            dom::setText(detail,"Дані: " + fmtInt(known) + " із " + fmtInt(total) + " постів");
            dom::appendChild(body,detail);
            if (value < 0) dom::setText(valueEl,"Немає даних");
            else if (models::jsonLong(coverage,"completePosts") < total) dom::setText(valueEl,"≥ " + fmtInt(value));
        }
        dom::appendChild(card, body);
        dom::appendChild(kpiGrid, card);
    };
    addKpi("file-text", "blue", g_dsnsSummary.partial ? "Постів у вибірці" : "Всього постів", g_dsnsSummary.totalPosts);
    addKpi("eye", "emerald", "Перегляди", g_dsnsSummary.totalViews, "views");
    addKpi("message-circle", "amber", "Взаємодії", g_dsnsSummary.totalInteractions, "interactions");
    addKpi("user", "purple", "Коментарі", g_dsnsSummary.totalComments, "comments");
    dom::appendChild(container, kpiGrid);

    val sectionTabs = dom::createEl("div", "tabs");
    for (const std::string &s : {std::string("Огляд"), std::string("Тональність"), std::string("Тематики"),
                                  std::string("Джерела"), std::string("Пости")})
    {
        val tab = dom::createEl("button", std::string("tabs__item") + (g_dsnsSection == s ? " tabs__item--active" : ""));
        dom::setText(tab, s);
        dom::on(tab, "click", [s](val) {
            g_dsnsSection = s;
            render();
        });
        dom::appendChild(sectionTabs, tab);
    }
    dom::appendChild(container, sectionTabs);

    val toolbar = dom::createEl("div", "analytics-toolbar");
    val regionGroup = dom::createEl("div", "analytics-toolbar__group");
    val regionLabel = dom::createEl("span", "analytics-toolbar__label");
    dom::setText(regionLabel, deployment::cloud ? "Підрозділ" : "Область:");
    dom::appendChild(regionGroup, regionLabel);
    dom::appendChild(regionGroup, components::selectDropdown(g_dsnsScope, g_dsnsScopeOptions, [](const std::string &v) {
                          g_dsnsScope = v;
                          fetchDsnsSummary();
                          if (!deployment::cloud) render();
                      }));
    dom::appendChild(toolbar, regionGroup);

    val periodGroup = dom::createEl("div", "analytics-toolbar__group");
    val periodLabel = dom::createEl("span", "analytics-toolbar__label");
    dom::setText(periodLabel, "Період:");
    dom::appendChild(periodGroup, periodLabel);
    std::vector<components::SelectOption> rangeOpts;
    for (const auto &r : kTimeRanges) rangeOpts.push_back({r.key, r.label});
    dom::appendChild(periodGroup, components::selectDropdown(g_dsnsRangeKey, rangeOpts, [](const std::string &v) {
                          g_dsnsRangeKey = v;
                          g_dsnsDateFrom.clear();
                          g_dsnsDateTo.clear();
                          fetchDsnsSummary();
                          if (!deployment::cloud) render();
                      }));
    dom::appendChild(toolbar, periodGroup);

    val dateGroup = dom::createEl("div", "analytics-toolbar__group");
    val dateLabel = dom::createEl("span", "analytics-toolbar__label");
    dom::setText(dateLabel, "Дати публікації:");
    dom::appendChild(dateGroup, dateLabel);
    dom::appendChild(dateGroup, components::dateRangeButton(
                                     g_dsnsDateFrom, g_dsnsDateTo,
                                     [](std::string from, std::string to) {
                                         g_dsnsDateFrom = std::move(from);
                                         g_dsnsDateTo = std::move(to);
                                         if (!g_dsnsDateFrom.empty()) g_dsnsRangeKey = "all";
                                         fetchDsnsSummary();
                                         if (!deployment::cloud) render();
                                     },
                                     []() {
                                         g_dsnsDateFrom.clear();
                                         g_dsnsDateTo.clear();
                                         fetchDsnsSummary();
                                         if (!deployment::cloud) render();
                                     }));
    dom::appendChild(toolbar, dateGroup);

    if (g_dsnsScope != "all" || g_dsnsRangeKey != "all" || !g_dsnsDateFrom.empty())
    {
        val resetBtn = dom::createEl("button", "analytics-reset-btn");
        dom::appendChild(resetBtn, dom::icon("x", 12));
        dom::appendText(resetBtn, " Скинути фільтри");
        dom::on(resetBtn, "click", [](val) {
            g_dsnsScope = "all";
            g_dsnsRangeKey = "all";
            g_dsnsDateFrom.clear();
            g_dsnsDateTo.clear();
            fetchDsnsSummary();
            if (!deployment::cloud) render();
        });
        dom::appendChild(toolbar, resetBtn);
    }
    if (!g_dsnsSummary.overview) dom::appendChild(container, toolbar);

    if (g_dsnsSection == "Огляд")
    {
        val row = dom::createEl("div", "analytics-grid analytics-grid--2");
        val dynCard = cardBegin("Динаміка постів");
        dom::appendChild(dynCard, legendDotsRow({{"#3B82F6", "Кількість постів"}}));
        if (g_dsnsSummary.postsByDay.empty())
        {
            dom::appendChild(dynCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
        }
        else
        {
            std::vector<std::string> labels;
            std::vector<double> values;
            for (const auto &d : g_dsnsSummary.postsByDay)
            {
                labels.push_back(dmy(d.date));
                values.push_back(static_cast<double>(d.posts));
            }
            dom::appendChild(dynCard, components::areaChart(labels, {{"Кількість постів", "#3B82F6", values, true}}, false, 240));
        }
        dom::appendChild(row, dynCard);

        val platCard = cardBegin("Розподіл постів за платформами");
        auto plats = excludeOsintPlatforms(g_dsnsSummary.platformBreakdown);
        long platTotal = 0;
        std::vector<components::ChartSlice> slices;
        for (const auto &p : plats)
        {
            slices.push_back({platformLabel(p.platform), static_cast<double>(p.count), platformColor(p.platform)});
            platTotal += p.count;
        }
        if (platTotal <= 0)
            dom::appendChild(platCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
        else
            dom::appendChild(platCard, donutWithCustomLegend(slices, static_cast<double>(platTotal)));
        dom::appendChild(row, platCard);
        dom::appendChild(container, row);
    }
    else if (g_dsnsSection == "Тональність")
    {
        val row = dom::createEl("div", "analytics-grid analytics-grid--main-2");
        val dynCard = cardBegin("Тональність постів у динаміці");
        dom::appendChild(dynCard, legendDotsRow({{"#22C55E", "Позитивні"}, {"#CBD5E1", "Нейтральні"}, {"#EF4444", "Негативні"}}));
        if (g_dsnsSummary.postsByDay.empty() || g_dsnsSummary.positive + g_dsnsSummary.neutral + g_dsnsSummary.negative == 0)
        {
            dom::appendChild(dynCard, emptySentiment(g_dsnsSummary));
        }
        else
        {
            appendAssessmentCoverage(dynCard, g_dsnsSummary);
            std::vector<std::string> labels;
            std::vector<double> pos, neu, neg;
            for (const auto &d : g_dsnsSummary.postsByDay)
            {
                labels.push_back(dmy(d.date));
                pos.push_back(static_cast<double>(d.positive));
                neu.push_back(static_cast<double>(d.neutral));
                neg.push_back(static_cast<double>(d.negative));
            }
            dom::appendChild(dynCard, components::areaChart(labels,
                                                              {{"Позитивні", "#22C55E", pos, false},
                                                               {"Нейтральні", "#94A3B8", neu, false},
                                                               {"Негативні", "#EF4444", neg, false}},
                                                              false, 260));
        }
        dom::appendChild(row, dynCard);

        val totalCard = cardBegin("Тональність (загальна)");
        appendPostTone(totalCard, g_dsnsSummary);
        const long total = g_dsnsSummary.positive + g_dsnsSummary.neutral + g_dsnsSummary.negative;
        if (total <= 0)
        {
            dom::appendChild(totalCard, emptySentiment(g_dsnsSummary));
        }
        else
        {
            appendAssessmentCoverage(totalCard, g_dsnsSummary);
            std::vector<components::ChartSlice> slices = {{"Позитивні", static_cast<double>(g_dsnsSummary.positive), "#22C55E"},
                                                            {"Нейтральні", static_cast<double>(g_dsnsSummary.neutral), "#CBD5E1"},
                                                            {"Негативні", static_cast<double>(g_dsnsSummary.negative), "#EF4444"}};
            dom::appendChild(totalCard, donutWithCustomLegend(slices, static_cast<double>(total)));
        }
        dom::appendChild(row, totalCard);
        dom::appendChild(container, row);
    }
    else if (g_dsnsSection == "Тематики")
    {
        val row = dom::createEl("div", "analytics-grid analytics-grid--2");
        val topicsCard = cardBegin("Топ тем");
        std::vector<components::ChartSlice> slices;
        for (const auto &t : g_dsnsSummary.topics)
            slices.push_back({models::jsonStr(t,"label"),static_cast<double>(models::jsonLong(t,"count")),"#3B82F6"});
        if (slices.empty()) dom::appendChild(topicsCard, components::emptyState(g_dsnsSummary.overview ? "Завантажуємо теми TypeSafe…" : "Немає оцінених тем", ""));
        else dom::appendChild(topicsCard, components::barList(slices));
        dom::appendChild(row, topicsCard);

        val topicSentCard = cardBegin("Тональність за темами");
        dom::appendChild(topicSentCard, legendDotsRow({{"#22C55E", "Позитивні"}, {"#CBD5E1", "Нейтральні"}, {"#EF4444", "Негативні"}}));
        appendAssessmentCoverage(topicSentCard, g_dsnsSummary);
        if (g_dsnsSummary.topicSentiment.empty()) dom::appendChild(topicSentCard, components::emptyState(g_dsnsSummary.overview ? "Завантажуємо теми TypeSafe…" : "Немає оцінених тем", ""));
        for (const auto &t : g_dsnsSummary.topicSentiment)
        {
            val entry = dom::createEl("div", "analytics-legend");
            dom::setText(entry, topicSentimentText(t));
            dom::appendChild(topicSentCard,entry);
        }
        dom::appendChild(row, topicSentCard);
        dom::appendChild(container, row);
    }
    else if (g_dsnsSection == "Джерела")
    {
        val row = dom::createEl("div", "analytics-grid analytics-grid--2");
        val platCard = cardBegin("Розподіл постів за платформами");
        auto plats = excludeOsintPlatforms(g_dsnsSummary.platformBreakdown);
        long platTotal = 0;
        std::vector<components::ChartSlice> slices;
        for (const auto &p : plats)
        {
            slices.push_back({platformLabel(p.platform), static_cast<double>(p.count), platformColor(p.platform)});
            platTotal += p.count;
        }
        if (platTotal <= 0)
            dom::appendChild(platCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
        else
            dom::appendChild(platCard, donutWithCustomLegend(slices, static_cast<double>(platTotal)));
        dom::appendChild(row, platCard);

        val srcCard = cardBegin("Топ джерел за кількістю постів");
        auto sources = deployment::cloud ? g_dsnsSummary.topSources : groupBySource(filteredDsnsPosts());
        if (sources.empty())
        {
            dom::appendChild(srcCard, components::emptyState("Даних за вибраний період немає", "Змініть період або фільтри. Недатовані публікації доступні лише за весь час."));
        }
        else
        {
            val list = dom::createEl("div");
            dom::setStyle(list, "display", "flex");
            dom::setStyle(list, "flex-direction", "column");
            dom::setStyle(list, "gap", "10px");
            int cnt = 0;
            for (const auto &s : sources)
            {
                if (cnt++ >= 8) break;
                val row2 = dom::createEl("div", "analytics-source-row");
                val name = dom::createEl("div", "analytics-source-row__name");
                dom::setText(name, s.sourceName.empty() ? s.sourceId : s.sourceName);
                dom::appendChild(row2, name);
                val plat = dom::createEl("span", "analytics-source-row__platform");
                dom::setText(plat, s.platform);
                dom::appendChild(row2, plat);
                val count = dom::createEl("div", "analytics-source-row__count");
                dom::setText(count, std::to_string(s.count));
                dom::appendChild(row2, count);
                dom::appendChild(list, row2);
            }
            dom::appendChild(srcCard, list);
        }
        dom::appendChild(row, srcCard);
        dom::appendChild(container, row);
    }
    else if (g_dsnsSection == "Пости")
    {
        val card = cardBegin("Топ постів за взаємодіями");
        auto sorted = g_dsnsSummary.topPosts;
        if (!deployment::cloud) {
            for (const auto *p : filteredDsnsPosts())
                sorted.push_back({!p->title.empty() ? p->title : (!p->text.empty() ? p->text : p->sourceName),
                                  p->imageUrl, static_cast<long long>(p->likes) + p->commentsCount});
            std::sort(sorted.begin(), sorted.end(), [](const TopPost &a, const TopPost &b) {
                return a.interactions > b.interactions;
            });
        }
        if (sorted.empty())
        {
            dom::appendChild(card, components::emptyState("Немає даних про взаємодії", "Колектори не надали підтверджених лічильників для цього періоду. Відсутні значення не дорівнюють нулю."));
        }
        else
        {
            val list = dom::createEl("div");
            dom::setStyle(list, "display", "flex");
            dom::setStyle(list, "flex-direction", "column");
            dom::setStyle(list, "gap", "10px");
            int i = 0;
            for (const auto &p : sorted)
            {
                if (i >= 5) break;
                val row = dom::createEl("div", "analytics-top-post");
                val rank = dom::createEl("span", "analytics-top-post__rank");
                dom::setText(rank, std::to_string(i + 1));
                dom::appendChild(row, rank);
                val title = dom::createEl("div", "analytics-top-post__title");
                dom::setText(title, p.title);
                dom::appendChild(row, title);
                val valueEl = dom::createEl("span", "analytics-top-post__value");
                dom::setText(valueEl, fmtInt(p.interactions));
                dom::appendChild(row, valueEl);
                if (!p.imageUrl.empty())
                {
                    val img = dom::createEl("img", "analytics-top-post__thumb");
                    dom::setAttr(img, "src", p.imageUrl);
                    dom::setAttr(img, "alt", "");
                    dom::appendChild(row, img);
                }
                else
                {
                    val ph = dom::createEl("div", "analytics-top-post__thumb analytics-top-post__thumb--empty");
                    dom::appendChild(ph, dom::icon("file-text", 16));
                    dom::appendChild(row, ph);
                }
                dom::appendChild(list, row);
                ++i;
            }
            dom::appendChild(card, list);
        }
        dom::appendChild(container, card);
    }
}

void render()
{
    dom::empty(g_main);

    val titleWrap = dom::createEl("div");
    val h1 = dom::createEl("h1", "page-header__title");
    dom::setText(h1, "Аналітика");
    dom::appendChild(titleWrap, h1);

    val tabsBar = dom::createEl("div", "tabs tabs--spaced");
    dom::setStyle(tabsBar, "margin-top", "12px");
    for (const auto &t : std::vector<std::pair<std::string, std::string>>{{"all", "Всі пости"}, {"dsns", "ДСНС"}})
    {
        val tab = dom::createEl("button", std::string("tabs__item") + (g_tab == t.first ? " tabs__item--active" : ""));
        dom::setText(tab, t.second);
        dom::on(tab, "click", [key = t.first](val) {
            g_tab = key;
            render();
        });
        dom::appendChild(tabsBar, tab);
    }
    dom::appendChild(titleWrap, tabsBar);
    dom::appendChild(g_main, titleWrap);
    // Local summaries can succeed before the shared archive has hydrated.
    // Keep that initial empty snapshot in the existing loading state.
    bool archiveLoading = false;
    if (deployment::cloud) {
        const val state = val::global("ArgusCloud").call<val>("archiveSnapshot");
        archiveLoading = state["phase"].as<std::string>() == "loading" &&
                         (state["analyticsReady"].isUndefined() || !state["analyticsReady"].as<bool>());
    }
    if (deployment::cloud && !g_loading && !archiveLoading && !g_allSummary.overview) {
        val filters = dom::createEl("div", "analytics-toolbar");
        dom::appendChild(filters, components::selectDropdown(g_platform, g_platformOptions, [](const std::string &v) {
            g_platform=v; fetchSummaries();
        }, "Платформа"));
        dom::appendChild(filters, components::selectDropdown(g_category, g_categoryOptions, [](const std::string &v) {
            g_category=v; fetchSummaries();
        }, "Категорія джерел"));
        dom::appendChild(g_main,filters);
    }
    if (g_loading || archiveLoading)
    {
        val state = components::loadingState("Завантаження аналітики...");
        if (deployment::cloud) dom::setAttr(state, "data-analytics-origin", g_tab == "dsns" ? "dsns" : "general");
        dom::appendChild(g_main, state);
        return;
    }
    if (g_error)
    {
        val state = components::errorState("Не вдалося завантажити аналітику", "Сталася помилка завантаження. Перевірте доступ до архіву й повторіть оновлення.");
        if (deployment::cloud) dom::setAttr(state, "data-analytics-origin", g_tab == "dsns" ? "dsns" : "general");
        dom::appendChild(g_main, state);
        return;
    }

    val body = dom::createEl("div");
    dom::setStyle(body, "display", "flex");
    dom::setStyle(body, "flex-direction", "column");
    dom::setStyle(body, "gap", "20px");
    dom::setStyle(body, "margin-top", "20px");
    if (g_tab == "dsns")
        renderDsnsTab(body);
    else
        renderAllPostsTab(body);
    dom::appendChild(g_main, body);
}

}  // namespace

void mount(val main)
{
    g_main = main;
    if (deployment::cloud) {
        dom::on(main, "argus-dsns-units", [](val event) {
            const auto metadata = nlohmann::json::parse(event["detail"].as<std::string>(), nullptr, false);
            if (metadata.is_object()) g_dsnsScopeOptions = components::dsnsFilterOptions(metadata, "Загальна");
        });
    }
    if (deployment::cloud) {
        dom::on(main, "argus-live-analytics", [](val) { fetchSummaries(); });
        EventBridge::instance().setPageUnmountHandler([main]() {
            main.call<void>("removeAttribute", std::string("data-argus-on-argus-live-analytics"));
            main.call<void>("removeAttribute", std::string("data-argus-on-argus-dsns-units"));
            main.call<void>("removeEventListener", std::string("argus-dsns-units"), val::module_property("argusDispatchEvent"));
            main.call<void>("removeEventListener", std::string("argus-live-analytics"), val::module_property("argusDispatchEvent"));
        });
    }
    g_loading = true;
    g_error = false;
    g_tab = "all";
    g_platform="all"; g_category="all";
    g_allRangeKey = "all";
    g_allDateFrom.clear();
    g_allDateTo.clear();
    g_dsnsSection = "Огляд";
    g_dsnsScope = "all";
    g_dsnsRangeKey = "all";
    g_dsnsDateFrom.clear();
    g_dsnsDateTo.clear();
    g_allSummary = AnalyticsSummary{};
    g_dsnsSummary = AnalyticsSummary{};
    render();

    fetchSummaries();
}

namespace {

// A later verified revision can introduce platforms, categories and units.
// Refresh them and the two summaries together without resetting selections.
void fetchSummaries()
{
    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/regions.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        g_dsnsScopeOptions = components::dsnsFilterOptions(ok ? body : nlohmann::json{}, "Загальна");
        g_platformOptions={{"all","Усі платформи"}};
        g_categoryOptions={{"all","Усі категорії джерел"}};
        if (body.contains("platforms")) for (const auto &p : body["platforms"])
            g_platformOptions.push_back({models::jsonStr(p,"id"),models::jsonStr(p,"label")});
        if (body.contains("categories")) for (const auto &c : body["categories"])
            if (c.is_string()) g_categoryOptions.push_back({c.get<std::string>(),c.get<std::string>()});


        const unsigned long allGen = ++g_allSummaryGeneration;
        const std::string allUrl = summaryUrl(deployment::cloud ? "general" : "", "", summaryFromParam(g_allDateFrom, g_allRangeKey), summaryToParam(g_allDateTo));
        fetch::getJson(allUrl, [myEpoch, allGen](bool ok2, nlohmann::json body2, int) {
            if (EventBridge::instance().epoch() != myEpoch || allGen != g_allSummaryGeneration) return;
            if (!ok2)
            {
                g_loading = false;
                g_error = true;
                render();
                return;
            }
            g_allSummary = parseSummary(body2);

            const unsigned long dsnsGen = ++g_dsnsSummaryGeneration;
            const auto scope = g_dsnsScope == "all" ? "" : g_dsnsScope;
            const std::string dsnsUrl =
                summaryUrl("dsns", scope, summaryFromParam(g_dsnsDateFrom, g_dsnsRangeKey), summaryToParam(g_dsnsDateTo));
            fetch::getJson(dsnsUrl, [myEpoch, dsnsGen](bool ok3, nlohmann::json body3, int) {
                if (EventBridge::instance().epoch() != myEpoch || dsnsGen != g_dsnsSummaryGeneration) return;
                if (!ok3)
                {
                    g_loading = false;
                    g_error = true;
                    render();
                    return;
                }
                g_dsnsSummary = parseSummary(body3);
                if (deployment::cloud) {
                    g_loading = false;
                    g_error = false;
                    render();
                    return;
                }

                fetch::getJson("/api/posts?limit=1000&origin=dsns", [myEpoch](bool ok4, nlohmann::json body4, int) {
                    if (EventBridge::instance().epoch() != myEpoch) return;
                    g_loading = false;
                    if (!ok4 || !body4.contains("posts"))
                    {
                        g_error = true;
                        render();
                        return;
                    }
                    g_dsnsPosts.clear();
                    for (const auto &item : body4["posts"]) g_dsnsPosts.push_back(models::parsePost(item));
                    render();
                });
            });
        });
    });
}

}  // namespace

}  // namespace argus::pages::AnalyticsPage

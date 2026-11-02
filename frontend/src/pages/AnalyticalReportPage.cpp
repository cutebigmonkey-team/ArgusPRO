#include "AnalyticalReportPage.h"

#include "components/Calendar.h"
#include "components/Chart.h"
#include "components/QueryState.h"
#include "components/SelectDropdown.h"
#include "components/StatusBadge.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/Deployment.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <algorithm>
#include <cstdio>
#include <unordered_map>
#include <vector>

using emscripten::val;
using argus::models::Platform;
using argus::models::Post;

namespace argus::pages::AnalyticalReportPage {

namespace {

struct ReportHistoryItem
{
    std::string id, name, templateId, period, generatedAt, status;
    long postCount = 0, sourceCount = 0;
};

struct GeneratedReport
{
    std::string generatedAtLabel;
    std::string periodLabel;
    long postCount = 0, sourceCount = 0;
    long totalLikes = 0, totalComments = 0, totalViews = 0;
    std::vector<components::ChartSlice> platformBreakdown;
    std::vector<components::ChartSlice> topRegions;
    std::vector<const Post *> samplePosts;
};

val g_main = val::undefined();
std::vector<Post> g_posts;
std::vector<std::string> g_regions;
std::vector<Platform> g_platforms;
std::vector<ReportHistoryItem> g_history;
bool g_loading = true;
bool g_error = false;

std::string g_tab = "new";
std::string g_periodPreset = "7d";
std::string g_customFrom, g_customTo;
std::string g_regionFilter = "all";
std::string g_platformFilter = "all";
bool g_dsnsOnly = false;
std::string g_selectedTemplate = "daily";
bool g_editable = true;

GeneratedReport g_report;
bool g_hasReport = false;

const std::unordered_map<std::string, std::pair<std::string, components::BadgeTone>> kStatusMeta = {
    {"pending", {"Очікує", components::BadgeTone::Amber}},
    {"processing", {"В процесі", components::BadgeTone::Blue}},
    {"completed", {"Завершено", components::BadgeTone::Amber}},
    {"completed_validated", {"Завершено · Validated", components::BadgeTone::Emerald}},
    {"failed", {"Помилка", components::BadgeTone::Rose}},
};

double nowMillis()
{
    return val::global("Date").new_().call<double>("getTime");
}
double parseMillis(const std::string &iso)
{
    if (iso.empty()) return 0;
    return val::global("Date").new_(iso).call<double>("getTime");
}

std::string periodLabel(const std::string &preset)
{
    if (preset == "today") return "Сьогодні";
    if (preset == "24h") return "Останні 24 години";
    if (preset == "48h") return "Останні 48 годин";
    if (preset == "7d") return "Останні 7 днів";
    if (preset == "30d") return "Останні 30 днів";
    if (preset == "all") return "Весь період";
    if (preset == "custom") return g_customFrom + " — " + (g_customTo.empty() ? g_customFrom : g_customTo);
    return preset;
}

bool withinPeriod(const std::string &publishedAt)
{
    if (g_periodPreset == "all") return true;
    if (g_periodPreset == "custom")
    {
        if (g_customFrom.empty()) return true;
        const std::string day = publishedAt.substr(0, 10);
        if (day < g_customFrom) return false;
        if (!g_customTo.empty() && day > g_customTo) return false;
        return true;
    }
    if (g_periodPreset == "today")
    {
        const std::string todayIso = val::global("Date").new_().call<val>("toISOString").as<std::string>().substr(0, 10);
        return publishedAt.substr(0, 10) == todayIso;
    }
    double hours = 24;
    if (g_periodPreset == "48h") hours = 48;
    else if (g_periodPreset == "7d") hours = 24 * 7;
    else if (g_periodPreset == "30d") hours = 24 * 30;
    const double diffH = (nowMillis() - parseMillis(publishedAt)) / 1000.0 / 3600.0;
    return diffH >= 0 && diffH <= hours;
}

std::string platformLabel(const std::string &id)
{
    for (const auto &p : g_platforms)
        if (p.id == id) return p.label;
    return id;
}

const char *kPlatformColors[] = {"#2563eb", "#059669", "#f59e0b", "#e11d48", "#7c3aed",
                                  "#0891b2", "#ea580c", "#4f46e5", "#0d9488", "#db2777"};

void render();
void regenerate();

// Old Argus toggled `iframe.contentDocument.body.contenteditable` and injected
// a hover/focus outline style while editing (Reports.tsx). Ported as-is.
void applyEditableState(val iframe)
{
    val doc = iframe["contentDocument"];
    if (doc.isNull() || doc.isUndefined()) return;
    val body = doc["body"];
    if (body.isNull() || body.isUndefined()) return;
    dom::setAttr(body, "contenteditable", g_editable ? "true" : "false");
    dom::setStyle(body, "outline", "none");

    const std::string styleId = "argus-report-edit-style";
    val styleEl = doc.call<val>("getElementById", styleId);
    if (styleEl.isNull())
    {
        styleEl = doc.call<val>("createElement", std::string("style"));
        dom::setAttr(styleEl, "id", styleId);
        dom::appendChild(doc["head"], styleEl);
    }
    dom::setText(styleEl,
                 g_editable ? "[contenteditable=\"true\"] *:hover { outline: 1px dashed #3b82f6; "
                              "outline-offset: 2px; }\n[contenteditable=\"true\"] *:focus { outline: 2px solid "
                              "#3b82f6 !important; outline-offset: 2px; background: rgba(59,130,246,.06); }"
                            : "");
}

std::string templateUrl(const std::string &templateId)
{
    return deployment::assetUrl(templateId == "zvit" ? "/report-templates/zvit.html" : "/report-templates/daily.html");
}

void buildReportPreview(val container)
{
    if (!g_hasReport)
    {
        dom::appendChild(container, components::emptyState("Довідку ще не сформовано",
                                                             "Натисніть «Згенерувати довідку», щоб побудувати "
                                                             "довідку за обраним шаблоном."));
        return;
    }

    val iframe = dom::createEl("iframe", "report-preview-frame");
    dom::setAttr(iframe, "id", "argus-report-frame");
    dom::setAttr(iframe, "title", g_selectedTemplate == "zvit" ? "Моніторинг відкритих джерел"
                                                                 : "Щоденна аналітична довідка");
    dom::setStyle(iframe, "width", "100%");
    dom::setStyle(iframe, "min-height", "1150px");
    dom::setStyle(iframe, "border", "0");
    dom::on(iframe, "load", [iframe](val) { applyEditableState(iframe); });
    dom::setAttr(iframe, "src", templateUrl(g_selectedTemplate));

    dom::appendChild(container, iframe);
}

void regenerate()
{
    std::vector<const Post *> matched;
    for (const auto &p : g_posts)
    {
        if (!withinPeriod(p.publishedAt)) continue;
        if (g_regionFilter != "all" && p.region != g_regionFilter) continue;
        if (g_platformFilter != "all" && p.platform != g_platformFilter) continue;
        if (g_dsnsOnly && p.origin != "dsns") continue;
        matched.push_back(&p);
    }

    GeneratedReport r;
    r.periodLabel = periodLabel(g_periodPreset);
    val now = val::global("Date").new_();
    char buf[8];
    std::snprintf(buf, sizeof(buf), "%02d:%02d", now.call<int>("getHours"), now.call<int>("getMinutes"));
    r.generatedAtLabel = std::string(buf);
    r.postCount = static_cast<long>(matched.size());

    std::unordered_map<std::string, long> byPlatform, byRegion;
    std::unordered_map<std::string, bool> sourcesSeen;
    for (const Post *p : matched)
    {
        r.totalLikes += p->likes;
        r.totalComments += p->commentsCount;
        r.totalViews += p->views;
        byPlatform[p->platform]++;
        if (!p->region.empty()) byRegion[p->region]++;
        sourcesSeen[p->sourceName] = true;
    }
    r.sourceCount = static_cast<long>(sourcesSeen.size());

    int colorIdx = 0;
    for (const auto &kv : byPlatform)
    {
        r.platformBreakdown.push_back(
            {platformLabel(kv.first), static_cast<double>(kv.second), kPlatformColors[colorIdx % 10]});
        ++colorIdx;
    }
    std::sort(r.platformBreakdown.begin(), r.platformBreakdown.end(),
              [](const auto &a, const auto &b) { return a.value > b.value; });

    std::vector<std::pair<std::string, long>> regionVec(byRegion.begin(), byRegion.end());
    std::sort(regionVec.begin(), regionVec.end(), [](auto &a, auto &b) { return a.second > b.second; });
    for (size_t i = 0; i < regionVec.size() && i < 6; ++i)
        r.topRegions.push_back({regionVec[i].first, static_cast<double>(regionVec[i].second), "#2563eb"});

    std::sort(matched.begin(), matched.end(),
              [](const Post *a, const Post *b) { return a->publishedAt > b->publishedAt; });
    for (size_t i = 0; i < matched.size() && i < 8; ++i) r.samplePosts.push_back(matched[i]);

    g_report = r;
    g_hasReport = true;
}

val buildParamPanel()
{
    val panel = dom::createEl("div", "report-param-panel");
    val card = dom::createEl("div", "section-card");
    dom::setStyle(card, "padding", "20px");
    val title = dom::createEl("div", "report-param-panel__title");
    dom::setText(title, "Параметри довідки");
    dom::appendChild(card, title);

    val fields = dom::createEl("div", "report-field-group");
    dom::setStyle(fields, "margin-top", "16px");

    auto field = [&](const std::string &label, val control) {
        val wrap = dom::createEl("label", "form-field");
        val labelEl = dom::createEl("span", "form-field__label");
        dom::setText(labelEl, label);
        dom::appendChild(wrap, labelEl);
        dom::appendChild(wrap, control);
        dom::appendChild(fields, wrap);
    };

    std::vector<components::SelectOption> periodOpts = {
        {"today", "Сьогодні"}, {"24h", "24 години"}, {"48h", "48 годин"}, {"7d", "7 днів"},
        {"30d", "30 днів"},    {"all", "Весь період"}, {"custom", "Власний період"}};
    field("Період", components::selectDropdown(g_periodPreset, periodOpts, [](const std::string &v) {
              g_periodPreset = v;
              render();
          }));

    if (g_periodPreset == "custom")
    {
        val dateBtn = dom::createEl("button", "report-toolbar-btn");
        dom::setStyle(dateBtn, "width", "100%");
        dom::setStyle(dateBtn, "justify-content", "space-between");
        val dateLabel = dom::createEl("span");
        dom::setText(dateLabel, g_customFrom.empty() ? "Оберіть дати" : periodLabel("custom"));
        dom::appendChild(dateBtn, dateLabel);
        dom::appendChild(dateBtn, dom::icon("calendar", 14));
        dom::on(dateBtn, "click", [dateBtn](val) {
            components::openDateRangePopover(dateBtn, g_customFrom, g_customTo,
                                              [](std::string from, std::string to) {
                                                  g_customFrom = std::move(from);
                                                  g_customTo = std::move(to);
                                                  render();
                                              });
        });
        val dateField = dom::createEl("label", "form-field");
        val dateFieldLabel = dom::createEl("span", "form-field__label");
        dom::setText(dateFieldLabel, "Дати");
        dom::appendChild(dateField, dateFieldLabel);
        dom::appendChild(dateField, dateBtn);
        dom::appendChild(fields, dateField);
    }

    std::vector<components::SelectOption> regionOpts = {{"all", "Усі регіони"}};
    for (const auto &r : g_regions) regionOpts.push_back({r, r});
    field("Регіон", components::selectDropdown(g_regionFilter, regionOpts, [](const std::string &v) {
              g_regionFilter = v;
              render();
          }));

    std::vector<components::SelectOption> platformOpts = {{"all", "Усі платформи"}};
    for (const auto &p : g_platforms)
        if (p.id != "all") platformOpts.push_back({p.id, p.label});
    field("Платформа джерел", components::selectDropdown(g_platformFilter, platformOpts, [](const std::string &v) {
              g_platformFilter = v;
              render();
          }));

    val dsnsRow = dom::createEl("label", "report-checkbox-row");
    val dsnsCheck = dom::createEl("input");
    dom::setAttr(dsnsCheck, "type", "checkbox");
    if (g_dsnsOnly) dom::setAttr(dsnsCheck, "checked", "true");
    dom::on(dsnsCheck, "change", [](val event) {
        g_dsnsOnly = event["target"]["checked"].as<bool>();
        render();
    });
    dom::appendChild(dsnsRow, dsnsCheck);
    val dsnsText = dom::createEl("span");
    dom::setText(dsnsText, "Тільки офіційні ресурси ДСНС");
    dom::appendChild(dsnsRow, dsnsText);
    dom::appendChild(fields, dsnsRow);

    val templateSelect = components::selectDropdown(
        g_selectedTemplate,
        {{"daily", "Щоденна аналітична довідка"}, {"zvit", "Моніторинг відкритих джерел"}},
        [](const std::string &v) {
            g_selectedTemplate = v;
            render();
        });
    field("Шаблон", templateSelect);

    dom::appendChild(card, fields);

    val genBtn = dom::createEl("button", "report-generate-btn");
    dom::setStyle(genBtn, "margin-top", "18px");
    dom::appendChild(genBtn, dom::icon("sparkles", 16));
    val genText = dom::createEl("span");
    dom::setText(genText, "Згенерувати довідку");
    dom::appendChild(genBtn, genText);
    dom::on(genBtn, "click", [](val) {
        regenerate();
        toast::show("Довідку сформовано на локальних даних", toast::Kind::Success);
        render();
    });
    dom::appendChild(card, genBtn);

    val summary = dom::createEl("div", "report-summary-box");
    dom::setStyle(summary, "margin-top", "12px");
    dom::setText(summary, g_hasReport
                               ? ("Знайдено " + std::to_string(g_report.postCount) + " постів за обраними фільтрами.")
                               : "Натисніть «Згенерувати довідку», щоб побудувати preview на локальних даних.");
    dom::appendChild(card, summary);

    dom::appendChild(panel, card);
    return panel;
}

val buildNewReportTab()
{
    val grid = dom::createEl("div", "reports-new-grid");

    val previewCard = dom::createEl("div", "section-card");
    val previewHeader = dom::createEl("div", "report-preview-header");
    val titleRow = dom::createEl("div", "report-preview-header__title-row");
    val title = dom::createEl("div", "report-preview-header__title");
    dom::setText(title, "Попередній перегляд довідки");
    dom::appendChild(titleRow, title);
    val draftBadge = dom::createEl("span", "badge badge--amber");
    dom::setText(draftBadge, "Демо-режим");
    dom::appendChild(titleRow, draftBadge);
    dom::appendChild(previewHeader, titleRow);

    val toolbar = dom::createEl("div", "report-preview-header__toolbar");

    // Old Argus: toggle between "Редагування" (contenteditable on) and
    // "Перегляд" (off), same Pencil/Eye icon swap (Reports.tsx).
    val editBtn = dom::createEl(
        "button", std::string("report-toolbar-btn") + (g_editable ? " report-toolbar-btn--active" : ""));
    dom::appendChild(editBtn, dom::icon(g_editable ? "pencil" : "eye", 14));
    val editText = dom::createEl("span");
    dom::setText(editText, g_editable ? "Редагування" : "Перегляд");
    dom::appendChild(editBtn, editText);
    dom::on(editBtn, "click", [](val) {
        g_editable = !g_editable;
        render();
    });
    dom::appendChild(toolbar, editBtn);

    val printBtn = dom::createEl("button", "report-toolbar-btn");
    dom::appendChild(printBtn, dom::icon("printer", 14));
    val printText = dom::createEl("span");
    dom::setText(printText, "Друк");
    dom::appendChild(printBtn, printText);
    dom::on(printBtn, "click", [](val) {
        if (!g_hasReport)
        {
            toast::show("Спочатку сформуйте довідку", toast::Kind::Info);
            return;
        }
        val frame = dom::query("#argus-report-frame");
        if (!frame.isNull() && !frame["contentWindow"].isUndefined())
        {
            frame["contentWindow"].call<void>("focus");
            frame["contentWindow"].call<void>("print");
        }
    });
    dom::appendChild(toolbar, printBtn);

    val copyBtn = dom::createEl("button", "report-toolbar-btn");
    dom::appendChild(copyBtn, dom::icon("copy", 14));
    val copyText = dom::createEl("span");
    dom::setText(copyText, "Копіювати текст");
    dom::appendChild(copyBtn, copyText);
    dom::on(copyBtn, "click", [](val) {
        if (!g_hasReport)
        {
            toast::show("Спочатку сформуйте довідку", toast::Kind::Info);
            return;
        }
        val frame = dom::query("#argus-report-frame");
        val doc = frame.isNull() ? val::null() : frame["contentDocument"];
        val body = (doc.isNull() || doc.isUndefined()) ? val::null() : doc["body"];
        std::string text = (body.isNull() || body.isUndefined()) ? "" : dom::val2str(body["innerText"]);
        val navigator = val::global("navigator");
        if (!navigator["clipboard"].isUndefined())
        {
            navigator["clipboard"].call<val>("writeText", text);
            toast::show("Текст довідки скопійовано", toast::Kind::Success);
        }
    });
    dom::appendChild(toolbar, copyBtn);
    dom::appendChild(previewHeader, toolbar);
    dom::appendChild(previewCard, previewHeader);

    val templateRow = dom::createEl("div", "report-template-row");
    for (const auto &t : std::vector<std::pair<std::string, std::string>>{
             {"daily", "Щоденна аналітична довідка"}, {"zvit", "Моніторинг відкритих джерел"}})
    {
        val pill = dom::createEl(
            "button", std::string("report-template-pill") +
                          (g_selectedTemplate == t.first ? " report-template-pill--active" : ""));
        val pillTitle = dom::createEl("div", "report-template-pill__title");
        dom::setText(pillTitle, t.second);
        dom::appendChild(pill, pillTitle);
        dom::on(pill, "click", [id = t.first](val) {
            g_selectedTemplate = id;
            render();
        });
        dom::appendChild(templateRow, pill);
    }
    dom::appendChild(previewCard, templateRow);

    val canvas = dom::createEl("div", "report-preview-canvas");
    buildReportPreview(canvas);
    dom::appendChild(previewCard, canvas);

    dom::appendChild(grid, previewCard);
    dom::appendChild(grid, buildParamPanel());
    return grid;
}

val buildHistoryTab()
{
    val card = dom::createEl("div", "data-table-card");
    if (g_history.empty())
    {
        dom::appendChild(card, components::emptyState("AI-звіти з'являться після першої генерації",
                                                        "Сформуйте першу довідку на вкладці «Нова довідка»."));
        return card;
    }
    val scroll = dom::createEl("div", "data-table-scroll");
    val table = dom::createEl("table", "data-table data-table--filled");
    val thead = dom::createEl("thead");
    val headRow = dom::createEl("tr");
    for (const char *h : {"Назва", "Дата генерації", "Період", "Статус"})
    {
        val th = dom::createEl("th");
        dom::setText(th, h);
        dom::appendChild(headRow, th);
    }
    dom::appendChild(thead, headRow);
    dom::appendChild(table, thead);
    val tbody = dom::createEl("tbody");
    for (const auto &item : g_history)
    {
        val tr = dom::createEl("tr");
        val nameTd = dom::createEl("td");
        val row = dom::createEl("div");
        dom::setStyle(row, "display", "flex");
        dom::setStyle(row, "align-items", "center");
        dom::setStyle(row, "gap", "10px");
        dom::appendChild(row, dom::icon("file-text", 15, ""));
        val nameSpan = dom::createEl("span");
        dom::setStyle(nameSpan, "font-weight", "600");
        dom::setText(nameSpan, item.name);
        dom::appendChild(row, nameSpan);
        dom::appendChild(nameTd, row);
        dom::appendChild(tr, nameTd);

        val dateTd = dom::createEl("td");
        dom::setText(dateTd, dateutil::formatDateTime(item.generatedAt));
        dom::appendChild(tr, dateTd);

        val periodTd = dom::createEl("td");
        dom::setText(periodTd, item.period);
        dom::appendChild(tr, periodTd);

        val statusTd = dom::createEl("td");
        auto it = kStatusMeta.find(item.status);
        auto meta = it != kStatusMeta.end() ? it->second
                                             : std::make_pair(std::string("—"), components::BadgeTone::Slate);
        dom::appendChild(statusTd, components::statusBadge(meta.first, meta.second));
        dom::appendChild(tr, statusTd);

        dom::appendChild(tbody, tr);
    }
    dom::appendChild(table, tbody);
    dom::appendChild(scroll, table);
    dom::appendChild(card, scroll);
    return card;
}

val buildTemplatesTab()
{
    val grid = dom::createEl("div", "kpi-grid");
    for (const auto &t : std::vector<std::tuple<std::string, std::string, std::string>>{
             {"daily", "Щоденна аналітична довідка", "Компактний огляд подій за добу"},
             {"zvit", "Моніторинг відкритих джерел", "Розширений звіт з розбивкою за платформами"}})
    {
        const auto &[id, name, subtitle] = t;
        val card = dom::createEl("div", "section-card kpi-card--lift");
        dom::setStyle(card, "padding", "20px");
        val iconBox = dom::createEl("div", "kpi-card__icon report-kpi-icon--blue");
        dom::appendChild(iconBox, dom::icon("file-bar-chart", 18));
        dom::appendChild(card, iconBox);
        val titleEl = dom::createEl("h3");
        dom::setStyle(titleEl, "margin-top", "12px");
        dom::setStyle(titleEl, "font-size", "15px");
        dom::setText(titleEl, name);
        dom::appendChild(card, titleEl);
        val subtitleEl = dom::createEl("p");
        dom::setStyle(subtitleEl, "font-size", "13px");
        dom::setStyle(subtitleEl, "color", "var(--text-muted)");
        dom::setText(subtitleEl, subtitle);
        dom::appendChild(card, subtitleEl);
        if (g_selectedTemplate == id)
        {
            val activeNote = dom::createEl("div");
            dom::setStyle(activeNote, "margin-top", "6px");
            dom::setStyle(activeNote, "font-size", "12px");
            dom::setStyle(activeNote, "color", "var(--emerald-600)");
            dom::setText(activeNote, "✓ Використовується");
            dom::appendChild(card, activeNote);
        }
        val actions = dom::createEl("div");
        dom::setStyle(actions, "display", "flex");
        dom::setStyle(actions, "gap", "8px");
        dom::setStyle(actions, "margin-top", "14px");
        val chooseBtn = dom::createEl(
            "button", std::string("btn ") + (g_selectedTemplate == id ? "btn--primary" : "btn--secondary"));
        dom::setText(chooseBtn, g_selectedTemplate == id ? "Обрано" : "Обрати");
        dom::on(chooseBtn, "click", [id](val) {
            g_selectedTemplate = id;
            g_tab = "new";
            render();
        });
        dom::appendChild(actions, chooseBtn);
        dom::appendChild(card, actions);
        dom::appendChild(grid, card);
    }
    return grid;
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "page-header");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Аналітична довідка");
    dom::appendChild(header, titleEl);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження даних для довідки..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити дані",
                                                          "Перевірте, що сервер запущений"));
        return;
    }

    long totalPosts = static_cast<long>(g_posts.size());
    long totalViews = 0, totalComments = 0;
    std::unordered_map<std::string, bool> sources;
    for (const auto &p : g_posts)
    {
        totalViews += p.views;
        totalComments += p.commentsCount;
        if (!p.sourceName.empty()) sources[p.sourceName] = true;
    }
    val kpiGrid = dom::createEl("div", "kpi-grid");
    dom::setStyle(kpiGrid, "margin-bottom", "20px");
    auto addKpi = [&](const std::string &icon, const std::string &tone, const std::string &label, long value) {
        val card = dom::createEl("div", "section-card kpi-card--lift");
        dom::setStyle(card, "padding", "18px");
        dom::setStyle(card, "display", "flex");
        dom::setStyle(card, "gap", "12px");
        dom::setStyle(card, "align-items", "flex-start");
        val iconBox = dom::createEl("div", std::string("kpi-card__icon report-kpi-icon--") + tone);
        dom::appendChild(iconBox, dom::icon(icon, 17));
        dom::appendChild(card, iconBox);
        val body = dom::createEl("div");
        val labelEl = dom::createEl("div", "kpi-card__label");
        dom::setText(labelEl, label);
        dom::appendChild(body, labelEl);
        val valueEl = dom::createEl("div", "kpi-card__value");
        dom::setText(valueEl, std::to_string(value));
        dom::appendChild(body, valueEl);
        dom::appendChild(card, body);
        dom::appendChild(kpiGrid, card);
    };
    addKpi("file-bar-chart", "blue", "Всього постів", totalPosts);
    addKpi("globe", "emerald", "Унікальних джерел", static_cast<long>(sources.size()));
    addKpi("eye", "amber", "Перегляди", totalViews);
    addKpi("message-square", "purple", "Коментарі", totalComments);
    dom::appendChild(g_main, kpiGrid);

    val tabs = dom::createEl("div", "tabs tabs--spaced reports-tabs");
    dom::setStyle(tabs, "margin-bottom", "20px");
    for (const auto &t : std::vector<std::pair<std::string, std::string>>{
             {"new", "Нова довідка"}, {"history", "Історія довідок"}, {"templates", "Шаблони"}})
    {
        val item = dom::createEl(
            "button", std::string("tabs__item") + (g_tab == t.first ? " tabs__item--active" : ""));
        dom::setText(item, t.second);
        dom::on(item, "click", [key = t.first](val) {
            g_tab = key;
            render();
        });
        dom::appendChild(tabs, item);
    }
    dom::appendChild(g_main, tabs);

    if (g_tab == "new")
        dom::appendChild(g_main, buildNewReportTab());
    else if (g_tab == "history")
        dom::appendChild(g_main, buildHistoryTab());
    else
        dom::appendChild(g_main, buildTemplatesTab());
}

}  // namespace

void mount(val main)
{
    if (deployment::cloud)
    {
        val::global("ArgusCloud").call<void>("mountReports", main);
        return;
    }
    g_main = main;
    g_tab = "new";
    g_hasReport = false;
    g_loading = true;
    g_error = false;
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/platforms.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (ok && body.contains("platforms"))
        {
            g_platforms.clear();
            for (const auto &item : body["platforms"]) g_platforms.push_back(models::parsePlatform(item));
        }
        fetch::getJson("/fixtures/regions.json", [myEpoch](bool ok2, nlohmann::json body2, int) {
            if (EventBridge::instance().epoch() != myEpoch) return;
            if (ok2 && body2.contains("regions"))
            {
                g_regions.clear();
                for (const auto &r : body2["regions"]) g_regions.push_back(r.value("name", ""));
            }
            fetch::getJson("/fixtures/reports.json", [myEpoch](bool ok3, nlohmann::json body3, int) {
                if (EventBridge::instance().epoch() != myEpoch) return;
                if (ok3 && body3.contains("reports"))
                {
                    g_history.clear();
                    for (const auto &item : body3["reports"])
                    {
                        ReportHistoryItem h;
                        h.id = item.value("id", "");
                        h.name = item.value("name", "");
                        h.templateId = item.value("templateId", "");
                        h.period = item.value("period", "");
                        h.generatedAt = item.value("generatedAt", "");
                        h.status = item.value("status", "");
                        h.postCount = item.value("postCount", 0);
                        h.sourceCount = item.value("sourceCount", 0);
                        g_history.push_back(h);
                    }
                }
                fetch::getJson("/fixtures/posts.json", [myEpoch](bool ok4, nlohmann::json body4, int) {
                    if (EventBridge::instance().epoch() != myEpoch) return;
                    g_loading = false;
                    if (!ok4 || !body4.contains("posts"))
                    {
                        g_error = true;
                        render();
                        return;
                    }
                    g_posts.clear();
                    for (const auto &item : body4["posts"]) g_posts.push_back(models::parsePost(item));
                    regenerate();
                    render();
                });
            });
        });
    });
}

}  // namespace argus::pages::AnalyticalReportPage

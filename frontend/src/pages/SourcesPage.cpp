#include "SourcesPage.h"

#include "components/ConfirmDialog.h"
#include "components/Modal.h"
#include "components/Pagination.h"
#include "components/QueryState.h"
#include "components/SearchInput.h"
#include "components/SelectDropdown.h"
#include "components/StatusBadge.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <algorithm>
#include <cstdio>
#include <memory>
#include <unordered_map>
#include <vector>

using emscripten::val;
using argus::models::Platform;

namespace argus::pages::SourcesPage {

namespace {

struct Source
{
    std::string id, name, url, platform, region, origin, status, lastPostAt, searchText;
    long postCount24h = 0;
    long postCountTotal = 0;
    bool isStatic = false;  // "source":"static" fallback rows (Postgres unreachable, read-only)
};

struct PlatformMeta
{
    const char *icon;
    const char *bg;
    const char *color;
};

val g_main = val::undefined();
std::vector<Source> g_sources;
std::vector<Platform> g_platforms;
std::vector<std::string> g_regions;
bool g_loading = true;
bool g_error = false;

std::string g_search;
std::string g_platformFilter = "all";
std::string g_originFilter = "all";
std::string g_statusFilter = "all";
std::string g_sortKey = "postCountTotal";
bool g_sortAsc = false;
int g_page = 1;
constexpr int kPageSize = 10;
int g_idCounter = 1000;

std::string lower(const std::string &s)
{
    return val(s).call<val>("normalize").call<std::string>("toLowerCase");
}

const PlatformMeta &platformMeta(const std::string &id)
{
    static const std::unordered_map<std::string, PlatformMeta> kMeta = {
        {"telegram", {"send", "var(--blue-50)", "var(--blue-600)"}},
        {"facebook", {"at-sign", "var(--blue-50)", "var(--blue-600)"}},
        {"instagram", {"camera", "var(--pink-50)", "var(--pink-600)"}},
        {"youtube", {"video", "var(--rose-50)", "var(--rose-600)"}},
        {"max", {"message-circle", "#F3E8FF", "#7C3AED"}},
        {"rutube", {"video", "var(--blue-50)", "#16385D"}},
        {"yandex", {"globe", "var(--rose-50)", "#C73519"}},
        {"rss", {"rss", "var(--orange-50)", "var(--orange-600)"}},
        {"x", {"at-sign", "var(--slate-100)", "var(--slate-700)"}},
    };
    static const PlatformMeta kFallback{"globe", "var(--slate-100)", "var(--slate-600)"};
    auto it = kMeta.find(id);
    return it != kMeta.end() ? it->second : kFallback;
}

std::string platformLabel(const std::string &id)
{
    for (const auto &p : g_platforms)
        if (p.id == id) return p.label;
    return id;
}

void render();

std::vector<const Source *> filteredSorted()
{
    std::vector<const Source *> out;
    const std::string q = lower(g_search);
    for (const auto &s : g_sources)
    {
        if (g_platformFilter != "all" && s.platform != g_platformFilter) continue;
        if (g_originFilter != "all" && s.origin != g_originFilter) continue;
        if (g_statusFilter != "all" && s.status != g_statusFilter) continue;
        if (!q.empty() && s.searchText.find(q) == std::string::npos)
            continue;
        out.push_back(&s);
    }
    std::stable_sort(out.begin(), out.end(), [](const Source *a, const Source *b) {
        auto key = [](const Source *s) {
            if (g_sortKey == "name") return s->name;
            if (g_sortKey == "lastPostAt") return s->lastPostAt;
            char buf[24];
            std::snprintf(buf, sizeof(buf), "%020ld", s->postCountTotal);
            return std::string(buf);
        };
        return g_sortAsc ? key(a) < key(b) : key(a) > key(b);
    });
    return out;
}

void openDetailModal(std::string sourceId);

void toggleStatus(const std::string &id)
{
    for (auto &s : g_sources)
    {
        if (s.id == id)
        {
            s.status = (s.status == "active") ? "inactive" : "active";
            toast::show(s.status == "active" ? "Джерело активовано (демонстраційний режим)"
                                              : "Джерело вимкнено (демонстраційний режим)",
                        toast::Kind::Success);
        }
    }
}

void deleteSource(const std::string &id)
{
    g_sources.erase(std::remove_if(g_sources.begin(), g_sources.end(),
                                    [&](const Source &s) { return s.id == id; }),
                     g_sources.end());
    toast::show("Джерело видалено (демонстраційний режим)", toast::Kind::Success);
    render();
}

void openAddModal(val)
{
    components::ModalHandle modal =
#ifdef ARGUS_CLOUD_APP
        components::openModal("Додати джерело", "Публічна адреса буде збережена в реєстрі для автоматичного збору.", "modal-card--md");
#else
        components::openModal("Додати джерело", "Демонстраційний режим — зміни не зберігаються на сервері", "modal-card--md");
#endif

    auto originValue = std::make_shared<std::string>("all");
    val originRow = dom::createEl("div", "origin-chip-group");
    val originAll = dom::createEl("button", "origin-chip origin-chip--active");
    dom::setAttr(originAll, "type", "button");
    dom::setText(originAll, "Усі пости");
    val originDsns = dom::createEl("button", "origin-chip");
    dom::setAttr(originDsns, "type", "button");
    dom::setText(originDsns, "ДСНС ресурси");
    dom::on(originAll, "click", [originAll, originDsns, originValue](val) mutable {
        *originValue = "all";
        dom::addClass(originAll, "origin-chip--active");
        dom::removeClass(originDsns, "origin-chip--active");
    });
    dom::on(originDsns, "click", [originAll, originDsns, originValue](val) mutable {
        *originValue = "dsns";
        dom::addClass(originDsns, "origin-chip--active");
        dom::removeClass(originAll, "origin-chip--active");
    });
    dom::appendChild(originRow, originAll);
    dom::appendChild(originRow, originDsns);

    auto field = [&](const std::string &label, val control) {
        val wrap = dom::createEl("label", "form-field");
        val labelEl = dom::createEl("span", "form-field__label");
        dom::setText(labelEl, label);
        dom::appendChild(wrap, labelEl);
        dom::appendChild(wrap, control);
        dom::appendChild(modal.body, wrap);
    };

    val originField = dom::createEl("label", "form-field");
    val originLabel = dom::createEl("span", "form-field__label");
    dom::setText(originLabel, "Тип джерела");
    dom::appendChild(originField, originLabel);
    dom::appendChild(originField, originRow);
    dom::appendChild(modal.body, originField);

    val nameInput = dom::createEl("input", "form-select");
    dom::setAttr(nameInput, "type", "text");
    dom::setAttr(nameInput, "placeholder", "Назва джерела");
    field("Назва", nameInput);

    val urlInput = dom::createEl("input", "form-select");
    dom::setAttr(urlInput, "type", "text");
    dom::setAttr(urlInput, "placeholder", "https://...");
    field("URL", urlInput);

    val platformSelect = dom::createEl("select", "form-select");
    for (const auto &p : g_platforms)
    {
        if (p.id == "all") continue;
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", p.id);
        dom::setText(opt, p.label);
        dom::appendChild(platformSelect, opt);
    }
#ifdef ARGUS_CLOUD_APP
    val autoPlatform = dom::createEl("span", "form-field__label");
    dom::setText(autoPlatform, "Визначається за адресою");
    field("Платформа", autoPlatform);
#else
    field("Платформа", platformSelect);
#endif

    val regionSelect = dom::createEl("select", "form-select");
    val noRegionOpt = dom::createEl("option");
    dom::setAttr(noRegionOpt, "value", "");
    dom::setText(noRegionOpt, "без регіону");
    dom::appendChild(regionSelect, noRegionOpt);
    for (const auto &r : g_regions)
    {
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", r);
        dom::setText(opt, r);
        dom::appendChild(regionSelect, opt);
    }
    field("Регіон", regionSelect);

    val errorBox = dom::createEl("div", "inline-banner inline-banner--error");
    dom::setStyle(errorBox, "display", "none");
    dom::appendChild(modal.body, errorBox);

    val cancelBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(cancelBtn, "Скасувати");
    dom::on(cancelBtn, "click", [overlay = modal.overlay](val) mutable { components::closeModal(overlay); });

    val submitBtn = dom::createEl("button", "btn btn--primary");
    dom::setText(submitBtn, "Додати джерело");
    dom::on(submitBtn, "click", [=, overlay = modal.overlay](val) mutable {
        const std::string name = dom::val2str(nameInput["value"]);
        const std::string url = dom::val2str(urlInput["value"]);
        const bool urlOk = url.rfind("http://", 0) == 0 || url.rfind("https://", 0) == 0;
        if (name.empty() || !urlOk)
        {
            dom::setText(errorBox, name.empty() ? "Вкажіть назву джерела" : "URL має починатися з http:// або https://");
            dom::setStyle(errorBox, "display", "block");
            return;
        }
#ifdef ARGUS_CLOUD_APP
        val::global("ArgusCloud").call<void>("addSource", name, url, dom::val2str(regionSelect["value"]),
            std::string(*originValue == "dsns" ? "dsns" : "general"), submitBtn, errorBox, overlay);
#else
        Source s;
        s.id = "src-new-" + std::to_string(++g_idCounter);
        s.name = name;
        s.url = url;
        s.searchText = lower(s.name + "\n" + s.url);
        s.platform = dom::val2str(platformSelect["value"]);
        s.region = dom::val2str(regionSelect["value"]);
        s.origin = *originValue;
        s.status = "active";
        s.postCount24h = 0;
        s.postCountTotal = 0;
        s.lastPostAt = "";
        g_sources.insert(g_sources.begin(), s);
        components::closeModal(overlay);
        toast::show("Джерело додано (демонстраційний режим)", toast::Kind::Success);
        render();
#endif
    });
    dom::appendChild(modal.footer, cancelBtn);
    dom::appendChild(modal.footer, submitBtn);
}

void openDetailModal(std::string sourceId)
{
    Source *src = nullptr;
    for (auto &s : g_sources)
        if (s.id == sourceId) src = &s;
    if (!src) return;

    components::ModalHandle modal = components::openModal(src->name, src->url, "modal-card--md");

#ifndef ARGUS_CLOUD_APP
    if (src->isStatic)
    {
        val warn = dom::createEl("div", "inline-banner inline-banner--warning");
        dom::setText(warn, "Джерело зі статичного резерву — Postgres недоступний, редагування вимкнено.");
        dom::appendChild(modal.body, warn);
    }
#endif

    auto field = [&](const std::string &label, val control) {
        val wrap = dom::createEl("label", "form-field");
        val labelEl = dom::createEl("span", "form-field__label");
        dom::setText(labelEl, label);
        dom::appendChild(wrap, labelEl);
        dom::appendChild(wrap, control);
        dom::appendChild(modal.body, wrap);
    };

    val platformStatic = dom::createEl("div", "form-static");
    dom::setText(platformStatic, platformLabel(src->platform));
    field("Платформа", platformStatic);

    val originStatic = dom::createEl("div", "form-static");
    dom::setText(originStatic, src->origin == "dsns" ? "ДСНС ресурси" : "Усі пости");
    field("Тип джерела", originStatic);

    val nameInput = dom::createEl("input", "form-select");
    dom::setAttr(nameInput, "type", "text");
    dom::setAttr(nameInput, "value", src->name);
    if (src->isStatic) dom::setAttr(nameInput, "disabled", "true");
    field("Назва", nameInput);

    val urlInput = dom::createEl("input", "form-select");
    dom::setAttr(urlInput, "type", "text");
    dom::setAttr(urlInput, "value", src->url);
    if (src->isStatic) dom::setAttr(urlInput, "disabled", "true");
    field("URL", urlInput);

    val regionSelect = dom::createEl("select", "form-select");
    val noRegionOpt = dom::createEl("option");
    dom::setAttr(noRegionOpt, "value", "");
    dom::setText(noRegionOpt, "без регіону");
    dom::appendChild(regionSelect, noRegionOpt);
    for (const auto &r : g_regions)
    {
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", r);
        dom::setText(opt, r);
        if (r == src->region) dom::setAttr(opt, "selected", "true");
        dom::appendChild(regionSelect, opt);
    }
    if (src->isStatic) dom::setAttr(regionSelect, "disabled", "true");
    field("Регіон", regionSelect);

    val statsRow = dom::createEl("div", "mini-stat-grid");
    val stat1 = dom::createEl("div", "mini-stat");
    val stat1v = dom::createEl("div", "mini-stat__value");
    dom::setText(stat1v, std::to_string(src->postCountTotal));
    dom::appendChild(stat1, stat1v);
    val stat1l = dom::createEl("div", "mini-stat__label");
    dom::setText(stat1l, "Публікацій всього");
    dom::appendChild(stat1, stat1l);
    val stat2 = dom::createEl("div", "mini-stat");
    val stat2v = dom::createEl("div", "mini-stat__value");
    dom::setText(stat2v, std::to_string(src->postCount24h));
    dom::appendChild(stat2, stat2v);
    val stat2l = dom::createEl("div", "mini-stat__label");
    dom::setText(stat2l, "За 24 год");
    dom::appendChild(stat2, stat2l);
    dom::appendChild(statsRow, stat1);
    dom::appendChild(statsRow, stat2);
    dom::appendChild(modal.body, statsRow);

    dom::addClass(modal.footer, "modal-card__footer--split");

    val leftActions = dom::createEl("div");
    dom::setStyle(leftActions, "display", "flex");
    dom::setStyle(leftActions, "gap", "8px");
    if (!src->isStatic)
    {
        val toggleBtn = dom::createEl(
            "button", std::string("btn ") + (src->status == "active" ? "btn--ghost" : "btn--secondary"));
        dom::appendChild(toggleBtn, dom::icon("power", 14));
        val toggleText = dom::createEl("span");
        dom::setText(toggleText, src->status == "active" ? " Вимкнути" : " Активувати");
        dom::appendChild(toggleBtn, toggleText);
        dom::on(toggleBtn, "click", [id = src->id, overlay = modal.overlay](val) mutable {
            toggleStatus(id);
            components::closeModal(overlay);
            render();
        });
        val deleteBtn = dom::createEl("button", "btn btn--danger");
        dom::appendChild(deleteBtn, dom::icon("trash-2", 14));
        val deleteText = dom::createEl("span");
        dom::setText(deleteText, " Видалити");
        dom::appendChild(deleteBtn, deleteText);
        dom::on(deleteBtn, "click", [id = src->id, name = src->name, overlay = modal.overlay](val) mutable {
            components::closeModal(overlay);
            components::confirmDialog(
                {.title = "Видалити джерело?",
                 .message = "Точно видалити «" + name + "» назавжди? Дію можна скасувати лише повторним додаванням.",
                 .confirmLabel = "Так, видалити",
                 .danger = true},
                [id] { deleteSource(id); });
        });
        dom::appendChild(leftActions, toggleBtn);
        dom::appendChild(leftActions, deleteBtn);
    }
    dom::appendChild(modal.footer, leftActions);

    val rightActions = dom::createEl("div");
    dom::setStyle(rightActions, "display", "flex");
    dom::setStyle(rightActions, "gap", "10px");
    val cancelBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(cancelBtn, "Скасувати");
    dom::on(cancelBtn, "click", [overlay = modal.overlay](val) mutable { components::closeModal(overlay); });
    rightActions.call<void>("appendChild", cancelBtn);
    if (!src->isStatic)
    {
        val saveBtn = dom::createEl("button", "btn btn--primary");
        dom::setText(saveBtn, "Зберегти");
        dom::on(saveBtn, "click", [id = src->id, nameInput, urlInput, regionSelect, overlay = modal.overlay](val) mutable {
            for (auto &s : g_sources)
            {
                if (s.id == id)
                {
                    s.name = dom::val2str(nameInput["value"]);
                    s.url = dom::val2str(urlInput["value"]);
                    s.searchText = lower(s.name + "\n" + s.url);
                    s.region = dom::val2str(regionSelect["value"]);
                }
            }
            components::closeModal(overlay);
            toast::show("Зміни збережено (демонстраційний режим)", toast::Kind::Success);
            render();
        });
        dom::appendChild(rightActions, saveBtn);
    }
    dom::appendChild(modal.footer, rightActions);
}

val buildToolbar()
{
    val toolbar = dom::createEl("div", "data-table-toolbar");
    dom::appendChild(toolbar, components::searchInput("Пошук за назвою або URL...", g_search, [](const std::string &q) {
                          g_search = q;
                          g_page = 1;
                          render();
                      }));

    std::vector<components::SelectOption> platformOpts = {{"all", "Усі платформи"}};
    for (const auto &p : g_platforms)
        if (p.id != "all") platformOpts.push_back({p.id, p.label});
    dom::appendChild(toolbar, components::selectDropdown(g_platformFilter, platformOpts, [](const std::string &v) {
                          g_platformFilter = v;
                          g_page = 1;
                          render();
                      }));

    std::vector<components::SelectOption> originOpts = {
        {"all", "Усе походження"}, {"all_posts", "Усі пости"}, {"dsns", "ДСНС ресурси"}};
    // "all_posts" maps to origin == "all" in our data model; translate below.
    dom::appendChild(toolbar, components::selectDropdown(g_originFilter == "all" ? "all" : g_originFilter,
                                                           originOpts, [](const std::string &v) {
                                                               g_originFilter = v == "all_posts" ? "all" : v;
                                                               g_page = 1;
                                                               render();
                                                           }));

    std::vector<components::SelectOption> statusOpts = {
        {"all", "Усі статуси"}, {"active", "Активні"}, {"inactive", "Вимкнені"}};
    dom::appendChild(toolbar, components::selectDropdown(g_statusFilter, statusOpts, [](const std::string &v) {
                          g_statusFilter = v;
                          g_page = 1;
                          render();
                      }));

    return toolbar;
}

val sortableHeader(const std::string &label, const std::string &key)
{
    val th = dom::createEl("th");
    val btn = dom::createEl("button", "data-table__sort-btn");
    val text = dom::createEl("span");
    dom::setText(text, label);
    dom::appendChild(btn, text);
    if (g_sortKey == key)
    {
        dom::appendChild(btn, dom::icon(g_sortAsc ? "arrow-up" : "arrow-down", 12));
    }
    dom::on(btn, "click", [key](val) {
        if (g_sortKey == key)
            g_sortAsc = !g_sortAsc;
        else
        {
            g_sortKey = key;
            g_sortAsc = false;
        }
        render();
    });
    dom::appendChild(th, btn);
    return th;
}

val buildTable(const std::vector<const Source *> &filtered)
{
    val card = dom::createEl("div", "data-table-card");
    dom::appendChild(card, buildToolbar());

    if (filtered.empty())
    {
        dom::appendChild(card, components::emptyState(
                                    g_sources.empty() ? "У базі поки немає жодного джерела"
                                                       : "Нічого не знайдено",
                                    g_sources.empty() ? "Додайте перше джерело кнопкою вище."
                                                       : "Спробуйте змінити фільтри або пошуковий запит."));
        return card;
    }

    const int totalPages = static_cast<int>((filtered.size() + kPageSize - 1) / kPageSize);
    g_page = std::min(g_page, std::max(1, totalPages));
    const int startIdx = (g_page - 1) * kPageSize;
    const int endIdx = std::min(static_cast<int>(filtered.size()), startIdx + kPageSize);

    val scroll = dom::createEl("div", "data-table-scroll");
    val table = dom::createEl("table", "data-table");
    val thead = dom::createEl("thead");
    val headRow = dom::createEl("tr");
    dom::appendChild(headRow, sortableHeader("Джерело", "name"));
    val platformTh = dom::createEl("th");
    dom::setText(platformTh, "Платформа");
    dom::appendChild(headRow, platformTh);
    val regionTh = dom::createEl("th");
    dom::setText(regionTh, "Регіон");
    dom::appendChild(headRow, regionTh);
    val typeTh = dom::createEl("th");
    dom::setText(typeTh, "Тип");
    dom::appendChild(headRow, typeTh);
    val statusTh = dom::createEl("th");
    dom::setText(statusTh, "Статус");
    dom::appendChild(headRow, statusTh);
    dom::appendChild(headRow, sortableHeader("Публікацій", "postCountTotal"));
    dom::appendChild(headRow, sortableHeader("Оновлено", "lastPostAt"));
    val actionsTh = dom::createEl("th");
    dom::setAttr(actionsTh, "style", "text-align:right");
    dom::setText(actionsTh, "Дії");
    dom::appendChild(headRow, actionsTh);
    dom::appendChild(thead, headRow);
    dom::appendChild(table, thead);

    val tbody = dom::createEl("tbody");
    for (int i = startIdx; i < endIdx; ++i)
    {
        const Source &s = *filtered[i];
        val tr = dom::createEl("tr");
        dom::on(tr, "click", [id = s.id](val) { openDetailModal(id); });

        val nameCell = dom::createEl("td");
        val row = dom::createEl("div", "source-row");
        const PlatformMeta &pm = platformMeta(s.platform);
        val iconBadge = dom::createEl("div", "platform-icon");
        dom::setStyle(iconBadge, "background-color", pm.bg);
        dom::setStyle(iconBadge, "color", pm.color);
        dom::appendChild(iconBadge, dom::icon(pm.icon, 18));
        dom::appendChild(row, iconBadge);
        val texts = dom::createEl("div");
        val nameEl = dom::createEl("div", "source-row__name");
        dom::setText(nameEl, s.name);
        dom::appendChild(texts, nameEl);
        val urlEl = dom::createEl("a", "source-row__url");
        dom::setAttr(urlEl, "href", s.url);
        dom::setAttr(urlEl, "target", "_blank");
        dom::setAttr(urlEl, "rel", "noopener noreferrer");
        dom::setText(urlEl, s.url);
        dom::on(urlEl, "click", [](val event) { event.call<void>("stopPropagation"); });
        dom::appendChild(texts, urlEl);
        dom::appendChild(row, texts);
        dom::appendChild(nameCell, row);
        dom::appendChild(tr, nameCell);

        val platformCell = dom::createEl("td");
        dom::appendChild(platformCell, components::statusBadge(platformLabel(s.platform), components::BadgeTone::Slate));
        dom::appendChild(tr, platformCell);

        val regionCell = dom::createEl("td");
        dom::setText(regionCell, s.region.empty() ? "—" : s.region);
        dom::appendChild(tr, regionCell);

        val typeCell = dom::createEl("td");
        dom::appendChild(typeCell, components::statusBadge(s.origin == "dsns" ? "ДСНС" : "Усі пости",
                                                             s.origin == "dsns" ? components::BadgeTone::Blue
                                                                                 : components::BadgeTone::Slate));
        dom::appendChild(tr, typeCell);

        val statusCell = dom::createEl("td");
        dom::appendChild(statusCell,
                          components::statusBadge(s.status == "active" ? "Активне" : "Вимкнене",
                                                   s.status == "active" ? components::BadgeTone::Emerald
                                                                         : components::BadgeTone::Slate,
                                                   true));
        dom::appendChild(tr, statusCell);

        val countCell = dom::createEl("td");
        dom::setText(countCell, std::to_string(s.postCountTotal));
        dom::appendChild(tr, countCell);

        val updatedCell = dom::createEl("td");
        dom::setText(updatedCell, s.lastPostAt.empty() ? "—" : dateutil::relativeFromNow(s.lastPostAt));
        dom::appendChild(tr, updatedCell);

        val actionsCell = dom::createEl("td");
        dom::setAttr(actionsCell, "style", "text-align:right");
        val openBtn = dom::createEl("button", "btn btn--ghost btn--sm");
        dom::appendChild(openBtn, dom::icon("pencil", 14));
        dom::on(openBtn, "click", [id = s.id](val event) {
            event.call<void>("stopPropagation");
            openDetailModal(id);
        });
        dom::appendChild(actionsCell, openBtn);
        dom::appendChild(tr, actionsCell);

        dom::appendChild(tbody, tr);
    }
    dom::appendChild(table, tbody);
    dom::appendChild(scroll, table);
    dom::appendChild(card, scroll);

    val footer = dom::createEl("div", "data-table-footer");
    val summary = dom::createEl("div", "data-table-footer__summary");
    dom::setText(summary, "Показано " + std::to_string(startIdx + 1) + "–" + std::to_string(endIdx) + " з " +
                               std::to_string(filtered.size()));
    dom::appendChild(footer, summary);
    dom::appendChild(footer, components::pagination(g_page, totalPages, [](int p) {
                          g_page = p;
                          render();
                      }));
    dom::appendChild(card, footer);

    return card;
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "sources-header");
    val left = dom::createEl("div", "sources-header__left");
    val icon = dom::createEl("div", "sources-header__icon");
    dom::appendChild(icon, dom::icon("globe", 24));
    dom::appendChild(left, icon);
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Джерела");
    dom::appendChild(headerText, titleEl);
    val subtitleEl = dom::createEl("p");
    dom::setStyle(subtitleEl, "font-size", "13px");
    dom::setStyle(subtitleEl, "color", "var(--text-muted)");
    dom::setStyle(subtitleEl, "margin-top", "4px");
    dom::setText(subtitleEl, "Управління та моніторинг усіх джерел даних");
    dom::appendChild(headerText, subtitleEl);
    dom::appendChild(left, headerText);
    dom::appendChild(header, left);

    val actions = dom::createEl("div", "sources-header__actions");
    val refreshBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(refreshBtn, dom::icon("refresh-cw", 16));
    val refreshText = dom::createEl("span");
    dom::setText(refreshText, " Оновити");
    dom::appendChild(refreshBtn, refreshText);
    dom::on(refreshBtn, "click", [](val) { render(); });
    dom::appendChild(actions, refreshBtn);

    val addBtn = dom::createEl("button", "btn btn--primary");
    dom::appendChild(addBtn, dom::icon("plus", 16));
    val addText = dom::createEl("span");
    dom::setText(addText, " Додати джерело");
    dom::appendChild(addBtn, addText);
    dom::on(addBtn, "click", openAddModal);
    dom::appendChild(actions, addBtn);
    dom::appendChild(header, actions);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження джерел..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main,
                          components::errorState("Не вдалося завантажити джерела", "Перевірте, що сервер запущений"));
        return;
    }

    long total = static_cast<long>(g_sources.size());
    long active = 0, postingNow = 0, disabled = 0;
    for (const auto &s : g_sources)
    {
        if (s.status == "active") ++active;
        if (s.postCount24h > 0) ++postingNow;
        if (s.status == "inactive") ++disabled;
    }

    val kpiGrid = dom::createEl("div", "kpi-grid");
    auto addKpi = [&](const std::string &icon, const std::string &tone, const std::string &label,
                       long value, const std::string &sub) {
        val card = dom::createEl("div", std::string("kpi-card kpi-card--lift kpi-card--tint-") + tone);
        val iconBox = dom::createEl("div", std::string("kpi-card__icon kpi-card__icon--") + tone);
        dom::appendChild(iconBox, dom::icon(icon, 18));
        dom::appendChild(card, iconBox);
        val body = dom::createEl("div", "kpi-card__body");
        val labelEl = dom::createEl("div", "kpi-card__label");
        dom::setText(labelEl, label);
        dom::appendChild(body, labelEl);
        val valueEl = dom::createEl("div", "kpi-card__value");
        dom::setText(valueEl, std::to_string(value));
        dom::appendChild(body, valueEl);
        if (!sub.empty())
        {
            val subEl = dom::createEl("div", "kpi-card__sub");
            dom::setText(subEl, sub);
            dom::appendChild(body, subEl);
        }
        dom::appendChild(card, body);
        dom::appendChild(kpiGrid, card);
    };
    const int activePct = total > 0 ? static_cast<int>(active * 100 / total) : 0;
    addKpi("radio", "blue", "Усі джерела", total, "У базі даних");
    addKpi("leaf", "emerald", "Активні", active, std::to_string(activePct) + "% від усіх");
    addKpi("arrow-up", "amber", "Постять зараз", postingNow, "За останні 24 год");
    addKpi("alert-octagon", "rose", "Вимкнені", disabled, "Потребують уваги");
    dom::appendChild(g_main, kpiGrid);

    dom::appendChild(g_main, buildTable(filteredSorted()));
}

}  // namespace

void mount(val main)
{
    g_main = main;
    g_search.clear();
    g_platformFilter = g_originFilter = g_statusFilter = "all";
    g_page = 1;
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

            fetch::getJson("/api/sources", [myEpoch](bool ok3, nlohmann::json body3, int) {
                if (EventBridge::instance().epoch() != myEpoch) return;
                g_loading = false;
                if (!ok3 || !body3.contains("sources"))
                {
                    g_error = true;
                    render();
                    return;
                }
                g_sources.clear();
                for (const auto &item : body3["sources"])
                {
                    Source s;
                    s.id = models::jsonStr(item, "id");
                    s.name = models::jsonStr(item, "name");
                    s.url = models::jsonStr(item, "url");
                    s.searchText = lower(s.name + "\n" + s.url + "\n" + models::jsonStr(item, "searchAliases"));
                    s.platform = models::jsonStr(item, "platform");
                    s.region = models::jsonStr(item, "region");
                    s.origin = models::jsonStr(item, "origin");
                    s.status = models::jsonStr(item, "status");
                    s.postCount24h = models::jsonLong(item, "postCount24h");
                    s.postCountTotal = models::jsonLong(item, "postCountTotal");
                    s.lastPostAt = models::jsonStr(item, "lastPostAt");
#ifdef ARGUS_CLOUD_APP
                    s.isStatic = true;
#else
                    s.isStatic = models::jsonStr(item, "source") == "static";
#endif
                    g_sources.push_back(s);
                }
                render();
            });
        });
    });
}

}  // namespace argus::pages::SourcesPage

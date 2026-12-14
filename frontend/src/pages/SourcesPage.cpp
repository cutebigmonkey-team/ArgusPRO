#include "SourcesPage.h"

#include "components/ConfirmDialog.h"
#include "components/Modal.h"
#include "components/Pagination.h"
#include "components/QueryState.h"
#include "components/SearchInput.h"
#include "components/StatusBadge.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <algorithm>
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
void renderResults();

// Only link to absolute web addresses without credentials. The anchor
// used for URL parsing is never attached to the page.
bool webAddress(const std::string &address)
{
    const auto prefix = lower(address.substr(0, 9));
    if ((!prefix.starts_with("https://") && !prefix.starts_with("http://")) ||
        address.find_first_of(" \t\r\n\\") != std::string::npos ||
        prefix.starts_with("http:///") || prefix.starts_with("https:///"))
        return false;
    val candidate = dom::createEl("a");
    candidate.set("href", address);
    return !dom::val2str(candidate["hostname"]).empty() &&
           dom::val2str(candidate["username"]).empty() && dom::val2str(candidate["password"]).empty();
}

std::string displayUrl(const Source &source)
{
    if (source.url.empty()) return "Адресу не вказано";
    return webAddress(source.url) ? source.url : "Адреса недоступна";
}

void configureDialog(components::ModalHandle modal)
{
    const auto overlay = modal.overlay;
    // The dialog is removed with this route, even on browser Back.
    dom::appendChild(g_main, overlay);
    dom::addClass(overlay, "source-dialog");
    auto card = dom::query(overlay, ".modal-card");
    auto close = dom::query(card, ".modal-card__close");
    dom::setAttr(card, "role", "dialog");
    dom::setAttr(card, "aria-modal", "true");
    dom::setAttr(dom::query(card, "h2"), "id", "source-dialog-title");
    dom::setAttr(card, "aria-labelledby", "source-dialog-title");
    dom::setAttr(close, "aria-label", "Закрити");
    dom::on(overlay, "keydown", [](val event) {
        auto dialog = event["currentTarget"];
        const auto key = dom::val2str(event["key"]);
        if (key == "Escape")
        {
            event.call<void>("preventDefault");
            components::closeModal(dialog);
        }
        else if (key == "Tab")
        {
            auto controls = dialog.call<val>("querySelectorAll",
                std::string("button:enabled,input:enabled,select:enabled"));
            auto first = controls[0], last = controls[controls["length"].as<int>() - 1];
            const bool back = event["shiftKey"].as<bool>();
            if (event["target"].call<bool>("isSameNode", back ? first : last))
            {
                event.call<void>("preventDefault");
                (back ? last : first).call<void>("focus");
            }
        }
    });
    close.call<void>("focus");
}

std::vector<const Source *> filteredSorted()
{
    std::vector<const Source *> out;
    const std::string q = lower(g_search);
    for (const auto &s : g_sources)
    {
        if (g_platformFilter != "all" && s.platform != g_platformFilter) continue;
        if (g_originFilter == "general" && s.origin != "general" && s.origin != "all") continue;
        if (g_originFilter == "dsns" && s.origin != "dsns") continue;
        if (g_statusFilter == "posting")
        {
            if (s.postCount24h <= 0) continue;
        }
        else if (g_statusFilter != "all" && s.status != g_statusFilter) continue;
        if (!q.empty() && s.searchText.find(q) == std::string::npos)
            continue;
        out.push_back(&s);
    }
    std::stable_sort(out.begin(), out.end(), [](const Source *a, const Source *b) {
        if (!g_sortAsc) std::swap(a, b);
        if (g_sortKey == "name") return a->name < b->name;
        if (g_sortKey == "lastPostAt") return a->lastPostAt < b->lastPostAt;
        return a->postCountTotal < b->postCountTotal;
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

    configureDialog(modal);
    auto originValue = std::make_shared<std::string>("all");
    val originRow = dom::createEl("div", "origin-chip-group");
    val originAll = dom::createEl("button", "origin-chip origin-chip--active");
    dom::setAttr(originAll, "type", "button");
    dom::setText(originAll, "Усі пости");
    val originDsns = dom::createEl("button", "origin-chip");
    dom::setAttr(originDsns, "type", "button");
    dom::setText(originDsns, "ДСНС ресурси");
    dom::setAttr(originAll, "aria-pressed", "true");
    dom::setAttr(originDsns, "aria-pressed", "false");
    dom::on(originAll, "click", [originAll, originDsns, originValue](val) mutable {
        *originValue = "all";
        dom::setAttr(originAll, "aria-pressed", "true");
        dom::setAttr(originDsns, "aria-pressed", "false");
        dom::addClass(originAll, "origin-chip--active");
        dom::removeClass(originDsns, "origin-chip--active");
    });
    dom::on(originDsns, "click", [originAll, originDsns, originValue](val) mutable {
        *originValue = "dsns";
        dom::setAttr(originAll, "aria-pressed", "false");
        dom::setAttr(originDsns, "aria-pressed", "true");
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

    val originField = dom::createEl("div", "form-field");
    dom::setAttr(originField, "role", "group");
    dom::setAttr(originField, "aria-label", "Тип джерела");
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
    dom::setAttr(urlInput, "type", "url");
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
    dom::setAttr(errorBox, "role", "alert");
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
        const bool urlOk = webAddress(url);
        if (name.empty() || !urlOk)
        {
            dom::setText(errorBox, name.empty() ? "Вкажіть назву джерела" : "Вкажіть публічну адресу http:// або https:// без логіна та пароля.");
            dom::setStyle(errorBox, "display", "block");
            (name.empty() ? nameInput : urlInput).call<void>("focus");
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

    components::ModalHandle modal = components::openModal(src->name, displayUrl(*src), "modal-card--md");
    configureDialog(modal);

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
    dom::setAttr(urlInput, "value", src->isStatic ? displayUrl(*src) : src->url);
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
    dom::setText(stat1l, "Усього публікацій");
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
    dom::setText(cancelBtn, src->isStatic ? "Закрити" : "Скасувати");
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
    dom::setAttr(toolbar, "role", "search");
    dom::setAttr(toolbar, "aria-label", "Фільтри джерел");
    const auto epoch = EventBridge::instance().epoch();
    auto search = components::searchInput("Пошук за назвою або URL...", g_search, [epoch](const std::string &q) {
        // A pending debounce must not overwrite a reset or another page.
        if (epoch != EventBridge::instance().epoch()) return;
        auto input = dom::query(g_main, ".search-input__field");
        if (input.isNull() || dom::val2str(input["value"]) != q) return;
        g_search = q;
        g_page = 1;
        renderResults();
    });
    auto input = dom::query(search, "input");
    dom::setAttr(input, "type", "search");
    dom::setAttr(input, "aria-label", "Пошук за назвою або URL");
    dom::appendChild(toolbar, search);

    using Options = std::vector<std::pair<std::string, std::string>>;
    auto select = [&](const std::string &label, std::string &filter, const Options &options) {
        auto control = dom::createEl("select", "form-select");
        if (&filter == &g_statusFilter) dom::addClass(control, "sources-status");
        dom::setAttr(control, "aria-label", label);
        for (const auto &[value, text] : options)
        {
            auto opt = dom::createEl("option");
            dom::setAttr(opt, "value", value);
            dom::setText(opt, text);
            dom::appendChild(control, opt);
        }
        control.set("value", filter);
        dom::on(control, "change", [&filter](val event) {
            filter = dom::val2str(event["target"]["value"]);
            g_page = 1;
            renderResults();
        });
        dom::appendChild(toolbar, control);
    };
    Options platforms = {{"all", "Усі платформи"}};
    for (const auto &p : g_platforms)
        if (p.id != "all") platforms.emplace_back(p.id, p.label);
    select("Платформа", g_platformFilter, platforms);
    select("Тип джерела", g_originFilter, {{"all", "Усі типи"}, {"general", "Усі пости"}, {"dsns", "ДСНС ресурси"}});
    select("Статус", g_statusFilter, {{"all", "Усі статуси"}, {"active", "Активні"},
                                      {"posting", "Пости за 24 год"}, {"inactive", "Вимкнені"}});

    auto reset = dom::createEl("button", "btn btn--secondary");
    dom::setText(reset, "Скинути фільтри");
    dom::on(reset, "click", [](val) {
        g_platformFilter = g_originFilter = g_statusFilter = "all";
        g_search.clear();
        g_page = 1;
        render();
        dom::query(g_main, ".search-input__field").call<void>("focus");
    });
    dom::appendChild(toolbar, reset);
    return toolbar;
}

val sortableHeader(const std::string &label, const std::string &key)
{
    val th = dom::createEl("th");
    dom::setAttr(th, "scope", "col");
    if (g_sortKey == key) dom::setAttr(th, "aria-sort", g_sortAsc ? "ascending" : "descending");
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
            g_sortAsc = key == "name";
        }
        g_page = 1;
        renderResults();
        dom::query(g_main, "th[aria-sort] button").call<void>("focus");
    });
    dom::appendChild(th, btn);
    return th;
}

val buildTable(const std::vector<const Source *> &filtered)
{
    val card = dom::createEl("div", "source-results");
    auto count = dom::query(g_main, ".sources-count");
    dom::setText(count, "У списку " + std::to_string(filtered.size()) + " із " + std::to_string(g_sources.size()));
    // These shortcuts and the select are two views of the same local filter.
    auto shortcuts = g_main.call<val>("querySelectorAll", std::string(".sources-view [data-source-filter]"));
    const int n = shortcuts["length"].as<int>();
    for (int i = 0; i < n; ++i)
    {
        auto shortcut = shortcuts[i];
        const bool selected = dom::val2str(shortcut["dataset"]["sourceFilter"]) == g_statusFilter;
        dom::setAttr(shortcut, "aria-pressed", selected ? "true" : "false");
    }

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
    val table = dom::createEl("table", "data-table data-table--filled");
    dom::setAttr(table, "aria-label", "Джерела");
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
        dom::setAttr(tr, "data-source-id", s.id);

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
        const bool linked = webAddress(s.url);
        val urlEl = dom::createEl(linked ? "a" : "span", "source-row__url");
        if (linked)
        {
            dom::setAttr(urlEl, "href", s.url);
            dom::setAttr(urlEl, "target", "_blank");
            dom::setAttr(urlEl, "rel", "noopener noreferrer");
            dom::setAttr(urlEl, "title", s.url);
        }
        dom::setText(urlEl, linked ? s.url : displayUrl(s));
        dom::appendChild(texts, urlEl);
        dom::appendChild(row, texts);
        dom::appendChild(nameCell, row);
        dom::appendChild(tr, nameCell);

        val platformCell = dom::createEl("td");
        dom::setAttr(platformCell, "data-heading", "Платформа");
        dom::appendChild(platformCell, components::statusBadge(platformLabel(s.platform), components::BadgeTone::Slate));
        dom::appendChild(tr, platformCell);

        val regionCell = dom::createEl("td");
        dom::setAttr(regionCell, "data-heading", "Регіон");
        dom::setText(regionCell, s.region.empty() ? "—" : s.region);
        dom::appendChild(tr, regionCell);

        val typeCell = dom::createEl("td");
        dom::setAttr(typeCell, "data-heading", "Тип");
        dom::appendChild(typeCell, components::statusBadge(s.origin == "dsns" ? "ДСНС" : "Усі пости",
                                                             s.origin == "dsns" ? components::BadgeTone::Blue
                                                                                 : components::BadgeTone::Slate));
        dom::appendChild(tr, typeCell);

        val statusCell = dom::createEl("td");
        dom::setAttr(statusCell, "data-heading", "Статус");
        dom::appendChild(statusCell,
                          components::statusBadge(s.status == "active" ? "Активне" : "Вимкнене",
                                                   s.status == "active" ? components::BadgeTone::Emerald
                                                                         : components::BadgeTone::Slate,
                                                   true));
        dom::appendChild(tr, statusCell);

        val countCell = dom::createEl("td");
        dom::setAttr(countCell, "data-heading", "Публікацій");
        dom::setText(countCell, std::to_string(s.postCountTotal));
        dom::appendChild(tr, countCell);

        val updatedCell = dom::createEl("td");
        dom::setAttr(updatedCell, "data-heading", "Оновлено");
        dom::setText(updatedCell, s.lastPostAt.empty() ? "—" : dateutil::relativeFromNow(s.lastPostAt));
        dom::appendChild(tr, updatedCell);

        val actionsCell = dom::createEl("td");
        dom::setAttr(actionsCell, "style", "text-align:right");
        val openBtn = dom::createEl("button", "btn btn--ghost btn--sm");
        dom::setAttr(openBtn, "aria-label", "Відомості про джерело «" + s.name + "»");
        dom::setAttr(openBtn, "aria-haspopup", "dialog");
        dom::setAttr(openBtn, "title", "Відомості про джерело");
        dom::appendChild(openBtn, dom::icon(s.isStatic ? "eye" : "pencil", 16));
        dom::appendChild(actionsCell, openBtn);
        dom::appendChild(tr, actionsCell);

        dom::appendChild(tbody, tr);
    }
    dom::appendChild(table, tbody);
    dom::appendChild(scroll, table);
    dom::appendChild(card, scroll);

    val footer = dom::createEl("div", "data-table-footer");
    val summary = dom::createEl("div", "data-table-footer__summary");
    dom::setAttr(summary, "role", "status");
    dom::setText(summary, "Показано " + std::to_string(startIdx + 1) + "–" + std::to_string(endIdx) + " з " +
                               std::to_string(filtered.size()));
    dom::appendChild(footer, summary);
    auto pager = components::pagination(g_page, totalPages, [](int p) {
        g_page = p;
        renderResults();
        auto current = dom::query(g_main, ".pagination__btn--active");
        if (!current.isNull()) current.call<void>("focus");
    });
    if (totalPages > 1)
    {
        dom::setAttr(pager, "role", "navigation");
        dom::setAttr(pager, "aria-label", "Сторінки джерел");
        dom::setAttr(pager["firstElementChild"], "aria-label", "Попередня сторінка");
        dom::setAttr(pager["lastElementChild"], "aria-label", "Наступна сторінка");
        dom::setAttr(dom::query(pager, ".pagination__btn--active"), "aria-current", "page");
    }
    dom::appendChild(footer, pager);
    dom::appendChild(card, footer);

    return card;
}

void renderResults()
{
    auto results = dom::query(g_main, ".source-results");
    if (!results.isNull()) results.call<void>("replaceWith", buildTable(filteredSorted()));
}

void render()
{
    dom::empty(g_main);
    auto view = dom::createEl("section", "sources-view");
    auto style = dom::createEl("style");
    style.set("textContent", std::string(R"css(
      #app-root .sources-view{container:sources / inline-size;max-width:1680px;margin:auto;--sources-ink:#152c45;--sources-accent:#155597;--sources-live:#0f706b}
      html.dark #app-root .sources-view{--sources-ink:var(--text-primary);--sources-accent:#a1caff;--sources-live:#74dfcc}
      #app-root .sources-view .sources-header{gap:10px;margin-bottom:14px}
      #app-root .sources-view .page-header__title{color:var(--sources-ink)}
      #app-root .sources-view .sources-count{font-size:13px;color:var(--text-secondary);font-variant-numeric:tabular-nums}
      #app-root .sources-view .sources-header__actions{flex-wrap:wrap;gap:8px}
      #app-root .sources-view .sources-header__actions .btn--primary{background:#155597;color:white;border-color:#155597}
      #app-root .sources-view .sources-header__actions .btn--primary:hover{background:#12457a}
      #app-root .sources-view .sources-header__icon{width:44px;height:44px;border-radius:11px;color:var(--sources-accent);background:var(--graphite-selected)}
      #app-root .sources-view .kpi-grid{gap:8px;margin-bottom:12px;grid-template-columns:repeat(4,minmax(0,1fr))}
      #app-root .sources-view .kpi-card{align-items:center;min-width:0;padding:12px 14px;gap:10px;text-align:left;background:var(--graphite-raised);border:1px solid var(--border-default);border-radius:10px;color:var(--sources-ink)}
      #app-root .sources-view .kpi-card:hover{border-color:var(--sources-accent)}
      #app-root .sources-view .kpi-card[data-source-filter=active]{color:var(--sources-live)}
      #app-root .sources-view .kpi-card[aria-pressed=true]{background:var(--graphite-selected);border-color:var(--sources-accent);box-shadow:inset 3px 0 var(--sources-accent)}
      #app-root .sources-view .kpi-card__value{margin:0;letter-spacing:-.035em;font-size:23px;color:inherit;font-variant-numeric:tabular-nums}
      #app-root .sources-view .kpi-card__label{display:block;font-weight:650;color:var(--sources-ink)}
      #app-root .sources-view .kpi-card__sub{display:block}
      #app-root .sources-view .data-table-toolbar{display:grid;grid-template-columns:minmax(225px,1fr) repeat(3,minmax(136px,170px)) auto;padding:12px;gap:8px;background:var(--graphite-raised)}
      #app-root .sources-view .data-table-toolbar :is(button,input,select){height:42px;border-radius:9px}
      #app-root .sources-view .data-table-toolbar :is(.search-input,select,input){min-width:0;max-width:100%}
      #app-root .sources-view .data-table :is(td,th){padding:6px 10px}
      #app-root .sources-view .data-table th{white-space:nowrap;letter-spacing:0;text-transform:none;font-size:12.5px;font-weight:650}
      #app-root .sources-view .data-table :is(th,td):nth-child(6){text-align:right;font-weight:700;padding-right:16px}
      #app-root .sources-view .data-table td:nth-child(7){font-size:12.5px;color:var(--text-secondary)}
      #app-root .sources-view .data-table .badge--slate{color:var(--text-secondary);background:var(--graphite-field)}
      #app-root .sources-view .data-table .badge--emerald{color:var(--sources-live);background:color-mix(in srgb,var(--sources-live) 8%,var(--graphite-raised))}
      #app-root .sources-view .data-table .badge--blue{color:var(--sources-accent);background:var(--graphite-selected)}
      #app-root .sources-view .data-table tbody tr:focus-within{background:var(--graphite-hover)}
      #app-root .sources-view .data-table td{overflow-wrap:anywhere}
      #app-root .sources-view .data-table__sort-btn{min-height:30px}
      #app-root .sources-view .data-table [aria-sort]{color:var(--graphite-link)}
      #app-root .sources-view .data-table td:first-child{width:30%}
      #app-root .sources-view .source-row>div:last-child{min-width:0}
      #app-root .sources-view .source-row .platform-icon{width:34px;height:34px;border-radius:9px}
      #app-root .sources-view .source-row__url{margin-top:1px;max-width:min(22cqi,340px);line-height:1.6}
      #app-root .sources-view span.source-row__url{color:var(--text-muted)}
      #app-root .sources-view .data-table td:last-child button{min-width:36px;min-height:36px}
      #app-root .sources-view .pagination__btn--active{background:var(--graphite-selected);color:var(--graphite-link);border-color:var(--graphite-focus)}
      #app-root .source-dialog{padding:12px}
      #app-root .source-dialog .modal-card{max-height:calc(100dvh - 24px);overflow:auto;overscroll-behavior:contain;overflow-wrap:anywhere}
      #app-root .source-dialog .modal-card__body-grid{grid-template-columns:minmax(0,1fr);gap:12px}
      #app-root .source-dialog :is(.modal-card__header,.modal-card__body-grid,.modal-card__footer){padding:16px}
      #app-root .source-dialog .modal-card__footer{flex-wrap:wrap}
      #app-root .source-dialog button{min-height:40px}
      #app-root .source-dialog .origin-chip--active{color:var(--graphite-link);background:var(--graphite-selected)}
      #app-root .source-dialog :disabled{opacity:1;color:var(--text-secondary)}
      @container sources (max-width:960px){
        #app-root .sources-view .data-table-toolbar{grid-template-columns:repeat(2,minmax(0,1fr))}
        #app-root .sources-view .search-input{grid-column:1/-1}
        #app-root .sources-view .kpi-card{padding:10px}
        #app-root .sources-view .kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
        #app-root .sources-view .source-row__url{max-width:100%}
        #app-root .sources-view .data-table :is(thead,tbody),#app-root .sources-view .data-table{display:block}
        #app-root .sources-view .data-table thead tr{display:flex;flex-wrap:wrap;justify-content:space-between;padding:4px 10px}
        #app-root .sources-view .data-table th:not(:has(button)){display:none}
        #app-root .sources-view .data-table th{padding:0}
        #app-root .sources-view .data-table tbody tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) 44px;border-bottom:1px solid var(--border-default);padding:10px;gap:8px}
        #app-root .sources-view .data-table td{border:none;padding:0;min-width:0}
        #app-root .sources-view .data-table :is(th,td):nth-child(6){padding:0;text-align:left}
        #app-root .sources-view .data-table td:nth-child(6)::before{font-weight:400}
        #app-root .sources-view .data-table td:first-child{grid-column:1/-2;width:auto}
        #app-root .sources-view .data-table td:last-child{grid-column:-2/-1;grid-row:1}
        #app-root .sources-view .data-table td[data-heading]::before{content:attr(data-heading);display:block;font-size:12px;color:var(--text-muted);margin-bottom:3px}
        #app-root .sources-view .data-table td:nth-child(4){grid-column:3/-1}
        #app-root .sources-view .data-table td:nth-child(7){grid-column:3/-1}
      }
      @container sources (max-width:560px){
        #app-root .sources-view .sources-header__actions button{min-height:44px}
        #app-root .sources-view .kpi-card{gap:6px;padding:9px 8px;flex-wrap:wrap}
        #app-root .sources-view .kpi-card__label{font-size:12px}
        #app-root .sources-view .kpi-card__value{font-size:18px}
        #app-root .sources-view .kpi-card__body{flex:1 1 82px}
        #app-root .sources-view .data-table-toolbar{padding:10px;gap:8px}
        #app-root .sources-view .data-table-toolbar :is(input,select,button){height:44px;padding-inline:7px;font-size:14px;white-space:normal}
        #app-root .sources-view .data-table-toolbar input{padding-left:38px;font-size:16px}
        #app-root .sources-view .data-table :is(button,td:last-child button){min-height:44px}
        #app-root .sources-view .data-table__sort-btn{font-size:12px;letter-spacing:0}
        #app-root .sources-view .data-table-footer{padding:10px}
        #app-root .sources-view .pagination{gap:2px}
      }
      @media(prefers-reduced-motion:reduce){
        #app-root .source-dialog,#app-root .source-dialog .modal-card{animation:none}
      }
    )css"));
    dom::appendChild(view, style);
    dom::appendChild(g_main, view);

    val header = dom::createEl("div", "sources-header");
    val left = dom::createEl("div", "sources-header__left");
    val icon = dom::createEl("div", "sources-header__icon");
    dom::appendChild(icon, dom::icon("globe", 24));
    dom::appendChild(left, icon);
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Джерела");
    dom::appendChild(headerText, titleEl);
    val subtitleEl = dom::createEl("p", "sources-count");
    dom::setAttr(subtitleEl, "role", "status");
    dom::appendChild(headerText, subtitleEl);
    dom::appendChild(left, headerText);
    dom::appendChild(header, left);

    val actions = dom::createEl("div", "sources-header__actions");
    val refreshBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(refreshBtn, dom::icon("refresh-cw", 16));
    val refreshText = dom::createEl("span");
    dom::setText(refreshText, " Оновити");
    dom::appendChild(refreshBtn, refreshText);
    dom::setAttr(refreshBtn, "title", "Оновити відображення поточного списку");
    dom::on(refreshBtn, "click", [](val) { renderResults(); });
    dom::appendChild(actions, refreshBtn);

    val addBtn = dom::createEl("button", "btn btn--primary");
    dom::appendChild(addBtn, dom::icon("plus", 16));
    val addText = dom::createEl("span");
    dom::setText(addText, " Додати джерело");
    dom::appendChild(addBtn, addText);
    dom::on(addBtn, "click", openAddModal);
    dom::appendChild(actions, addBtn);
    dom::appendChild(header, actions);
    dom::appendChild(view, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження джерел..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main,
                          components::errorState("Не вдалося завантажити джерела", "Перевірте з’єднання та повторіть спробу."));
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
    dom::setAttr(kpiGrid, "role", "group");
    dom::setAttr(kpiGrid, "aria-label", "Швидкі фільтри. Кількість джерел у всьому каталозі");
    auto addKpi = [&](const std::string &key, const std::string &label, long value, const std::string &sub) {
        val card = dom::createEl("button", "kpi-card");
        dom::setAttr(card, "type", "button");
        dom::setAttr(card, "data-source-filter", key);
        dom::on(card, "click", [key](val) {
            g_statusFilter = g_statusFilter == key ? "all" : key;
            dom::query(g_main, ".sources-status").set("value", g_statusFilter);
            g_page = 1;
            renderResults();
        });
        val valueEl = dom::createEl("span", "kpi-card__value");
        dom::setText(valueEl, std::to_string(value));
        dom::appendChild(card, valueEl);
        val body = dom::createEl("span", "kpi-card__body");
        val labelEl = dom::createEl("span", "kpi-card__label");
        dom::setText(labelEl, label);
        dom::appendChild(body, labelEl);
        val subEl = dom::createEl("span", "kpi-card__sub");
        dom::setText(subEl, sub);
        dom::appendChild(body, subEl);
        dom::appendChild(card, body);
        dom::appendChild(kpiGrid, card);
    };
    const int activePct = total > 0 ? static_cast<int>(active * 100 / total) : 0;
    addKpi("all", "Усі джерела", total, "Усі статуси");
    addKpi("active", "Активні", active, std::to_string(activePct) + "% від усіх");
    addKpi("posting", "З дописами", postingNow, "За 24 год");
    addKpi("inactive", "Вимкнені", disabled, "Збір вимкнено");
    dom::appendChild(view, kpiGrid);
    auto card = dom::createEl("div", "data-table-card");
    dom::appendChild(card, buildToolbar());
    dom::appendChild(card, buildTable(filteredSorted()));
    // One listener for table rows across searches, sorting and pagination.
    dom::on(card, "click", [](val event) {
        auto target = event["target"];
        if (!target.call<val>("closest", std::string("a")).isNull()) return;
        auto row = target.call<val>("closest", std::string("tr[data-source-id]"));
        if (!row.isNull()) openDetailModal(dom::val2str(row["dataset"]["sourceId"]));
    });
    dom::appendChild(view, card);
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

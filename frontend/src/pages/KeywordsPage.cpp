#include "KeywordsPage.h"

#include "components/ConfirmDialog.h"
#include "components/Drawer.h"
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
#include <array>
#include <cctype>
#include <memory>
#include <set>
#include <unordered_map>
#include <vector>

using emscripten::val;

namespace argus::pages::KeywordsPage {

namespace {

struct Group
{
    std::string id, name, color;
};
struct Category
{
    std::string id, label;
};
struct Keyword
{
    std::string id, word, groupId, category, language, status, createdAt;
    long matchesTotal = 0;
    bool hasDelta = false;
    long matchesDelta = 0;
};

val g_main = val::undefined();
std::vector<Group> g_groups;
std::vector<Category> g_categories;
std::vector<Keyword> g_keywords;
std::vector<nlohmann::json> g_posts;  // for live match-count preview in the drawer
bool g_loading = true;
bool g_error = false;

std::string g_search;
std::string g_activeGroupId;  // "" = all
std::string g_categoryFilter = "all";
std::string g_languageFilter = "all";
std::string g_statusTab = "all";  // all | active | inactive
std::string g_sortKey = "matchesTotal";
bool g_sortAsc = false;
std::set<std::string> g_selected;
int g_page = 1;
constexpr int kPageSize = 10;
int g_idCounter = 5000;

// Cyclic palette for newly-created groups (keyword_groups has no color column
// in Postgres — same convention the backend's /api/keyword-groups uses).
constexpr std::array<const char *, 10> kGroupColorPalette = {
    "rose", "amber", "emerald", "orange", "blue", "indigo", "slate", "cyan", "purple", "teal",
};

const std::unordered_map<std::string, components::BadgeTone> kColorNameToTone = {
    {"rose", components::BadgeTone::Rose},       {"amber", components::BadgeTone::Amber},
    {"emerald", components::BadgeTone::Emerald}, {"orange", components::BadgeTone::Orange},
    {"blue", components::BadgeTone::Blue},       {"indigo", components::BadgeTone::Indigo},
    {"slate", components::BadgeTone::Slate},     {"cyan", components::BadgeTone::Cyan},
    {"purple", components::BadgeTone::Purple},   {"teal", components::BadgeTone::Teal},
};

std::string lower(const std::string &s)
{
    std::string out = s;
    std::transform(out.begin(), out.end(), out.begin(), [](unsigned char c) { return std::tolower(c); });
    return out;
}

const Group *findGroup(const std::string &id)
{
    for (const auto &g : g_groups)
        if (g.id == id) return &g;
    return nullptr;
}
std::string groupName(const std::string &id)
{
    const Group *g = findGroup(id);
    return g ? g->name : "Без групи";
}
std::string categoryLabel(const std::string &id)
{
    for (const auto &c : g_categories)
        if (c.id == id) return c.label;
    return id;
}
std::string languageLabel(const std::string &code)
{
    if (code == "uk") return "Українська";
    if (code == "en") return "Англійська";
    if (code == "ru") return "Російська";
    return code;
}
long countPostMatches(const std::string &word)
{
    if (word.empty()) return 0;
    const std::string w = lower(word);
    long n = 0;
    for (const auto &p : g_posts)
    {
        std::string text = lower(p.value("text", std::string()));
        if (text.find(w) != std::string::npos) ++n;
    }
    return n;
}

void render();

// Fetches /api/keywords (real groups/categories/keywords from Postgres) and
// replaces g_groups/g_categories/g_keywords. Shared by mount() and the
// "Перерахувати" button, which needs to refresh match counts after a
// server-side recalculation without re-fetching posts.json too.
void loadKeywords(std::function<void(bool ok)> onDone)
{
    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/api/keywords", [myEpoch, onDone](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (!ok || !body.contains("keywords"))
        {
            onDone(false);
            return;
        }
        g_groups.clear();
        for (const auto &g : body["groups"])
            g_groups.push_back({g.value("id", ""), g.value("name", ""), g.value("color", "slate")});
        g_categories.clear();
        for (const auto &c : body["categories"])
            g_categories.push_back({c.value("id", ""), c.value("label", "")});
        g_keywords.clear();
        for (const auto &k : body["keywords"])
        {
            Keyword kw;
            kw.id = k.value("id", "");
            kw.word = k.value("word", "");
            kw.groupId = k.value("groupId", "");
            kw.category = k.value("category", "");
            kw.language = k.value("language", "uk");
            kw.status = k.value("status", "active");
            kw.matchesTotal = k.value("matchesTotal", 0);
            kw.createdAt = k.value("createdAt", "");
            g_keywords.push_back(kw);
        }
        onDone(true);
    });
}

std::vector<const Keyword *> filteredSorted()
{
    std::vector<const Keyword *> out;
    const std::string q = lower(g_search);
    for (const auto &k : g_keywords)
    {
        if (!g_activeGroupId.empty() && k.groupId != g_activeGroupId) continue;
        if (g_categoryFilter != "all" && k.category != g_categoryFilter) continue;
        if (g_languageFilter != "all" && k.language != g_languageFilter) continue;
        if (g_statusTab != "all" && k.status != g_statusTab) continue;
        if (!q.empty() && lower(k.word).find(q) == std::string::npos) continue;
        out.push_back(&k);
    }
    std::stable_sort(out.begin(), out.end(), [](const Keyword *a, const Keyword *b) {
        if (g_sortKey == "word") return g_sortAsc ? a->word < b->word : a->word > b->word;
        if (g_sortKey == "status") return g_sortAsc ? a->status < b->status : a->status > b->status;
        return g_sortAsc ? a->matchesTotal < b->matchesTotal : a->matchesTotal > b->matchesTotal;
    });
    return out;
}

void openKeywordDrawer(std::string keywordId);  // empty id = create mode

void createNewGroupViaPrompt(std::function<void(const std::string &)> onCreated)
{
    val name = val::global("window").call<val>("prompt", std::string("Назва нової групи:"));
    if (name.isNull() || name.isUndefined()) return;
    const std::string nameStr = dom::val2str(name);
    if (nameStr.empty()) return;

    nlohmann::json payload;
    payload["name"] = nameStr;
    const int myEpoch = EventBridge::instance().epoch();
    fetch::sendJson("POST", "/api/keyword-groups", payload.dump(),
                     [nameStr, onCreated, myEpoch](bool ok, nlohmann::json body, int status) {
                         if (EventBridge::instance().epoch() != myEpoch) return;
                         if (!ok)
                         {
                             toast::show(status == 409 ? "Така група вже існує" : "Не вдалося створити групу",
                                         toast::Kind::Error);
                             return;
                         }
                         Group g;
                         g.id = body.value("id", "");
                         g.name = nameStr;
                         g.color = kGroupColorPalette[g_groups.size() % kGroupColorPalette.size()];
                         g_groups.push_back(g);
                         toast::show("Групу «" + nameStr + "» створено", toast::Kind::Success);
                         onCreated(g.id);
                     });
}

void toggleKeywordStatus(const std::string &id)
{
    Keyword *kw = nullptr;
    for (auto &k : g_keywords)
        if (k.id == id) kw = &k;
    if (!kw) return;
    const std::string newStatus = kw->status == "active" ? "inactive" : "active";

    nlohmann::json payload;
    payload["word"] = kw->word;
    payload["groupId"] = kw->groupId;
    payload["category"] = kw->category;
    payload["language"] = kw->language;
    payload["status"] = newStatus;
    const int myEpoch = EventBridge::instance().epoch();
    fetch::sendJson("PUT", "/api/keywords/" + id, payload.dump(),
                     [id, newStatus, myEpoch](bool ok, nlohmann::json, int) {
                         if (EventBridge::instance().epoch() != myEpoch) return;
                         if (!ok)
                         {
                             toast::show("Не вдалося змінити статус", toast::Kind::Error);
                             return;
                         }
                         for (auto &k : g_keywords)
                             if (k.id == id) k.status = newStatus;
                         render();
                     });
}

void deleteKeyword(const std::string &id)
{
    const int myEpoch = EventBridge::instance().epoch();
    fetch::sendJson("DELETE", "/api/keywords/" + id, "", [id, myEpoch](bool ok, nlohmann::json, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (!ok)
        {
            toast::show("Не вдалося видалити ключове слово", toast::Kind::Error);
            return;
        }
        g_keywords.erase(std::remove_if(g_keywords.begin(), g_keywords.end(),
                                         [&](const Keyword &k) { return k.id == id; }),
                          g_keywords.end());
        g_selected.erase(id);
        toast::show("Ключове слово видалено", toast::Kind::Success);
        render();
    });
}

void deleteGroup(const std::string &id)
{
    const int myEpoch = EventBridge::instance().epoch();
    fetch::sendJson("DELETE", "/api/keyword-groups/" + id, "", [id, myEpoch](bool ok, nlohmann::json, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (!ok)
        {
            toast::show("Не вдалося видалити групу", toast::Kind::Error);
            return;
        }
        g_groups.erase(std::remove_if(g_groups.begin(), g_groups.end(),
                                       [&](const Group &g) { return g.id == id; }),
                        g_groups.end());
        for (auto &k : g_keywords)
            if (k.groupId == id) k.groupId.clear();
        if (g_activeGroupId == id) g_activeGroupId.clear();
        toast::show("Групу видалено", toast::Kind::Success);
        render();
    });
}

val buildKpis()
{
    long total = static_cast<long>(g_keywords.size());
    long withMatches = 0, withoutMatches = 0, totalLinks = 0;
    for (const auto &k : g_keywords)
    {
        if (k.matchesTotal > 0) ++withMatches; else ++withoutMatches;
        totalLinks += k.matchesTotal;
    }
    val grid = dom::createEl("div", "kpi-grid");
    auto addKpi = [&](const std::string &icon, const std::string &tone, const std::string &label, long value) {
        val card = dom::createEl("div", "kpi-card kpi-card--lift");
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
        dom::appendChild(card, body);
        dom::appendChild(grid, card);
    };
    addKpi("tag", "blue", "Всього ключових слів", total);
    addKpi("check-circle-2", "emerald", "Із збігами", withMatches);
    addKpi("x-circle", "rose", "Без збігів", withoutMatches);
    addKpi("file-text", "slate", "Прив'язок до постів", totalLinks);
    return grid;
}

val buildGroupsPanel()
{
    val card = dom::createEl("div", "keyword-groups-card");
    val header = dom::createEl("div", "keyword-groups-card__header");
    val title = dom::createEl("div", "keyword-groups-card__title");
    dom::setText(title, "Групи слів");
    dom::appendChild(header, title);
    val newBtn = dom::createEl("button", "btn btn--ghost btn--sm");
    dom::appendChild(newBtn, dom::icon("plus", 14));
    val newBtnText = dom::createEl("span");
    dom::setText(newBtnText, " Нова група");
    dom::appendChild(newBtn, newBtnText);
    dom::on(newBtn, "click", [](val) { createNewGroupViaPrompt([](const std::string &) { render(); }); });
    dom::appendChild(header, newBtn);
    dom::appendChild(card, header);

    val list = dom::createEl("div", "keyword-groups-list");
    auto addGroupRow = [&](const std::string &id, const std::string &name, long count, bool deletable) {
        val item = dom::createEl(
            "button", std::string("keyword-group-item") +
                          (id == g_activeGroupId ? " keyword-group-item--active" : ""));
        val nameEl = dom::createEl("span");
        dom::setText(nameEl, name);
        dom::appendChild(item, nameEl);
        val rightEl = dom::createEl("span", "keyword-group-item__right");
        val countEl = dom::createEl("span", "keyword-group-item__count");
        dom::setText(countEl, std::to_string(count));
        dom::appendChild(rightEl, countEl);
        if (deletable)
        {
            val deleteBtn = dom::createEl("span", "keyword-group-item__delete");
            dom::appendChild(deleteBtn, dom::icon("trash-2", 12));
            dom::on(deleteBtn, "click", [id, name](val event) {
                event.call<void>("stopPropagation");
                components::confirmDialog(
                    {.title = "Видалити групу «" + name + "»?",
                     .message = "Слова з цієї групи залишаться, але втратять прив'язку до групи. Дію не можна скасувати.",
                     .confirmLabel = "Видалити",
                     .danger = true},
                    [id] { deleteGroup(id); });
            });
            dom::appendChild(rightEl, deleteBtn);
        }
        dom::appendChild(item, rightEl);
        dom::on(item, "click", [id](val) {
            g_activeGroupId = id;
            g_page = 1;
            render();
        });
        dom::appendChild(list, item);
    };
    long allCount = static_cast<long>(g_keywords.size());
    addGroupRow("", "Усі групи", allCount, false);
    for (const auto &g : g_groups)
    {
        long count = 0;
        for (const auto &k : g_keywords)
            if (k.groupId == g.id) ++count;
        addGroupRow(g.id, g.name, count, true);
    }
    dom::appendChild(card, list);

    val footer = dom::createEl("div", "keyword-groups-card__footer");
    val l1 = dom::createEl("div");
    dom::setHtml(l1, "Всього груп: <strong>" + std::to_string(g_groups.size()) + "</strong>");
    val l2 = dom::createEl("div");
    dom::setHtml(l2, "Всього слів: <strong>" + std::to_string(g_keywords.size()) + "</strong>");
    dom::appendChild(footer, l1);
    dom::appendChild(footer, l2);
    dom::appendChild(card, footer);

    return card;
}

val buildBulkToolbar()
{
    if (g_selected.empty()) return dom::createEl("div");
    val bar = dom::createEl("div", "bulk-toolbar");
    val label = dom::createEl("span", "bulk-toolbar__label");
    dom::setText(label, "Обрано: " + std::to_string(g_selected.size()));
    dom::appendChild(bar, label);
    dom::appendChild(bar, dom::createEl("div", "bulk-toolbar__divider"));

    auto addBtn = [&](const std::string &icon, const std::string &label2, bool danger,
                       std::function<void()> onClick) {
        val btn = dom::createEl("button", std::string("bulk-btn") + (danger ? " bulk-btn--danger" : ""));
        dom::appendChild(btn, dom::icon(icon, 14));
        val text = dom::createEl("span");
        dom::setText(text, label2);
        dom::appendChild(btn, text);
        dom::on(btn, "click", [onClick](val) { onClick(); });
        dom::appendChild(bar, btn);
    };
    addBtn("check-circle-2", "Активувати", false, [] {
        for (auto &k : g_keywords)
            if (g_selected.count(k.id)) k.status = "active";
        toast::show("Активовано (демонстраційний режим)", toast::Kind::Success);
        render();
    });
    addBtn("x-circle", "Деактивувати", false, [] {
        for (auto &k : g_keywords)
            if (g_selected.count(k.id)) k.status = "inactive";
        toast::show("Деактивовано (демонстраційний режим)", toast::Kind::Success);
        render();
    });
    addBtn("folder", "Перемістити", false, [] { toast::showComingSoon(); });
    addBtn("upload", "Експорт", false, [] { toast::showComingSoon(); });
    addBtn("trash-2", "Видалити", true, [] {
        const size_t n = g_selected.size();
        components::confirmDialog(
            {.title = "Видалити обрані слова?",
             .message = "Буде видалено " + std::to_string(n) + " ключових слів. Дію не можна скасувати.",
             .confirmLabel = "Видалити",
             .danger = true},
            [] {
                g_keywords.erase(std::remove_if(g_keywords.begin(), g_keywords.end(),
                                                 [](const Keyword &k) { return g_selected.count(k.id) > 0; }),
                                  g_keywords.end());
                g_selected.clear();
                toast::show("Видалено (демонстраційний режим)", toast::Kind::Success);
                render();
            });
    });

    val closeBtn = dom::createEl("button", "modal-card__close");
    dom::setStyle(closeBtn, "margin-left", "4px");
    dom::appendChild(closeBtn, dom::icon("x", 16));
    dom::on(closeBtn, "click", [](val) {
        g_selected.clear();
        render();
    });
    dom::appendChild(bar, closeBtn);
    return bar;
}

val buildTable()
{
    val card = dom::createEl("div", "data-table-card");

    val toolbar = dom::createEl("div", "data-table-toolbar");
    dom::appendChild(toolbar, components::searchInput("Пошук ключового слова...", g_search,
                                                        [](const std::string &q) {
                                                            g_search = q;
                                                            g_page = 1;
                                                            render();
                                                        }));
    std::vector<components::SelectOption> catOpts = {{"all", "Усі категорії"}};
    for (const auto &c : g_categories) catOpts.push_back({c.id, c.label});
    dom::appendChild(toolbar, components::selectDropdown(g_categoryFilter, catOpts, [](const std::string &v) {
                          g_categoryFilter = v;
                          g_page = 1;
                          render();
                      }));
    std::vector<components::SelectOption> langOpts = {
        {"all", "Усі мови"}, {"uk", "Українська"}, {"en", "Англійська"}, {"ru", "Російська"}};
    dom::appendChild(toolbar, components::selectDropdown(g_languageFilter, langOpts, [](const std::string &v) {
                          g_languageFilter = v;
                          g_page = 1;
                          render();
                      }));
    if (!g_search.empty() || g_categoryFilter != "all" || g_languageFilter != "all" ||
        !g_activeGroupId.empty() || g_statusTab != "all")
    {
        val resetBtn = dom::createEl("button", "btn btn--ghost");
        dom::setText(resetBtn, "Скинути фільтри");
        dom::on(resetBtn, "click", [](val) {
            g_search.clear();
            g_categoryFilter = g_languageFilter = "all";
            g_activeGroupId.clear();
            g_statusTab = "all";
            g_page = 1;
            render();
        });
        dom::appendChild(toolbar, resetBtn);
    }
    dom::appendChild(card, toolbar);

    const std::vector<const Keyword *> filtered = filteredSorted();
    if (filtered.empty())
    {
        dom::appendChild(card, components::emptyState(
                                    g_keywords.empty() ? "Ключових слів ще немає"
                                                        : "Нічого не знайдено",
                                    g_keywords.empty() ? "Додайте перше ключове слово кнопкою вище."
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

    val checkTh = dom::createEl("th");
    val selectAll = dom::createEl("input");
    dom::setAttr(selectAll, "type", "checkbox");
    dom::on(selectAll, "change", [filtered](val event) {
        const bool checked = event["target"]["checked"].as<bool>();
        if (checked)
            for (const auto *k : filtered) g_selected.insert(k->id);
        else
            for (const auto *k : filtered) g_selected.erase(k->id);
        render();
    });
    dom::appendChild(checkTh, selectAll);
    dom::appendChild(headRow, checkTh);

    auto sortableTh = [&](const std::string &label, const std::string &key) {
        val th = dom::createEl("th");
        val btn = dom::createEl("button", "data-table__sort-btn");
        val text = dom::createEl("span");
        dom::setText(text, label);
        dom::appendChild(btn, text);
        if (g_sortKey == key) dom::appendChild(btn, dom::icon(g_sortAsc ? "arrow-up" : "arrow-down", 12));
        dom::on(btn, "click", [key](val) {
            if (g_sortKey == key) g_sortAsc = !g_sortAsc; else { g_sortKey = key; g_sortAsc = false; }
            render();
        });
        dom::appendChild(th, btn);
        dom::appendChild(headRow, th);
    };
    sortableTh("Ключове слово", "word");
    val groupTh = dom::createEl("th"); dom::setText(groupTh, "Група"); dom::appendChild(headRow, groupTh);
    val catTh = dom::createEl("th"); dom::setText(catTh, "Категорія"); dom::appendChild(headRow, catTh);
    val langTh = dom::createEl("th"); dom::setText(langTh, "Мова"); dom::appendChild(headRow, langTh);
    sortableTh("Збіги (всього)", "matchesTotal");
    sortableTh("Статус", "status");
    val actTh = dom::createEl("th"); dom::setAttr(actTh, "style", "text-align:right"); dom::setText(actTh, "Дії");
    dom::appendChild(headRow, actTh);
    dom::appendChild(thead, headRow);
    dom::appendChild(table, thead);

    val tbody = dom::createEl("tbody");
    for (int i = startIdx; i < endIdx; ++i)
    {
        const Keyword &k = *filtered[i];
        val tr = dom::createEl("tr");
        dom::on(tr, "click", [id = k.id](val) { openKeywordDrawer(id); });

        val checkTd = dom::createEl("td");
        val check = dom::createEl("input");
        dom::setAttr(check, "type", "checkbox");
        if (g_selected.count(k.id)) dom::setAttr(check, "checked", "true");
        dom::on(check, "click", [](val event) { event.call<void>("stopPropagation"); });
        dom::on(check, "change", [id = k.id](val event) {
            if (event["target"]["checked"].as<bool>()) g_selected.insert(id); else g_selected.erase(id);
            render();
        });
        dom::appendChild(checkTd, check);
        dom::appendChild(tr, checkTd);

        val wordTd = dom::createEl("td");
        dom::setStyle(wordTd, "font-weight", "600");
        dom::setText(wordTd, k.word);
        dom::appendChild(tr, wordTd);

        val groupTd = dom::createEl("td");
        const Group *group = findGroup(k.groupId);
        auto toneIt = group ? kColorNameToTone.find(group->color) : kColorNameToTone.end();
        dom::appendChild(groupTd, components::statusBadge(groupName(k.groupId),
                                                            toneIt != kColorNameToTone.end() ? toneIt->second
                                                                                              : components::BadgeTone::Slate));
        dom::appendChild(tr, groupTd);

        val catTd = dom::createEl("td");
        dom::appendChild(catTd, components::statusBadge(categoryLabel(k.category), components::BadgeTone::Slate));
        dom::appendChild(tr, catTd);

        val langTd = dom::createEl("td");
        dom::setText(langTd, languageLabel(k.language));
        dom::appendChild(tr, langTd);

        val matchesTd = dom::createEl("td");
        std::string matchesText = std::to_string(k.matchesTotal);
        dom::setText(matchesTd, matchesText);
        if (k.hasDelta && k.matchesDelta != 0)
        {
            val delta = dom::createEl("span");
            dom::setStyle(delta, "margin-left", "6px");
            dom::setStyle(delta, "font-size", "11px");
            dom::setStyle(delta, "color", k.matchesDelta > 0 ? "var(--emerald-600)" : "var(--rose-600)");
            dom::setText(delta, (k.matchesDelta > 0 ? "+" : "") + std::to_string(k.matchesDelta));
            dom::appendChild(matchesTd, delta);
        }
        dom::appendChild(tr, matchesTd);

        val statusTd = dom::createEl("td");
        dom::appendChild(statusTd, components::statusBadge(k.status == "active" ? "Активний" : "Неактивний",
                                                             k.status == "active" ? components::BadgeTone::Emerald
                                                                                   : components::BadgeTone::Slate,
                                                             true));
        dom::appendChild(tr, statusTd);

        val actionsTd = dom::createEl("td");
        dom::setAttr(actionsTd, "style", "text-align:right");
        val editBtn = dom::createEl("button", "btn btn--ghost btn--sm");
        dom::appendChild(editBtn, dom::icon("pencil", 14));
        dom::on(editBtn, "click", [id = k.id](val event) {
            event.call<void>("stopPropagation");
            openKeywordDrawer(id);
        });
        dom::appendChild(actionsTd, editBtn);
        dom::appendChild(tr, actionsTd);

        dom::appendChild(tbody, tr);
    }
    dom::appendChild(table, tbody);
    dom::appendChild(scroll, table);
    dom::appendChild(card, scroll);

    val footer = dom::createEl("div", "data-table-footer");
    val summary = dom::createEl("div", "data-table-footer__summary");
    dom::setText(summary, "Показано " + std::to_string(startIdx + 1) + "–" + std::to_string(endIdx) + " з " +
                               std::to_string(filtered.size()) + " слів");
    dom::appendChild(footer, summary);
    dom::appendChild(footer, components::pagination(g_page, totalPages, [](int p) {
                          g_page = p;
                          render();
                      }));
    dom::appendChild(card, footer);

    return card;
}

void openKeywordDrawer(std::string keywordId)
{
    const bool editing = !keywordId.empty();
    Keyword *existing = nullptr;
    if (editing)
        for (auto &k : g_keywords)
            if (k.id == keywordId) existing = &k;

    components::DrawerHandle drawer =
        components::openDrawer(editing ? "Редагувати ключове слово" : "Нове ключове слово");

    auto field = [&](const std::string &label, val control) {
        val wrap = dom::createEl("label", "form-field");
        val labelEl = dom::createEl("span", "form-field__label");
        dom::setText(labelEl, label);
        dom::appendChild(wrap, labelEl);
        dom::appendChild(wrap, control);
        dom::appendChild(drawer.body, wrap);
        return control;
    };

    val wordInput = dom::createEl("input", "form-select");
    dom::setAttr(wordInput, "type", "text");
    dom::setAttr(wordInput, "value", existing ? existing->word : "");
    dom::setAttr(wordInput, "placeholder", "наприклад: пожежа");
    field("Ключове слово", wordInput);

    val previewText = dom::createEl("div");
    dom::setStyle(previewText, "font-size", "11.5px");
    dom::setStyle(previewText, "color", "var(--text-muted)");
    dom::setStyle(previewText, "margin-top", "-4px");
    auto updatePreview = [previewText](const std::string &word) mutable {
        long n = countPostMatches(word);
        dom::setText(previewText, word.empty() ? "Введіть слово для перевірки збігів"
                                                : (std::to_string(n) + " наявних постів містять це слово"));
    };
    updatePreview(existing ? existing->word : "");
    dom::appendChild(drawer.body, previewText);
    dom::on(wordInput, "input", [updatePreview](val event) mutable {
        updatePreview(dom::val2str(event["target"]["value"]));
    });

    val errorBox = dom::createEl("div", "validation-error");
    dom::setStyle(errorBox, "display", "none");
    dom::appendChild(drawer.body, errorBox);

    auto groupSelectId = std::make_shared<std::string>(existing ? existing->groupId
                                                                  : (g_groups.empty() ? "" : g_groups.front().id));
    val groupSelect = dom::createEl("select", "form-select");
    for (const auto &g : g_groups)
    {
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", g.id);
        dom::setText(opt, g.name);
        if (g.id == *groupSelectId) dom::setAttr(opt, "selected", "true");
        dom::appendChild(groupSelect, opt);
    }
    dom::on(groupSelect, "change", [groupSelectId](val event) { *groupSelectId = dom::val2str(event["target"]["value"]); });
    field("Група слів", groupSelect);

    val newGroupLink = dom::createEl("button", "btn btn--ghost btn--sm");
    dom::setStyle(newGroupLink, "margin-top", "-4px");
    dom::setText(newGroupLink, "+ Створити нову групу");
    dom::on(newGroupLink, "click", [groupSelect, groupSelectId](val) mutable {
        createNewGroupViaPrompt([groupSelect, groupSelectId](const std::string &newId) mutable {
            val opt = dom::createEl("option");
            dom::setAttr(opt, "value", newId);
            dom::setText(opt, groupName(newId));
            dom::setAttr(opt, "selected", "true");
            dom::appendChild(groupSelect, opt);
            *groupSelectId = newId;
        });
    });
    dom::appendChild(drawer.body, newGroupLink);

    auto categoryId = std::make_shared<std::string>(existing ? existing->category
                                                                : (g_categories.empty() ? "" : g_categories.front().id));
    val categorySelect = dom::createEl("select", "form-select");
    for (const auto &c : g_categories)
    {
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", c.id);
        dom::setText(opt, c.label);
        if (c.id == *categoryId) dom::setAttr(opt, "selected", "true");
        dom::appendChild(categorySelect, opt);
    }
    dom::on(categorySelect, "change", [categoryId](val event) { *categoryId = dom::val2str(event["target"]["value"]); });
    field("Категорія", categorySelect);

    auto languageId = std::make_shared<std::string>(existing ? existing->language : "uk");
    val langSelect = dom::createEl("select", "form-select");
    for (const auto &pair : std::vector<std::pair<std::string, std::string>>{
             {"uk", "Українська"}, {"en", "Англійська"}, {"ru", "Російська"}})
    {
        val opt = dom::createEl("option");
        dom::setAttr(opt, "value", pair.first);
        dom::setText(opt, pair.second);
        if (pair.first == *languageId) dom::setAttr(opt, "selected", "true");
        dom::appendChild(langSelect, opt);
    }
    dom::on(langSelect, "change", [languageId](val event) { *languageId = dom::val2str(event["target"]["value"]); });
    field("Мова", langSelect);

    auto statusVal = std::make_shared<std::string>(existing ? existing->status : "active");
    val statusRow = dom::createEl("div", "chip-group");
    val activeChip = dom::createEl(
        "button", std::string("chip-toggle") + (*statusVal == "active" ? " chip-toggle--active-emerald" : ""));
    dom::setAttr(activeChip, "type", "button");
    dom::setText(activeChip, "Активний");
    val inactiveChip = dom::createEl(
        "button", std::string("chip-toggle") + (*statusVal == "inactive" ? " chip-toggle--active-slate" : ""));
    dom::setAttr(inactiveChip, "type", "button");
    dom::setText(inactiveChip, "Неактивний");
    dom::on(activeChip, "click", [activeChip, inactiveChip, statusVal](val) mutable {
        *statusVal = "active";
        dom::addClass(activeChip, "chip-toggle--active-emerald");
        dom::removeClass(inactiveChip, "chip-toggle--active-slate");
    });
    dom::on(inactiveChip, "click", [activeChip, inactiveChip, statusVal](val) mutable {
        *statusVal = "inactive";
        dom::addClass(inactiveChip, "chip-toggle--active-slate");
        dom::removeClass(activeChip, "chip-toggle--active-emerald");
    });
    dom::appendChild(statusRow, activeChip);
    dom::appendChild(statusRow, inactiveChip);
    val statusField = dom::createEl("label", "form-field");
    val statusLabel = dom::createEl("span", "form-field__label");
    dom::setText(statusLabel, "Статус");
    dom::appendChild(statusField, statusLabel);
    dom::appendChild(statusField, statusRow);
    dom::appendChild(drawer.body, statusField);

    if (existing)
    {
        val statsBox = dom::createEl("div", "mini-stat-grid");
        val s1 = dom::createEl("div", "mini-stat");
        val s1v = dom::createEl("div", "mini-stat__value");
        dom::setText(s1v, std::to_string(existing->matchesTotal));
        dom::appendChild(s1, s1v);
        val s1l = dom::createEl("div", "mini-stat__label");
        dom::setText(s1l, "Збігів всього");
        dom::appendChild(s1, s1l);
        val s2 = dom::createEl("div", "mini-stat");
        val s2v = dom::createEl("div", "mini-stat__value");
        dom::setText(s2v, dateutil::dateOnly(existing->createdAt));
        dom::appendChild(s2, s2v);
        val s2l = dom::createEl("div", "mini-stat__label");
        dom::setText(s2l, "Створено");
        dom::appendChild(s2, s2l);
        dom::appendChild(statsBox, s1);
        dom::appendChild(statsBox, s2);
        dom::appendChild(drawer.body, statsBox);
    }

    val leftFooter = dom::createEl("div");
    dom::setStyle(leftFooter, "display", "flex");
    dom::setStyle(leftFooter, "gap", "8px");
    if (existing)
    {
        val archiveBtn = dom::createEl("button", "btn btn--ghost btn--sm");
        dom::setText(archiveBtn, "Архівувати");
        dom::on(archiveBtn, "click", [id = existing->id, overlay = drawer.overlay](val) mutable {
            components::closeDrawer(overlay);
            toggleKeywordStatus(id);
        });
        val deleteBtn = dom::createEl("button", "btn btn--danger btn--sm");
        dom::setText(deleteBtn, "Видалити");
        dom::on(deleteBtn, "click", [id = existing->id, overlay = drawer.overlay](val) mutable {
            components::closeDrawer(overlay);
            components::confirmDialog({.title = "Видалити ключове слово?",
                                        .message = "Дію не можна буде скасувати.",
                                        .confirmLabel = "Видалити",
                                        .danger = true},
                                       [id] { deleteKeyword(id); });
        });
        dom::appendChild(leftFooter, archiveBtn);
        dom::appendChild(leftFooter, deleteBtn);
    }
    dom::appendChild(drawer.footer, leftFooter);

    val rightFooter = dom::createEl("div");
    dom::setStyle(rightFooter, "display", "flex");
    dom::setStyle(rightFooter, "gap", "10px");
    val cancelBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(cancelBtn, "Скасувати");
    dom::on(cancelBtn, "click", [overlay = drawer.overlay](val) mutable { components::closeDrawer(overlay); });
    dom::appendChild(rightFooter, cancelBtn);

    const std::string existingId = existing ? existing->id : std::string();
    val saveBtn = dom::createEl("button", "btn btn--primary");
    dom::setText(saveBtn, "Зберегти");
    dom::on(saveBtn, "click", [=, overlay = drawer.overlay](val) mutable {
        const std::string word = dom::val2str(wordInput["value"]);
        if (word.empty())
        {
            dom::setText(errorBox, "Введіть ключове слово");
            dom::setStyle(errorBox, "display", "block");
            return;
        }
        const std::string wordLower = lower(word);
        for (const auto &k : g_keywords)
        {
            if (lower(k.word) == wordLower && (existingId.empty() || k.id != existingId))
            {
                dom::setText(errorBox, "Таке ключове слово вже існує");
                dom::setStyle(errorBox, "display", "block");
                return;
            }
        }

        nlohmann::json payload;
        payload["word"] = word;
        payload["groupId"] = *groupSelectId;
        payload["category"] = *categoryId;
        payload["language"] = *languageId;
        payload["status"] = *statusVal;

        const int myEpoch = EventBridge::instance().epoch();
        const std::string method = existingId.empty() ? "POST" : "PUT";
        const std::string url = existingId.empty() ? "/api/keywords" : "/api/keywords/" + existingId;
        fetch::sendJson(method, url, payload.dump(),
                         [overlay, existingId, word, payload, errorBox, myEpoch](bool ok, nlohmann::json body, int status) mutable {
                             if (EventBridge::instance().epoch() != myEpoch) return;
                             if (!ok)
                             {
                                 dom::setText(errorBox, status == 409 ? "Таке ключове слово вже існує"
                                                                       : "Не вдалося зберегти — перевірте з'єднання");
                                 dom::setStyle(errorBox, "display", "block");
                                 return;
                             }
                             if (existingId.empty())
                             {
                                 Keyword k;
                                 k.id = body.value("id", "");
                                 k.word = word;
                                 k.groupId = payload.value("groupId", "");
                                 k.category = payload.value("category", "");
                                 k.language = payload.value("language", "uk");
                                 k.status = payload.value("status", "active");
                                 k.matchesTotal = body.value("matchesTotal", 0L);
                                 k.createdAt = body.value("createdAt", "");
                                 g_keywords.insert(g_keywords.begin(), k);
                             }
                             else
                             {
                                 for (auto &k : g_keywords)
                                 {
                                     if (k.id == existingId)
                                     {
                                         k.word = word;
                                         k.groupId = payload.value("groupId", "");
                                         k.category = payload.value("category", "");
                                         k.language = payload.value("language", "uk");
                                         k.status = payload.value("status", "active");
                                         k.matchesTotal = body.value("matchesTotal", k.matchesTotal);
                                         break;
                                     }
                                 }
                             }
                             components::closeDrawer(overlay);
                             toast::show(existingId.empty() ? "Ключове слово додано" : "Зміни збережено", toast::Kind::Success);
                             render();
                         });
    });
    dom::appendChild(rightFooter, saveBtn);
    dom::appendChild(drawer.footer, rightFooter);
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "page-header");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "Ключові слова");
    dom::appendChild(header, titleEl);

    val actions = dom::createEl("div");
    dom::setStyle(actions, "display", "flex");
    dom::setStyle(actions, "gap", "10px");
    val reindexBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(reindexBtn, dom::icon("refresh-cw", 15));
    val reindexText = dom::createEl("span");
    dom::setText(reindexText, " Перерахувати");
    dom::appendChild(reindexBtn, reindexText);
    dom::on(reindexBtn, "click", [](val) {
        const int myEpoch = EventBridge::instance().epoch();
        fetch::sendJson("POST", "/api/keywords/recalculate", "", [myEpoch](bool ok, nlohmann::json, int) {
            if (EventBridge::instance().epoch() != myEpoch) return;
            if (!ok)
            {
                toast::show("Не вдалося перерахувати збіги", toast::Kind::Error);
                return;
            }
            loadKeywords([myEpoch](bool ok2) {
                if (EventBridge::instance().epoch() != myEpoch) return;
                toast::show(ok2 ? "Перераховано збіги" : "Збіги перераховано, але оновити список не вдалося",
                            ok2 ? toast::Kind::Success : toast::Kind::Error);
                render();
            });
        });
    });
    dom::appendChild(actions, reindexBtn);
    val importBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(importBtn, dom::icon("upload", 15));
    val importText = dom::createEl("span");
    dom::setText(importText, " Імпорт");
    dom::appendChild(importBtn, importText);
    dom::on(importBtn, "click", [](val) { toast::showComingSoon(); });
    dom::appendChild(actions, importBtn);
    val addBtn = dom::createEl("button", "btn btn--primary");
    dom::appendChild(addBtn, dom::icon("plus", 15));
    val addText = dom::createEl("span");
    dom::setText(addText, " Додати ключове слово");
    dom::appendChild(addBtn, addText);
    dom::on(addBtn, "click", [](val) { openKeywordDrawer(""); });
    dom::appendChild(actions, addBtn);
    dom::appendChild(header, actions);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження ключових слів..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити ключові слова",
                                                          "Перевірте, що сервер запущений"));
        return;
    }

    dom::appendChild(g_main, buildKpis());

    val tabs = dom::createEl("div", "tabs");
    dom::setStyle(tabs, "margin-top", "16px");
    dom::setStyle(tabs, "margin-bottom", "16px");
    for (const auto &tab : std::vector<std::pair<std::string, std::string>>{
             {"all", "Всі ключові слова"}, {"active", "Активні"}, {"inactive", "Неактивні"}})
    {
        val item = dom::createEl(
            "button", std::string("tabs__item") + (g_statusTab == tab.first ? " tabs__item--active" : ""));
        dom::setText(item, tab.second);
        dom::on(item, "click", [key = tab.first](val) {
            g_statusTab = key;
            g_page = 1;
            render();
        });
        dom::appendChild(tabs, item);
    }
    dom::appendChild(g_main, tabs);

    val body = dom::createEl("div", "keywords-body");
    dom::appendChild(body, buildGroupsPanel());
    dom::appendChild(body, buildTable());
    dom::appendChild(g_main, body);

    dom::appendChild(g_main, buildBulkToolbar());
}

}  // namespace

void mount(val main)
{
    g_main = main;
    g_search.clear();
    g_activeGroupId.clear();
    g_categoryFilter = g_languageFilter = "all";
    g_statusTab = "all";
    g_selected.clear();
    g_page = 1;
    g_loading = true;
    g_error = false;
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/posts.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (ok && body.contains("posts"))
        {
            g_posts.clear();
            for (const auto &p : body["posts"]) g_posts.push_back(p);
        }

        loadKeywords([myEpoch](bool ok2) {
            if (EventBridge::instance().epoch() != myEpoch) return;
            g_loading = false;
            g_error = !ok2;
            render();
        });
    });
}

}  // namespace argus::pages::KeywordsPage

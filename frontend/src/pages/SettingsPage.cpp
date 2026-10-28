#include "SettingsPage.h"

#include "components/ConfirmDialog.h"
#include "components/QueryState.h"
#include "components/SelectDropdown.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <emscripten/html5.h>

#include <algorithm>
#include <functional>
#include <string>
#include <vector>

using emscripten::val;

// ArgusPRO's Settings tab — a C++/WASM port of the reference React app's
// src/components/argus/Settings.tsx. See docs/ui-migration-inventory.md.
//
// "Загальні" and "Джерела та парсинг"'s parsing card are real, locally
// editable forms (dirty-tracking + save/cancel/reset, matching the
// reference's own GeneralSettings/ParsingSettings shape 1:1) — nothing is
// sent to a server. The collector/user/infra/scheduling/audit/log tables
// mirror the reference's layout and columns exactly, but read from
// fixtures/settings.json instead of live health-check endpoints (this phase
// has no Postgres/Redis/Kafka/OpenSearch/collectors to actually check).
namespace argus::pages::SettingsPage {

namespace {

val g_main = val::undefined();
bool g_loading = true;
bool g_error = false;
std::string g_tab = "general";

struct GeneralSettings
{
    std::string language = "Українська";
    std::string timezone = "(UTC+03:00) Київ";
    std::string postsPerPage = "25";
    std::string dateFormat = "DD.MM.YYYY";
    bool showImagePreview = true;
    bool showCommentCount = true;
    bool autoRefresh = true;
    bool confirmBeforeDelete = true;
    std::string retentionPosts = "365 днів";
    std::string retentionComments = "180 днів";
    std::string retentionMedia = "90 днів";
    std::string retentionLogs = "30 днів";
    bool autoBackupEnabled = false;

    bool operator==(const GeneralSettings &) const = default;
};

struct ParsingSettings
{
    std::string checkInterval = "15 хвилин";
    std::string requestTimeout = "30 секунд";
    std::string maxConcurrent = "50";
    std::string retryAttempts = "3 спроби";
    bool parseFullText = true;
    bool parseCommentsByDefault = true;
    bool keepDeletedPosts = false;
    bool useProxy = false;

    bool operator==(const ParsingSettings &) const = default;
};

GeneralSettings g_defaultGeneral;
ParsingSettings g_defaultParsing;
GeneralSettings g_form, g_loadedForm;
ParsingSettings g_parsingForm, g_parsingLoaded;
bool g_saving = false;

struct CollectorRow
{
    std::string origin, platform, lastRunAt;
    long ok = 0, failed = 0, partial = 0;
};
struct ChannelRow
{
    std::string name, icon, detail;
    bool configured = false;
};
struct UserRow
{
    std::string id, email, displayName, createdAt;
    bool isActive = true;
};
struct InfraItem
{
    std::string name, detail;
    bool available = false;
};
struct SchedPlatform
{
    std::string origin, platform, lastPostAt, lastCheckedAt;
    long sourceCount = 0, activeCount = 0, delayedCount = 0, cooldownCount = 0, failingCount = 0;
    long avgPollIntervalSeconds = -1, avgLatencySeconds = -1;
};
struct LaggingSource
{
    std::string sourceId, name, origin, platform, lastPostAt;
    long overdueSeconds = 0, consecutiveFailures = 0;
};
struct LogRow
{
    std::string id, actor, action, entityType, entityId, createdAt;
};

std::vector<CollectorRow> g_collectors;
std::vector<ChannelRow> g_channels;
std::vector<UserRow> g_users;
std::vector<InfraItem> g_infra;  // PostgreSQL, Cloudflare D1, Redis, Kafka, OpenSearch (in this order)
std::vector<SchedPlatform> g_schedPlatforms;
std::vector<LaggingSource> g_laggingSources;
std::vector<LogRow> g_auditLog;
std::vector<LogRow> g_systemLogs;
bool g_secretRedditConfigured = false, g_secretVkConfigured = false;
std::string g_secretRedditDetail, g_secretVkDetail;
std::string g_aiProvider, g_aiModel, g_aiGatewayUrl;
bool g_aiEnabled = false;
std::string g_cacheLastClearedAt;
bool g_systemLogsExpanded = false;
bool g_clearingCache = false;

void render();

// ------------------------------------------------------------ small helpers

std::string formatWhen(const std::string &iso)
{
    if (iso.empty()) return "ще не запускався";
    if (iso.size() < 16) return iso;
    return iso.substr(8, 2) + "." + iso.substr(5, 2) + " " + iso.substr(11, 2) + ":" + iso.substr(14, 2);
}

std::string formatDateTimeFull(const std::string &iso)
{
    if (iso.empty()) return "—";
    if (iso.size() < 16) return iso;
    return iso.substr(8, 2) + "." + iso.substr(5, 2) + "." + iso.substr(0, 4) + " " + iso.substr(11, 2) + ":" +
           iso.substr(14, 2);
}

std::string formatDuration(long seconds)
{
    if (seconds < 0) return "—";
    if (seconds < 60) return std::to_string(seconds) + " с";
    if (seconds < 3600) return std::to_string(seconds / 60) + " хв";
    return std::to_string(seconds / 3600) + " год " + std::to_string((seconds % 3600) / 60) + " хв";
}

val cardBegin(const std::string &title, val action = val::undefined())
{
    val card = dom::createEl("div", "settings-card");
    if (!title.empty())
    {
        val head = dom::createEl("div", "settings-card__head");
        val t = dom::createEl("div", "settings-card__title");
        dom::setText(t, title);
        dom::appendChild(head, t);
        if (!action.isUndefined() && !action.isNull()) dom::appendChild(head, action);
        dom::appendChild(card, head);
    }
    return card;
}

val hintText(const std::string &text)
{
    val el = dom::createEl("div", "settings-card__hint");
    dom::setText(el, text);
    return el;
}

val fieldWrap(const std::string &label, val control)
{
    val wrap = dom::createEl("div", "form-field");
    val labelEl = dom::createEl("span", "form-field__label");
    dom::setText(labelEl, label);
    dom::appendChild(wrap, labelEl);
    dom::appendChild(wrap, control);
    return wrap;
}

val selectField(const std::string &label, const std::string &value, const std::vector<std::string> &options,
                 std::function<void(std::string)> onChange)
{
    std::vector<components::SelectOption> opts;
    for (const auto &o : options) opts.push_back({o, o});
    return fieldWrap(label, components::selectDropdown(value, opts, [onChange](const std::string &v) { onChange(v); }));
}

val switchButton(bool on, std::function<void(bool)> onChange)
{
    val btn = dom::createEl("button", std::string("settings-switch") + (on ? " settings-switch--on" : ""));
    dom::setAttr(btn, "type", "button");
    dom::appendChild(btn, dom::createEl("span", "settings-switch__thumb"));
    dom::on(btn, "click", [onChange, on](val) { onChange(!on); });
    return btn;
}

val switchRow(const std::string &label, const std::string &hint, bool checked, std::function<void(bool)> onChange)
{
    val row = dom::createEl("div", "settings-switch-row");
    val left = dom::createEl("div");
    val labelEl = dom::createEl("div", "settings-switch-row__label");
    dom::setText(labelEl, label);
    dom::appendChild(left, labelEl);
    if (!hint.empty())
    {
        val hintEl = dom::createEl("div", "settings-switch-row__hint");
        dom::setText(hintEl, hint);
        dom::appendChild(left, hintEl);
    }
    dom::appendChild(row, left);
    dom::appendChild(row, switchButton(checked, onChange));
    return row;
}

val statusDot(const std::string &status)
{
    return dom::createEl("span", "settings-status-dot settings-status-dot--" + status);
}

val row2(const std::string &label, const std::string &value)
{
    val r = dom::createEl("div", "settings-row");
    val l = dom::createEl("span", "settings-row__label");
    dom::setText(l, label);
    dom::appendChild(r, l);
    val v = dom::createEl("span", "settings-row__value");
    dom::setText(v, value);
    dom::appendChild(r, v);
    return r;
}

val emptyBox(const std::string &text)
{
    val el = dom::createEl("div", "settings-empty-box");
    dom::setText(el, text);
    return el;
}

val td(const std::string &text, bool right = false, bool strong = false)
{
    val cell = dom::createEl("td");
    if (strong)
    {
        dom::setStyle(cell, "color", "var(--text-primary)");
        dom::setStyle(cell, "font-weight", "500");
    }
    if (right) dom::setStyle(cell, "text-align", "right");
    dom::setText(cell, text);
    return cell;
}

// Extracts up to the first two UTF-8 codepoints that start a "word" in
// `name` (position 0, or right after a space) — used for the user-avatar
// initials. Byte-wise std::toupper would corrupt multi-byte Cyrillic, so
// this deliberately takes the source casing as-is instead.
std::string wordInitials(const std::string &name)
{
    std::string initials;
    size_t consumed = 0;
    for (size_t i = 0; i < name.size() && consumed < 2;)
    {
        const unsigned char c = static_cast<unsigned char>(name[i]);
        size_t len = 1;
        if ((c & 0x80) == 0x00) len = 1;
        else if ((c & 0xE0) == 0xC0) len = 2;
        else if ((c & 0xF0) == 0xE0) len = 3;
        else if ((c & 0xF8) == 0xF0) len = 4;
        if (i == 0 || name[i - 1] == ' ')
        {
            initials += name.substr(i, len);
            ++consumed;
        }
        i += len;
    }
    return initials;
}

val tableWrap(const std::vector<std::pair<std::string, bool>> &headers, std::function<void(val)> buildRows)
{
    val wrap = dom::createEl("div", "settings-table-wrap");
    val table = dom::createEl("table", "settings-table");
    val thead = dom::createEl("thead");
    val htr = dom::createEl("tr");
    for (const auto &h : headers)
    {
        val th = dom::createEl("th");
        dom::setText(th, h.first);
        if (h.second) dom::setStyle(th, "text-align", "right");
        dom::appendChild(htr, th);
    }
    dom::appendChild(thead, htr);
    dom::appendChild(table, thead);
    val tbody = dom::createEl("tbody");
    buildRows(tbody);
    dom::appendChild(table, tbody);
    dom::appendChild(wrap, table);
    return wrap;
}

void exportSettingsJson()
{
    nlohmann::json j = {
        {"language", g_form.language},
        {"timezone", g_form.timezone},
        {"postsPerPage", g_form.postsPerPage},
        {"dateFormat", g_form.dateFormat},
        {"showImagePreview", g_form.showImagePreview},
        {"showCommentCount", g_form.showCommentCount},
        {"autoRefresh", g_form.autoRefresh},
        {"confirmBeforeDelete", g_form.confirmBeforeDelete},
        {"retentionPosts", g_form.retentionPosts},
        {"retentionComments", g_form.retentionComments},
        {"retentionMedia", g_form.retentionMedia},
        {"retentionLogs", g_form.retentionLogs},
        {"autoBackupEnabled", g_form.autoBackupEnabled},
    };
    const std::string text = j.dump(2);

    val parts = val::array();
    parts.call<void>("push", val(text));
    val opts = val::object();
    opts.set("type", val("application/json"));
    val blob = val::global("Blob").new_(parts, opts);
    val url = val::global("URL").call<val>("createObjectURL", blob);

    val a = dom::create("a");
    dom::setAttr(a, "href", url.as<std::string>());
    val d = val::global("Date").new_();
    const std::string iso = d.call<std::string>("toISOString");
    dom::setAttr(a, "download", "argus-settings-" + iso.substr(0, 10) + ".json");
    a.call<void>("click");
    val::global("URL").call<void>("revokeObjectURL", url);
    toast::show("Файл налаштувань завантажено", toast::Kind::Success);
}

// ---------------------------------------------------------------- "Загальні"

void renderGeneralTab(val container)
{
    val card1 = cardBegin("Загальні налаштування");
    val grid1 = dom::createEl("div", "settings-field-grid");
    dom::appendChild(grid1, selectField("Мова інтерфейсу", g_form.language, {"Українська", "English"},
                                         [](std::string v) {
                                             g_form.language = v;
                                             render();
                                         }));
    dom::appendChild(grid1, selectField("Часовий пояс", g_form.timezone,
                                         {"(UTC+03:00) Київ", "(UTC+00:00) London", "(UTC+02:00) Warsaw"},
                                         [](std::string v) {
                                             g_form.timezone = v;
                                             render();
                                         }));
    dom::appendChild(grid1, selectField("Кількість постів на сторінці", g_form.postsPerPage,
                                         {"10", "25", "50", "100"}, [](std::string v) {
                                             g_form.postsPerPage = v;
                                             render();
                                         }));
    dom::appendChild(grid1, selectField("Формат дати", g_form.dateFormat,
                                         {"DD.MM.YYYY", "MM/DD/YYYY", "YYYY-MM-DD"}, [](std::string v) {
                                             g_form.dateFormat = v;
                                             render();
                                         }));
    dom::appendChild(card1, grid1);

    val switches1 = dom::createEl("div", "settings-switch-grid");
    dom::appendChild(switches1, switchRow("Показувати прев'ю зображень у списку постів", "", g_form.showImagePreview,
                                           [](bool v) {
                                               g_form.showImagePreview = v;
                                               render();
                                           }));
    dom::appendChild(switches1, switchRow("Показувати кількість коментарів", "", g_form.showCommentCount,
                                           [](bool v) {
                                               g_form.showCommentCount = v;
                                               render();
                                           }));
    dom::appendChild(switches1, switchRow("Автоматично оновлювати дані на дашборді", "", g_form.autoRefresh,
                                           [](bool v) {
                                               g_form.autoRefresh = v;
                                               render();
                                           }));
    dom::appendChild(switches1, switchRow("Підтвердження перед видаленням", "", g_form.confirmBeforeDelete,
                                           [](bool v) {
                                               g_form.confirmBeforeDelete = v;
                                               render();
                                           }));
    dom::appendChild(card1, switches1);
    dom::appendChild(container, card1);

    val card2 = cardBegin("Період зберігання даних");
    dom::appendChild(card2, hintText("Бажані значення — зберігаються, але автоматичне видалення застарілих даних "
                                      "(cron) наразі не реалізоване."));
    val grid2 = dom::createEl("div", "settings-field-grid");
    const std::vector<std::string> retOpts = {"30 днів", "90 днів", "180 днів", "365 днів", "Не видаляти"};
    dom::appendChild(grid2, selectField("Пости", g_form.retentionPosts, retOpts, [](std::string v) {
                          g_form.retentionPosts = v;
                          render();
                      }));
    dom::appendChild(grid2, selectField("Коментарі", g_form.retentionComments, retOpts, [](std::string v) {
                          g_form.retentionComments = v;
                          render();
                      }));
    dom::appendChild(grid2, selectField("Медіафайли", g_form.retentionMedia, retOpts, [](std::string v) {
                          g_form.retentionMedia = v;
                          render();
                      }));
    dom::appendChild(grid2, selectField("Логи системи", g_form.retentionLogs,
                                         {"7 днів", "30 днів", "90 днів", "Не видаляти"}, [](std::string v) {
                                             g_form.retentionLogs = v;
                                             render();
                                         }));
    dom::appendChild(card2, grid2);
    dom::appendChild(container, card2);

    val card3 = cardBegin("Безпека та доступ");
    val notice = dom::createEl("div", "settings-notice");
    dom::appendChild(notice, dom::icon("shield", 18));
    val noticeText = dom::createEl("div");
    dom::setText(noticeText, "Не реалізовано. Вхід в ARGUS зараз — локальний флаг у браузері без перевірки пароля чи "
                              "зовнішнього провайдера, тож 2FA/IP-обмеження/SSO/сесії нема з чим пов'язати. Реальна "
                              "автентифікація — окрема, велика задача.");
    dom::appendChild(notice, noticeText);
    dom::appendChild(card3, notice);
    dom::appendChild(container, card3);

    val twoCol = dom::createEl("div", "settings-two-col");

    val card4 = cardBegin("Експорт та резервне копіювання");
    val btnRow = dom::createEl("div", "settings-btn-row");
    val exportBtn = dom::createEl("button", "btn btn--secondary");
    dom::appendChild(exportBtn, dom::icon("file-down", 14));
    dom::appendText(exportBtn, " Експорт налаштувань");
    dom::on(exportBtn, "click", [](val) { exportSettingsJson(); });
    dom::appendChild(btnRow, exportBtn);

    val importLabel = dom::createEl("label", "btn btn--secondary");
    dom::appendChild(importLabel, dom::icon("file-up", 14));
    dom::appendText(importLabel, " Імпорт налаштувань");
    val fileInput = dom::createEl("input");
    dom::setAttr(fileInput, "type", "file");
    dom::setAttr(fileInput, "accept", "application/json");
    dom::setStyle(fileInput, "display", "none");
    dom::on(fileInput, "change", [](val) {
        toast::show("Імпорт файлів налаштувань поки не реалізовано в цій демо-версії", toast::Kind::Info);
    });
    dom::appendChild(importLabel, fileInput);
    dom::appendChild(btnRow, importLabel);
    dom::appendChild(card4, btnRow);

    val backupBlock = dom::createEl("div");
    dom::setStyle(backupBlock, "margin-top", "18px");
    val backupTop = dom::createEl("div");
    dom::setStyle(backupTop, "display", "flex");
    dom::setStyle(backupTop, "align-items", "center");
    dom::setStyle(backupTop, "justify-content", "space-between");
    val backupLabel = dom::createEl("div");
    dom::setStyle(backupLabel, "font-size", "13.5px");
    dom::setStyle(backupLabel, "color", "var(--text-secondary)");
    dom::setText(backupLabel, "Автоматичне резервне копіювання");
    dom::appendChild(backupTop, backupLabel);
    dom::appendChild(backupTop, switchButton(g_form.autoBackupEnabled, [](bool v) {
                          g_form.autoBackupEnabled = v;
                          render();
                      }));
    dom::appendChild(backupBlock, backupTop);
    val backupHint = dom::createEl("div", "settings-switch-row__hint");
    dom::setStyle(backupHint, "margin-top", "4px");
    dom::setText(backupHint, "Лише прапорець-намір — щоденний cron для авто-бекапу ще не реалізовано. Кнопка нижче "
                              "створює демонстраційну копію зараз.");
    dom::appendChild(backupBlock, backupHint);
    dom::appendChild(card4, backupBlock);

    val backupNowBtn = dom::createEl("button", "btn btn--secondary");
    dom::setStyle(backupNowBtn, "margin-top", "14px");
    dom::setStyle(backupNowBtn, "width", "100%");
    dom::setStyle(backupNowBtn, "justify-content", "center");
    dom::appendChild(backupNowBtn, dom::icon("file-down", 14));
    dom::appendText(backupNowBtn, " Створити резервну копію зараз");
    dom::on(backupNowBtn, "click", [](val) {
        exportSettingsJson();
        toast::show("Резервну копію створено (демонстраційний режим)", toast::Kind::Success);
    });
    dom::appendChild(card4, backupNowBtn);
    dom::appendChild(twoCol, card4);

    val card5 = cardBegin("Скидання налаштувань");
    val resetText = dom::createEl("p");
    dom::setStyle(resetText, "font-size", "13.5px");
    dom::setStyle(resetText, "color", "var(--text-muted)");
    dom::setText(resetText, "Повернути всі налаштування до значень за замовчуванням.");
    dom::appendChild(card5, resetText);
    val resetAllBtn = dom::createEl("button", "settings-danger-btn");
    dom::setStyle(resetAllBtn, "margin-top", "14px");
    dom::appendChild(resetAllBtn, dom::icon("rotate-ccw", 14));
    dom::appendText(resetAllBtn, " Скинути всі налаштування");
    dom::on(resetAllBtn, "click", [](val) {
        components::confirmDialog({.title = "Скинути налаштування?",
                                    .message = "Скинути всі налаштування до стандартних значень?",
                                    .confirmLabel = "Так, скинути",
                                    .danger = true},
                                   []() {
                                       g_form = g_defaultGeneral;
                                       g_loadedForm = g_form;
                                       toast::show("Налаштування скинуто", toast::Kind::Success);
                                       render();
                                   });
    });
    dom::appendChild(card5, resetAllBtn);
    dom::appendChild(twoCol, card5);
    dom::appendChild(container, twoCol);
}

// ---------------------------------------------------------- "Джерела та парсинг"

val renderParsingCard()
{
    const bool dirty = !(g_parsingForm == g_parsingLoaded);
    val action = val::undefined();
    if (dirty)
    {
        val saveBtn = dom::createEl("button", "btn btn--primary btn--sm");
        dom::setText(saveBtn, "Зберегти");
        dom::on(saveBtn, "click", [](val) {
            g_parsingLoaded = g_parsingForm;
            toast::show("Налаштування парсингу збережено (демонстраційний режим)", toast::Kind::Success);
            render();
        });
        action = saveBtn;
    }
    val card = cardBegin("Налаштування парсингу", action);
    dom::appendChild(card, hintText("Бажані значення — зберігаються реально, але колектори поки читають власні "
                                     "жорстко задані таймаути/concurrency, а не цей рядок."));
    val grid = dom::createEl("div", "settings-field-grid");
    dom::appendChild(grid, selectField("Інтервал перевірки джерел", g_parsingForm.checkInterval,
                                        {"5 хвилин", "15 хвилин", "30 хвилин", "60 хвилин"}, [](std::string v) {
                                            g_parsingForm.checkInterval = v;
                                            render();
                                        }));
    dom::appendChild(grid, selectField("Таймаут запиту", g_parsingForm.requestTimeout,
                                        {"15 секунд", "30 секунд", "60 секунд"}, [](std::string v) {
                                            g_parsingForm.requestTimeout = v;
                                            render();
                                        }));
    dom::appendChild(grid, selectField("Макс. кількість одночасних запитів", g_parsingForm.maxConcurrent,
                                        {"10", "25", "50", "100"}, [](std::string v) {
                                            g_parsingForm.maxConcurrent = v;
                                            render();
                                        }));
    dom::appendChild(grid, selectField("Повтор при помилці", g_parsingForm.retryAttempts,
                                        {"0 спроб", "1 спроба", "3 спроби", "5 спроб"}, [](std::string v) {
                                            g_parsingForm.retryAttempts = v;
                                            render();
                                        }));
    dom::appendChild(card, grid);

    val switches = dom::createEl("div", "settings-switch-grid");
    dom::appendChild(switches, switchRow("Парсити повний текст постів", "", g_parsingForm.parseFullText,
                                          [](bool v) {
                                              g_parsingForm.parseFullText = v;
                                              render();
                                          }));
    dom::appendChild(switches, switchRow("Парсити коментарі за замовчуванням", "", g_parsingForm.parseCommentsByDefault,
                                          [](bool v) {
                                              g_parsingForm.parseCommentsByDefault = v;
                                              render();
                                          }));
    dom::appendChild(switches, switchRow("Зберігати видалені пости (soft delete)", "", g_parsingForm.keepDeletedPosts,
                                          [](bool v) {
                                              g_parsingForm.keepDeletedPosts = v;
                                              render();
                                          }));
    dom::appendChild(switches, switchRow("Використовувати проксі", "", g_parsingForm.useProxy, [](bool v) {
                          g_parsingForm.useProxy = v;
                          render();
                      }));
    dom::appendChild(card, switches);
    return card;
}

void renderSourcesTab(val container)
{
    val card = cardBegin("Колектори даних");
    if (g_collectors.empty())
    {
        dom::appendChild(card, emptyBox("Дані відсутні — потрібен прямий доступ до Postgres (локальний "
                                         "collector-скрипт ще не запускав жодного циклу збору)"));
    }
    else
    {
        dom::appendChild(card, tableWrap({{"Платформа", false}, {"Статус", false}, {"Останній запуск", false},
                                           {"Успішних / всього", true}},
                                          [](val tbody) {
                                              for (const auto &p : g_collectors)
                                              {
                                                  val tr = dom::createEl("tr");
                                                  const std::string status =
                                                      p.failed == 0 ? "ok" : (p.ok > p.failed ? "warn" : "err");
                                                  val nameCell = dom::createEl("td");
                                                  val nameWrap = dom::createEl("div");
                                                  dom::setStyle(nameWrap, "display", "flex");
                                                  dom::setStyle(nameWrap, "align-items", "center");
                                                  dom::setStyle(nameWrap, "gap", "8px");
                                                  dom::appendChild(nameWrap, dom::icon("square", 14));
                                                  val nameText = dom::createEl("span");
                                                  dom::setStyle(nameText, "font-weight", "500");
                                                  dom::setStyle(nameText, "color", "var(--text-primary)");
                                                  dom::setText(nameText, p.platform + "  (" + p.origin + ")");
                                                  dom::appendChild(nameWrap, nameText);
                                                  dom::appendChild(nameCell, nameWrap);
                                                  dom::appendChild(tr, nameCell);

                                                  val statusCell = dom::createEl("td");
                                                  val statusWrap = dom::createEl("div");
                                                  dom::setStyle(statusWrap, "display", "flex");
                                                  dom::setStyle(statusWrap, "align-items", "center");
                                                  dom::setStyle(statusWrap, "gap", "6px");
                                                  dom::appendChild(statusWrap, statusDot(status));
                                                  val statusText = dom::createEl("span");
                                                  dom::setText(statusText, status == "ok" ? "Online"
                                                                            : status == "warn" ? "Warning"
                                                                                                : "Offline");
                                                  dom::appendChild(statusWrap, statusText);
                                                  dom::appendChild(statusCell, statusWrap);
                                                  dom::appendChild(tr, statusCell);

                                                  dom::appendChild(tr, td(formatWhen(p.lastRunAt)));
                                                  dom::appendChild(tr, td(std::to_string(p.ok) + " / " +
                                                                              std::to_string(p.ok + p.failed + p.partial),
                                                                          true));
                                                  dom::appendChild(tbody, tr);
                                              }
                                          }));
    }
    dom::appendChild(container, card);

    dom::appendChild(container, renderParsingCard());

    val secretsCard = cardBegin("Секрети колекторів");
    dom::appendChild(secretsCard, hintText("Значення секретів ніколи не показуються в UI — лише те, чи вони "
                                            "встановлені."));
    val secretsGrid = dom::createEl("div", "settings-tile-grid");
    auto addSecret = [&](const std::string &name, bool configured, const std::string &detail) {
        val tile = dom::createEl("div", "settings-tile");
        val left = dom::createEl("div");
        val nameEl = dom::createEl("div", "settings-tile__name");
        dom::setText(nameEl, name);
        dom::appendChild(left, nameEl);
        if (!detail.empty())
        {
            val detailEl = dom::createEl("div", "settings-switch-row__hint");
            dom::setStyle(detailEl, "margin-top", "2px");
            dom::setText(detailEl, detail);
            dom::appendChild(left, detailEl);
        }
        dom::appendChild(tile, left);
        val statusWrap = dom::createEl("div");
        dom::setStyle(statusWrap, "display", "flex");
        dom::setStyle(statusWrap, "align-items", "center");
        dom::setStyle(statusWrap, "gap", "6px");
        dom::appendChild(statusWrap, statusDot(configured ? "ok" : "err"));
        val statusText = dom::createEl("span");
        dom::setStyle(statusText, "font-size", "12px");
        dom::setText(statusText, configured ? "Налаштовано" : "Не налаштовано");
        dom::appendChild(statusWrap, statusText);
        dom::appendChild(tile, statusWrap);
        dom::appendChild(secretsGrid, tile);
    };
    addSecret("Reddit (OAuth / cookie)", g_secretRedditConfigured, g_secretRedditDetail);
    addSecret("VK Token", g_secretVkConfigured, g_secretVkDetail);
    dom::appendChild(secretsCard, secretsGrid);
    dom::appendChild(container, secretsCard);
}

// ------------------------------------------------------------- "Сповіщення"

void renderNotificationsTab(val container)
{
    val card = cardBegin("Канали сповіщень");
    dom::appendChild(card, hintText("Тестове надсилання — на сторінці «Сповіщення», для кожного правила окремо."));
    val grid = dom::createEl("div", "settings-tile-grid");
    for (const auto &ch : g_channels)
    {
        val tile = dom::createEl("div", "settings-tile");
        val left = dom::createEl("div", "settings-tile__left");
        val iconBox = dom::createEl("div", "settings-tile__icon");
        dom::appendChild(iconBox, dom::icon(ch.icon.empty() ? "bell" : ch.icon, 16));
        dom::appendChild(left, iconBox);
        val texts = dom::createEl("div");
        val nameEl = dom::createEl("div", "settings-tile__name");
        dom::setText(nameEl, ch.name);
        dom::appendChild(texts, nameEl);
        val statusEl = dom::createEl("div", "settings-tile__status");
        dom::appendChild(statusEl, statusDot(ch.configured ? "ok" : "err"));
        val statusText = dom::createEl("span");
        dom::setText(statusText, ch.configured ? (ch.detail.empty() ? "Налаштовано" : ch.detail) : "Не налаштовано");
        dom::appendChild(statusEl, statusText);
        dom::appendChild(texts, statusEl);
        dom::appendChild(left, texts);
        dom::appendChild(tile, left);
        dom::appendChild(grid, tile);
    }
    dom::appendChild(card, grid);
    dom::appendChild(container, card);
}

// ---------------------------------------------------------- "Користувачі"

void renderUsersTab(val container)
{
    val addBtn = dom::createEl("button");
    dom::setStyle(addBtn, "background", "none");
    dom::setStyle(addBtn, "border", "none");
    dom::setStyle(addBtn, "color", "var(--blue-600)");
    dom::setStyle(addBtn, "font-size", "13.5px");
    dom::setStyle(addBtn, "font-weight", "500");
    dom::setText(addBtn, "+ Додати користувача");
    dom::on(addBtn, "click", [](val) { toast::showComingSoon(); });

    val card = cardBegin("Користувачі", addBtn);
    if (g_users.empty())
    {
        dom::appendChild(card, emptyBox("Користувачів ще немає"));
    }
    else
    {
        dom::appendChild(card, tableWrap({{"Користувач", false}, {"Створено", false}, {"Статус", false},
                                           {"Активний", true}},
                                          [](val tbody) {
                                              for (const auto &u : g_users)
                                              {
                                                  const std::string name = u.displayName.empty() ? u.email : u.displayName;
                                                  const std::string initials = wordInitials(name);

                                                  val tr = dom::createEl("tr");
                                                  val userCell = dom::createEl("td");
                                                  val row = dom::createEl("div", "settings-user-row");
                                                  val avatar = dom::createEl("div", "settings-avatar");
                                                  dom::setText(avatar, initials);
                                                  dom::appendChild(row, avatar);
                                                  val texts = dom::createEl("div");
                                                  val nameEl = dom::createEl("div");
                                                  dom::setStyle(nameEl, "font-weight", "500");
                                                  dom::setStyle(nameEl, "color", "var(--text-primary)");
                                                  dom::setText(nameEl, name);
                                                  dom::appendChild(texts, nameEl);
                                                  val emailEl = dom::createEl("div");
                                                  dom::setStyle(emailEl, "font-size", "11.5px");
                                                  dom::setStyle(emailEl, "color", "var(--text-muted)");
                                                  dom::setText(emailEl, u.email);
                                                  dom::appendChild(texts, emailEl);
                                                  dom::appendChild(row, texts);
                                                  dom::appendChild(userCell, row);
                                                  dom::appendChild(tr, userCell);

                                                  dom::appendChild(tr, td(formatDateTimeFull(u.createdAt).substr(0, 10)));

                                                  val statusCell = dom::createEl("td");
                                                  val statusWrap = dom::createEl("div");
                                                  dom::setStyle(statusWrap, "display", "flex");
                                                  dom::setStyle(statusWrap, "align-items", "center");
                                                  dom::setStyle(statusWrap, "gap", "6px");
                                                  dom::appendChild(statusWrap, statusDot(u.isActive ? "ok" : "err"));
                                                  val statusText = dom::createEl("span");
                                                  dom::setText(statusText, u.isActive ? "Активний" : "Вимкнений");
                                                  dom::appendChild(statusWrap, statusText);
                                                  dom::appendChild(statusCell, statusWrap);
                                                  dom::appendChild(tr, statusCell);

                                                  val toggleCell = dom::createEl("td");
                                                  dom::setStyle(toggleCell, "text-align", "right");
                                                  val toggle = switchButton(u.isActive, [id = u.id](bool) {
                                                      for (auto &uu : g_users)
                                                          if (uu.id == id) uu.isActive = !uu.isActive;
                                                      toast::show("Статус користувача змінено (демонстраційний режим)",
                                                                  toast::Kind::Success);
                                                      render();
                                                  });
                                                  dom::appendChild(toggleCell, toggle);
                                                  dom::appendChild(tr, toggleCell);
                                                  dom::appendChild(tbody, tr);
                                              }
                                          }));
    }
    dom::appendChild(container, card);

    val rolesCard = cardBegin("Ролі, права та зовнішня автентифікація");
    val notice = dom::createEl("div", "settings-notice");
    dom::appendChild(notice, dom::icon("shield", 18));
    val noticeText = dom::createEl("div");
    dom::setText(noticeText, "Не реалізовано. Вхід в ARGUS зараз — локальний флаг у браузері (localStorage), без "
                              "перевірки пароля чи зовнішнього провайдера — тож немає системи ролей/прав і немає з "
                              "чим інтегрувати LDAP/OAuth/SAML/SSO.");
    dom::appendChild(notice, noticeText);
    dom::appendChild(rolesCard, notice);
    dom::appendChild(container, rolesCard);
}

// -------------------------------------------------------------- "Інтеграції"

void renderIntegrationsTab(val container)
{
    val card = cardBegin("Інфраструктура");
    val grid = dom::createEl("div", "settings-tile-grid");
    for (const auto &it : g_infra)
    {
        val tile = dom::createEl("div", "settings-tile");
        val left = dom::createEl("div", "settings-tile__left");
        val iconBox = dom::createEl("div", "settings-tile__icon");
        dom::appendChild(iconBox, dom::icon("archive", 16));
        dom::appendChild(left, iconBox);
        val texts = dom::createEl("div");
        val nameEl = dom::createEl("div", "settings-tile__name");
        dom::setText(nameEl, it.name);
        dom::appendChild(texts, nameEl);
        val statusEl = dom::createEl("div", "settings-tile__status");
        dom::appendChild(statusEl, statusDot(it.available ? "ok" : "err"));
        val statusText = dom::createEl("span");
        dom::setText(statusText, it.available ? (it.detail.empty() ? "Доступний" : it.detail) : "Недоступний");
        dom::appendChild(statusEl, statusText);
        dom::appendChild(texts, statusEl);
        dom::appendChild(left, texts);
        dom::appendChild(tile, left);
        dom::appendChild(grid, tile);
    }
    dom::appendChild(card, grid);
    dom::appendChild(container, card);

    val aiCard = cardBegin("Конфігурація AI");
    dom::appendChild(aiCard, hintText("Реальні env-змінні деплою — не редагується тут."));
    dom::appendChild(aiCard, row2("Провайдер", g_aiProvider.empty() ? "—" : g_aiProvider));
    dom::appendChild(aiCard, row2("Модель", g_aiModel.empty() ? "—" : g_aiModel));
    dom::appendChild(aiCard, row2("Gateway URL", g_aiGatewayUrl.empty() ? "—" : g_aiGatewayUrl));
    val enabledRow = dom::createEl("div", "settings-row");
    val enabledLabel = dom::createEl("span", "settings-row__label");
    dom::setText(enabledLabel, "Увімкнено");
    dom::appendChild(enabledRow, enabledLabel);
    val enabledVal = dom::createEl("span", "settings-row__value");
    dom::setStyle(enabledVal, "display", "flex");
    dom::setStyle(enabledVal, "align-items", "center");
    dom::setStyle(enabledVal, "gap", "6px");
    dom::appendChild(enabledVal, statusDot(g_aiEnabled ? "ok" : "err"));
    val enabledText = dom::createEl("span");
    dom::setText(enabledText, g_aiEnabled ? "Так" : "Ні");
    dom::appendChild(enabledVal, enabledText);
    dom::appendChild(enabledRow, enabledVal);
    dom::appendChild(aiCard, enabledRow);
    dom::appendChild(container, aiCard);
}

// ------------------------------------------------------------------ "Система"

void renderSystemTab(val container)
{
    val card = cardBegin("Стан колекторів за платформами");
    if (g_collectors.empty())
    {
        dom::appendChild(card, emptyBox("Дані відсутні"));
    }
    else
    {
        dom::appendChild(card, tableWrap({{"Платформа", false}, {"Стан", false}, {"Останній запуск", false},
                                           {"Успішних / всього запусків", true}},
                                          [](val tbody) {
                                              for (const auto &p : g_collectors)
                                              {
                                                  const std::string status =
                                                      p.failed == 0 ? "ok" : (p.ok > p.failed ? "warn" : "err");
                                                  val tr = dom::createEl("tr");
                                                  dom::appendChild(tr, td(p.platform + " (" + p.origin + ")", false, true));
                                                  val statusCell = dom::createEl("td");
                                                  val statusWrap = dom::createEl("div");
                                                  dom::setStyle(statusWrap, "display", "flex");
                                                  dom::setStyle(statusWrap, "align-items", "center");
                                                  dom::setStyle(statusWrap, "gap", "6px");
                                                  dom::appendChild(statusWrap, statusDot(status));
                                                  val statusText = dom::createEl("span");
                                                  dom::setText(statusText, status);
                                                  dom::appendChild(statusWrap, statusText);
                                                  dom::appendChild(statusCell, statusWrap);
                                                  dom::appendChild(tr, statusCell);
                                                  dom::appendChild(tr, td(formatWhen(p.lastRunAt)));
                                                  dom::appendChild(tr, td(std::to_string(p.ok) + " / " +
                                                                              std::to_string(p.ok + p.failed + p.partial),
                                                                          true));
                                                  dom::appendChild(tbody, tr);
                                              }
                                          }));
    }
    dom::appendChild(container, card);

    val schedCard = cardBegin("Near-real-time розклад джерел");
    if (g_schedPlatforms.empty())
    {
        dom::appendChild(schedCard, emptyBox("Недоступно в цьому середовищі (потрібен прямий доступ до Postgres)"));
    }
    else
    {
        dom::appendChild(schedCard, tableWrap({{"Платформа", false}, {"Джерел", true}, {"Active", true},
                                                {"Delayed", true}, {"Cooldown", true}, {"Failing", true},
                                                {"Інтервал", true}, {"Затримка", true}, {"Останній пост", false},
                                                {"Остання перевірка", false}},
                                               [](val tbody) {
                                                   for (const auto &p : g_schedPlatforms)
                                                   {
                                                       val tr = dom::createEl("tr");
                                                       dom::appendChild(tr, td(p.platform + " (" + p.origin + ")", false, true));
                                                       dom::appendChild(tr, td(std::to_string(p.sourceCount), true));
                                                       dom::appendChild(tr, td(std::to_string(p.activeCount), true));
                                                       dom::appendChild(tr, td(std::to_string(p.delayedCount), true));
                                                       dom::appendChild(tr, td(std::to_string(p.cooldownCount), true));
                                                       dom::appendChild(tr, td(std::to_string(p.failingCount), true));
                                                       dom::appendChild(tr, td(formatDuration(p.avgPollIntervalSeconds), true));
                                                       dom::appendChild(tr, td(formatDuration(p.avgLatencySeconds), true));
                                                       dom::appendChild(tr, td(formatWhen(p.lastPostAt)));
                                                       dom::appendChild(tr, td(formatWhen(p.lastCheckedAt)));
                                                       dom::appendChild(tbody, tr);
                                                   }
                                               }));
        if (!g_laggingSources.empty())
        {
            val laggingTitle = dom::createEl("div");
            dom::setStyle(laggingTitle, "margin", "16px 0 8px");
            dom::setStyle(laggingTitle, "font-size", "11px");
            dom::setStyle(laggingTitle, "font-weight", "500");
            dom::setStyle(laggingTitle, "text-transform", "uppercase");
            dom::setStyle(laggingTitle, "color", "var(--text-muted)");
            dom::setText(laggingTitle, "Топ джерел, які відстають");
            dom::appendChild(schedCard, laggingTitle);
            dom::appendChild(schedCard, tableWrap({{"Джерело", false}, {"Платформа", false}, {"Прострочено на", true},
                                                    {"Останній пост", false}, {"Помилок поспіль", true}},
                                                   [](val tbody) {
                                                       for (const auto &s : g_laggingSources)
                                                       {
                                                           val tr = dom::createEl("tr");
                                                           dom::appendChild(tr, td(s.name, false, true));
                                                           dom::appendChild(tr, td(s.platform + " (" + s.origin + ")"));
                                                           dom::appendChild(tr, td(formatDuration(s.overdueSeconds), true));
                                                           dom::appendChild(tr, td(formatWhen(s.lastPostAt)));
                                                           dom::appendChild(tr, td(std::to_string(s.consecutiveFailures), true));
                                                           dom::appendChild(tbody, tr);
                                                       }
                                                   }));
        }
    }
    dom::appendChild(container, schedCard);

    val healthCard = cardBegin("Health Check");
    val healthGrid = dom::createEl("div", "settings-tile-grid");
    dom::setStyle(healthGrid, "grid-template-columns", "repeat(2, 1fr)");
    for (const auto &it : g_infra)
    {
        val tile = dom::createEl("div");
        dom::setStyle(tile, "display", "flex");
        dom::setStyle(tile, "align-items", "center");
        dom::setStyle(tile, "gap", "8px");
        dom::setStyle(tile, "border-radius", "var(--radius-xl)");
        dom::setStyle(tile, "border", "1px solid var(--card-border-alt)");
        dom::setStyle(tile, "padding", "10px 12px");
        val icon = dom::icon(it.available ? "check-circle-2" : "x-circle", 16);
        dom::setStyle(icon, "color", it.available ? "var(--emerald-600)" : "var(--red-600)");
        dom::appendChild(tile, icon);
        val label = dom::createEl("span");
        dom::setStyle(label, "font-size", "13px");
        dom::setText(label, it.name);
        dom::appendChild(tile, label);
        dom::appendChild(healthGrid, tile);
    }
    dom::appendChild(healthCard, healthGrid);
    dom::appendChild(container, healthCard);

    val auditCard = cardBegin("Журнал аудиту");
    if (g_auditLog.empty())
    {
        dom::appendChild(auditCard, emptyBox("Записів ще немає"));
    }
    else
    {
        val list = dom::createEl("div");
        for (const auto &e : g_auditLog)
        {
            val entry = dom::createEl("div", "settings-log-row");
            val avatar = dom::createEl("div", "settings-avatar");
            dom::setStyle(avatar, "width", "30px");
            dom::setStyle(avatar, "height", "30px");
            dom::appendChild(avatar, dom::icon("user", 14));
            dom::appendChild(entry, avatar);
            val texts = dom::createEl("div");
            dom::setStyle(texts, "min-width", "0");
            dom::setStyle(texts, "flex", "1");
            val line = dom::createEl("div", "settings-log-row__action");
            std::string text = (e.actor.empty() ? "system" : e.actor) + " · " + e.action;
            if (!e.entityId.empty()) text += " (" + e.entityType + ": " + e.entityId.substr(0, 8) + ")";
            dom::setText(line, text);
            dom::appendChild(texts, line);
            val time = dom::createEl("div", "settings-log-row__time");
            dom::setText(time, formatDateTimeFull(e.createdAt));
            dom::appendChild(texts, time);
            dom::appendChild(entry, texts);
            dom::appendChild(list, entry);
        }
        dom::appendChild(auditCard, list);
    }
    dom::appendChild(container, auditCard);
}

// ---------------------------------------------------------------- right rail

val systemInfoCard()
{
    val card = cardBegin("Інформація про систему");
    dom::appendChild(card, row2("Середовище", "development"));
    dom::appendChild(card, row2("Платформа", "Localhost (Drogon)"));
    val btn = dom::createEl("button", "btn btn--ghost");
    dom::setStyle(btn, "margin-top", "14px");
    dom::setStyle(btn, "width", "100%");
    dom::setStyle(btn, "justify-content", "center");
    dom::appendChild(btn, dom::icon("refresh-cw", 14));
    dom::appendText(btn, " Перевірити стан системи");
    dom::on(btn, "click", [](val) {
        long ok = 0;
        for (const auto &it : g_infra)
            if (it.available) ++ok;
        toast::show("Доступно " + std::to_string(ok) + " з " + std::to_string(g_infra.size()) + " сервісів",
                    ok == static_cast<long>(g_infra.size()) ? toast::Kind::Success : toast::Kind::Info);
    });
    dom::appendChild(card, btn);
    return card;
}

val systemStatusCard()
{
    val card = cardBegin("Стан системи");
    for (const auto &name : {"PostgreSQL", "Redis", "Kafka", "OpenSearch"})
    {
        bool available = false;
        for (const auto &it : g_infra)
            if (it.name == std::string(name)) available = it.available;
        val r = dom::createEl("div", "settings-row");
        val l = dom::createEl("span", "settings-row__label");
        dom::setText(l, std::string(name) == "PostgreSQL" ? "База даних" : name);
        dom::appendChild(r, l);
        val v = dom::createEl("span");
        dom::setStyle(v, "display", "flex");
        dom::setStyle(v, "align-items", "center");
        dom::setStyle(v, "gap", "6px");
        dom::setStyle(v, "font-size", "12px");
        dom::setStyle(v, "font-weight", "500");
        val vt = dom::createEl("span");
        dom::setText(vt, available ? "Підключено" : "Недоступно");
        dom::appendChild(v, vt);
        dom::appendChild(v, statusDot(available ? "ok" : "err"));
        dom::appendChild(r, v);
        dom::appendChild(card, r);
    }
    if (!g_collectors.empty())
    {
        long ok = 0;
        for (const auto &c : g_collectors)
            if (c.failed == 0) ++ok;
        val r = dom::createEl("div", "settings-row");
        val l = dom::createEl("span", "settings-row__label");
        dom::setText(l, "Колектори (без збоїв)");
        dom::appendChild(r, l);
        val v = dom::createEl("span");
        dom::setStyle(v, "display", "flex");
        dom::setStyle(v, "align-items", "center");
        dom::setStyle(v, "gap", "6px");
        dom::setStyle(v, "font-size", "12px");
        dom::setStyle(v, "font-weight", "500");
        val vt = dom::createEl("span");
        dom::setText(vt, std::to_string(ok) + "/" + std::to_string(g_collectors.size()));
        dom::appendChild(v, vt);
        dom::appendChild(v, statusDot(ok == static_cast<long>(g_collectors.size()) ? "ok" : "warn"));
        dom::appendChild(r, v);
        dom::appendChild(card, r);
    }
    return card;
}

val cacheCard()
{
    val card = cardBegin("Керування кешем");
    dom::appendChild(card, row2("Останнє очищення", g_cacheLastClearedAt.empty() ? "—" : formatDateTimeFull(g_cacheLastClearedAt)));
    val btn = dom::createEl("button", "btn btn--ghost");
    dom::setStyle(btn, "margin-top", "14px");
    dom::setStyle(btn, "width", "100%");
    dom::setStyle(btn, "justify-content", "center");
    dom::appendChild(btn, dom::icon("trash-2", 14));
    dom::appendText(btn, g_clearingCache ? " Очищення..." : " Очистити кеш");
    if (g_clearingCache) dom::setAttr(btn, "disabled", "true");
    dom::on(btn, "click", [](val) {
        if (g_clearingCache) return;
        g_clearingCache = true;
        render();
        auto *epochBox = new int(EventBridge::instance().epoch());
        emscripten_set_timeout(
            [](void *userData) {
                auto *box = static_cast<int *>(userData);
                const int myEpoch = *box;
                delete box;
                if (EventBridge::instance().epoch() != myEpoch) return;
                g_clearingCache = false;
                val d = val::global("Date").new_();
                g_cacheLastClearedAt = d.call<std::string>("toISOString");
                toast::show("Кеш очищено (демонстраційний режим)", toast::Kind::Success);
                render();
            },
            400, epochBox);
    });
    dom::appendChild(card, btn);
    return card;
}

val systemLogsCard()
{
    val card = cardBegin("Системні логи");
    if (g_systemLogs.empty())
    {
        val empty = dom::createEl("div");
        dom::setStyle(empty, "font-size", "13px");
        dom::setStyle(empty, "color", "var(--text-muted)");
        dom::setText(empty, "Записів поки немає.");
        dom::appendChild(card, empty);
    }
    else
    {
        const size_t limit = g_systemLogsExpanded ? g_systemLogs.size() : std::min<size_t>(5, g_systemLogs.size());
        for (size_t i = 0; i < limit; ++i)
        {
            const auto &l = g_systemLogs[i];
            val entry = dom::createEl("div", "settings-log-row");
            std::string color = "var(--emerald-500)";
            if (l.action.find("delete") != std::string::npos) color = "var(--red-600)";
            else if (l.action.find("update") != std::string::npos || l.action.find("reset") != std::string::npos)
                color = "var(--amber-500)";
            val dot = dom::createEl("span", "settings-log-row__dot");
            dom::setStyle(dot, "background", color);
            dom::appendChild(entry, dot);
            val texts = dom::createEl("div");
            dom::setStyle(texts, "min-width", "0");
            dom::setStyle(texts, "flex", "1");
            val time = dom::createEl("div", "settings-log-row__time");
            dom::setText(time, formatDateTimeFull(l.createdAt));
            dom::appendChild(texts, time);
            val action = dom::createEl("div", "settings-log-row__action");
            std::string text = l.action;
            if (!l.entityId.empty()) text += " · " + l.entityType + ":" + l.entityId.substr(0, 8);
            dom::setText(action, text);
            dom::appendChild(texts, action);
            dom::appendChild(entry, texts);
            dom::appendChild(card, entry);
        }
    }
    val toggleBtn = dom::createEl("button", "btn btn--ghost");
    dom::setStyle(toggleBtn, "margin-top", "10px");
    dom::setStyle(toggleBtn, "width", "100%");
    dom::setStyle(toggleBtn, "justify-content", "center");
    dom::setText(toggleBtn, g_systemLogsExpanded ? "Згорнути" : "Переглянути всі логи");
    dom::on(toggleBtn, "click", [](val) {
        g_systemLogsExpanded = !g_systemLogsExpanded;
        render();
    });
    dom::appendChild(card, toggleBtn);
    return card;
}

// --------------------------------------------------------------------- main

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "settings-header");
    val left = dom::createEl("div");
    dom::setStyle(left, "display", "flex");
    dom::setStyle(left, "align-items", "flex-start");
    dom::setStyle(left, "gap", "12px");
    val iconBox = dom::createEl("div", "settings-header__icon");
    dom::appendChild(iconBox, dom::icon("settings", 22));
    dom::appendChild(left, iconBox);
    val titleBlock = dom::createEl("div");
    val titleEl = dom::createEl("h1", "settings-header__title");
    dom::setText(titleEl, "Налаштування");
    dom::appendChild(titleBlock, titleEl);
    val subtitleEl = dom::createEl("p", "settings-header__subtitle");
    dom::setText(subtitleEl, "Керування системою, інтеграціями та особистими параметрами");
    dom::appendChild(titleBlock, subtitleEl);
    dom::appendChild(left, titleBlock);
    dom::appendChild(header, left);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження налаштувань..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main, components::errorState("Не вдалося завантажити налаштування", "Перевірте, що сервер запущений"));
        return;
    }

    val tabsBar = dom::createEl("div", "tabs tabs--spaced");
    dom::setStyle(tabsBar, "margin-top", "18px");
    const std::vector<std::pair<std::string, std::string>> tabs = {
        {"general", "Загальні"},           {"sources", "Джерела та парсинг"}, {"notifications", "Сповіщення"},
        {"users", "Користувачі та доступ"}, {"integrations", "Інтеграції"},    {"system", "Система"},
    };
    for (const auto &t : tabs)
    {
        val tab = dom::createEl("button", std::string("tabs__item") + (g_tab == t.first ? " tabs__item--active" : ""));
        dom::setText(tab, t.second);
        dom::on(tab, "click", [key = t.first](val) {
            g_tab = key;
            render();
        });
        dom::appendChild(tabsBar, tab);
    }
    dom::appendChild(g_main, tabsBar);

    val layout = dom::createEl("div", "settings-layout");
    dom::setStyle(layout, "margin-top", "18px");
    val main = dom::createEl("div", "settings-main");
    if (g_tab == "general") renderGeneralTab(main);
    else if (g_tab == "sources") renderSourcesTab(main);
    else if (g_tab == "notifications") renderNotificationsTab(main);
    else if (g_tab == "users") renderUsersTab(main);
    else if (g_tab == "integrations") renderIntegrationsTab(main);
    else renderSystemTab(main);
    dom::appendChild(layout, main);

    val rail = dom::createEl("div", "settings-rail");
    dom::appendChild(rail, systemInfoCard());
    dom::appendChild(rail, systemStatusCard());
    dom::appendChild(rail, cacheCard());
    dom::appendChild(rail, systemLogsCard());
    dom::appendChild(layout, rail);
    dom::appendChild(g_main, layout);

    const bool dirty = !(g_form == g_loadedForm);
    val saveBar = dom::createEl("div", "settings-savebar");
    dom::setStyle(saveBar, "margin-top", "20px");
    val status = dom::createEl("div", std::string("settings-savebar__status") + (dirty ? " settings-savebar__status--dirty" : ""));
    dom::setText(status, dirty ? "Є незбережені зміни" : "Усі зміни синхронізовані");
    dom::appendChild(saveBar, status);
    val actions = dom::createEl("div", "settings-savebar__actions");
    val resetBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(resetBtn, "Відновити стандартні");
    dom::on(resetBtn, "click", [](val) {
        g_form = g_defaultGeneral;
        g_loadedForm = g_form;
        toast::show("Налаштування скинуто до стандартних", toast::Kind::Success);
        render();
    });
    dom::appendChild(actions, resetBtn);
    val cancelBtn = dom::createEl("button", "btn btn--ghost");
    dom::setText(cancelBtn, "Скасувати");
    if (!dirty) dom::setAttr(cancelBtn, "disabled", "true");
    dom::on(cancelBtn, "click", [](val) {
        g_form = g_loadedForm;
        render();
    });
    dom::appendChild(actions, cancelBtn);
    val saveBtn = dom::createEl("button", "btn btn--primary");
    dom::setText(saveBtn, "Зберегти");
    if (!dirty) dom::setAttr(saveBtn, "disabled", "true");
    dom::on(saveBtn, "click", [](val) {
        g_loadedForm = g_form;
        toast::show("Налаштування збережено", toast::Kind::Success);
        render();
    });
    dom::appendChild(actions, saveBtn);
    dom::appendChild(saveBar, actions);
    dom::appendChild(g_main, saveBar);
}

}  // namespace

void mount(val main)
{
    g_main = main;
    g_loading = true;
    g_error = false;
    g_tab = "general";
    g_form = g_defaultGeneral;
    g_loadedForm = g_defaultGeneral;
    g_parsingForm = g_defaultParsing;
    g_parsingLoaded = g_defaultParsing;
    g_systemLogsExpanded = false;
    g_clearingCache = false;
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/settings.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        g_loading = false;
        if (!ok)
        {
            g_error = true;
            render();
            return;
        }

        if (body.contains("general"))
        {
            const auto &g = body["general"];
            g_form.language = models::jsonStr(g, "language", g_form.language);
            g_form.timezone = models::jsonStr(g, "timezone", g_form.timezone);
            g_form.postsPerPage = models::jsonStr(g, "postsPerPage", g_form.postsPerPage);
            g_form.dateFormat = models::jsonStr(g, "dateFormat", g_form.dateFormat);
            g_form.showImagePreview = g.value("showImagePreview", g_form.showImagePreview);
            g_form.showCommentCount = g.value("showCommentCount", g_form.showCommentCount);
            g_form.autoRefresh = g.value("autoRefresh", g_form.autoRefresh);
            g_form.confirmBeforeDelete = g.value("confirmBeforeDelete", g_form.confirmBeforeDelete);
            g_form.retentionPosts = models::jsonStr(g, "retentionPosts", g_form.retentionPosts);
            g_form.retentionComments = models::jsonStr(g, "retentionComments", g_form.retentionComments);
            g_form.retentionMedia = models::jsonStr(g, "retentionMedia", g_form.retentionMedia);
            g_form.retentionLogs = models::jsonStr(g, "retentionLogs", g_form.retentionLogs);
            g_form.autoBackupEnabled = g.value("autoBackupEnabled", g_form.autoBackupEnabled);
            g_loadedForm = g_form;
        }
        if (body.contains("parsing"))
        {
            const auto &p = body["parsing"];
            g_parsingForm.checkInterval = models::jsonStr(p, "checkInterval", g_parsingForm.checkInterval);
            g_parsingForm.requestTimeout = models::jsonStr(p, "requestTimeout", g_parsingForm.requestTimeout);
            g_parsingForm.maxConcurrent = models::jsonStr(p, "maxConcurrent", g_parsingForm.maxConcurrent);
            g_parsingForm.retryAttempts = models::jsonStr(p, "retryAttempts", g_parsingForm.retryAttempts);
            g_parsingForm.parseFullText = p.value("parseFullText", g_parsingForm.parseFullText);
            g_parsingForm.parseCommentsByDefault = p.value("parseCommentsByDefault", g_parsingForm.parseCommentsByDefault);
            g_parsingForm.keepDeletedPosts = p.value("keepDeletedPosts", g_parsingForm.keepDeletedPosts);
            g_parsingForm.useProxy = p.value("useProxy", g_parsingForm.useProxy);
            g_parsingLoaded = g_parsingForm;
        }

        g_collectors.clear();
        if (body.contains("collectors"))
            for (const auto &c : body["collectors"])
                g_collectors.push_back({models::jsonStr(c, "origin"), models::jsonStr(c, "platform"),
                                         models::jsonStr(c, "lastRunAt"), models::jsonLong(c, "ok"),
                                         models::jsonLong(c, "failed"), models::jsonLong(c, "partial")});

        if (body.contains("secrets"))
        {
            const auto &s = body["secrets"];
            if (s.contains("collectors"))
            {
                const auto &c = s["collectors"];
                if (c.contains("reddit"))
                {
                    g_secretRedditConfigured = c["reddit"].value("configured", false);
                    g_secretRedditDetail = models::jsonStr(c["reddit"], "detail");
                }
                if (c.contains("vk"))
                {
                    g_secretVkConfigured = c["vk"].value("configured", false);
                    g_secretVkDetail = models::jsonStr(c["vk"], "detail");
                }
            }
            if (s.contains("ai"))
            {
                g_aiProvider = models::jsonStr(s["ai"], "provider");
                g_aiModel = models::jsonStr(s["ai"], "model");
                g_aiGatewayUrl = models::jsonStr(s["ai"], "gatewayUrl");
                g_aiEnabled = s["ai"].value("enabled", false);
            }
        }

        g_channels.clear();
        if (body.contains("notificationChannels"))
            for (const auto &c : body["notificationChannels"])
                g_channels.push_back({models::jsonStr(c, "name"), models::jsonStr(c, "icon"),
                                       models::jsonStr(c, "detail"), c.value("configured", false)});

        g_users.clear();
        if (body.contains("users"))
            for (const auto &u : body["users"])
                g_users.push_back({models::jsonStr(u, "id"), models::jsonStr(u, "email"),
                                    models::jsonStr(u, "displayName"), models::jsonStr(u, "createdAt"),
                                    u.value("isActive", true)});

        g_infra.clear();
        if (body.contains("infra"))
        {
            const auto &inf = body["infra"];
            auto addInfra = [&](const char *key, const char *label) {
                if (!inf.contains(key)) return;
                g_infra.push_back({label, models::jsonStr(inf[key], "detail"), inf[key].value("available", false)});
            };
            addInfra("postgres", "PostgreSQL");
            addInfra("d1", "Cloudflare D1");
            addInfra("redis", "Redis");
            addInfra("kafka", "Kafka");
            addInfra("opensearch", "OpenSearch");
        }

        g_schedPlatforms.clear();
        g_laggingSources.clear();
        if (body.contains("scheduling"))
        {
            const auto &sc = body["scheduling"];
            if (sc.value("available", false) && sc.contains("platforms"))
                for (const auto &p : sc["platforms"])
                    g_schedPlatforms.push_back({models::jsonStr(p, "origin"), models::jsonStr(p, "platform"),
                                                 models::jsonStr(p, "lastPostAt"), models::jsonStr(p, "lastCheckedAt"),
                                                 models::jsonLong(p, "sourceCount"), models::jsonLong(p, "activeCount"),
                                                 models::jsonLong(p, "delayedCount"), models::jsonLong(p, "cooldownCount"),
                                                 models::jsonLong(p, "failingCount"),
                                                 models::jsonLong(p, "avgPollIntervalSeconds", -1),
                                                 models::jsonLong(p, "avgLatencySeconds", -1)});
            if (sc.contains("laggingSources"))
                for (const auto &s : sc["laggingSources"])
                    g_laggingSources.push_back({models::jsonStr(s, "sourceId"), models::jsonStr(s, "name"),
                                                 models::jsonStr(s, "origin"), models::jsonStr(s, "platform"),
                                                 models::jsonStr(s, "lastPostAt"), models::jsonLong(s, "overdueSeconds"),
                                                 models::jsonLong(s, "consecutiveFailures")});
        }

        g_auditLog.clear();
        if (body.contains("auditLog"))
            for (const auto &e : body["auditLog"])
                g_auditLog.push_back({models::jsonStr(e, "id"), models::jsonStr(e, "actor"), models::jsonStr(e, "action"),
                                       models::jsonStr(e, "entityType"), models::jsonStr(e, "entityId"),
                                       models::jsonStr(e, "createdAt")});

        g_systemLogs.clear();
        if (body.contains("systemLogs"))
            for (const auto &e : body["systemLogs"])
                g_systemLogs.push_back({models::jsonStr(e, "id"), "", models::jsonStr(e, "action"),
                                         models::jsonStr(e, "entityType"), models::jsonStr(e, "entityId"),
                                         models::jsonStr(e, "createdAt")});

        if (body.contains("cache")) g_cacheLastClearedAt = models::jsonStr(body["cache"], "lastClearedAt");

        render();
    });
}

}  // namespace argus::pages::SettingsPage

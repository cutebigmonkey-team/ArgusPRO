#include "Sidebar.h"

#include "components/ConfirmDialog.h"
#include "core/Dom.h"
#include "core/Deployment.h"
#include "core/Router.h"
#include "core/Routes.h"
#include "core/Store.h"
#include "core/Toast.h"

#include <functional>
#include <vector>

using emscripten::val;

namespace argus::layout {

namespace {

val g_aside = val::undefined();
std::string g_path;
bool g_postsGroupOpen = true;
bool g_userMenuOpen = false;

struct NavItem
{
    std::string label;
    std::string path;
    std::string icon;   // lucide icon name, empty if useEmblem
    bool useEmblem = false;
};

bool isActive(const std::string &path, const std::string &current)
{
    return path == current;
}

bool postsGroupActive(const std::string &current)
{
    return current == routes::kHome || current == routes::kDsns || current == routes::kComments;
}

void rebuildContents();

// This menu is also used by protected screens. Limit workspace-only actions
// to an explicit set of rendered pages, including when a dialog is open.
bool onOperatorPage()
{
    if (!deployment::cloud) return false;
    const bool allowed = g_path == routes::kHome || g_path == routes::kDsns ||
        g_path == routes::kFilters || g_path == routes::kComments || g_path == routes::kMaps || g_path == routes::kTv ||
        g_path == routes::kKeywords || g_path == routes::kSources ||
        g_path == routes::kArgusAi || g_path == routes::kNotifications ||
        g_path == "/profile" || g_path == "/personalization" || g_path == "/help";
    return allowed && val::global("location")["hash"].as<std::string>() == "#" + g_path;
}

val navRow(const std::string &label, const std::string &path, const std::string &iconName,
           bool useEmblem, bool active, bool indented)
{
    val row = dom::createEl("a", std::string("sidebar__item") +
                                      (active ? " sidebar__item--active" : "") +
                                      (indented ? " sidebar__item--child" : ""));
    val iconEl = useEmblem
                     ? dom::createEl("span", "argus-icon argus-icon--emblem")
                     : dom::icon(iconName, 18);
    if (useEmblem)
    {
        dom::setStyle(iconEl, "width", "18px");
        dom::setStyle(iconEl, "height", "18px");
        val emblem = dom::createEl("img");
        dom::setAttr(emblem, "src", deployment::assetUrl("/icons/dsns-emblem.svg"));
        dom::setAttr(emblem, "alt", "");
        dom::appendChild(iconEl, emblem);
    }
    dom::appendChild(row, iconEl);
    val labelEl = dom::createEl("span", "sidebar__item-label");
    dom::setText(labelEl, label);
    dom::appendChild(row, labelEl);
    if (active) dom::setAttr(row, "aria-current", "page");
    Router::instance().linkify(row, path);
    return row;
}

void toggleTheme(val)
{
    if (deployment::cloud) {
        val::global("ArgusCloud")["control"].call<void>("toggleTheme");
        return;
    }
    store::toggleTheme();
    rebuildContents();
}

void togglePostsGroup(val)
{
    g_postsGroupOpen = !g_postsGroupOpen;
    rebuildContents();
    if (onOperatorPage())
        g_aside.call<val>("querySelector", std::string(".sidebar__item--group")).call<void>("focus");
}

void toggleUserMenu(val)
{
    g_userMenuOpen = !g_userMenuOpen;
    rebuildContents();
    if (onOperatorPage())
        g_aside.call<val>("querySelector", std::string(g_userMenuOpen ? ".sidebar__user-panel-item" : ".sidebar__user-button")).call<void>("focus");
}

void openLogoutModal(val)
{
    components::confirmDialog(
        {.title = "Вийти з системи?",
         .message = "Ви точно хочете завершити поточний сеанс роботи в ARGUS?",
         .confirmLabel = "Вийти",
         .cancelLabel = "Скасувати",
         .danger = true},
        [] {
            if (deployment::cloud)
            {
                // Settings also hosts read-only protected panels. Only the three
                // personal forms opt in to the explicit end-session action.
                const bool personalSettings = g_path == routes::kSettings &&
                    val::global("location")["hash"].as<std::string>() == "#/settings" &&
                    !val::global("document").call<val>("querySelector", std::string(
                        ".control-settings-content > form.control-personal,"
                        ".control-settings-content > .control-notifications > form.control-notifications-card")).isNull();
                if (onOperatorPage() || personalSettings)
                {
                    val options = val::object();
                    options.set("revoke", true);
                    val::global("ArgusCloud").call<void>("logout", std::string{}, options);
                    return;
                }
                val::global("ArgusCloud").call<void>("logout");
                return;
            }
            store::setAuthed(false);
            Router::instance().navigate(routes::kLogin, /*replace=*/true);
        });
}

void buildUserMenu(val parent)
{
    val wrap = dom::createEl("div", "sidebar__user");
    val button = dom::createEl("button", "sidebar__user-button");
    dom::setAttr(button, "aria-expanded", g_userMenuOpen ? "true" : "false");
    dom::setAttr(button, "aria-label", "Меню користувача");
    dom::on(wrap, "keydown", [](val event) {
        if (dom::val2str(event["key"]) == "Escape") {
            g_userMenuOpen = false;
            rebuildContents();
            g_aside.call<val>("querySelector", std::string(".sidebar__user-button")).call<void>("focus");
        }
    });

    val avatar = dom::createEl("div", "sidebar__avatar");
    dom::setText(avatar, "МК");
    dom::appendChild(button, avatar);

    val info = dom::createEl("div", "sidebar__user-info");
    val name = dom::createEl("div", "sidebar__user-name");
    dom::setText(name, "Медіа моніторинг");
    val role = dom::createEl("div", "sidebar__user-role");
    dom::setText(role, deployment::cloud ? "" : "Адміністратор");
    dom::appendChild(info, name);
    dom::appendChild(info, role);
    dom::appendChild(button, info);

    val chevron = dom::icon("chevron-right", 16, g_userMenuOpen ? "icon-rotate-90" : "");
    dom::appendChild(button, chevron);

    dom::on(button, "click", toggleUserMenu);
    dom::appendChild(wrap, button);

    if (g_userMenuOpen)
    {
        val panel = dom::createEl("div", "sidebar__user-panel");

        auto addEntry = [&](const std::string &label, const std::string &iconName,
                             std::function<void(val)> handler) {
            val entry = dom::createEl("button", "sidebar__user-panel-item");
            dom::appendChild(entry, dom::icon(iconName, 16));
            val text = dom::createEl("span");
            dom::setText(text, label);
            dom::appendChild(entry, text);
            dom::on(entry, "click", std::move(handler));
            dom::appendChild(panel, entry);
        };

        addEntry("Персоналізація", "settings", [](val) { g_userMenuOpen = false; Router::instance().navigate("/personalization"); });
        addEntry("Профіль", "user", [](val) { g_userMenuOpen = false; Router::instance().navigate("/profile"); });
        addEntry("Налаштування", "settings",
                  [](val) { g_userMenuOpen = false; Router::instance().navigate(routes::kSettings); });
        addEntry("Довідка", "circle-x", [](val) { g_userMenuOpen = false; Router::instance().navigate("/help"); });

        val divider = dom::createEl("div", "sidebar__divider");
        dom::appendChild(panel, divider);

        val logoutBtn = dom::createEl("button", "sidebar__user-panel-item sidebar__user-panel-item--danger");
        dom::appendChild(logoutBtn, dom::icon("log-out", 16));
        val logoutText = dom::createEl("span");
        dom::setText(logoutText, "Вийти");
        dom::appendChild(logoutBtn, logoutText);
        dom::on(logoutBtn, "click", openLogoutModal);
        dom::appendChild(panel, logoutBtn);

        if (!deployment::cloud)
        {
            val meta = dom::createEl("div", "sidebar__user-meta");
            dom::setHtml(meta, "Версія v2.6.0<br/>Роль: Адміністратор<br/>Останній вхід: 22.07.2026 08:43");
            dom::appendChild(panel, meta);
        }

        dom::appendChild(wrap, panel);
    }

    dom::appendChild(parent, wrap);
}

void rebuildContents()
{
    dom::empty(g_aside);

    // Logo
    val logo = dom::createEl("div", "sidebar__logo");
    val logoBox = dom::createEl("div", "sidebar__logo-box");
    dom::appendChild(logoBox, dom::icon("search", 18));
    dom::appendChild(logo, logoBox);
    val logoText = dom::createEl("span", "sidebar__logo-text");
    dom::setText(logoText, "ARGUS");
    dom::appendChild(logo, logoText);
    dom::appendChild(g_aside, logo);

    // Nav
    val nav = dom::createEl("nav", "sidebar__nav");
    if (onOperatorPage()) dom::setAttr(nav, "aria-label", "Головне меню");
    if (deployment::archiveShell)
    {
        dom::appendChild(nav, navRow("Отримані матеріали", routes::kArchive, "file-bar-chart", false, true, false));
        dom::appendChild(g_aside, nav);
        val theme = dom::createEl("button", "sidebar__item");
        dom::appendChild(theme, dom::icon("sun", 18));
        val themeLabel = dom::createEl("span");
        dom::setText(themeLabel, "Світла / темна тема");
        dom::appendChild(theme, themeLabel);
        dom::on(theme, "click", toggleTheme);
        dom::appendChild(g_aside, theme);
        return;
    }

    // Пости group
    val groupHeader = dom::createEl(
        "button", std::string("sidebar__item sidebar__item--group") +
                      (postsGroupActive(g_path) ? " sidebar__item--active" : ""));
    dom::appendChild(groupHeader, dom::icon("layout-grid", 18));
    val groupLabel = dom::createEl("span", "sidebar__item-label");
    dom::setText(groupLabel, "Пости");
    dom::appendChild(groupHeader, groupLabel);
    dom::appendChild(groupHeader,
                      dom::icon("chevron-down", 16, g_postsGroupOpen ? "" : "icon-rotate-neg90"));
    if (onOperatorPage()) dom::setAttr(groupHeader, "aria-expanded", g_postsGroupOpen ? "true" : "false");
    dom::on(groupHeader, "click", togglePostsGroup);
    dom::appendChild(nav, groupHeader);

    if (g_postsGroupOpen)
    {
        val children = dom::createEl("div", "sidebar__group-children");
        dom::appendChild(children,
                          navRow("Всі пости", routes::kHome, "list-checks", false,
                                 isActive(routes::kHome, g_path), true));
        dom::appendChild(children,
                          navRow("ДСНС ресурси", routes::kDsns, "", true,
                                 isActive(routes::kDsns, g_path), true));
        dom::appendChild(children,
                          navRow("Коментарі", routes::kComments, "message-square", false,
                                 isActive(routes::kComments, g_path), true));
        dom::appendChild(nav, children);
    }

    const std::vector<NavItem> topLevel = {
        {"Отримані матеріали", routes::kArchive, "file-bar-chart", false},
        {"Карти", routes::kMaps, "map", false},
        {"Телебачення", routes::kTv, "tv", false},
        {"Джерела", routes::kSources, "globe", false},
        {"Аналітика", routes::kAnalytics, "line-chart", false},
        {"Ключові слова", routes::kKeywords, "tag", false},
        {"Аналітична довідка", routes::kReports, "file-bar-chart", false},
        {"ARGUS_AI", routes::kArgusAi, "sparkles", false},
        {"Сповіщення", routes::kNotifications, "bell", false},
        {"Налаштування", routes::kSettings, "settings", false},
    };
    for (const auto &item : topLevel)
    {
        if (deployment::cloud && item.path == routes::kArchive) continue;
        if (!deployment::cloud && item.path == routes::kNotifications) continue;
        dom::appendChild(nav, navRow(item.label, item.path, item.icon, item.useEmblem,
                                      isActive(item.path, g_path), false));
    }

    dom::appendChild(g_aside, nav);

    // Theme toggle
    val themeRow = dom::createEl("div", "sidebar__theme");
    dom::appendChild(themeRow, dom::icon("sun", 16, "sidebar__theme-icon"));
    val switchTrack = dom::createEl(
        "button", std::string("theme-switch") + (store::theme() == "dark" ? " theme-switch--on" : ""));
    val switchThumb = dom::createEl("span", "theme-switch__thumb");
    dom::appendChild(switchTrack, switchThumb);
    dom::on(switchTrack, "click", toggleTheme);
    dom::appendChild(themeRow, switchTrack);
    dom::appendChild(themeRow, dom::icon("moon", 16, "sidebar__theme-icon"));
    dom::appendChild(g_aside, themeRow);

    // User menu
    buildUserMenu(g_aside);
}

}  // namespace

void Sidebar::mount(val parent, const std::string &currentPath)
{
    g_path = currentPath;
    g_aside = dom::createEl("aside", "sidebar");
    dom::appendChild(parent, g_aside);
    rebuildContents();
}

}  // namespace argus::layout

#include "core/Dom.h"
#include "core/Router.h"
#include "core/Routes.h"
#include "core/Store.h"
#include "core/Deployment.h"
#include "core/EventBridge.h"
#include "pages/ArchivePage.h"
#include "pages/AnalyticalReportPage.h"
#include "pages/AnalyticsPage.h"
#include "pages/ArgusAiPage.h"
#include "pages/CommentsPage.h"
#include "pages/DsnsResourcesPage.h"
#include "pages/HomePage.h"
#include "pages/KeywordsPage.h"
#include "pages/PlaceholderPage.h"
#include "pages/SettingsPage.h"
#include "pages/SourcesPage.h"
#include "pages/TelevisionPage.h"

using emscripten::val;
using namespace argus;

namespace {

void registerPlaceholder(const char *path, const std::string &title, const std::string &note)
{
    Router::instance().addRoute(path, [title, note](val main) {
        pages::PlaceholderPage::mount(main, title, note);
    });
}

}  // namespace

int main()
{
    store::applyThemeToDocument();

    Router &router = Router::instance();
    router.addRoute(routes::kArchive, [](val main) { pages::ArchivePage::mount(main); });
    if (deployment::archiveShell)
    {
        router.addRoute(routes::kHome, [](val main) { pages::ArchivePage::mount(main); });
        router.start(dom::byId("app-root"));
        return 0;
    }

    router.addRoute(routes::kHome, [](val main) { pages::HomePage::mount(main); });
    router.addRoute(routes::kTv, [](val main) { pages::TelevisionPage::mount(main); });
    router.addRoute(routes::kSources, [](val main) { pages::SourcesPage::mount(main); });
    router.addRoute(routes::kKeywords, [](val main) { pages::KeywordsPage::mount(main); });
    router.addRoute(routes::kReports, [](val main) { pages::AnalyticalReportPage::mount(main); });
    router.addRoute(routes::kArgusAi, [](val main) { pages::ArgusAiPage::mount(main); });
    router.addRoute(routes::kAnalytics, [](val main) { pages::AnalyticsPage::mount(main); });
    router.addRoute(routes::kSettings, [](val main) { pages::SettingsPage::mount(main); });
    router.addRoute(routes::kDsns, [](val main) { pages::DsnsResourcesPage::mount(main); });
    router.addRoute(routes::kComments, [](val main) { pages::CommentsPage::mount(main); });

    const std::string note =
        "Ця сторінка запланована на наступний етап розробки ArgusPRO. Загальна навігація, "
        "sidebar, перемикач теми та маршрутизація вже повністю працюють.";

    registerPlaceholder(routes::kNotifications, "Сповіщення", note);
    registerPlaceholder(routes::kFilters, "Фільтри", note);

    if (deployment::cloud)
    {
        router.addRoute(routes::kMaps, [](val main) {
            val::global("ArgusCloud").call<void>("mountMaps", main);
            EventBridge::instance().setPageUnmountHandler([] {
                val::global("ArgusCloud").call<void>("unmountMaps");
            });
        });
        router.addRoute(routes::kTv, [](val main) {
            val::global("ArgusCloud").call<void>("mountTelevision", main);
            EventBridge::instance().setPageUnmountHandler([] {
                val::global("ArgusCloud").call<void>("unmountTelevision");
            });
        });
        router.addRoute(routes::kKeywords, [](val main) {
            val::global("ArgusCloud")["keywords"].call<void>("mount", main);
        });
        router.addRoute(routes::kArgusAi, [](val main) {
            val::global("ArgusCloud").call<void>("mountAi", main);
            EventBridge::instance().setPageUnmountHandler([] {
                val::global("ArgusCloud").call<void>("unmountAi");
            });
        });
        for (const auto &section : {"settings", "personalization", "profile", "help", "notifications"})
        {
            const std::string name(section);
            router.addRoute("/" + name, [name](val main) {
                val::global("ArgusCloud")["control"].call<void>("mount", main, name);
            });
        }
    }
    else
    {
        registerPlaceholder(routes::kMaps, "Медіа карта", note);
    }

    val root = dom::byId("app-root");
    router.start(root);

    return 0;
}

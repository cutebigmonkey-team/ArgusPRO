#include "Router.h"
#include "Deployment.h"

#include "Dom.h"
#include "EventBridge.h"
#include "Store.h"
#include "layout/DashboardLayout.h"
#include "pages/LoginPage.h"

using emscripten::val;

namespace argus {

namespace {
constexpr const char *kLoginPath = "/login";
}

Router &Router::instance()
{
    static Router router;
    return router;
}

void Router::addRoute(const std::string &path, PageMount mount)
{
    routes_[path] = std::move(mount);
}

std::string Router::currentPath() const
{
    val loc = val::global("window")["location"];
    if (deployment::staticShell)
    {
        const auto hash = loc["hash"].as<std::string>();
        return hash.starts_with("#/") ? hash.substr(1) : "/";
    }
    return loc["pathname"].as<std::string>();
}

void Router::linkify(val anchorEl, const std::string &href)
{
    if (deployment::cloud && href == "/archive")
    {
        dom::setAttr(anchorEl, "href", "./archive/");
        return;
    }
    dom::setAttr(anchorEl, "href", deployment::staticShell ? "#" + href : href);
    dom::on(anchorEl, "click", [this, href](val event) {
        // Let modified clicks (open-in-new-tab etc.) behave normally.
        if (event["metaKey"].as<bool>() || event["ctrlKey"].as<bool>() ||
            event["shiftKey"].as<bool>() || event["button"].as<int>() != 0)
        {
            return;
        }
        event.call<void>("preventDefault");
        navigate(href);
    });
}

void Router::navigate(const std::string &path, bool replace)
{
    val history = val::global("window")["history"];
    val state = val::object();
    const auto target = deployment::staticShell ? "#" + path : path;
    if (replace)
    {
        history.call<void>("replaceState", state, std::string(""), target);
    }
    else
    {
        history.call<void>("pushState", state, std::string(""), target);
    }
    renderCurrent();
}

void Router::start(val rootEl)
{
    root_ = rootEl;
    if (!started_)
    {
        started_ = true;
        EventBridge::instance().setPopStateHandler([this](val) { renderCurrent(); });
        val::global("window").call<void>("addEventListener", std::string("popstate"),
                                          val::module_property("argusOnPopState"));
    }
    renderCurrent();
}

void Router::renderCurrent()
{
    EventBridge::instance().firePageUnmount();
    EventBridge::instance().beginNewPage();
    if (deployment::cloud && !val::global("ArgusCloud")["authenticated"].as<bool>())
        return;
    const std::string path = currentPath();
    dom::empty(root_);

    if (path == kLoginPath)
    {
        if (deployment::staticShell || store::isAuthed())
        {
            navigate("/", /*replace=*/true);
            return;
        }
        pages::LoginPage::mount(root_);
        return;
    }

    if (!deployment::staticShell && !store::isAuthed())
    {
        navigate(kLoginPath, /*replace=*/true);
        return;
    }

    auto it = routes_.find(path);
    PageMount mount = (it != routes_.end()) ? it->second : PageMount{};
    layout::DashboardLayout::mount(root_, path, mount);
}

}  // namespace argus

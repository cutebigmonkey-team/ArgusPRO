#include "DashboardLayout.h"

#include "Sidebar.h"
#include "Topbar.h"
#include "core/Dom.h"
#include "core/Deployment.h"

using emscripten::val;

namespace argus::layout {

void DashboardLayout::mount(val root, const std::string &path,
                             std::function<void(val)> pageMount)
{
    val shell = dom::createEl("div", "dashboard-shell");
    dom::appendChild(root, shell);

    Sidebar::mount(shell, path);

    val wrapper = dom::createEl("div", "dashboard-shell__wrapper");
    dom::appendChild(shell, wrapper);

    Topbar::setOnChange([] {});
    if (!deployment::archiveShell) Topbar::mount(wrapper, path);

    val main = dom::createEl("main", "dashboard-shell__main");
    dom::appendChild(wrapper, main);

    if (deployment::cloud)
    {
        val notice = dom::createEl("div", "cloud-note");
        dom::setText(notice, "Зібрані матеріали · Відсутні показники взаємодій відображаються як 0. "
                            "Оцінки TypeSafe — лише для дозволених матеріалів, потребують перевірки. ДСНС — за позначенням або назвою джерела.");
        wrapper.call<void>("insertBefore", notice, main);
    }

    if (deployment::preview)
    {
        val notice = dom::createEl("div", "preview-notice");
        dom::setAttr(notice, "role", "status");
        dom::setText(notice, "Демонстраційний режим · Приклади даних із репозиторію. "
                            "Парсинг і серверне збереження ще не підключені.");
        wrapper.call<void>("insertBefore", notice, main);
    }

    if (pageMount)
    {
        pageMount(main);
    }
    else
    {
        val notFound = dom::createEl("div", "empty-state");
        dom::setText(notFound, "Сторінку не знайдено.");
        dom::appendChild(main, notFound);
    }
}

}  // namespace argus::layout

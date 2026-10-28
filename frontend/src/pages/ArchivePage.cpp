#include "ArchivePage.h"
#include "core/EventBridge.h"
namespace argus::pages::ArchivePage {
void mount(emscripten::val main)
{
    emscripten::val::global("ArgusArchive").call<void>("mount", main);
    EventBridge::instance().setPageUnmountHandler([] {
        emscripten::val::global("ArgusArchive").call<void>("unmount");
    });
}
}

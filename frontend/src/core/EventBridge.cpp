#include "EventBridge.h"

#include <emscripten/bind.h>
#include <string>

namespace argus {

EventBridge &EventBridge::instance()
{
    static EventBridge bridge;
    return bridge;
}

int EventBridge::registerHandler(std::function<void(emscripten::val)> handler)
{
    const int id = nextId_++;
    handlers_[id] = std::move(handler);
    return id;
}

void EventBridge::dispatch(int id, emscripten::val event)
{
    auto it = handlers_.find(id);
    if (it != handlers_.end())
    {
        it->second(event);
    }
}

void EventBridge::beginNewPage()
{
    ++epoch_;
}

void EventBridge::setPageUnmountHandler(std::function<void()> handler)
{
    pageUnmountHandler_ = std::move(handler);
}

void EventBridge::firePageUnmount()
{
    if (pageUnmountHandler_)
    {
        auto handler = std::move(pageUnmountHandler_);
        pageUnmountHandler_ = nullptr;
        handler();
    }
}

void EventBridge::setPopStateHandler(std::function<void(emscripten::val)> handler)
{
    popStateHandler_ = std::move(handler);
}

void EventBridge::dispatchPopState(emscripten::val event)
{
    if (popStateHandler_)
    {
        popStateHandler_(event);
    }
}

namespace {

// The single JS-visible entry point for every DOM event ArgusPRO listens to.
// It reads which handler id applies from a data-argus-on-<type> attribute
// stamped on event.currentTarget by Dom::on(), then dispatches into C++.
void argusDispatchEvent(emscripten::val event)
{
    emscripten::val target = event["currentTarget"];
    if (target.isNull() || target.isUndefined())
    {
        return;
    }
    const std::string type = event["type"].as<std::string>();
    emscripten::val attrVal = target.call<emscripten::val>(
        "getAttribute", std::string("data-argus-on-") + type);
    if (attrVal.isNull() || attrVal.isUndefined())
    {
        return;
    }
    const int id = std::stoi(attrVal.as<std::string>());
    EventBridge::instance().dispatch(id, event);
}

void argusOnPopState(emscripten::val event)
{
    EventBridge::instance().dispatchPopState(event);
}

}  // namespace

EMSCRIPTEN_BINDINGS(argus_event_bridge)
{
    emscripten::function("argusDispatchEvent", &argusDispatchEvent);
    emscripten::function("argusOnPopState", &argusOnPopState);
}

}  // namespace argus

#pragma once

#include <string>

namespace argus::toast {

enum class Kind
{
    Info,
    Success,
    Error,
};

void show(const std::string &message, Kind kind = Kind::Info, int durationMs = 3500);

// The one message every not-yet-backed action must show instead of faking
// success — see ui-inventory.md "never fake success" note.
void showComingSoon();

}  // namespace argus::toast

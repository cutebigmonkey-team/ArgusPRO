#pragma once

#include <string>

namespace argus::dateutil {

// "2026-07-22T21:37:39+03:00" -> "2 хв тому" / "3 год тому" / "5 дн тому" /
// falls back to "22.07.2026" beyond ~7 days.
std::string relativeFromNow(const std::string &isoDateTime);

// "2026-07-22T21:37:39+03:00" -> "22.07.2026 21:37"
std::string formatDateTime(const std::string &isoDateTime);

// "2026-07-22T21:37:39+03:00" -> "2026-07-22"
std::string dateOnly(const std::string &isoDateTime);

// Milliseconds since epoch (via JS Date parsing) — used for time-range/
// date-range filtering. Returns 0 for an unparseable string.
double epochMillis(const std::string &isoDateTime);

}  // namespace argus::dateutil

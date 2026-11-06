#include "DateUtil.h"
#include "Deployment.h"

#include <cstdio>
#include <emscripten/val.h>

using emscripten::val;

namespace argus::dateutil {

namespace {
double parseMillis(const std::string &iso)
{
    val d = val::global("Date").new_(iso);
    return d.call<double>("getTime");
}
}  // namespace

std::string relativeFromNow(const std::string &isoDateTime)
{
    if (deployment::cloud) return val::global("ArgusCloud")["control"].call<std::string>("formatDate", isoDateTime, false);
    if (isoDateTime.empty()) return "";
    const double then = parseMillis(isoDateTime);
    const double now = val::global("Date").new_().call<double>("getTime");
    double diffSec = (now - then) / 1000.0;
    if (diffSec < 0) diffSec = 0;

    if (diffSec < 60) return "щойно";
    const long diffMin = static_cast<long>(diffSec / 60);
    if (diffMin < 60) return std::to_string(diffMin) + " хв тому";
    const long diffHr = diffMin / 60;
    if (diffHr < 24) return std::to_string(diffHr) + " год тому";
    const long diffDay = diffHr / 24;
    if (diffDay < 7) return std::to_string(diffDay) + " дн тому";
    return dateOnly(isoDateTime);
}

std::string formatDateTime(const std::string &isoDateTime)
{
    if (deployment::cloud) return val::global("ArgusCloud")["control"].call<std::string>("formatDate", isoDateTime, false);
    if (isoDateTime.size() < 16) return isoDateTime;
    // "YYYY-MM-DDTHH:MM:.." -> "DD.MM.YYYY HH:MM"
    const std::string y = isoDateTime.substr(0, 4);
    const std::string mo = isoDateTime.substr(5, 2);
    const std::string d = isoDateTime.substr(8, 2);
    const std::string hh = isoDateTime.substr(11, 2);
    const std::string mm = isoDateTime.substr(14, 2);
    return d + "." + mo + "." + y + " " + hh + ":" + mm;
}

std::string dateOnly(const std::string &isoDateTime)
{
    if (deployment::cloud) return val::global("ArgusCloud")["control"].call<std::string>("formatDate", isoDateTime, true);
    if (isoDateTime.size() < 10) return isoDateTime;
    const std::string y = isoDateTime.substr(0, 4);
    const std::string mo = isoDateTime.substr(5, 2);
    const std::string d = isoDateTime.substr(8, 2);
    return d + "." + mo + "." + y;
}

double epochMillis(const std::string &isoDateTime)
{
    if (isoDateTime.empty()) return 0;
    return parseMillis(isoDateTime);
}

}  // namespace argus::dateutil

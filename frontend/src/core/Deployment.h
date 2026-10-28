#pragma once

#include <string>

namespace argus::deployment {
#ifdef ARGUS_PAGES_PREVIEW
inline constexpr bool preview = true;
#else
inline constexpr bool preview = false;
#endif

// Hash routes keep the document at the repository root on static hosting.
// Backend builds retain their existing absolute asset and API URLs.
inline std::string assetUrl(const std::string &path)
{
    if (preview && path.starts_with("/") && !path.starts_with("//"))
        return "." + path;
    return path;
}
}  // namespace argus::deployment

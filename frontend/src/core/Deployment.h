#pragma once

#include <string>

namespace argus::deployment {
#ifdef ARGUS_PAGES_PREVIEW
inline constexpr bool preview = true;
#else
inline constexpr bool preview = false;
#endif

#ifdef ARGUS_ARCHIVE_SHELL
inline constexpr bool archiveShell = true;
#else
inline constexpr bool archiveShell = false;
#endif
#ifdef ARGUS_CLOUD_APP
inline constexpr bool cloud = true;
#else
inline constexpr bool cloud = false;
#endif
inline constexpr bool staticShell = preview || archiveShell || cloud;

// Hash routes keep the document at the repository root on static hosting.
// Backend builds retain their existing absolute asset and API URLs.
inline std::string assetUrl(const std::string &path)
{
    if (staticShell && path.starts_with("/") && !path.starts_with("//"))
        return "." + path;
    return path;
}
}  // namespace argus::deployment

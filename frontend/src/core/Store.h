#pragma once

#include <string>

namespace argus::store {

// localStorage["argus_authed"] === "1" — same fake-but-faithful check as the
// reference React app's AuthGuard. No real credential validation exists.
bool isAuthed();
void setAuthed(bool authed);

// localStorage["argus-theme"] — "light" | "dark", toggled on <html class="dark">.
std::string theme();
void setTheme(const std::string &theme);
void toggleTheme();
void applyThemeToDocument();

std::string localStorageGet(const std::string &key);
void localStorageSet(const std::string &key, const std::string &value);
void localStorageRemove(const std::string &key);

}  // namespace argus::store

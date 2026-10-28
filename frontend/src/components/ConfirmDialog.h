#pragma once

#include <functional>
#include <string>

namespace argus::components {

struct ConfirmOptions
{
    std::string title;
    std::string message;
    std::string confirmLabel = "Підтвердити";
    std::string cancelLabel = "Скасувати";
    bool danger = false;
};

void confirmDialog(const ConfirmOptions &opts, std::function<void()> onConfirm);

}  // namespace argus::components

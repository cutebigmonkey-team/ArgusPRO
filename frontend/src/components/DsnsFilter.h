#pragma once

#include "components/SelectDropdown.h"
#include "core/Deployment.h"
#include "core/Models.h"

namespace argus::components {

inline std::vector<SelectOption> dsnsFilterOptions(const nlohmann::json &metadata, const std::string &localAllLabel)
{
    std::vector<SelectOption> choices{{"all", deployment::cloud ? "Усі підрозділи" : localAllLabel}};
    const char *field = deployment::cloud ? "dsnsUnits" : "regions";
    if (metadata.contains(field) && metadata[field].is_array())
        for (const auto &row : metadata[field]) {
            const auto name = models::jsonStr(row, "name");
            const auto id = deployment::cloud ? models::jsonStr(row, "id") : name;
            if (!id.empty() && !name.empty()) choices.push_back({id, name});
        }
    return choices;
}

}  // namespace argus::components

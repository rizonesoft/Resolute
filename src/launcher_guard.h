#pragma once

#include <resolute/controls/sidebar.h>
#include <windows.h>

namespace resolute_launcher {

// Validates a WM_COMMAND notification from the sidebar and resolves its category label.
// Returns nullptr if sender does not match expectedSidebar or HIWORD(wp) is out of range.
inline const wchar_t* ResolveSidebarCommandLabel(HWND sender, HWND expectedSidebar, WPARAM wp) noexcept {
    if (!expectedSidebar || sender != expectedSidebar) return nullptr;
    const int catIdx = static_cast<int>(HIWORD(wp));
    if (catIdx < 0 || catIdx >= rui::kCategoryCount) return nullptr;
    return rui::kCategories[catIdx].label;
}

}  // namespace resolute_launcher

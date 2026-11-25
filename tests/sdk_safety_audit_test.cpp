// Regression tests for the 2026-11-25 Resolute-SDK C++ safety hot-spot audit
// (Conclave-SDK D00 T03 §15, findings #3, #5, #6, #8, #9).

#include "ui_host.h"

#include <resolute/animation.h>
#include <resolute/controls/listview.h>
#include <resolute/controls/toolbar.h>

#include <catch2/catch_test_macros.hpp>

#include <stdexcept>
#include <windows.h>

TEST_CASE("Toolbar overflow button-up after widen does not write out of bounds", "[sdk-safety-audit][ui]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditToolbarHost", DefWindowProcW, /*animate=*/false, 1200, 200);
    REQUIRE(host.ready);

    rui::Toolbar tb;
    tb.Create(host.hwnd, GetModuleHandleW(nullptr), 501);
    REQUIRE(tb.Handle() != nullptr);

    // Narrow enough that left items overflow without overlapping right-aligned items.
    tb.Resize(0, 0, 220, tb.ScaledHeight());
    SendMessageW(tb.Handle(), WM_PAINT, 0, 0);
    HMENU overflowBefore = tb.BuildOverflowMenu();
    REQUIRE(overflowBefore != nullptr);
    DestroyMenu(overflowBefore);

    RECT rc{};
    GetClientRect(tb.Handle(), &rc);
    const auto overRc = tb.OverflowRect(static_cast<float>(rc.right));
    const int ox = static_cast<int>((overRc.left + overRc.right) * 0.5f);
    const int oy = static_cast<int>((overRc.top + overRc.bottom) * 0.5f);
    SendMessageW(tb.Handle(), WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(ox, oy));

    // Widen before button-up so overflow disappears on repaint.
    tb.Resize(0, 0, 1200, tb.ScaledHeight());
    SendMessageW(tb.Handle(), WM_PAINT, 0, 0);
    HMENU overflowAfter = tb.BuildOverflowMenu();
    REQUIRE(overflowAfter == nullptr);

    rui::AnimationManager::Instance().CancelAll();
    SendMessageW(tb.Handle(), WM_LBUTTONUP, 0, MAKELPARAM(ox, oy));
    rui::AnimationManager::Instance().Flush();
    REQUIRE(rui::AnimationManager::Instance().Count() == 0);
}

TEST_CASE("ListView ClearColumns during resize drag does not write out of bounds", "[sdk-safety-audit][ui]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditListResizeHost", DefWindowProcW, /*animate=*/false, 800, 400);
    REQUIRE(host.ready);

    rui::ListView lv;
    lv.Create(host.hwnd, GetModuleHandleW(nullptr), 502);
    REQUIRE(lv.Handle() != nullptr);
    lv.Resize(0, 0, 600, 300);
    lv.SetViewMode(rui::ViewMode::Details);
    lv.AddColumn(L"Name", 120.0f);
    lv.AddColumn(L"Value", 120.0f);

    // Start dragging the right edge of column 0 at the window's actual DPI.
    const int dpi = static_cast<int>(GetDpiForWindow(lv.Handle()));
    const int edgeX = rui::Dpi::Scale(120, dpi);
    const int headerY = rui::Dpi::Scale(10, dpi);
    SendMessageW(lv.Handle(), WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(edgeX, headerY));
    lv.ClearColumns();
    SendMessageW(lv.Handle(), WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(edgeX + 60, headerY));
    SendMessageW(lv.Handle(), WM_LBUTTONUP, 0, MAKELPARAM(edgeX + 60, headerY));
    REQUIRE(lv.ColumnCount() == 0);
}

TEST_CASE("ListView BeginEdit rejects negative column index", "[sdk-safety-audit][ui]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditListEditHost", DefWindowProcW, /*animate=*/false, 800, 400);
    REQUIRE(host.ready);

    rui::ListView lv;
    lv.Create(host.hwnd, GetModuleHandleW(nullptr), 503);
    REQUIRE(lv.Handle() != nullptr);
    lv.Resize(0, 0, 600, 300);
    lv.SetViewMode(rui::ViewMode::Details);
    lv.AddColumn(L"Name", 120.0f);

    rui::ListItem item;
    item.cells = {L"alpha"};
    lv.SetItemCount(1);
    lv.SetItemProvider([&item](int) -> const rui::ListItem& { return item; });

    lv.BeginEdit(0, -1);
    REQUIRE_FALSE(lv.IsEditing());
}

TEST_CASE("AnimationManager Stop during callback cancels in-flight completions and restores nothing",
          "[sdk-safety-audit][anim]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditAnimStopHost", DefWindowProcW, /*animate=*/true, 200, 200);
    REQUIRE(host.ready);

    auto& mgr = rui::AnimationManager::Instance();
    mgr.CancelAll();

    bool firstCompleted = false;
    bool secondRan = false;
    mgr.Animate(
        0.0f, 1.0f, 100.0f, rui::ease::Linear,
        [&mgr](float, const rui::Animation&) { mgr.Stop(); },
        [&firstCompleted]() { firstCompleted = true; });
    mgr.Animate(
        0.0f, 1.0f, 100.0f, rui::ease::Linear,
        [&secondRan](float, const rui::Animation&) { secondRan = true; });

    mgr.Flush();
    REQUIRE_FALSE(firstCompleted);
    REQUIRE_FALSE(secondRan);
    REQUIRE(mgr.Count() == 0);
}

TEST_CASE("AnimationManager recovers from a throwing callback on Flush", "[sdk-safety-audit][anim]") {
    auto& mgr = rui::AnimationManager::Instance();
    mgr.CancelAll();

    mgr.Animate(
        0.0f, 1.0f, 50.0f, rui::ease::Linear,
        [](float, const rui::Animation&) { throw std::runtime_error("audit-probe"); });

    REQUIRE_THROWS_AS(mgr.Flush(), std::runtime_error);

    bool ranAfter = false;
    mgr.Animate(
        0.0f, 1.0f, 50.0f, rui::ease::Linear,
        [&ranAfter](float, const rui::Animation&) { ranAfter = true; });

    mgr.Flush();
    REQUIRE(ranAfter);
    REQUIRE(mgr.Count() == 0);
}

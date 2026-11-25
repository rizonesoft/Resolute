// Regression tests for the 2026-11-25 Resolute-SDK C++ safety hot-spot audit
// (Conclave-SDK D00 T03 §15, findings #3, #5, #6, #8, #9).

#include "ui_host.h"
#include "../src/launcher_guard.h"

#include <resolute/animation.h>
#include <resolute/controls/contentview.h>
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
    REQUIRE(GetCapture() == tb.Handle());

    // Widen before button-up so overflow disappears on repaint.
    tb.Resize(0, 0, 1200, tb.ScaledHeight());
    SendMessageW(tb.Handle(), WM_PAINT, 0, 0);
    HMENU overflowAfter = tb.BuildOverflowMenu();
    REQUIRE(overflowAfter == nullptr);

    rui::AnimationManager::Instance().CancelAll();
    SendMessageW(tb.Handle(), WM_LBUTTONUP, 0, MAKELPARAM(ox, oy));
    REQUIRE(GetCapture() == nullptr);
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
    REQUIRE(GetCapture() == lv.Handle());
    lv.ClearColumns();
    REQUIRE(GetCapture() == nullptr);
    SendMessageW(lv.Handle(), WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(edgeX + 60, headerY));
    SendMessageW(lv.Handle(), WM_LBUTTONUP, 0, MAKELPARAM(edgeX + 60, headerY));
    REQUIRE(GetCapture() == nullptr);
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

TEST_CASE("Launcher ResolveSidebarCommandLabel rejects wrong sender and out-of-range indices",
          "[sdk-safety-audit][launcher]") {
    const HWND expected = reinterpret_cast<HWND>(static_cast<uintptr_t>(0x1234));
    const HWND other    = reinterpret_cast<HWND>(static_cast<uintptr_t>(0x5678));

    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, 0)) ==
            rui::kCategories[0].label);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(
                expected, expected, MAKEWPARAM(100, rui::kCategoryCount - 1)) ==
            rui::kCategories[rui::kCategoryCount - 1].label);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, rui::kCategoryCount)) ==
            nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, 999)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(other, expected, MAKEWPARAM(100, 0)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(nullptr, expected, MAKEWPARAM(100, 0)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, nullptr, MAKEWPARAM(100, 0)) == nullptr);
}

TEST_CASE("Uncreated ContentView ShowEmpty and Repaint do not invalidate desktop windows",
          "[sdk-safety-audit][ui]") {
    auto& mgr = rui::AnimationManager::Instance();
    mgr.CancelAll();

    rui::ContentView cv;
    REQUIRE(cv.Handle() == nullptr);
    REQUIRE_FALSE(cv.Repaint());
    cv.ShowEmpty(L"Empty", L"None", "inbox");
    REQUIRE(mgr.Count() == 0);
    cv.UpdateDpi(144);
    REQUIRE(mgr.Count() == 0);
}

TEST_CASE("AnimationManager Start retries cleanly after failed SetTimer on invalid HWND",
          "[sdk-safety-audit][anim]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditTimerRetryHost", DefWindowProcW, /*animate=*/false, 100, 100);
    REQUIRE(host.ready);

    auto& mgr = rui::AnimationManager::Instance();
    mgr.Stop();
    mgr.CancelAll();

    // Invalid HWND makes SetTimer return 0; manager must not claim m_running == true.
    mgr.Start(reinterpret_cast<HWND>(static_cast<uintptr_t>(0x1)));
    // Subsequent valid Start must install the timer and drive queued animations to completion.
    mgr.Start(host.hwnd);

    bool completed = false;
    mgr.Animate(
        0.0f, 1.0f, 30.0f, rui::ease::Linear,
        [](float, const rui::Animation&) {},
        [&completed]() { completed = true; });

    const bool settled = uitest::PumpUntil([&completed]() { return completed; }, 500);
    mgr.Stop();
    REQUIRE(settled);
    REQUIRE(completed);
}

TEST_CASE("AnimationManager Stop clears queued animations even after failed SetTimer",
          "[sdk-safety-audit][anim]") {
    uitest::HiddenHost host(L"ResoluteSdkAuditStopAfterFailHost", DefWindowProcW, /*animate=*/false, 100, 100);
    REQUIRE(host.ready);

    auto& mgr = rui::AnimationManager::Instance();
    mgr.Stop();

    // Failed Start leaves m_running == false, yet Add still queues callbacks.
    mgr.Start(reinterpret_cast<HWND>(static_cast<uintptr_t>(0x1)));
    bool staleRan = false;
    mgr.Animate(
        0.0f, 1.0f, 30.0f, rui::ease::Linear,
        [&staleRan](float, const rui::Animation&) { staleRan = true; },
        [&staleRan]() { staleRan = true; });
    REQUIRE(mgr.Count() == 1);

    // Stop must clear queued callbacks even when timer registration failed.
    mgr.Stop();
    REQUIRE(mgr.Count() == 0);

    mgr.Start(host.hwnd);
    mgr.Flush();
    mgr.Stop();
    REQUIRE_FALSE(staleRan);
}

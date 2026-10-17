// Loaded into KWin by cokb at startup and unloaded when it quits. main.py substitutes the
// @...@ placeholders before handing the file to org.kde.KWin /Scripting.
//
// Why this lives inside KWin: a Wayland client can neither grab a global hotkey nor ask
// where the pointer is. KWin can do both. The shortcut is registered here (it shows up in
// System Settings › Shortcuts › KWin as "CoKB: toggle keyboard"), and the callback passes
// the cursor position to cokb in the same instant, with no polling. `t` is a wall-clock
// stamp, so cokb can measure the KWin → D-Bus → first-frame latency.

registerShortcut("@ACTION@", "CoKB: toggle keyboard", "@KEYS@", function () {
    const c = workspace.cursorPos;
    const s = workspace.activeScreen;
    callDBus("@SERVICE@", "/Cokb", "@SERVICE@", "Trigger",
             JSON.stringify({ x: c.x, y: c.y, screen: s ? s.name : "", t: Date.now() }));
});

// Lets cokb auto-hide when you move to another window (unless it's pinned). cokb ignores
// changes it caused itself, e.g. by typing Alt+Tab or Super.
workspace.windowActivated.connect(function (w) {
    if (!w) return;
    callDBus("@SERVICE@", "/Cokb", "@SERVICE@", "FocusChanged",
             JSON.stringify({ cls: String(w.resourceClass), t: Date.now() }));
});

// agentsoneq: a Dock icon of its own whose badge is the number of agents that need you (macOS).
// A stay-open script application, built by badge.py with osacompile. It reads the state file the heartbeat
// writes and keeps nothing itself. A click on the icon brings the terminal that shows Herdr to the front; with
// Herdr shown in no terminal, it starts Herdr in a terminal window of its own.
ObjC.import('AppKit');

var STATE = "__STATE__";   // badge.json in the state directory; filled in when the application is built
var BUILD = "__BUILD__";   // id of this source; the heartbeat names the one its checkout holds
var STARTER = STATE.replace(/[^\/]*$/, 'herdr.command');   // the script that starts Herdr in a terminal window; badge.py writes it
var INSIDE_APP = '.app/Contents/MacOS/';
var EVERY = 3;             // seconds between two looks at the state file
var STALE = 45;            // a heartbeat older than this: no number
var GONE = 600;            // older than this: Herdr is not running, quit
var SETTLE = 5000;         // ms after the start in which a reopen event is the launch itself, not a click
var WAIT = 120;            // seconds Herdr, started from here, has to bring the heartbeat back
var AGAIN = 15;            // seconds in which Herdr is not started twice, and an icon left in front asks once

var app = $.NSApplication.sharedApplication;
var born = Date.now(), shown = null, drawn = false, first = true, started = 0, asked = 0;

function state() {
    var text = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(STATE, $.NSUTF8StringEncoding, null));
    try { return typeof text === 'string' ? JSON.parse(text) : null; } catch (e) { return null; }
}

function save(path, text) {
    $.NSString.stringWithString(text).writeToFileAtomicallyEncodingError(path, true, $.NSUTF8StringEncoding, null);
}

// A script application shows an error in a dialog; nobody asked this one anything, so it writes it down instead.
function quietly(what) {
    try { what(); } catch (e) { save(STATE.replace(/\.json$/, '.error'), new Date().toISOString() + ' ' + e + '\n'); }
}

function color(hex) {
    var n = parseInt(hex.slice(1), 16);
    return $.NSColor.colorWithSRGBRedGreenBlueAlpha((n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255, 1);
}

function box(x, y, w, h, r, hex) {
    color(hex).setFill;
    $.NSBezierPath.bezierPathWithRoundedRectXRadiusYRadius($.NSMakeRect(x, y, w, h), r, r).fill;
}

// The icon: the board's four columns of cards, drawn on a 512 grid from the top left. Kept to the columns so
// it still reads at Dock size.
function icon() {
    var img = $.NSImage.alloc.initWithSize($.NSMakeSize(512, 512));
    img.lockFocus;
    var s = 412 / 512, o = 50;
    function paint(hex, a) {
        var n = parseInt(hex.slice(1), 16);
        $.NSColor.colorWithSRGBRedGreenBlueAlpha((n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255, a === undefined ? 1 : a).setFill;
    }
    function rect(x, y, w, h, r, hex, a) {
        paint(hex, a);
        $.NSBezierPath.bezierPathWithRoundedRectXRadiusYRadius($.NSMakeRect(o + x * s, o + (512 - y - h) * s, w * s, h * s), r * s, r * s).fill;
    }
    var bg = '#2b3040', M = 52, gap = 14, cw = (512 - 2 * M - 3 * gap) / 4, top = 62, ch = 84, step = 94;
    rect(0, 0, 512, 512, 112, bg);
    [['#ff5468', 2], ['#5fe36a', 4], ['#ffc93c', 3], ['#9aa3b8', 1]].forEach(function (p, i) {
        var x = M + i * (cw + gap);
        rect(x, top, cw, 16, 8, p[0]);
        for (var j = 0; j < p[1]; j++) {
            var y = top + 30 + j * step;
            rect(x, y, cw, ch, 14, p[0]);
            rect(x + 12, y + 18, cw - 34, 12, 6, bg, 0.8);
            rect(x + 12, y + 42, cw - 24, 9, 4.5, bg, 0.4);
            rect(x + 12, y + 59, cw - 44, 9, 4.5, bg, 0.4);
        }
    });
    img.unlockFocus;
    return img;
}

// Bring the terminal forward; in Apple's Terminal, the window that holds Herdr first.
function raise(d) {
    d = d || state() || {};
    if (d.tty && /\/Terminal\.app$/.test(d.app || '')) {
        try {
            var windows = Application('Terminal').windows();
            for (var i = 0; i < windows.length; i++) {
                var tabs = windows[i].tabs();
                for (var k = 0; k < tabs.length; k++) {
                    if (tabs[k].tty() === d.tty) { tabs[k].selected = true; windows[i].frontmost = true; }
                }
            }
        } catch (e) {}   // not allowed to control Terminal: the application is still brought forward below
    }
    var term = d.pid ? $.NSRunningApplication.runningApplicationWithProcessIdentifier(d.pid) : $();
    var moved = false;
    if (!term.isNil()) {
        try { app.yieldActivationToApplication(term); } catch (e) {}   // macOS 14 and later
        moved = term.activateWithOptions(0);
    }
    if (!moved && d.app) $.NSWorkspace.sharedWorkspace.openURL($.NSURL.fileURLWithPath(d.app));
}

// The terminal that shows Herdr now: {pid, app, tty}, or {} when no terminal application of this machine
// shows it. null when ps cannot be asked. The same search as terminal() in badge.py, on a fresh process list:
// what the heartbeat wrote down may be minutes old, and it stops when Herdr does.
function where() {
    var out;
    try {
        var me = Application.currentApplication();
        me.includeStandardAdditions = true;
        out = me.doShellScript('/bin/ps -axo pid=,ppid=,tty=,command=');
    } catch (e) { return null; }
    function herdr(command) { return command.split(' ')[0].split('/').pop() === 'herdr'; }
    var table = {}, rows = [], lines = out.split(/[\r\n]+/);
    for (var i = 0; i < lines.length; i++) {
        var m = /^\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/.exec(lines[i]);
        if (m) { var row = {pid: Number(m[1]), ppid: Number(m[2]), tty: m[3], command: m[4]}; table[row.pid] = row; rows.push(row); }
    }
    rows.sort(function (a, b) { return a.pid - b.pid; });
    for (var k = 0; k < rows.length; k++) {
        if (rows[k].tty.charAt(0) === '?' || !herdr(rows[k].command)) continue;
        var up = rows[k].ppid, seen = {};
        while (table[up] && !seen[up]) {
            seen[up] = true;
            var cmd = table[up].command, at = cmd.indexOf(INSIDE_APP);
            if (herdr(cmd)) break;   // a herdr command run in one of Herdr's own panes, not a client
            if (at >= 0) return {pid: up, app: cmd.slice(0, at + 4), tty: '/dev/' + rows[k].tty};
            up = table[up].ppid;
        }
    }
    return {};
}

// A click on the icon (byHand), or the icon in front for another reason: to the terminal that shows Herdr,
// or, when no terminal does, start Herdr in a window of its own.
function click(d, byHand) {
    var now = Date.now();
    if (now - started < AGAIN * 1000 || (!byHand && now - asked < AGAIN * 1000)) return;
    asked = now;
    var w = where();
    if (!w) { raise(d); return; }   // as much as the heartbeat knew
    if (w.pid) { raise(w); return; }
    if ($.NSFileManager.defaultManager.isExecutableFileAtPath(STARTER)) {
        started = now;
        $.NSWorkspace.sharedWorkspace.openURL($.NSURL.fileURLWithPath(STARTER));   // macOS opens *.command in a terminal window
    }
}

function look() {
    if (!drawn) {
        app.setApplicationIconImage(icon());
        save(STATE.replace(/\.json$/, '-helper.json'), JSON.stringify({pid: $.NSProcessInfo.processInfo.processIdentifier}));
        drawn = true;
    }
    var d = state(), age = d ? Date.now() / 1000 - (d.at || 0) : GONE + 1;
    // The heartbeat starts this application right after it wrote the state file. Started with an old state
    // file, it was started by a click on its icon in the Dock while Herdr is not running.
    if (first) { first = false; if (!d || !d.on || age > STALE) click(d, true); }
    var waiting = age > STALE && Date.now() - started < WAIT * 1000;   // Herdr was started from here a moment ago
    if (waiting) return;
    if (!d || !d.on || d.build !== BUILD || age > GONE) { app.terminate($()); return; }
    var label = age < STALE && d.count > 0 ? String(d.count) : '';
    if (label !== shown) { app.dockTile.setBadgeLabel(label); shown = label; }
    if (app.isActive) click(d, false);   // chosen in the application switcher: there is nothing to show here
}

function run() { quietly(look); }
function idle() { quietly(look); return EVERY; }
function reopen() { if (Date.now() - born > SETTLE) quietly(function () { click(null, true); }); }

#!/usr/bin/env python3
"""Drive fm46 (vc 2105046) on redroid Android 13 over adb - pass 3.

Pass 2 proved the share/open flows reach the system "Open with" chooser.
This pass taps through the chooser into the real Package installer, completes
the save flow into an allowed folder, and walks onboarding to the apps list.
"""
import glob, os, random, re, subprocess, time
import xml.etree.ElementTree as ET

DEV = os.environ.get("ANDROID_SERIAL", "localhost:5555")
S = ["adb", "-s", DEV]
OUT = "out"
os.makedirs(OUT, exist_ok=True)
FMPKG = "local.camerafiles.merged2.plus2"
AUTH = "content://local.camerafiles.merged2.plus2.fmfiles"
APK = "/sdcard/Download/fm46.apk"


def log(m):
    print(m, flush=True)


def run(args, timeout=300, binary=False):
    try:
        r = subprocess.run(S + args, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log("TIMEOUT adb " + " ".join(args))
        return b""
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def shell(cmd, timeout=300):
    return run(["shell", cmd], timeout)


def save(name, text):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(text)


def shot(tag):
    data = run(["exec-out", "screencap", "-p"], binary=True)
    with open(os.path.join(OUT, "shot-%s.png" % tag), "wb") as f:
        f.write(data)
    log("SHOT %s bytes=%d" % (tag, len(data)))


def dump(tag):
    xml = ""
    for att in range(4):
        flag = " --compressed" if att % 2 else ""
        shell("rm -f /sdcard/ui.xml")
        shell("uiautomator dump%s /sdcard/ui.xml" % flag)
        xml = shell("cat /sdcard/ui.xml")
        if xml.strip().startswith("<?xml"):
            break
        time.sleep(1)
    if not xml.strip().startswith("<?xml"):
        log("UI DUMP FAIL %s" % tag)
        return None
    try:
        return ET.fromstring(xml)
    except Exception as e:
        log("UI PARSE FAIL %s %s" % (tag, e))
        return None


def items(root):
    for n in root.iter("node"):
        b = n.get("bounds", "")
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        c = None
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            c = ((x1 + x2) // 2, (y1 + y2) // 2)
        yield n, b, c


def show(root, tag):
    log("---- UI %s ----" % tag)
    if root is None:
        log(" (no dump)")
        return
    for n, b, c in items(root):
        t = (n.get("text", "") or "").strip()
        d = (n.get("content-desc", "") or "").strip()
        i = (n.get("resource-id", "") or "").strip()
        if t or d:
            log(" %s text='%s' desc='%s' id='%s' click=%s bounds=%s"
                % (n.get("class", "").split(".")[-1], t[:60], d[:40], i, n.get("clickable"), b))


def top_text(root):
    if root is None:
        return ""
    parts = []
    for n, b, c in items(root):
        t = (n.get("text", "") or n.get("content-desc", "")).strip()
        if t:
            parts.append(t)
    return " | ".join(parts[:60])


def find(root, pat, clickable=False):
    if root is None:
        return None
    rx = re.compile(pat, re.I)
    for n, b, c in items(root):
        t = (n.get("text", "") or "").strip()
        d = (n.get("content-desc", "") or "").strip()
        i = (n.get("resource-id", "") or "").strip()
        if not (rx.search(t) or rx.search(d) or rx.search(i) or rx.search(" ".join([t, d, i]))):
            continue
        if clickable and n.get("clickable") != "true":
            continue
        if c:
            return (c, (t or d))
    return None


def back_until(pat, tries=6, tag="back"):
    """Press back until the focused window matches pat."""
    for i in range(tries):
        if re.search(pat, current_focus(), re.I):
            return True
        log("BACK %s %d" % (tag, i))
        shell("input keyevent 4")
        time.sleep(2)
    return re.search(pat, current_focus(), re.I) is not None


def tap(x, y, tag=""):
    log("TAP %s %d,%d" % (tag, x, y))
    shell("input tap %d %d" % (x, y))
    time.sleep(2)


def tap_text(root, pat, tag, fallback=None):
    hit = find(root, pat)
    if hit:
        tap(hit[0][0], hit[0][1], "%s '%s'" % (tag, hit[1][:30]))
        return True
    if fallback:
        tap(fallback[0], fallback[1], "%s fallback" % tag)
        return True
    log("TAP-TEXT miss %s /%s" % (tag, pat))
    return False


def share_uri():
    return AUTH + "/storage/emulated/0/Download/fm46.apk"


def start_intent(action, comp, extra=()):
    cmd = ("am start -a %s -t application/vnd.android.package-archive -d %s -n %s/%s %s"
           % (action, share_uri(), FMPKG, comp, extra))
    log("INTENT " + cmd)
    log(shell(cmd).strip()[:400])


def current_focus():
    return shell("dumpsys window 2>/dev/null | grep -E 'mCurrentFocus|mFocusedApp' | head -3").strip()


def wait_focus(pat, secs=40):
    """Poll the focused window until it matches pat; return True on match."""
    for _ in range(secs // 2):
        f = current_focus()
        if re.search(pat, f, re.I):
            return True
        time.sleep(2)
    return False


def chooser_to_installer(tag):
    """In the Open with chooser: pick Package installer, then Just once."""
    ok = wait_focus(r"ResolverActivity", 40)
    log("%s-chooser-appeared=%s" % (tag, ok))
    shot(tag + "-chooser")
    r = dump(tag + "-chooser")
    show(r, tag + "-chooser")
    hit = find(r, r"^Package installer$") if r else None
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-pick-installer")
    else:
        tap(250, 844, tag + "-pick-installer-fallback")
    time.sleep(2)
    shot(tag + "-after-pick")
    r2 = dump(tag + "-after-pick")
    show(r2, tag + "-after-pick")
    j = find(r2, r"^Just once$|^مرة واحدة$") if r2 else None
    if j:
        tap(j[0][0], j[0][1], tag + "-just-once")
    else:
        tap(461, 1120, tag + "-just-once-fallback")
    time.sleep(5)
    shot(tag + "-installer")
    r3 = dump(tag + "-installer")
    show(r3, tag + "-installer")
    save(tag + "-installer-text.txt", top_text(r3))
    log("%s-FOCUS %s" % (tag, current_focus().replace("\n", " ")))
    return r3


def ensure_onboarded():

    """Launch the app and walk the first-run onboarding to the file manager home."""
    shell("am start -n %s/local.camerafiles.merged.HubActivity" % FMPKG)
    time.sleep(4)
    r = dump("OB0")
    show(r, "OB0")
    tap_text(r, r"مدير الملفات", "OB1", fallback=(360, 321))
    time.sleep(3)
    for i in range(10):
        r = dump("OB%d" % (i + 2))
        show(r, "OB%d" % (i + 2))
        if r is None:
            break
        if find(r, r"switch_widget"):
            sw = find(r, r"switch_widget")
            tap(sw[0][0], sw[0][1], "OB-switch")
            time.sleep(2)
            shot("OB-after-switch")
            shell("input keyevent 4")
            time.sleep(3)
            continue
        if find(r, r"NEXT|التالي"):
            shot("OB-%d-onboard" % i)
            tap_text(r, r"NEXT|التالي", "OB-next-%d" % i)
            time.sleep(2)
            continue
        break
    time.sleep(2)
    shot("OB-home")
    r = dump("OB-home")
    show(r, "OB-home")
    save("OB-home.txt", top_text(r))
    return r



def open_apk_by_route(tag):
    """Flow 4 by the real route: app home -> Main storage -> Download -> tap fm46.apk."""
    shell("input keyevent 4")
    time.sleep(2)
    shell("am start -n %s/local.camerafiles.merged.HubActivity" % FMPKG)
    time.sleep(4)
    r = dump(tag + "-hub")
    show(r, tag + "-hub")
    tap_text(r, r"\u0645\u062f\u064a\u0631 \u0627\u0644\u0645\u0644\u0641\u0627\u062a", tag + "-fm", fallback=(360, 321))
    time.sleep(4)
    r = dump(tag + "-home")
    show(r, tag + "-home")
    hit = find(r, r"Main storage") if r is not None else None
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-storage")
    else:
        tap(138, 360, tag + "-storage-fb")
    time.sleep(4)
    shot(tag + "-storage")
    r = dump(tag + "-st")
    show(r, tag + "-st")
    hit = find(r, r"^Download$") if r is not None else None
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-download")
    else:
        log(tag + "-ROUTE: no Download folder")
        return False
    time.sleep(4)
    shot(tag + "-download")
    r = dump(tag + "-dl")
    show(r, tag + "-dl")
    save(tag + "-dl.txt", top_text(r))
    hit = find(r, r"fm46\.apk") if r is not None else None
    if not hit:
        log(tag + "-ROUTE: fm46.apk not visible in Download")
        return False
    tap(hit[0][0], hit[0][1], tag + "-apk")
    time.sleep(6)
    shot(tag + "-after-open")
    log(tag + "-FOCUS " + current_focus().replace("\n", " "))
    r = dump(tag + "-res")
    show(r, tag + "-res")
    upd = find(r, r"^UPDATE$") if r is not None else None
    if upd:
        tap(upd[0][0], upd[0][1], tag + "-update")
        time.sleep(8)
        shot(tag + "-after-update")
        log(tag + "-UPDATE-FOCUS " + current_focus().replace("\n", " "))
        r = dump(tag + "-upd")
        show(r, tag + "-upd")
        tap_chooser(tag + "-upd-inst")
        return True
    tap_chooser(tag + "-inst")
    return True



def long_press(x, y, ms=900, tag=""):
    log("LONGPRESS %s %d,%d" % (tag, x, y))
    shell("input swipe %d %d %d %d %d" % (x, y, x, y, ms))
    time.sleep(2)


def type_pin(pin):
    for ch in pin:
        shell("input keyevent KEYCODE_%s" % ch)
        time.sleep(0.35)


def pick_file(tag, name="codec-probe"):
    """Walk the system file picker to the pushed probe apk."""
    for i in range(4):
        r = dump(tag + "-p%d" % i)
        show(r, tag + "-p%d" % i)
        h = find(r, name)
        if h:
            tap(h[0][0], h[0][1], tag + "-file")
            return True
        for pat in (r"^redroid", r"^Download$", r"^Main storage$", r"^Downloads$"):
            h2 = find(r, pat)
            if h2:
                tap(h2[0][0], h2[0][1], tag + "-nav")
                break
        time.sleep(3)
    return False


def ala_suite():
    """ala v2 vc41: 8 runbook items, per-item verdicts."""
    ALA = "/tmp/apk/ala-v2-41-signed-80abbb80.apk"
    for alt in ("/tmp/apk/ala-v2-40-signed-fed754d0.apk", "/tmp/apk/ala-v2-39-signed-a600e39e.apk"):
        if not os.path.exists(ALA):
            ALA = alt
    PROBE = "/tmp/apk/codec-probe-c084c15c.apk"
    APKG = "top.niunaijun.blackboxa32.v2"
    CALC = APKG + "/top.niunaijun.blackboxa.view.vault.CalculatorActivity"
    PIN = "".join(random.choice("0123456789") for _ in range(6))
    log("########## ALA (vc41, 8 items) ##########")
    log("ALA-install: " + run(["install", "-r", ALA]).strip()[-300:])
    import hashlib as _h
    log("ALA-md5: " + _h.md5(open(ALA, "rb").read()).hexdigest())
    log("ALA-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -2" % APKG).strip().replace("\n", " ; "))
    if os.path.exists(PROBE):
        log("ALA-push: " + run(["push", PROBE, "/sdcard/Download/codec-probe.apk"]).strip()[-120:])
    shell("pm clear %s" % APKG)
    shell("logcat -c")
    time.sleep(1)
    shell("am start -n %s" % CALC)
    time.sleep(8)

    # ---------------- item 1: calculator opens, no crash, keypad order
    log("ALA-ITEM1-start")
    shot("A1-calc")
    r = dump("A1")
    show(r, "A1")
    log("A1-TEXT " + top_text(r)[:700])
    keys = ["C", "7", "8", "9", "4", "5", "6", "1", "2", "3", "0", "=", "+", "-", "x", "\u00d7", "\u00f7", "%"]
    present = [k for k in keys if find(r, "^" + re.escape(k) + "$")]
    log("A1-KEYS " + ",".join(present))
    lc = shell("logcat -d -v time")
    save("ala-logcat-1.txt", lc)
    fatal = [l for l in lc.splitlines() if "FATAL EXCEPTION" in l]
    log("A1-FATAL %d" % len(fatal))
    for l in fatal[:6]:
        log("A1L " + l[:190])

    # ---------------- item 2: PIN setup then unlock into the vault
    log("ALA-ITEM2-start")
    for attempt in (1, 2):
        r = dump("A2-setup%d" % attempt)
        show(r, "A2-setup%d" % attempt)
        log("A2-setup%d-TEXT %s" % (attempt, top_text(r)[:400]))
        f1 = find(r, r"pin1")
        f2 = find(r, r"pin2")
        if not f1 or not f2:
            break
        tap(f1[0][0], f1[0][1], "A2-pin1-%d" % attempt)
        type_pin(PIN)
        shell("input keyevent 4")
        time.sleep(1)
        r = dump("A2-kb%d" % attempt)
        f2 = find(r, r"pin2")
        if f2:
            tap(f2[0][0], f2[0][1], "A2-pin2-%d" % attempt)
            type_pin(PIN)
            shell("input keyevent 4")
            time.sleep(1)
        r = dump("A2-filled%d" % attempt)
        log("A2-filled%d-TEXT %s" % (attempt, top_text(r)[:300]))
        sv = find(r, r"^SAVE$")
        if sv:
            tap(sv[0][0], sv[0][1], "A2-save-%d" % attempt)
        time.sleep(7)
        r = dump("A2-after%d" % attempt)
        show(r, "A2-after%d" % attempt)
        log("A2-after%d-TEXT %s" % (attempt, top_text(r)[:400]))
        if not find(r, r"pin1"):
            break
    log("A2-PIN random, not logged")
    r = dump("A1b-calc")
    show(r, "A1b-calc")
    log("A1b-TEXT " + top_text(r)[:600])
    present2 = [k for k in ["C", "7", "8", "9", "4", "5", "6", "1", "2", "3", "0", "=", "+", "-", "\u00d7", "\u00f7", "%"] if find(r, "^" + re.escape(k) + "$")]
    log("A1b-KEYS " + ",".join(present2))
    # unlock: tap the PIN digits on the keypad, then '=' (BACK would exit the calculator)
    shell("am start -n %s" % CALC)
    time.sleep(7)
    r = dump("A2-calc")
    show(r, "A2-calc")
    log("A2-calc-TEXT " + top_text(r)[:500])
    for i, d in enumerate(PIN):
        h = find(r, "^" + d + "$")
        if h:
            tap(h[0][0], h[0][1], "A2-key-%d" % i)
        else:
            log("A2-key-%d missing" % i)
    time.sleep(1)
    r = dump("A2-typed")
    log("A2-typed-TEXT " + top_text(r)[:300])
    eq = find(r, r"^=$")
    if eq:
        tap(eq[0][0], eq[0][1], "A2-eq")
    time.sleep(4)
    lc2 = shell("logcat -d -v time")
    save("ala-logcat-2.txt", lc2)
    fat2 = [l for l in lc2.splitlines() if "FATAL EXCEPTION" in l or "AndroidRuntime" in l or "blackboxa" in l.lower()]
    log("A2-LOGCAT-LINES %d" % len(fat2))
    for l in fat2[-40:]:
        log("A2L " + l[:190])
    log("A2-ACT " + shell("dumpsys activity activities | grep -m3 -E 'mResumedActivity|mFocusedApp'").replace("\n", " ")[:300])
    time.sleep(3)
    shot("A2-vault")
    r = dump("A2-vault")
    show(r, "A2-vault")
    log("A2-vault-TEXT " + top_text(r)[:800])
    log("A2-FOCUS " + current_focus().replace("\n", " "))
    log("A2-USER0 " + ("YES" if find(r, r"User 0") else "NO"))
    log("A2-ITEM2-done")

    # ---------------- item 3: import the codec probe and run it
    log("ALA-ITEM3-start")
    add = None
    for pat in (r"^\+$", r"^ADD$", r"^Add$", r"Import", r"IMPORT", r"Install"):
        add = find(r, pat)
        if add:
            log("A3-add-control " + pat)
            break
    if add:
        tap(add[0][0], add[0][1], "A3-add")
        time.sleep(4)
        r = dump("A3-picker")
        show(r, "A3-picker")
        log("A3-picker-TEXT " + top_text(r)[:500])
        pick_file("A3")
        time.sleep(6)
        shot("A3-after-import")
        r = dump("A3-after-import")
        show(r, "A3-after-import")
        log("A3-after-import-TEXT " + top_text(r)[:600])
    else:
        log("A3: no add/import control found")
    # launch the imported app
    h = find(r, r"probe|codec")
    if h:
        tap(h[0][0], h[0][1], "A3-launch-probe")
        time.sleep(9)
        shot("A3-probe")
        r = dump("A3-probe")
        show(r, "A3-probe")
        log("A3-probe-TEXT " + top_text(r)[:500])
        log("A3-HEX " + ("FOUND" if find(r, r"FOUND") else ("MISSING" if find(r, r"MISSING") else "unknown")))
    else:
        log("A3: probe not in the list")

    # ---------------- item 7: rename an app inside the vault
    log("ALA-ITEM7-start")
    shell("am start -n %s" % CALC)
    time.sleep(6)
    type_pin(PIN)
    time.sleep(1)
    r = dump("A7-calc")
    eq = find(r, r"^=$")
    if eq:
        tap(eq[0][0], eq[0][1], "A7-eq")
    time.sleep(7)
    r = dump("A7-vault")
    show(r, "A7-vault")
    log("A7-vault-TEXT " + top_text(r)[:600])
    row = find(r, r"probe|codec")
    if row:
        long_press(row[0][0], row[0][1], 1000, "A7-longpress")
        r = dump("A7-menu")
        show(r, "A7-menu")
        log("A7-menu-TEXT " + top_text(r)[:500])
        ren = find(r, r"Rename")
        if ren:
            tap(ren[0][0], ren[0][1], "A7-rename")
            time.sleep(3)
            r = dump("A7-dialog")
            show(r, "A7-dialog")
            log("A7-dialog-TEXT " + top_text(r)[:400])
            box = find(r, r"EditText|name|Name")
            if box:
                tap(box[0][0], box[0][1], "A7-field")
                shell("input keyevent KEYCODE_MOVE_END")
                for _ in range(20):
                    shell("input keyevent KEYCODE_DEL")
                shell("input text MyProbe")
                time.sleep(1)
            sav = find(r, r"^Save$|^SAVE$|^OK$")
            if sav:
                tap(sav[0][0], sav[0][1], "A7-save")
            time.sleep(4)
            shot("A7-renamed")
            r = dump("A7-renamed")
            show(r, "A7-renamed")
            log("A7-renamed-TEXT " + top_text(r)[:500])
        else:
            log("A7: no Rename item in the long-press menu")
    else:
        log("A7: no app row to long-press")

    # ---------------- item 5/8: copy survives uninstalling the original
    log("ALA-ITEM58-start")
    log("A58-uninstall: " + shell("pm uninstall probe.codec").strip()[:120])
    log("A58-installed: " + shell("pm list packages | grep -c probe.codec").strip())
    shell("am start -n %s" % CALC)
    time.sleep(6)
    type_pin(PIN)
    time.sleep(1)
    r = dump("A58-calc")
    eq = find(r, r"^=$")
    if eq:
        tap(eq[0][0], eq[0][1], "A58-eq")
    time.sleep(7)
    r = dump("A58-vault")
    show(r, "A58-vault")
    log("A58-vault-TEXT " + top_text(r)[:600])
    row = find(r, r"probe|codec|MyProbe")
    if row:
        tap(row[0][0], row[0][1], "A58-launch")
        time.sleep(10)
        shot("A58-launched")
        r = dump("A58-launched")
        show(r, "A58-launched")
        log("A58-launched-TEXT " + top_text(r)[:500])
        log("A58-FOCUS " + current_focus().replace("\n", " "))
    else:
        log("A58: app row gone from the list")

    # ---------------- item 4: spaces, rename, persistence
    log("ALA-ITEM4-start")
    r = dump("A4-vault")
    st = None
    for pat in (r"Settings", r"SETTINGS", r"\u2699", r"More options"):
        st = find(r, pat)
        if st:
            log("A4-settings-control " + pat)
            break
    if st:
        tap(st[0][0], st[0][1], "A4-settings")
        time.sleep(4)
        r = dump("A4-settings")
        show(r, "A4-settings")
        log("A4-settings-TEXT " + top_text(r)[:600])
        ns = find(r, r"New space|NEW SPACE|Add space|Create")
        if ns:
            tap(ns[0][0], ns[0][1], "A4-new-space")
            time.sleep(5)
            shot("A4-new-space")
            r = dump("A4-after-new")
            show(r, "A4-after-new")
            log("A4-after-new-TEXT " + top_text(r)[:600])
            ren = find(r, r"Rename")
            if ren:
                tap(ren[0][0], ren[0][1], "A4-rename")
                time.sleep(3)
                r = dump("A4-rename-dialog")
                show(r, "A4-rename-dialog")
                box = find(r, r"EditText")
                if box:
                    tap(box[0][0], box[0][1], "A4-field")
                    shell("input text SpaceA")
                sav = find(r, r"^Save$|^SAVE$|^OK$")
                if sav:
                    tap(sav[0][0], sav[0][1], "A4-save")
                time.sleep(3)
                shot("A4-renamed")
                r = dump("A4-renamed")
                show(r, "A4-renamed")
                log("A4-renamed-TEXT " + top_text(r)[:600])
            else:
                log("A4: no Rename control on the spaces list")
        else:
            log("A4: no New space control")
        # restart and check persistence
        shell("am force-stop %s" % APKG)
        time.sleep(2)
        shell("am start -n %s" % CALC)
        time.sleep(6)
        type_pin(PIN)
        time.sleep(1)
        r = dump("A4-calc2")
        eq = find(r, r"^=$")
        if eq:
            tap(eq[0][0], eq[0][1], "A4-eq2")
        time.sleep(7)
        shot("A4-after-restart")
        r = dump("A4-after-restart")
        show(r, "A4-after-restart")
        log("A4-after-restart-TEXT " + top_text(r)[:800])
    else:
        log("A4: no settings control found")
    lc = shell("logcat -d -v time")
    save("ala-logcat-2.txt", lc)
    hits = [l for l in lc.splitlines() if re.search(r"FATAL EXCEPTION|NoClassDefFoundError|commons\.codec|blackboxa32\.v2", l)]
    log("ALA-LOG %d lines" % len(hits))
    for l in hits[:25]:
        log("ALAL " + l[:190])
    log("########## ALA done ##########")


def save_mode_probe(tag="S"):
    """What does the app's own SAVE_FILE mode look like, and what does the top-bar tick do?"""
    log("########## %s: save-mode probe ##########" % tag)
    back_until(r"local.camerafiles", 6, tag + "-pre")
    shell("am force-stop %s" % FMPKG)
    time.sleep(2)
    log(shell("am start -a local.camerafiles.merged.SAVE_FILE -d %s -t application/vnd.android.package-archive -n %s/local.camerafiles.merged.activity.MainActivity 2>&1" % (share_uri(), FMPKG)).strip()[:250])
    time.sleep(9)
    r = dump(tag + "1")
    show(r, tag + "1")
    h = find(r, r"^Main storage$")
    if h:
        tap(h[0][0], h[0][1], tag + "-storage")
    time.sleep(4)
    r = dump(tag + "2")
    show(r, tag + "2")
    h = find(r, r"^Download$")
    if h:
        tap(h[0][0], h[0][1], tag + "-download")
    time.sleep(4)
    shot(tag + "3-download")
    r = dump(tag + "3")
    show(r, tag + "3")
    log(tag + "3-TEXT " + top_text(r)[:500])
    log(tag + "-ls-before: " + shell("ls -l /sdcard/Download").strip().replace("\n", " ; ")[:300])
    tick = find(r, r"^\u2713$")
    if tick:
        tap(tick[0][0], tick[0][1], tag + "-tick")
        time.sleep(5)
        shot(tag + "4-after-tick")
        r4 = dump(tag + "4")
        show(r4, tag + "4")
        log(tag + "4-TEXT " + top_text(r4)[:500])
    else:
        log(tag + "-no tick button in the bar")
    log(tag + "-ls-after: " + shell("ls -l /sdcard/Download").strip().replace("\n", " ; ")[:300])


def fm50_suite():
    """fm50: sharing a file must open the file manager with the save-here item in the top bar."""
    log("########## M: fm50 save-here flow ##########")
    parts = sorted(glob.glob("/tmp/apk/fm51.part.*")) or sorted(glob.glob("/tmp/apk/fm50c.part.*"))
    log("M-parts: %d %s" % (len(parts), ",".join(os.path.basename(p) for p in parts)))
    if not parts:
        log("M: no fm51/fm50c parts in the release")
        return
    with open("/tmp/apk/fm50.apk", "wb") as f:
        for p in parts:
            f.write(open(p, "rb").read())
    import hashlib
    log("M-md5: " + hashlib.md5(open("/tmp/apk/fm50.apk", "rb").read()).hexdigest())
    log("M-install: " + run(["install", "-r", "/tmp/apk/fm50.apk"]).strip()[-300:])
    log("M-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -2" % FMPKG).strip().replace("\n", " ; "))
    shell("rm -f /sdcard/Movies/*")
    log("M-movies-before: " + shell("ls /sdcard/Movies").strip().replace("\n", " ; "))
    # first launch: what the app does on a fresh install, and give it a folder
    shell("am force-stop %s" % FMPKG)
    time.sleep(1)
    shell("am start -n %s/local.camerafiles.merged.activity.MainActivity" % FMPKG)
    time.sleep(8)
    r = dump("M0-app")
    show(r, "M0-app")
    log("M0-TEXT " + top_text(r)[:500])
    log("M0-FOCUS " + current_focus().replace("\n", " "))
    h = find(r, r"USE THIS FOLDER")
    if h:
        tap(h[0][0], h[0][1], "M0-use-folder")
        time.sleep(4)
        r = dump("M0b")
        show(r, "M0b")
        log("M0b-TEXT " + top_text(r)[:400])
        a = find(r, r"^Allow$|^ALLOW$|Allow access")
        if a:
            tap(a[0][0], a[0][1], "M0-allow")
            time.sleep(4)
            r = dump("M0c")
            show(r, "M0c")
            log("M0c-TEXT " + top_text(r)[:400])
    shell("am force-stop %s" % FMPKG)
    time.sleep(2)
    shell("logcat -c")
    start_intent("android.intent.action.SEND", "local.camerafiles.merged.SaveIn",
                 "--eu android.intent.extra.STREAM " + share_uri())
    time.sleep(4)
    log("M-FOCUS-early " + current_focus().replace("\n", " "))
    log("M-SAVEHERE-LOG1 " + shell("logcat -d -s SaveHere:V | tail -6").strip().replace("\n", " || ")[:700])
    time.sleep(5)
    shot("M1-after-share")
    r = dump("M1")
    show(r, "M1")
    log("M1-FOCUS " + current_focus().replace("\n", " "))
    log("M1-TEXT " + top_text(r)[:700])
    log("M1-picker=" + ("YES" if "documentsui" in current_focus() else "NO"))
    h = find(r, r"\u062d\u0641\u0638 \u0647\u0646\u0627")
    if not h:
        mo = find(r, r"More options")
        if mo:
            tap(mo[0][0], mo[0][1], "M1b-overflow")
            time.sleep(3)
            r = dump("M1b")
            show(r, "M1b")
            log("M1b-TEXT " + top_text(r)[:600])
            h = find(r, r"\u062d\u0641\u0638 \u0647\u0646\u0627")
    if h:
        tap(h[0][0], h[0][1], "M2-save-here")
        time.sleep(5)
        shot("M2-after-save-here")
        r = dump("M2")
        show(r, "M2")
        log("M2-TEXT " + top_text(r)[:700])
    else:
        log("M2: no save-here item anywhere")
        shot("M2-no-item")
    log("M-SAVEHERE-LOG2 " + shell("logcat -d -s SaveHere:V | tail -8").strip().replace("\n", " || ")[:900])
    log("M-movies-after: " + shell("ls -l /sdcard/Movies").strip().replace("\n", " ; ")[:400])
    log("M-sdroot-after: " + shell("ls -l /sdcard | grep -i fm46").strip().replace("\n", " ; ")[:400])
    log("M-dl-after: " + shell("ls -l /sdcard/Download | grep -i apk").strip().replace("\n", " ; ")[:400])
    log("M-FOCUS-end " + current_focus().replace("\n", " "))


# ---------------------------------------------------------------- setup
log("########## SETUP ##########")
log("adb devices: " + shell("adb devices").strip().replace("\n", " ; "))
boot = shell("getprop sys.boot_completed").strip()
log("boot_completed='" + boot + "'")
if boot != "1":
    log("DEVICE NOT AVAILABLE - the emulator did not come up on this runner")
    log("########## DONE ##########")
    raise SystemExit(0)
log(shell("getprop ro.build.version.release").strip() + " sdk=" +
    shell("getprop ro.build.version.sdk").strip())
log(run(["install", "-r", "/tmp/apk/fm46.apk"]).strip()[-400:])
_fp = sorted(glob.glob("/tmp/apk/fm54.part.*")) or sorted(glob.glob("/tmp/apk/fm53.part.*"))
if _fp:
    with open("/tmp/apk/fm54.apk", "wb") as _f:
        for _x in _fp:
            _f.write(open(_x, "rb").read())
    import hashlib as _hh
    log("F-md5: " + _hh.md5(open("/tmp/apk/fm54.apk", "rb").read()).hexdigest())
    log("F-install: " + run(["install", "-r", "/tmp/apk/fm54.apk"]).strip()[-300:])
    log("F-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -2" % FMPKG).strip().replace("\n", " ; "))
log(shell("appops set %s REQUEST_INSTALL_PACKAGES allow" % FMPKG).strip())
log("appops: " + shell("appops set --uid %s MANAGE_EXTERNAL_STORAGE allow" % FMPKG).strip())
log("appops get: " + shell("appops get %s MANAGE_EXTERNAL_STORAGE" % FMPKG).strip().replace("\n", " ; "))
log(run(["push", "/tmp/apk/fm46.apk", APK]).strip()[-150:])
shell("logcat -c")
# ---------------------------------------------------------------- B: share -> save here
log("########## B: share -> file manager with save-here ##########")
back_until(r"local.camerafiles", 6, "B-pre")
shell("am force-stop %s" % FMPKG)
time.sleep(2)
shell("rm -f /sdcard/Movies/*")
log("B-movies-before: " + shell("ls /sdcard/Movies").strip().replace("\n", " ; "))
shell("logcat -c")
start_intent("android.intent.action.SEND", "local.camerafiles.merged.SaveIn",
             "--eu android.intent.extra.STREAM " + share_uri())
time.sleep(8)
shot("B1-file-manager")
rb = dump("B1")
show(rb, "B1")
log("B1-FOCUS " + current_focus().replace("\n", " "))
log("B1-TEXT " + top_text(rb)[:700])
log("B-SAVEHERE-LOG " + shell("logcat -d -s SaveHere:V | tail -4").strip().replace("\n", " || ")[:500])
# walk into a folder: the save item lives on the file list, not the home screen
hit = find(rb, r"^Main storage$")
if hit:
    tap(hit[0][0], hit[0][1], "B1-storage")
    time.sleep(4)
    rb = dump("B1c")
    show(rb, "B1c")
    log("B1c-TEXT " + top_text(rb)[:600])
    d = find(rb, r"^Movies$") or find(rb, r"^Download$")
    if d:
        tap(d[0][0], d[0][1], "B1-target-folder")
        time.sleep(4)
        shot("B2-in-download")
        rb = dump("B2")
        show(rb, "B2")
        log("B2-TEXT " + top_text(rb)[:700])
hit = find(rb, r"\u062d\u0641\u0638 \u0647\u0646\u0627")
if not hit:
    mo = find(rb, r"More options")
    if mo:
        tap(mo[0][0], mo[0][1], "B2b-overflow")
        time.sleep(3)
        rb = dump("B2b")
        show(rb, "B2b")
        log("B2b-TEXT " + top_text(rb)[:500])
        hit = find(rb, r"\u062d\u0641\u0638 \u0647\u0646\u0627")
if hit:
    shot("B3-save-here-found")
    tap(hit[0][0], hit[0][1], "B3-save")
    time.sleep(6)
    shot("B4-after-save")
    rb4 = dump("B4")
    show(rb4, "B4")
    log("B4-TEXT " + top_text(rb4)[:600])
    log("B4-FOCUS " + current_focus().replace("\n", " "))
    nu = find(rb4, r"Navigate up")
    if nu:
        tap(nu[0][0], nu[0][1], "B5-up")
        time.sleep(2)
        rb5 = dump("B5")
        m5 = find(rb5, r"^Movies$")
        if m5:
            tap(m5[0][0], m5[0][1], "B5-movies")
            time.sleep(3)
            shot("B5-movies-after-save")
            rb5b = dump("B5b")
            show(rb5b, "B5b")
            log("B5b-TEXT " + top_text(rb5b)[:700])
else:
    log("B3: no save-here item on screen")
log("B-SAVEHERE-LOG2 " + shell("logcat -d -s SaveHere:V | tail -6").strip().replace("\n", " || ")[:700])
log("B-movies-after: " + shell("ls -l /sdcard/Movies").strip().replace("\n", " ; ")[:300])
log("B-dl-after: " + shell("ls -l /sdcard/Download | grep -i fm46").strip().replace("\n", " ; ")[:300])
log("B-movies-md5: " + shell("md5sum /sdcard/Movies/fm46.apk").strip().replace("\n", " ; ")[:200])
log("B-any: " + shell("find /sdcard -name '*fm46*' 2>/dev/null | head -10").strip().replace("\n", " ; ")[:400])
log("########## B section done ##########")
try:
    ala_suite()
except SystemExit:
    raise
except Exception as e:
    log("ALA-SUITE-EXC " + repr(e)[:300])




if any(os.path.exists(p) for p in ("/tmp/apk/ala-v2-41-signed-80abbb80.apk", "/tmp/apk/ala-v2-40-signed-fed754d0.apk")):
    ala_suite()
ensure_onboarded()

def tap_chooser(tag):
    if not wait_focus("ResolverActivity", 30):
        log(tag + "-NO RESOLVER")
    r = dump(tag + "-ch")
    show(r, tag + "-ch")
    hit = find(r, r"Package installer")
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-pkg")
    else:
        tap(218, 976, tag + "-pkg-fb")
    time.sleep(1)
    r2 = dump(tag + "-ch2")
    show(r2, tag + "-ch2")
    j = find(r2, r"Just once")
    if j:
        tap(j[0][0], j[0][1], tag + "-once")
    else:
        tap(460, 1120, tag + "-once-fb")
    time.sleep(5)
    shot(tag + "-after-pkg")
    log(tag + "-FOCUS2 " + current_focus().replace("\n", " "))
    r3 = dump(tag + "-res")
    show(r3, tag + "-res")


# ---------------------------------------------------------------- diag: root
log("########## DIAG ##########")
log(shell("id").strip())
log(shell("adb root").strip()[:200])
time.sleep(2)

# ---------------------------------------------------------------- A: share -> install
log("########## A: share -> install ##########")
start_intent("android.intent.action.SEND", "local.camerafiles.merged.ApksInstall",
             "--eu android.intent.extra.STREAM " + share_uri())
time.sleep(8)
shot("A1-after-share")
log("A1-FOCUS " + current_focus().replace("\n", " "))
log("A1-CACHE: " + shell("ls -l /data/data/%s/cache/apks_in 2>&1" % FMPKG).strip().replace("\n", " ; "))
log("A1-ACTIVITIES: " + shell("dumpsys activity activities | grep -E 'mResumedActivity|ResumedActivity' | head -3").strip().replace("\n", " ; "))
log("A1-LOGCAT: " + shell("logcat -d -v brief | grep -i -E 'ActivityNotFound|SecurityException|Permission Denial|FileProv|apks_in|PackageInstaller|install' | tail -25").strip().replace("\n", " ; ")[:2000])
ra = dump("A1")
show(ra, "A1")
tap_chooser("A2")

# ---------------------------------------------------------------- D: open apk -> install
log("########## D: open apk -> install ##########")
log("D-ROUTE-OK " + str(open_apk_by_route("D")))
shell("input keyevent 4")
time.sleep(2)
start_intent("android.intent.action.VIEW", "local.camerafiles.merged.ApksInstall")
time.sleep(8)
shot("D1-after-open")
log("D1-FOCUS " + current_focus().replace("\n", " "))
log("D1-LOGCAT: " + shell("logcat -d -v brief | grep -i -E 'ActivityNotFound|SecurityException|Permission Denial|FileProv|apks_in' | tail -20").strip().replace("\n", " ; ")[:1500])
rd = dump("D1")
show(rd, "D1")
tap_chooser("D2")

# control: can the shell open a package-archive view at all right now?
log("D-CTRL: " + shell("am start -a android.intent.action.VIEW -t application/vnd.android.package-archive -d %s 2>&1" % share_uri()).strip()[:400])
time.sleep(4)
shot("D2-control")
log("D2-FOCUS " + current_focus().replace("\n", " "))
shell("input keyevent 4")
time.sleep(2)

# ---------------------------------------------------------------- C: multi-select
log("########## C: multi-select ##########")
back_until(r"local.camerafiles", 6, "C-pre")
shell("am force-stop %s" % FMPKG)
time.sleep(2)
log(shell("am start -n %s/local.camerafiles.merged.HubActivity 2>&1" % FMPKG).strip()[:200])
time.sleep(4)
rc = dump("C0")
show(rc, "C0")
shot("C0-hub")
hit = find(rc, r"^\u0645\u062f\u064a\u0631 \u0627\u0644\u0645\u0644\u0641\u0627\u062a$")
if hit:
    tap(hit[0][0], hit[0][1], "C1-filemanager")
else:
    tap(360, 321, "C1-filemanager-fb")
time.sleep(4)
rc = dump("C2")
show(rc, "C2")
hit = find(rc, r"^Main storage$")
if hit:
    tap(hit[0][0], hit[0][1], "C2-storage")
else:
    tap(138, 359, "C2-storage-fb")
time.sleep(4)
rc = dump("C3")
show(rc, "C3")
hit = find(rc, r"^Download$")
if hit:
    tap(hit[0][0], hit[0][1], "C3-download")
else:
    tap(220, 638, "C3-download-fb")
time.sleep(4)
shot("C4-download")
rc = dump("C4")
show(rc, "C4")
save("C4-text.txt", top_text(rc))


def fnodes(root):
    if root is None:
        return []
    return [c for n, b, c in items(root) if (n.get("resource-id") or "").endswith("/filename") and c]


rows = fnodes(rc)
log("C4 rows in Download: %d" % len(rows))
if rows:
    x, y = rows[0]
    log("LONGPRESS 0 %d,%d" % (x, y))
    shell("input swipe %d %d %d %d 1200" % (x, y, x, y))
    time.sleep(3)
    shot("C5-select-1")
    rc5 = dump("C5")
    show(rc5, "C5")
    save("C5-text.txt", top_text(rc5))
    log("C5-TEXT " + top_text(rc5)[:400])
    rows2 = fnodes(rc5)
    log("C5 rows after first select: %d" % len(rows2))
    if len(rows2) >= 2:
        x2, y2 = rows2[1]
        tap(x2, y2, "C6-second")
        time.sleep(3)
        shot("C6-select-2")
        rc6 = dump("C6")
        show(rc6, "C6")
        save("C6-text.txt", top_text(rc6))
        log("C6-TEXT " + top_text(rc6)[:400])
        log("C6-FOCUS " + current_focus().replace("\n", " "))
shell("input keyevent 4")
time.sleep(1)

# ---------------------------------------------------------------- I: install test
log("########## I: install test (manus file) ##########")


def cat_parts(prefix, out):
    parts = sorted(glob.glob("/tmp/apk/%s.part.*" % prefix))
    log("parts %s: %d" % (prefix, len(parts)))
    if not parts:
        return False
    with open(out, "wb") as f:
        for p in parts:
            f.write(open(p, "rb").read())
    return True


HAVE_FIX = cat_parts("rel_fix", "/tmp/apk/fix.apk")
HAVE_ORIG = cat_parts("rel_orig", "/tmp/apk/orig.apk")
log("I-parts fix=%s orig=%s" % (HAVE_FIX, HAVE_ORIG))
if not (HAVE_FIX and HAVE_ORIG):
    log("I: skipped, release assets not present")
if HAVE_FIX and HAVE_ORIG:
    log("I-md5: " + shell("md5sum /tmp/apk/fix.apk /tmp/apk/orig.apk 2>&1").strip().replace("\n", " ; "))
    shell("am force-stop %s" % FMPKG)
    log("I-uninstall: " + shell("pm uninstall %s 2>&1" % FMPKG).strip()[:200])
    log("I1-install ORIGINAL: " + run(["install", "/tmp/apk/orig.apk"]).strip()[-500:])
    log("I1-present: " + shell("pm list packages %s 2>&1" % FMPKG).strip()[:120])
    log("I2-install FIXED: " + run(["install", "/tmp/apk/fix.apk"]).strip()[-500:])
    log("I2-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName|firstInstallTime|lastUpdateTime' | head -4" % FMPKG).strip().replace("\n", " ; "))
    log("I3-marker: " + shell("run-as %s sh -c 'echo keepme > files/marker.txt; cat files/marker.txt' 2>&1" % FMPKG).strip()[:200])
    log("I4-reinstall -r (no -d): " + run(["install", "-r", "/tmp/apk/fix.apk"]).strip()[-500:])
    log("I5-marker after: " + shell("run-as %s cat files/marker.txt 2>&1" % FMPKG).strip()[:160])
    log("I5-state: " + shell("dumpsys package %s | grep -E 'versionCode|firstInstallTime|lastUpdateTime' | head -3" % FMPKG).strip().replace("\n", " ; "))
    shell("am start -n %s/local.camerafiles.merged.HubActivity" % FMPKG)
    time.sleep(8)
    shot("I6-app-runs")
    log("I6-FOCUS " + current_focus().replace("\n", " "))
    r6 = dump("I6")
    show(r6, "I6")

# ---------------------------------------------------------------- J: SAVE_FILE mode probe
log("########## J: SAVE_FILE mode probe ##########")
back_until(r"local.camerafiles", 6, "J-pre")
shell("am force-stop %s" % FMPKG)
time.sleep(2)
log(shell("am start -a local.camerafiles.merged.SAVE_FILE -d %s -t application/vnd.android.package-archive -n %s/local.camerafiles.merged.activity.MainActivity 2>&1" % (share_uri(), FMPKG)).strip()[:300])
time.sleep(9)
shot("J1-save-mode")
rj = dump("J1")
show(rj, "J1")
log("J1-FOCUS " + current_focus().replace("\n", " "))
save("J1-text.txt", top_text(rj))
log("J1-TEXT " + top_text(rj)[:600])
hit = find(rj, r"^Main storage$")
if hit:
    tap(hit[0][0], hit[0][1], "J2-storage")
else:
    tap(138, 359, "J2-storage-fb")
time.sleep(4)
shot("J2-storage")
rj2 = dump("J2")
show(rj2, "J2")
log("J2-TEXT " + top_text(rj2)[:600])
hit = find(rj2, r"^Download$")
if hit:
    tap(hit[0][0], hit[0][1], "J3-download")
else:
    tap(220, 638, "J3-download-fb")
time.sleep(4)
shot("J3-download")
rj3 = dump("J3")
show(rj3, "J3")
log("J3-TEXT " + top_text(rj3)[:700])
log("J3-FOCUS " + current_focus().replace("\n", " "))

# ---------------------------------------------------------------- logcat
lc = shell("logcat -d -v time")
save("logcat.txt", lc)
lines = lc.splitlines()
fatal = [i for i, l in enumerate(lines) if "FATAL EXCEPTION" in l]
appfatal = [i for i in fatal if any("local.camerafiles" in lines[j] for j in range(i, min(i + 25, len(lines))))]
log("FATAL LINES: %d (app: %d)" % (len(fatal), len(appfatal)))
for i in appfatal[:4]:
    for l in lines[i:i + 18]:
        log("APPC " + l[:220])
log("########## DONE ##########")

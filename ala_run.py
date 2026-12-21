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

EXTRA_APPS = [("com.google.android.youtube", "YouTube"), ("com.android.chrome", "Chrome"),
              ("com.google.android.apps.maps", "Maps"), ("com.google.android.gm", "Gmail"),
              ("com.instagram.android", "Instagram"), ("com.google.android.apps.photos", "Photos")]


def log(m):
    print(m, flush=True)


def run(args, timeout=300, binary=False):
    try:
        r = subprocess.run(S + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        log("TIMEOUT adb " + " ".join(args))
        return b""
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def shell(cmd, timeout=300):
    return run(["shell", cmd], timeout)


def local(cmd, timeout=900):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    return r.stdout.decode("utf-8", "replace")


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


def find_id(root, ident, clickable=False):
    """Find a node whose resource-id contains ident; return (center, text)."""
    if root is None:
        return None
    for n, b, c in items(root):
        i = (n.get("resource-id", "") or "").strip()
        if ident not in i:
            continue
        if clickable and n.get("clickable") != "true":
            continue
        if c:
            return (c, (n.get("text", "") or "").strip())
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


def launchlog(tag):
    lc = shell("logcat -d -v time | grep -E 'vaultx-launch|vaultx-codec|Settings|BlackBox' | tail -80")
    save("ala-logcat-%s.txt" % tag, lc)
    for l in lc.splitlines()[-60:]:
        log(tag.upper().replace("-", "") + "L " + l[:190])
    lcf = shell("logcat -d -v time | grep -E 'AndroidRuntime|FATAL|probe|ProxyActivity|LauncherActivity|BlackBox|vaultx' | tail -80")
    save("ala-logcat-%s-full.txt" % tag, lcf)
    for l in lcf.splitlines()[-80:]:
        log(tag.upper().replace("-", "") + "F " + l[:190])
    st = shell("dumpsys activity activities | grep -E 'Hist #|topResumedActivity|mResumedActivity' | head -12")
    for l in st.splitlines()[:12]:
        log(tag.upper().replace("-", "") + "S " + l[:190])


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
    ALA = os.environ.get("ALA_APK") or "/tmp/apk/ala.apk"
    if not os.path.exists(ALA):
        ALA = "/tmp/apk/ala-v2-41-signed-80abbb80.apk"
    for alt in ("/tmp/apk/ala-v2-40-signed-fed754d0.apk", "/tmp/apk/ala-v2-39-signed-a600e39e.apk"):
        if not os.path.exists(ALA):
            ALA = alt
    IDENT = "/tmp/apk/identity-probe.apk"
    PROBE = "/tmp/apk/codec-probe.apk"
    if not os.path.exists(PROBE):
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
        h = find_id(r, "btn" + d)
        if not h:
            h = find(r, "^" + re.escape(d) + "$")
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
    # wait for the vault itself (focused activity must leave the calculator)
    vault_ok = False
    for w in range(8):
        foc = current_focus()
        rv = dump("A2-vault%d" % w)
        on_vault = ("view.main.MainActivity" in foc) or find(rv, r"User 0")
        log("A2-VAULT-CHECK%d focus=%s" % (w, foc.replace("\n", " ")[:160]))
        if on_vault and not find(rv, r"btnEq"):
            vault_ok = True
            shot("VAULT-OPEN")
            log("VAULT-OPEN-TEXT " + top_text(rv)[:900])
            break
        if w == 2 and not vault_ok:
            # wrong PIN or missed key: clear and retype once
            cbtn = find_id(rv, "btnC")
            if cbtn:
                tap(cbtn[0][0], cbtn[0][1], "A2-clear")
                time.sleep(1)
                rv2 = dump("A2-retype")
                for i, d in enumerate(PIN):
                    h = find_id(rv2, "btn" + d)
                    if h:
                        tap(h[0][0], h[0][1], "A2-key2-%d" % i)
                eq2 = find_id(rv2, "btnEq")
                if eq2:
                    tap(eq2[0][0], eq2[0][1], "A2-eq2")
                time.sleep(4)
        time.sleep(3)
    log("A2-VAULT-OPEN " + ("YES" if vault_ok else "NO"))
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





# ---------------------------------------------------------------- vc42 suite
KEYPAD_ORDER = ["C","Del","Percent","Div","7","8","9","Mul","4","5","6","Minus","1","2","3","Plus","Sign","0","Dot","Eq"]


def keypad_layout(r):
    got = []
    for ident in KEYPAD_ORDER:
        h = find_id(r, "btn" + ident)
        if h:
            got.append(ident)
    return ",".join(got)


def unlock(tag):
    shell("am start -n %s" % CALC)
    time.sleep(6)
    r = dump(tag + "-calc")
    show(r, tag + "-calc")
    if find_id(r, "btnEq") is None:
        log(tag + "-no-keypad focus=" + current_focus().replace("\n", " ")[:160])
        return dump(tag + "-vault0")
    log(tag + "-KEYS " + keypad_layout(r))
    for i, d in enumerate(PIN):
        h = find_id(r, "btn" + d)
        if h:
            tap(h[0][0], h[0][1], tag + "-key-%d" % i)
        else:
            log(tag + "-key-%d missing" % i)
    eq = find_id(r, "btnEq")
    if eq:
        tap(eq[0][0], eq[0][1], tag + "-eq")
    for w in range(8):
        time.sleep(2)
        foc = current_focus()
        if "view.main.MainActivity" in foc:
            rv = dump(tag + "-vault")
            log(tag + "-VAULT-OPEN YES")
            return rv
    log(tag + "-VAULT-OPEN NO focus=" + current_focus().replace("\n", " ")[:200])
    return None


def setup_pin_if_needed(tag):
    r = dump(tag + "-first")
    show(r, tag + "-first")
    if not find_id(r, "pin1"):
        log(tag + "-PIN-ALREADY-SET")
        return False
    h = find_id(r, "pin1")
    tap(h[0][0], h[0][1], tag + "-pin1")
    type_pin(PIN)
    shell("input keyevent 4")
    time.sleep(1)
    r = dump(tag + "-p1")
    h2 = find_id(r, "pin2")
    if h2:
        tap(h2[0][0], h2[0][1], tag + "-pin2")
        type_pin(PIN)
        shell("input keyevent 4")
        time.sleep(1)
    r = dump(tag + "-filled")
    log(tag + "-FILLED " + top_text(r)[:200])
    sv = find_id(r, "save")
    if not sv:
        sv = find(r, r"^SAVE$")
    if sv:
        tap(sv[0][0], sv[0][1], tag + "-save")
    time.sleep(6)
    log(tag + "-AFTER-SETUP " + top_text(dump(tag + "-after"))[:250])
    return True


def find_row(r, pat):
    return find(r, pat)


def vault_list(tag):
    time.sleep(3)
    r = dump(tag)
    show(r, tag)
    log(tag + "-TEXT " + top_text(r)[:400])
    return r


APKG = "top.niunaijun.blackboxa32.v2"
CALC = APKG + "/top.niunaijun.blackboxa.view.vault.CalculatorActivity"
ALA = os.environ.get("ALA_APK") or "/tmp/apk/ala.apk"
PROBE = "/tmp/apk/codec-probe.apk"
IDENT = "/tmp/apk/identity-probe.apk"
PIN = "".join(random.choice("0123456789") for _ in range(6))


def ala42_suite():
    log("########## ALA vc42 SUITE ##########")
    log("I0-install: " + run(["install", "-r", ALA]).strip()[-300:])
    import hashlib as _h
    log("I0-md5: " + _h.md5(open(ALA, "rb").read()).hexdigest())
    log("I0-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -2" % APKG).strip().replace("\n", " ; "))
    if os.path.exists(PROBE):
        log("I0-install-codec: " + run(["install", "-r", PROBE]).strip()[-200:])
        log("I0-push-codec: " + run(["push", PROBE, "/sdcard/Download/codec-probe.apk"]).strip()[-100:])
    if os.path.exists(IDENT):
        log("I0-install-identity: " + run(["install", "-r", IDENT]).strip()[-200:])
        log("I0-push-identity: " + run(["push", IDENT, "/sdcard/Download/identity-probe.apk"]).strip()[-100:])
    shell("pm clear %s" % APKG)
    shell("logcat -c")
    time.sleep(1)
    shell("am start -n %s" % CALC)
    time.sleep(8)
    setup_pin_if_needed("I1")

    # item 1: calculator keypad
    r = dump("I1-calc")
    show(r, "I1-calc")
    keys = keypad_layout(r)
    log("I1-KEYS " + keys)
    expect = "C,Del,Percent,Div,7,8,9,Mul,4,5,6,Minus,1,2,3,Plus,Sign,0,Dot,Eq"
    log("I1-ORDER-OK " + ("YES" if keys == expect else "NO"))
    shot("I1-calculator")
    lc = shell("logcat -d -v time")
    save("ala-logcat-1.txt", lc)
    log("I1-FATAL %d" % len([l for l in lc.splitlines() if "FATAL EXCEPTION" in l]))

    # item 2: unlock -> vault
    rv = unlock("I2")
    log("I2-VAULT " + ("OPEN" if rv is not None else "FAILED"))
    if rv is not None:
        shot("I2-vault")
        log("I2-VAULT-TEXT " + top_text(rv)[:400])

    # item 3: import the codec probe via the FAB and run it
    log("I3-start")
    if rv is None:
        log("I3: no vault")
    else:
        fab = find_id(rv, "fab")
        if fab:
            tap(fab[0][0], fab[0][1], "I3-fab")
            time.sleep(5)
            r = dump("I3-picker")
            show(r, "I3-picker")
            log("I3-picker-TEXT " + top_text(r)[:400])
            prow = find(r, r"codec|probe")
            if prow:
                tap(prow[0][0], prow[0][1], "I3-pick-app")
                time.sleep(2)
                ch = find_id(r, "list_choose")
                if ch:
                    tap(ch[0][0], ch[0][1], "I3-choose")
                    time.sleep(10)
            else:
                log("I3: probe app not listed in the picker")
            time.sleep(6)
            shell("input keyevent 4")
            time.sleep(4)
            r = dump("I3-back")
            show(r, "I3-back")
            log("I3-back-TEXT " + top_text(r)[:400])
            shot("I3-after-import")
            r = dump("I3-after-import")
            show(r, "I3-after-import")
            log("I3-after-import-TEXT " + top_text(r)[:500])
        else:
            log("I3: no fab")
            r = rv
        row = find(r, r"codec|probe")
        if row:
            tap(row[0][0], row[0][1], "I3-launch")
            time.sleep(18)
            shot("I3-probe")
            rp = dump("I3-probe")
            show(rp, "I3-probe")
            log("I3-probe-TEXT " + top_text(rp)[:500])
            log("I3-HEX " + ("FOUND" if find(rp, r"FOUND") else ("MISSING" if find(rp, r"MISSING") else "unknown")))
        else:
            log("I3: probe row not in list")

    # item 7: rename inside the vault, then check it persists
    log("I7-start")
    shell("am force-stop %s" % APKG)
    time.sleep(2)
    rv = unlock("I7")
    if rv is None:
        log("I7: vault did not open")
    else:
        row = find(rv, r"codec|probe|MyProbe")
        log("I7-rows " + top_text(rv)[:300])
        if row:
            long_press(row[0][0], row[0][1], 1200, "I7-longpress")
            time.sleep(2)
            rm = dump("I7-menu")
            show(rm, "I7-menu")
            log("I7-menu-TEXT " + top_text(rm)[:400])
            ren = find(rm, r"Rename")
            if ren:
                tap(ren[0][0], ren[0][1], "I7-rename")
                time.sleep(3)
                rd = dump("I7-dialog")
                show(rd, "I7-dialog")
                log("I7-dialog-TEXT " + top_text(rd)[:300])
                box = find(rd, r"EditText|Name|name")
                if box:
                    tap(box[0][0], box[0][1], "I7-field")
                    for _ in range(30):
                        shell("input keyevent KEYCODE_DEL")
                    shell("input text MyProbe")
                    time.sleep(1)
                    ok = find(rd, r"^OK$|^Save$|^SAVE$|^Rename$")
                    if ok:
                        tap(ok[0][0], ok[0][1], "I7-save")
                    time.sleep(4)
                    r1 = dump("I7-after")
                    log("I7-after-TEXT " + top_text(r1)[:400])
            else:
                log("I7: no rename item")
        else:
            log("I7: no row to long-press")
        shell("am force-stop %s" % APKG)
        time.sleep(2)
        rv2 = unlock("I7b")
        if rv2 is not None:
            shot("I7-after-restart")
            log("I7-after-restart-TEXT " + top_text(rv2)[:400])
            log("I7-PERSIST " + ("YES" if find(rv2, r"MyProbe") else "NO"))

    # item 6: uninstall the original probe, launch the vault copy
    log("I6-start")
    log("I6-uninstall: " + shell("pm uninstall probe.codec").strip()[:200])
    log("I6-installed: " + shell("pm list packages probe.codec | wc -l").strip())
    rv = unlock("I6")
    if rv is None:
        log("I6: vault did not open")
    else:
        rv = vault_list("I6-list")
        row = find(rv, r"codec|probe|MyProbe")
        if not row:
            log("I6-COPY-GONE: the vault list no longer shows the app after uninstalling the original")
            shot("I6-copy-gone")
        if row:
            tap(row[0][0], row[0][1], "I6-launch")
            time.sleep(18)
            shot("I6-after-uninstall")
            r6 = dump("I6-after-uninstall")
            show(r6, "I6-after-uninstall")
            log("I6-TEXT " + top_text(r6)[:400])
            log("I6-HEX " + ("FOUND" if find(r6, r"FOUND") else ("MISSING" if find(r6, r"MISSING") else "unknown")))
        else:
            log("I6: no row")

    # item 4: settings / spaces screen dump (learn the flow)
    log("I4-start")
    rv = unlock("I4")
    if rv is None:
        log("I4: vault did not open")
    else:
        mo = find(rv, r"More options")
        if mo:
            tap(mo[0][0], mo[0][1], "I4-overflow")
            time.sleep(3)
            rmo = dump("I4-overflow")
            show(rmo, "I4-overflow")
            log("I4-overflow-TEXT " + top_text(rmo)[:400])
            shell("input keyevent 4")
            time.sleep(2)
            rv = dump("I4-back")
        st = find_id(rv, "main_setting")
        if st:
            tap(st[0][0], st[0][1], "I4-setting")
            time.sleep(4)
            r4 = dump("I4-setting")
            show(r4, "I4-setting")
            log("I4-setting-TEXT " + top_text(r4)[:600])
            shot("I4-setting")
            for sc in range(3):
                shell("input swipe 360 900 360 400 300")
                time.sleep(2)
                r4 = dump("I4-scroll%d" % sc)
                show(r4, "I4-scroll%d" % sc)
                log("I4-scroll%d-TEXT " % sc + top_text(r4)[:600])
                if find(r4, r"New space|Spaces|space"):
                    shot("I4-spaces")
                    break
        else:
            log("I4: no setting button")




def import_app(rv, tag, pattern):
    """Import an installed app into the vault through the + picker."""
    fab = find_id(rv, "fab")
    if not fab:
        log(tag + ": no fab")
        return None
    tap(fab[0][0], fab[0][1], tag + "-fab")
    time.sleep(5)
    r = dump(tag + "-picker")
    log(tag + "-picker-TEXT " + top_text(r)[:300])
    row = find(r, pattern)
    if not row:
        log(tag + ": app not listed in the picker")
        return None
    tap(row[0][0], row[0][1], tag + "-pick")
    time.sleep(2)
    ch = find_id(r, "list_choose")
    if ch:
        tap(ch[0][0], ch[0][1], tag + "-choose")
        time.sleep(8)
    ra = dump(tag + "-after-choose")
    log(tag + "-after-choose-TEXT " + top_text(ra)[:400])
    if find_id(ra, "list_choose"):
        log(tag + ": still on the picker, tapping CHOOSE again")
        tap(ch[0][0], ch[0][1], tag + "-choose2")
        time.sleep(8)
    shell("input keyevent 4")
    time.sleep(4)
    return vault_list(tag + "-list")


def crashlog(tag, ctx=50):
    """Save the full logcat and the crash buffer for this step, and log any crash block with context."""
    cb = shell("logcat -b crash -d -v time")
    save("crashbuf-%s.txt" % tag, cb)
    full = shell("logcat -d -v time")
    save("logcat-%s.txt" % tag, full)
    log("%s-LOGBYTES full=%d crash=%d" % (tag, len(full), len(cb)))
    ours = [APKG, "probe.codec", "com.facebook.lite", "com.whatsapp", "ai.manus.agents", "devbox"]
    bad = False
    procs = [l for l in full.splitlines() if "Process: " in l or "ANR in " in l]
    if any(any(o in l for o in ours) for l in procs):
        bad = True
        log("%s-OURS java" % tag)
    tombstones = [l for l in full.splitlines() if "Cmdline: " in l]
    mine = [l for l in tombstones if any(o in l for o in ours)]
    if mine:
        bad = True
        log("%s-OURS native %s" % (tag, mine[-1].split("Cmdline: ")[-1][:80]))
    if not bad and ("FATAL EXCEPTION" in full or "Fatal signal" in full):
        log("%s-IGNORED foreign crash (not ours)" % tag)
    if bad:
        shot(tag + "-crash")
        block = shell("logcat -d -v time | grep -n -B%d -A40 -E 'FATAL EXCEPTION|ANR in|VerifyError|Fatal signal' | head -220" % ctx)
        for l in block.splitlines()[:220]:
            log("%s-CRASH %s" % (tag, l[:200]))
        log("%s-CRASH YES" % tag)
    else:
        log("%s-CRASH NO" % tag)
    return bad


def type_field(tag, pat, text):
    """Tap a text field and type into it, then capture the result."""
    r = dump(tag + "-f")
    t = find(r, pat, clickable=True) or find(r, pat)
    if not t:
        log("%s-FIELD-NOTFOUND %s" % (tag, pat))
        return False
    tap(t[0][0], t[0][1], tag + "-field")
    time.sleep(2)
    shell("input text '%s'" % text.replace(" ", "%s"))
    time.sleep(2)
    shot(tag + "-typed")
    rr = dump(tag + "-typed")
    log("%s-TYPED-TEXT %s" % (tag, top_text(rr)[:400]))
    crashlog(tag + "-typed")
    return True


def extra_apps(tag, limit=3):
    """Import and open a few more installed apps in the vault, looking for crashes."""
    have = shell("pm list packages").split()
    pkgs = sorted(set(x.replace("package:", "") for x in have))
    log("%s-PKGS %s" % (tag, " ".join(pkgs)[:900]))
    n = 0
    for pkg, label in EXTRA_APPS:
        if n >= limit:
            break
        if pkg not in pkgs:
            log("%s-SKIP %s not installed" % (tag, pkg))
            continue
        vault_import_and_open(label, "%s-%s" % (tag, pkg.split(".")[-1]), pkg)
        n += 1


def step(tag, i, lbl, pat, wait):
    """Tap one follow-on control inside an app opened in the vault, then look at what happened."""
    name = "%s-s%d" % (tag, i)
    r = dump(name + "a")
    t = find(r, pat, clickable=True) or find(r, pat)
    if not t:
        log("%s-NOTFOUND %s" % (name, lbl))
        return False
    shell("logcat -c")
    tap(t[0][0], t[0][1], name)
    time.sleep(wait)
    shot(name)
    rr = dump(name + "b")
    log("%s-TEXT %s" % (name, top_text(rr)[:400]))
    log("%s-FOCUS %s" % (name, current_focus().replace("\n", " ")[:200]))
    crashlog(name)
    return True


def vault_import_and_open(label, tag, pkgpat=None, steps=(), post=None):
    rv = unlock(tag + "-unlock")
    if rv is None:
        log(tag + ": vault did not open")
        return
    rv = vault_list(tag + "-list0")
    fab = find_id(rv, "fab")
    if not fab:
        log(tag + ": no fab")
        return
    tap(fab[0][0], fab[0][1], tag + "-fab")
    time.sleep(4)
    rp = dump(tag + "-picker")
    show(rp, tag + "-picker")
    row = find(rp, pkgpat or label)
    if not row:
        log(tag + ": app not in picker")
        shell("input keyevent 4")
        time.sleep(2)
        return
    tap(row[0][0], row[0][1], tag + "-pick")
    time.sleep(3)
    rp2 = dump(tag + "-picker2")
    ch = find(rp2, r"^CHOOSE$")
    if ch:
        tap(ch[0][0], ch[0][1], tag + "-choose")
    time.sleep(5)
    shell("input keyevent 4")
    time.sleep(3)
    rl = dump(tag + "-list1")
    row2 = find(rl, label)
    if not row2:
        time.sleep(8)
        rl = dump(tag + "-list1b")
        row2 = find(rl, label)
    if not row2:
        shell("am force-stop %s" % APKG)
        time.sleep(3)
        if unlock(tag + "-reunlock") is not None:
            rl = vault_list(tag + "-list2")
            row2 = find(rl, label)
    log(tag + "-IN-LIST " + ("YES" if row2 else "NO"))
    if not row2:
        return
    tap(row2[0][0], row2[0][1], tag + "-launch")
    opened = False
    for w in range(14):
        time.sleep(5)
        if "view.main.MainActivity" not in current_focus():
            opened = True
            break
    log(tag + "-opened " + ("YES" if opened else "NO"))
    time.sleep(10)
    shot(tag + "-app")
    ra = dump(tag + "-app")
    show(ra, tag + "-app")
    log(tag + "-TEXT " + top_text(ra)[:400])
    log(tag + "-FOCUS " + current_focus().replace("\n", " ")[:160])
    lc = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|ANR in' | head -12")
    for l in lc.splitlines()[:12]:
        log(tag + "-FATAL " + l[:190])
    for i, (lbl, pat, wait) in enumerate(steps):
        step(tag, i, lbl, pat, wait)
    if post is not None:
        try:
            post(tag)
        except Exception as e:
            log(tag + "-POST-EXC " + repr(e)[:300])
        crashlog(tag + "-post")
    shell("input keyevent 4")
    time.sleep(3)
    shell("input keyevent 4")
    time.sleep(3)


RENAME_PAT = r"rename|\u0625\u0639\u0627\u062f\u0629 \u062a\u0633\u0645\u064a\u0629|\u062a\u0633\u0645\u064a\u0629|\u062a\u0639\u062f\u064a\u0644 \u0627\u0644\u0627\u0633\u0645|edit name"
DELETE_PAT = r"delete|\u0645\u0633\u062d|\u062d\u0630\u0641|remove|\u0625\u0632\u0627\u0644\u0629"
OK_PAT = r"^(ok|\u0645\u0648\u0627\u0641\u0642|\u062d\u0641\u0638|\u062a\u0623\u0643\u064a\u062f|save|done|\u062a\u0645|yes|\u0646\u0639\u0645)$"


def find_class(root, cls):
    if root is None:
        return None
    for n, b, c in items(root):
        if cls.lower() in (n.get("class", "") or "").lower() and c:
            return (c, n.get("class", ""))
    return None


def long_press_menu(tag, label_pat):
    unlock(tag + "-u")
    rl = vault_list(tag + "-list")
    if rl is None:
        log(tag + "-no-list")
        return None
    row = find(rl, label_pat)
    if not row:
        log(tag + "-no-row")
        return None
    long_press(row[0][0], row[0][1], 1200, tag + "-lp")
    time.sleep(3)
    rm = dump(tag + "-menu")
    show(rm, tag + "-menu")
    log(tag + "-menu-TEXT " + top_text(rm)[:600])
    return rm


def rename_copy(tag, label_pat, newname):
    """Rename an imported copy the way the user does: long-press the row, rename, confirm."""
    rm = long_press_menu(tag, label_pat)
    if rm is None:
        return False
    t = find(rm, RENAME_PAT, clickable=True) or find(rm, RENAME_PAT)
    if not t:
        log(tag + "-no-rename-option")
        shell("input keyevent 4")
        time.sleep(2)
        return False
    tap(t[0][0], t[0][1], tag + "-rename")
    time.sleep(3)
    rd = dump(tag + "-dialog")
    show(rd, tag + "-dialog")
    log(tag + "-dialog-TEXT " + top_text(rd)[:500])
    et = find_class(rd, "EditText")
    if not et:
        log(tag + "-no-field")
        return False
    tap(et[0][0], et[0][1], tag + "-field")
    time.sleep(2)
    shell("input keyevent 123")
    for _ in range(40):
        shell("input keyevent 67")
    shell("input text '%s'" % newname.replace(" ", "%s"))
    time.sleep(2)
    shot(tag + "-typed")
    rd2 = dump(tag + "-dialog2")
    log(tag + "-dialog2-TEXT " + top_text(rd2)[:500])
    ok = find(rd2, OK_PAT, clickable=True) or find(rd2, OK_PAT)
    if not ok:
        log(tag + "-no-ok")
        return False
    tap(ok[0][0], ok[0][1], tag + "-ok")
    time.sleep(4)
    shot(tag + "-renamed")
    rl = vault_list(tag + "-list2")
    log(tag + "-renamed-IN-LIST " + ("YES" if find(rl, newname) else "NO"))
    log(tag + "-list2-TEXT " + top_text(rl)[:400])
    return True


def open_row(tag, label_pat):
    rv = unlock(tag + "-unlock")
    if rv is None:
        log(tag + "-vault-fail")
        return False
    rl = vault_list(tag + "-list")
    row = find(rl, label_pat)
    if not row:
        log(tag + "-no-row")
        log(tag + "-list-TEXT " + top_text(rl)[:400])
        return False
    shell("logcat -c")
    tap(row[0][0], row[0][1], tag + "-launch")
    time.sleep(12)
    shot(tag + "-app")
    ra = dump(tag + "-app")
    show(ra, tag + "-app")
    log(tag + "-TEXT " + top_text(ra)[:400])
    log(tag + "-FOCUS " + current_focus().replace("\n", " ")[:160])
    crashlog(tag)
    shell("input keyevent 4")
    time.sleep(3)
    shell("input keyevent 4")
    time.sleep(3)
    return True


def delete_copy(tag, label_pat):
    rm = long_press_menu(tag, label_pat)
    if rm is None:
        return False
    t = find(rm, DELETE_PAT, clickable=True) or find(rm, DELETE_PAT)
    if not t:
        log(tag + "-no-delete-option")
        shell("input keyevent 4")
        time.sleep(2)
        return False
    tap(t[0][0], t[0][1], tag + "-delete")
    time.sleep(3)
    rc = dump(tag + "-confirm")
    show(rc, tag + "-confirm")
    log(tag + "-confirm-TEXT " + top_text(rc)[:400])
    ok = find(rc, OK_PAT, clickable=True) or find(rc, DELETE_PAT, clickable=True) or find(rc, OK_PAT)
    if ok:
        tap(ok[0][0], ok[0][1], tag + "-confirm-ok")
        time.sleep(4)
    shot(tag + "-after-delete")
    rl = vault_list(tag + "-list2")
    log(tag + "-deleted " + ("YES" if not find(rl, label_pat) else "NO"))
    log(tag + "-list2-TEXT " + top_text(rl)[:400])
    return True


def rename_test(tag):
    """The user's sequence: copy Lite, copy WhatsApp, rename the Lite copy, delete the WhatsApp copy, reopen Lite."""
    log(tag + "-start")
    rename_copy(tag + "-rename", r"Lite", "FB Copy")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    open_row(tag + "-afterrename", r"FB Copy|Lite")
    delete_copy(tag + "-delwa", r"WhatsApp")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    open_row(tag + "-afterdelete", r"FB Copy|Lite")
    log(tag + "-done")


def spaces_test(tag):
    """Create a second space and read the identity probe inside each space."""
    log(tag + "-start")
    shell("am force-stop %s" % APKG)
    time.sleep(2)
    rv = unlock(tag)
    if rv is None:
        log(tag + ": vault did not open")
        return
    st = find_id(rv, "main_setting")
    if not st:
        log(tag + ": no settings button")
        return
    tap(st[0][0], st[0][1], tag + "-settings")
    time.sleep(3)
    ns = None
    for sc in range(3):
        shell("input swipe 360 900 360 380 300")
        time.sleep(2)
        r = dump(tag + "-scroll%d" % sc)
        log(tag + "-scroll%d-TEXT " % sc + top_text(r)[:400])
        ns = find(r, r"NEW SPACE")
        if ns:
            break
    if not ns:
        log(tag + ": no NEW SPACE button")
        return
    tap(ns[0][0], ns[0][1], tag + "-newspace")
    time.sleep(5)
    r2 = dump(tag + "-after-new")
    show(r2, tag + "-after-new")
    log(tag + "-after-new-TEXT " + top_text(r2)[:400])
    shot(tag + "-after-new")
    shell("input keyevent 4")
    time.sleep(3)
    rl = vault_list(tag + "-list0")
    log(tag + "-list0-TEXT " + top_text(rl)[:300])
    shot(tag + "-space0")


CUE_URL = "https://dl.androidpot.net/apk/ai.manus.agents/466/decc7ee4/files/"
CUE_FILES = ["ai.manus.agents-466.apk",
             "ai.manus.agents-466-config.arm64_v8a.apk",
             "ai.manus.agents-466-config.xxhdpi.apk"]


def devbox_smoke():
    """Install the devbox assistant APK (shipped encrypted in the repo) and look at its first screen."""
    log("D0-start")
    enc = "devbox.enc"
    apk = "/tmp/apk/devbox.apk"
    if not os.path.exists(enc):
        log("D0-no-enc")
        return
    log("D0-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in %s -out %s -pass env:CUE_KEY 2>&1" % (enc, apk)).strip()[:200])
    log("D0-size " + local("ls -l %s 2>/dev/null | awk '{print $5}'" % apk).strip())
    before = shell("pm list packages -3").split()
    log("D0-install " + run(["install", "-r", apk], timeout=300).strip()[-300:])
    after = shell("pm list packages -3").split()
    new = [x.replace("package:", "") for x in after if x not in before]
    log("D0-newpkgs " + " ".join(new)[:200])
    if not new:
        log("D0: nothing new installed, stop")
        return
    pkg = new[0]
    log("D0-pkg " + pkg)
    log("D0-perms " + shell("dumpsys package %s | grep -E 'android.permission' | head -20" % pkg).replace("\n", " ; ")[:600])
    log("D0-granted " + shell("dumpsys package %s | grep -E 'granted=true' | head -20" % pkg).replace("\n", " ; ")[:400])
    uid = shell("dumpsys package %s | grep -m1 userId= | tr -d ' '" % pkg).strip()
    log("D0-uid " + uid[:60])
    shell("logcat -c")
    shell("monkey -p %s -c android.intent.category.LAUNCHER 1" % pkg)
    time.sleep(12)
    shot("D1-first")
    r = dump("D1-first")
    show(r, "D1-first")
    txt = top_text(r)
    log("D1-TEXT " + txt[:600])
    log("D1-FOCUS " + current_focus().replace("\n", " ")[:160])
    latin = re.findall(r"[A-Za-z]{2,}", txt)
    log("D1-LATIN " + ("NONE" if not latin else " ".join(sorted(set(latin)))[:200]))
    crashlog("D1")
    log("D1-CONN " + shell("su 0 ss -tnp 2>/dev/null | grep -F '%s' | head -10" % (uid.split("=")[-1] if uid else "-1")).replace("\n", " ; ")[:400])
    lc = shell("logcat -d -v time | grep -iE 'http|connect|socket|okhttp|volley' | tail -20")
    save("devbox-netlog.txt", lc)
    log("D1-NETLINES %d" % len(lc.splitlines()))
    for l in lc.splitlines()[-15:]:
        log("D1-NET " + l[:190])
    shell("input keyevent 4")
    time.sleep(2)


STRESS_APPS = [("Lite", r"Lite"), ("WhatsApp", r"WhatsApp"), ("Codec", r"Codec Probe"),
               ("S1", r"Probe S1"), ("S2", r"Probe S2"), ("S3", r"Probe S3"),
               ("S4", r"Probe S4"), ("S5", r"Probe S5"), ("S6", r"Probe S6")]


def rotate(tag, mode):
    shell("settings put system accelerometer_rotation 0")
    shell("settings put system user_rotation %d" % mode)
    time.sleep(3)
    shot(tag + "-rot%d" % mode)
    crashlog(tag + "-rot%d" % mode)
    shell("settings put system user_rotation 0")
    time.sleep(2)


def scroll_sweep(tag):
    shell("input swipe 360 1000 360 300 250")
    time.sleep(2)
    shell("input swipe 360 300 360 1000 250")
    time.sleep(2)
    crashlog(tag + "-scroll")


def settings_sweep(tag):
    rv = unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list")
    st = find_id(rl, "main_setting")
    if not st:
        log(tag + "-no-settings")
        return
    tap(st[0][0], st[0][1], tag + "-settings")
    time.sleep(4)
    rs = dump(tag + "-settings")
    show(rs, tag + "-settings")
    log(tag + "-settings-TEXT " + top_text(rs)[:1500])
    n = 0
    for node, b, c in list(items(rs)):
        if not c:
            continue
        cls = (node.get("class") or "")
        txt = (node.get("text") or node.get("content-desc") or "").strip()
        if not txt:
            continue
        if ("Switch" in cls) or ("Button" in cls) or node.get("checkable") == "true" or ("TextView" in cls and node.get("clickable") == "true"):
            tap(c[0], c[1], "%s-t%d" % (tag, n))
            time.sleep(2)
            n += 1
            if n >= 10:
                break
    shot(tag + "-toggles")
    crashlog(tag + "-toggles")
    scroll_sweep(tag)
    shell("input keyevent 4")
    time.sleep(2)


def space_sweep(tag):
    rv = unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list")
    st = find_id(rl, "main_setting")
    if not st:
        log(tag + "-no-settings")
        return
    tap(st[0][0], st[0][1], tag + "-settings")
    time.sleep(4)
    shell("input swipe 360 1000 360 300 250")
    time.sleep(3)
    rs = dump(tag + "-settings2")
    show(rs, tag + "-settings2")
    log(tag + "-settings2-TEXT " + top_text(rs)[:1200])
    new = find(rs, r"NEW SPACE|\u0645\u0633\u0627\u062d\u0629 \u062c\u062f\u064a\u062f\u0629", clickable=True) or find(rs, r"NEW SPACE")
    if not new:
        log(tag + "-no-new-space")
        shell("input keyevent 4")
        return
    tap(new[0][0], new[0][1], tag + "-newspace")
    time.sleep(6)
    shot(tag + "-newspace")
    r2 = dump(tag + "-newspace")
    show(r2, tag + "-newspace")
    log(tag + "-newspace-TEXT " + top_text(r2)[:800])
    crashlog(tag + "-newspace")
    ren = find(r2, r"Rename|\u0625\u0639\u0627\u062f\u0629 \u062a\u0633\u0645\u064a\u0629", clickable=True) or find(r2, r"Rename")
    if ren:
        tap(ren[0][0], ren[0][1], tag + "-rename-space")
        time.sleep(3)
        rd = dump(tag + "-rename-space")
        log(tag + "-rename-space-TEXT " + top_text(rd)[:400])
        et = find_class(rd, "EditText")
        if et:
            tap(et[0][0], et[0][1], tag + "-field")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(30):
                shell("input keyevent 67")
            shell("input text 'SPACE%s'" % tag)
            ok = find(rd, OK_PAT, clickable=True) or find(rd, OK_PAT)
            if ok:
                tap(ok[0][0], ok[0][1], tag + "-ok")
                time.sleep(4)
        crashlog(tag + "-rename-space")
    shell("input keyevent 4")
    time.sleep(2)
    r3 = dump(tag + "-after-space")
    log(tag + "-after-space-TEXT " + top_text(r3)[:800])
    crashlog(tag + "-after-space")
    shell("input keyevent 4")
    time.sleep(2)


def open3(tag, pat, times=3):
    """Open one app `times` times, closing in between; returns the last screen text."""
    txt = ""
    for k in range(times):
        t = "%s-%d" % (tag, k)
        rv = unlock(t + "-unlock")
        if rv is None:
            rv = media_unlock(t + "-unlock2")
        if rv is None:
            log(t + "-vault-fail")
            return txt
        rl = vault_list(t + "-list")
        row = find(rl, pat)
        if not row:
            log(t + "-no-row")
            return txt
        shell("logcat -c")
        tap(row[0][0], row[0][1], t + "-launch")
        time.sleep(11)
        ra = dump(t + "-app")
        txt = top_text(ra)
        log(t + "-TEXT " + txt[:300])
        shot(t + "-app")
        crashlog(t)
        shell("input keyevent 4")
        time.sleep(2)
        shell("input keyevent 4")
        time.sleep(2)
    return txt


def link_phase(tag="L"):
    """The download-from-link flow: open the paste screen, paste a URL, fetch, capture the sheet."""
    import base64 as _b64
    import subprocess as _sp
    log(tag + "-start")
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-160:])
    os.makedirs("/tmp/media", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/index.html").strip()[:20])
    log(tag + "-reverse " + run(["reverse", "tcp:8080", "tcp:8080"]).strip()[:100])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list")
    shot(tag + "-list")
    # first the overflow menu (More options), then the + fab, whichever carries the link entry
    opt = None
    more = find(rl, "More options|\u062e\u064a\u0627\u0631\u0627\u062a")
    log(tag + "-more " + (str(more) if more else "none"))
    if more:
        tap(more[0][0], more[0][1], tag + "-more")
        time.sleep(3)
        rm = dump(tag + "-moremenu")
        log(tag + "-moremenu-TEXT " + top_text(rm)[:600])
        shot(tag + "-moremenu")
        opt = find(rm, "\u062a\u062d\u0645\u064a\u0644 \u0645\u0646 \u0631\u0627\u0628\u0637|\u0631\u0627\u0628\u0637|link|paste|URL")
        log(tag + "-moremenu-link " + (str(opt) if opt else "none"))
    if not opt:
        fab = find_id(rl, "fab")
        if not fab:
            log(tag + "-no-fab")
            return
        tap(fab[0][0], fab[0][1], tag + "-fab")
        time.sleep(4)
        rm = dump(tag + "-fabmenu")
        log(tag + "-fabmenu-TEXT " + top_text(rm)[:600])
        shot(tag + "-fabmenu")
        opt = find(rm, "\u062a\u062d\u0645\u064a\u0644 \u0645\u0646 \u0631\u0627\u0628\u0637|\u0631\u0627\u0628\u0637|link|paste|URL")
        log(tag + "-fabmenu-link " + (str(opt) if opt else "none"))
    if not opt:
        return
    tap(opt[0][0], opt[0][1], tag + "-open-link")
    time.sleep(5)
    rp = dump(tag + "-paste")
    log(tag + "-paste-TEXT " + top_text(rp)[:600])
    shot(tag + "-paste")
    et = find_class(rp, "EditText")
    if not et:
        log(tag + "-no-field")
        return
    tap(et[0][0], et[0][1], tag + "-field")
    time.sleep(1)
    shell("input text 'http://127.0.0.1:8080/index.html'")
    time.sleep(2)
    rp2 = dump(tag + "-filled")
    log(tag + "-filled-TEXT " + top_text(rp2)[:400])
    shot(tag + "-filled")
    btn = find(rp2, "^\u062a\u062d\u0645\u064a\u0644$") or find(rp2, "\u062c\u0644\u0628|download|fetch|GET")
    log(tag + "-paste-btn " + (str(btn) if btn else "none"))
    if not btn:
        return
    tap(btn[0][0], btn[0][1], tag + "-go")
    rs = None
    for w in range(14):
        time.sleep(5)
        rs = dump(tag + "-poll%d" % w)
        txt = top_text(rs) or ""
        log(tag + "-poll%d %s" % (w, txt[:220]))
        if ("\u0646\u0632" in txt) or ("\u0645\u064a\u062c\u0627" in txt) or ("\u0627\u0644\u0648\u0633\u0627\u0626\u0637" in txt):
            break
    log(tag + "-result-TEXT " + top_text(rs)[:700])
    shot(tag + "-result")
    crashlog(tag + "-result")
    dl = find(rs, "\u0646\u0632\u0651\u0644|\u0646\u0632\u0644")
    log(tag + "-result-dl " + (str(dl) if dl else "none"))
    if dl:
        tap(dl[0][0], dl[0][1], tag + "-dl-all")
        time.sleep(16)
        shot(tag + "-downloaded")
        media_downloads(tag + "-downloaded")
        crashlog(tag + "-downloaded")
    lc = shell("logcat -d -v time | grep -E 'vaultx-media|vaultx-save|vaultx-link' | tail -60")
    save("ala-link.txt", lc)
    for l in lc.splitlines()[-30:]:
        log(tag + "-LOG " + l[:190])
    log(tag + "-done")


def stress3_phase(tag="Z"):
    """Short round: the update button on one app, uninstalling another, and the list afterwards."""
    log(tag + "-start")
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-160:])
    if os.path.exists("stress-apks.enc"):
        local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in stress-apks.enc -out /tmp/stress.zip -pass env:CUE_KEY 2>&1")
        local("rm -rf /tmp/stress && mkdir -p /tmp/stress && cd /tmp/stress && unzip -o -q /tmp/stress.zip 2>&1")
        for i in range(1, 4):
            p = "/tmp/stress/sv%d-final.apk" % i
            if os.path.exists(p):
                log("%s-install sv%d %s" % (tag, i, run(["install", "-r", p]).strip()[-120:]))
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    if media_unlock(tag + "-u") is None:
        log(tag + "-vault-fail")
        return
    apps = [r"Probe S1", r"Probe S2", r"Probe S3"]
    for i, pat in enumerate(apps):
        rl = vault_list("%s-l%d" % (tag, i))
        if find(rl, pat):
            continue
        import_app(rl, "%s-i%d" % (tag, i), pat)
        crashlog("%s-i%d" % (tag, i))
    rl = vault_list(tag + "-apps")
    log(tag + "-apps-TEXT " + top_text(rl)[:500])
    shot(tag + "-apps")
    # 1) the update control on Probe S1
    row = find(rl, r"Probe S1")
    if row:
        long_press(row[0][0], row[0][1], 900, tag + "-lp1")
        time.sleep(2)
        rm = dump(tag + "-menu1")
        log(tag + "-menu1-TEXT " + top_text(rm)[:400])
        up = find(rm, "^\\u062a\\u062d\\u062f\\u064a\\u062b$") or find(rm, "\\u062a\\u062d\\u062f\\u064a\\u062b")
        log(tag + "-menu1-update " + (str(up) if up else "none"))
        shot(tag + "-menu1")
        if up:
            tap(up[0][0], up[0][1], tag + "-upd")
            time.sleep(12)
            ru = dump(tag + "-after-upd")
            log(tag + "-after-upd-TEXT " + top_text(ru)[:500])
            shot(tag + "-after-upd")
            crashlog(tag + "-upd")
            shell("input keyevent 4")
            time.sleep(2)
    # 2) uninstall Probe S3
    rl = vault_list(tag + "-pre-del")
    row3 = find(rl, r"Probe S3")
    if row3:
        long_press(row3[0][0], row3[0][1], 900, tag + "-lp3")
        time.sleep(2)
        rm3 = dump(tag + "-menu3")
        log(tag + "-menu3-TEXT " + top_text(rm3)[:400])
        shot(tag + "-menu3")
        un = find(rm3, "Uninstall App|UNINSTALL|\\u0625\\u0632\\u0627\\u0644\\u0629")
        log(tag + "-menu3-uninstall " + (str(un) if un else "none"))
        if un:
            tap(un[0][0], un[0][1], tag + "-un")
            time.sleep(4)
            rc = dump(tag + "-confirm")
            log(tag + "-confirm-TEXT " + top_text(rc)[:400])
            shot(tag + "-confirm")
            ok = find(rc, "^(OK|\\u0645\\u0648\\u0627\\u0641\\u0642|\\u062d\\u0630\\u0641|\\u0646\\u0639\\u0645|UNINSTALL)$")
            log(tag + "-confirm-ok " + (str(ok) if ok else "none"))
            if ok:
                tap(ok[0][0], ok[0][1], tag + "-confirm-ok")
                time.sleep(8)
            crashlog(tag + "-un")
    rl = vault_list(tag + "-after")
    log(tag + "-after-TEXT " + top_text(rl)[:500])
    log(tag + "-S3-gone " + ("YES" if not find(rl, r"Probe S3") else "NO"))
    log(tag + "-S1-kept " + ("YES" if find(rl, r"Probe S1") else "NO"))
    shot(tag + "-after")
    bb = badge_node(rl)
    log(tag + "-vault-badge " + (str(bb) if bb else "none"))
    # open what is left to prove nothing broke
    for i, pat in enumerate((r"Probe S1", r"Probe S2")):
        rv = media_unlock("%s-o%d-u" % (tag, i))
        if rv is None:
            continue
        rl2 = vault_list("%s-o%d-list" % (tag, i))
        r2 = find(rl2, pat)
        if r2:
            shell("logcat -c")
            tap(r2[0][0], r2[0][1], "%s-o%d-tap" % (tag, i))
            time.sleep(12)
            ra = dump("%s-o%d" % (tag, i))
            log("%s-o%d-TEXT " % (tag, i) + top_text(ra)[:250])
            shot("%s-o%d" % (tag, i))
            crashlog("%s-o%d" % (tag, i))
            shell("input keyevent 4")
            time.sleep(2)
            shell("input keyevent 4")
            time.sleep(2)
    lc = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|ANR in|VerifyError' | head -20")
    for l in lc.splitlines()[:20]:
        log(tag + "-FATAL " + l[:190])
    crashlog(tag + "-end")
    log(tag + "-done")


def stress2_phase(tag="T"):
    """Short stress round: 3 opens per app, the per-app update button, deletes, then reopen the vault."""
    log(tag + "-start")
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-160:])
    log(tag + "-ala-pkg " + shell("pm list packages %s" % APKG).strip()[:120])
    if os.path.exists("stress-apks.enc"):
        local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in stress-apks.enc -out /tmp/stress.zip -pass env:CUE_KEY 2>&1")
        local("rm -rf /tmp/stress && mkdir -p /tmp/stress && cd /tmp/stress && unzip -o -q /tmp/stress.zip 2>&1")
        for i in range(1, 7):
            p = "/tmp/stress/sv%d-final.apk" % i
            if os.path.exists(p):
                log("%s-install sv%d %s" % (tag, i, run(["install", "-r", p]).strip()[-120:]))
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    if media_unlock(tag + "-u") is None:
        log(tag + "-vault-fail")
        return
    apps = [r"Probe S1", r"Probe S2", r"Probe S3", r"Probe S4", r"Probe S5"]
    for i, pat in enumerate(apps):
        rl = vault_list("%s-l%d" % (tag, i))
        if find(rl, pat):
            log("%s-import-%d already" % (tag, i))
            continue
        import_app(rl, "%s-i%d" % (tag, i), pat)
        crashlog("%s-i%d" % (tag, i))
    rl = vault_list(tag + "-apps")
    log(tag + "-apps-TEXT " + top_text(rl)[:600])
    shot(tag + "-apps")
    bb = badge_node(rl)
    log(tag + "-vault-badge " + (str(bb) if bb else "none"))
    for i, pat in enumerate(apps):
        open3("%s-o%d" % (tag, i), pat, 3)
    # the per-app update control: long press the first app and dump the menu
    rl = vault_list(tag + "-menu0")
    row = find(rl, r"Probe S1")
    if row:
        long_press(row[0][0], row[0][1], 900, tag + "-lp")
        time.sleep(2)
        rm = dump(tag + "-menu")
        log(tag + "-menu-TEXT " + top_text(rm)[:500])
        shot(tag + "-menu")
        up = find(rm, "\u062a\u062d\u062f\u064a\u062b|update|refresh|UPDATE")
        log(tag + "-menu-update " + (str(up) if up else "none"))
        if up:
            tap(up[0][0], up[0][1], tag + "-upd")
            time.sleep(8)
            ru = dump(tag + "-after-update")
            log(tag + "-after-update-TEXT " + top_text(ru)[:400])
            shot(tag + "-after-update")
            crashlog(tag + "-upd")
        else:
            shell("input keyevent 4")
            time.sleep(2)
    # deletes
    for i in (3, 4):
        delete_copy("%s-del%d" % (tag, i), apps[i])
        crashlog("%s-del%d" % (tag, i))
    rl = vault_list(tag + "-after-del")
    log(tag + "-after-del-TEXT " + top_text(rl)[:600])
    shot(tag + "-after-del")
    bb2 = badge_node(rl)
    log(tag + "-vault-badge2 " + (str(bb2) if bb2 else "none"))
    # reopen the vault twice
    for k in range(2):
        shell("am force-stop %s" % APKG)
        time.sleep(3)
        rv = media_unlock("%s-re%d" % (tag, k))
        if rv is None:
            log("%s-re%d-fail" % (tag, k))
            continue
        rl2 = vault_list("%s-re%d-list" % (tag, k))
        log("%s-re%d-TEXT " % (tag, k) + top_text(rl2)[:400])
        shot("%s-re%d" % (tag, k))
    lc = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|ANR in|VerifyError' | head -20")
    for l in lc.splitlines()[:20]:
        log(tag + "-FATAL " + l[:190])
    crashlog(tag + "-end")
    log(tag + "-done")


def update_phase(tag="U"):
    """Install the old build (vc41), set it up with data, then update to the current build and check nothing is lost."""
    log(tag + "-start")
    if os.path.exists("ala41c.enc"):
        log(tag + "-old-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala41c.enc -out /tmp/apk/ala41.apk -pass env:CUE_KEY 2>&1").strip()[:150])
    log(tag + "-old-size " + local("ls -l /tmp/apk/ala41.apk 2>/dev/null | awk '{print $5}'").strip())
    log(tag + "-codec-install " + run(["install", "-r", PROBE]).strip()[-120:])
    log(tag + "-old-install " + run(["install", "-r", "/tmp/apk/ala41.apk"]).strip()[-200:])
    log(tag + "-old-version " + shell("dumpsys package %s | grep -E 'versionName|versionCode' | head -2" % APKG).replace("\n", " ; ")[:200])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        rv = media_unlock(tag + "-u2")
    if rv is None:
        log(tag + "-old-vault-fail")
        return
    rl = vault_list(tag + "-list0")
    if not find(rl, r"Codec Probe|Probe"):
        rl = import_app(rl, tag + "-imp", r"Codec Probe|Probe") or rl
    log(tag + "-before-TEXT " + top_text(rl)[:500])
    log(tag + "-before-has-app " + ("YES" if find(rl, r"Codec Probe|Probe") else "NO"))
    shot(tag + "-before")
    # update to the current build over the old one
    log(tag + "-new-install " + run(["install", "-r", ALA]).strip()[-200:])
    log(tag + "-new-version " + shell("dumpsys package %s | grep -E 'versionName|versionCode' | head -2" % APKG).replace("\n", " ; ")[:200])
    shell("am start -n %s" % CALC)
    time.sleep(8)
    rv2 = media_unlock(tag + "-u3")
    if rv2 is None:
        rv2 = media_unlock(tag + "-u4")
    log(tag + "-after-unlock " + ("YES" if rv2 is not None else "NO"))
    if rv2 is None:
        shot(tag + "-after-fail")
        crashlog(tag + "-after-fail")
        return
    rl2 = vault_list(tag + "-after")
    log(tag + "-after-TEXT " + top_text(rl2)[:500])
    log(tag + "-data-kept " + ("YES" if find(rl2, r"Codec Probe|Probe") else "NO"))
    shot(tag + "-after")
    bb = badge_node(rl2)
    log(tag + "-vault-badge " + (str(bb) if bb else "none"))
    row = find(rl2, r"Codec Probe|Probe")
    if row:
        shell("logcat -c")
        tap(row[0][0], row[0][1], tag + "-open")
        time.sleep(15)
        ra = dump(tag + "-app")
        log(tag + "-app-TEXT " + top_text(ra)[:300])
        log(tag + "-app-HEX " + ("FOUND" if "FOUND" in top_text(ra) else "MISSING"))
        shot(tag + "-app")
        crashlog(tag + "-open")
    lc = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|ANR in' | head -10")
    for l in lc.splitlines()[:10]:
        log(tag + "-FATAL " + l[:190])


def stress_phase(tag="S"):
    """Try hard to break the vault: 10 apps, renames, open/close cycles, spaces, settings, deletes, rotate."""
    log(tag + "-start")
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-200:])
    log(tag + "-ala-pkg " + shell("pm list packages %s" % APKG).strip()[:120])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    if media_unlock(tag + "-u") is None:
        log(tag + "-vault-fail")
        return
    if os.path.exists("stress-apks.enc"):
        local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in stress-apks.enc -out /tmp/stress.zip -pass env:CUE_KEY 2>&1")
        local("rm -rf /tmp/stress && mkdir -p /tmp/stress && cd /tmp/stress && unzip -o -q /tmp/stress.zip 2>&1")
        for i in range(1, 7):
            p = "/tmp/stress/sv%d-final.apk" % i
            if os.path.exists(p):
                log("%s-install sv%d %s" % (tag, i, run(["install", "-r", p]).strip()[-200:]))
    log(tag + "-pkgs " + shell("pm list packages probe").replace("\n", " ")[:400])

    # 1) ten apps in one space
    for label, pat in STRESS_APPS:
        rv = unlock("%s-u-%s" % (tag, label))
        if rv is None:
            log("%s-import-%s: vault did not open" % (tag, label))
            continue
        rl = vault_list("%s-l-%s" % (tag, label))
        if find(rl, pat):
            log("%s-import-%s already there" % (tag, label))
            continue
        import_app(rl, "%s-i-%s" % (tag, label), pat)
        crashlog("%s-i-%s" % (tag, label))
    rl = vault_list(tag + "-ten")
    log(tag + "-ten-TEXT " + top_text(rl)[:900])
    shot(tag + "-ten")
    crashlog(tag + "-ten")

    # 2) rename every one of them
    for i, (label, pat) in enumerate(STRESS_APPS):
        rename_copy("%s-r%d" % (tag, i), pat, "APP%d" % (i + 1))
        crashlog("%s-r%d" % (tag, i))

    # 3) open each three times, closing in between
    for i in range(len(STRESS_APPS)):
        for k in range(3):
            open_row("%s-o%d-%d" % (tag, i, k), r"APP%d" % (i + 1))

    # 4) close and reopen the vault five times
    for k in range(5):
        shell("am force-stop %s" % APKG)
        time.sleep(3)
        rv = unlock("%s-reopen%d" % (tag, k))
        log("%s-reopen%d %s" % (tag, k, "OK" if rv is not None else "FAILED"))
        crashlog("%s-reopen%d" % (tag, k))

    # 5) spaces: new space, rename, switch, delete
    space_sweep(tag + "-space")

    # 6) settings: every switch, scrolls, in and out
    settings_sweep(tag + "-set1")
    settings_sweep(tag + "-set2")

    # 7) delete the ten apps one by one
    for i in range(len(STRESS_APPS)):
        delete_copy("%s-d%d" % (tag, i), r"APP%d" % (i + 1))
        crashlog("%s-d%d" % (tag, i))

    # 8) scroll everywhere and rotate
    rv = unlock(tag + "-last")
    if rv is not None:
        vault_list(tag + "-last-list")
        scroll_sweep(tag + "-last")
        rotate(tag + "-last", 1)
        rotate(tag + "-last", 3)
    log(tag + "-done")


def splits_test(tag="SP"):
    """Install a base+split pair and see whether the vault opens an app that has splits."""
    log(tag + "-start")
    if not os.path.exists("splits-test.enc"):
        log(tag + "-no-enc")
        return
    log(tag + "-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in splits-test.enc -out /tmp/splits.zip -pass env:CUE_KEY 2>&1").strip()[:200])
    local("rm -rf /tmp/splits && mkdir -p /tmp/splits && cd /tmp/splits && unzip -o -q /tmp/splits.zip 2>&1")
    log(tag + "-install " + run(["install-multiple", "-r", "/tmp/splits/sb-final.apk", "/tmp/splits/ss2-final.apk"], timeout=300).strip()[-300:])
    paths = shell("pm path probe.split")
    log(tag + "-paths " + paths.replace("\n", " ; ")[:500])
    log(tag + "-pathcount %d" % len([l for l in paths.splitlines() if l.strip()]))
    vault_import_and_open("Split Probe", tag + "-v", "probe.split")
    lc = shell("logcat -d -v time | grep -iE 'vaultx-splits|splitSourceDirs|split' | tail -40")
    save("ala-splits.txt", lc)
    for l in lc.splitlines()[-25:]:
        log(tag + "-LOG " + l[:190])


def open_keep(tag, label_pat):
    """Open an imported app and leave it in the foreground."""
    rv = unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        return None
    rl = vault_list(tag + "-list")
    row = find(rl, label_pat)
    if not row:
        log(tag + "-no-row")
        log(tag + "-list-TEXT " + top_text(rl)[:400])
        return None
    shell("logcat -c")
    tap(row[0][0], row[0][1], tag + "-launch")
    time.sleep(12)
    return dump(tag + "-app")


def badge_node(root, w=720, h=1280):
    """Find a small digit bubble near the top-right corner of the guest screen."""
    if root is None:
        return None
    for n, b, c in items(root):
        t = (n.get("text") or "").strip()
        if not c or not t:
            continue
        if t.isdigit() and len(t) <= 2:
            x, y = c
            if x > w * 0.62 and y < h * 0.30:
                return (c, t)
    return None


MEDIA_ZIP_B64 = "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"

MEDIA_APK_B64 = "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AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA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"


MEDIA_LABEL = r"ALA Media"
MEDIA_PKG = "com.alamedia"


def media_open(tag):
    """From the vault list, tap the ALA Media row and let the page load."""
    rl = vault_list(tag + "-list")
    row = find(rl, MEDIA_LABEL)
    if not row:
        log(tag + "-no-row " + top_text(rl)[:200])
        return None
    shell("logcat -c")
    tap(row[0][0], row[0][1], tag + "-launch")
    time.sleep(15)
    return dump(tag + "-page")


def media_unlock(tag):
    """Unlock the vault: dump before every digit, check the display length, retry up to 3 times."""
    shell("am start -n %s" % CALC)
    time.sleep(6)
    r = dump(tag + "-calc")
    if find_id(r, "btnEq") is None:
        log(tag + "-no-keypad")
        return dump(tag + "-v0")
    for attempt in range(3):
        for i, d in enumerate(PIN):
            rd = dump(tag + "-a%d-d%d" % (attempt, i))
            h = find_id(rd, "btn" + d)
            if h:
                tap(h[0][0], h[0][1], tag + "-a%d-k%d" % (attempt, i))
            else:
                log(tag + "-a%d-key%d-missing" % (attempt, i))
            time.sleep(0.6)
        rd = dump(tag + "-a%d-pre" % attempt)
        disp = find_id(rd, "display")
        shown = (disp[1] if disp else "") or ""
        digits = "".join(ch for ch in shown if ch.isdigit())
        log(tag + "-a%d-display %s len=%d" % (attempt, shown, len(digits)))
        if len(digits) != len(PIN):
            c = find_id(rd, "btnC")
            if c:
                tap(c[0][0], c[0][1], tag + "-a%d-clear" % attempt)
                time.sleep(1)
            continue
        eq = find_id(rd, "btnEq")
        if eq:
            tap(eq[0][0], eq[0][1], tag + "-a%d-eq" % attempt)
        for w in range(8):
            time.sleep(2)
            if "view.main.MainActivity" in current_focus():
                log(tag + "-VAULT-OPEN YES")
                return dump(tag + "-vault")
        log(tag + "-a%d-open-NO focus=%s" % (attempt, current_focus().replace("\n", " ")[:140]))
        c = find_id(dump(tag + "-a%d-after" % attempt), "btnC")
        if c:
            tap(c[0][0], c[0][1], tag + "-a%d-clear2" % attempt)
            time.sleep(1)
    log(tag + "-VAULT-OPEN NO")
    return None


def media_downloads(tag):
    log(tag + "-dl " + shell("ls -l /sdcard/Download").replace("\n", " ; ")[:900])
    newf = shell("ls -t /sdcard/Download | head -6").replace("\n", " ")
    log(tag + "-new-files " + newf[:300])
    for name in newf.split()[:4]:
        log(tag + "-file %s %s" % (name, shell("ls -l /sdcard/Download/%s" % name).strip()[:140]))


def media_test(tag="M"):
    """A WebView app imported into the vault, loading a local page with images and a video:
    the badge, its number, the downloads (names + sizes), navigation, vault screens and HLS."""
    import base64 as _b64
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    open("/tmp/apk/ala-media.apk", "wb").write(_b64.b64decode(MEDIA_APK_B64))
    log(tag + "-unpack " + local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip && ls /tmp/media | tr '\\n' ' '").strip()[:300])
    log(tag + "-assets " + local("ls -l /tmp/media").replace("\n", " ; ")[:600])
    import subprocess as _sp
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/index.html").strip()[:40])
    log(tag + "-srv-log " + local("tail -3 /tmp/http.log").strip()[:200])
    log(tag + "-reverse " + run(["reverse", "tcp:8080", "tcp:8080"]).strip()[:200])
    log(tag + "-reverse-list " + run(["reverse", "--list"]).strip().replace("\n", " ; ")[:200])
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-200:])
    log(tag + "-ala-pkg " + shell("pm list packages %s" % APKG).strip()[:120])
    log(tag + "-app-install " + run(["install", "-r", "/tmp/apk/ala-media.apk"]).strip()[-200:])
    log(tag + "-app-pkg " + shell("pm list packages com.alamedia").strip())
    log(tag + "-dl-before " + shell("ls -l /sdcard/Download").replace("\n", " ; ")[:600])
    # the vault screens themselves must not show a badge
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        rv = media_unlock(tag + "-u2")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rb = badge_node(rv)
    log(tag + "-vault-badge " + (str(rb) if rb else "none"))
    shot(tag + "-vault")
    rl = vault_list(tag + "-list0")
    if not find(rl, MEDIA_LABEL):
        fab = find_id(rl, "fab")
        if fab:
            tap(fab[0][0], fab[0][1], tag + "-fab")
            time.sleep(4)
            rp = dump(tag + "-picker")
            show(rp, tag + "-picker")
            row = find(rp, MEDIA_LABEL) or find(rp, r"com\.alamedia")
            log(tag + "-picker-row " + (str(row) if row else "none"))
            if row:
                tap(row[0][0], row[0][1], tag + "-pick")
                time.sleep(3)
                rp2 = dump(tag + "-picker2")
                ch = find(rp2, r"^CHOOSE$")
                if ch:
                    tap(ch[0][0], ch[0][1], tag + "-choose")
                time.sleep(6)
                shell("input keyevent 4")
                time.sleep(3)
                rl = dump(tag + "-list1")
                if not find(rl, MEDIA_LABEL):
                    shell("am force-stop %s" % APKG)
                    time.sleep(3)
                    if unlock(tag + "-reunlock") is not None:
                        rl = vault_list(tag + "-list2")
    log(tag + "-IN-LIST " + ("YES" if find(rl, MEDIA_LABEL) else "NO"))
    if not find(rl, MEDIA_LABEL):
        log(tag + "-stop-no-app")
        return
    # page 1: two images and a video
    r1 = media_open(tag + "-p1")
    shot(tag + "-page")
    show(r1, tag + "-page")
    log(tag + "-page-TEXT " + top_text(r1)[:400])
    log(tag + "-focus " + current_focus().replace("\n", " ")[:160])
    b1 = badge_node(r1)
    log(tag + "-badge " + (str(b1) if b1 else "none"))
    shot(tag + "-badge")
    # navigation: tap the green NEXT PAGE block at the top of the page, the badge must not double up
    shell("input tap 360 108")
    time.sleep(8)
    r2 = dump(tag + "-p2")
    log(tag + "-p2-TEXT " + top_text(r2)[:400])
    b2 = badge_node(r2)
    log(tag + "-badge-nav " + (str(b2) if b2 else "none"))
    shot(tag + "-nav")
    # tap the badge: it opens a sheet, then "download all"
    if b2:
        tap(b2[0][0], b2[0][1], tag + "-badge-tap")
        time.sleep(6)
        rs = dump(tag + "-sheet")
        log(tag + "-sheet-TEXT " + top_text(rs)[:400])
        shot(tag + "-sheet")
        dl = find(rs, "\u0646\u0632\u0651\u0644|\u0646\u0632\u0644")
        log(tag + "-sheet-dl " + (str(dl) if dl else "none"))
        if dl:
            tap(dl[0][0], dl[0][1], tag + "-dl-all")
            time.sleep(16)
            shot(tag + "-after-download")
            media_downloads(tag + "-after-download")
            log(tag + "-after-download-TEXT " + top_text(dump(tag + "-after-download"))[:400])
            log(tag + "-notif " + shell("dumpsys notification --noredact | grep -iE 'com.alamedia|vaultx|download' | head -12").replace("\n", " ; ")[:600])
            log(tag + "-save " + shell("logcat -d -v time | grep -E 'vaultx-save' | tail -20").replace("\n", " ; ")[:900])
        crashlog(tag + "-tap")
    # HLS: tap the blue link at the top of page 2
    shell("input tap 360 108")
    time.sleep(10)
    r4 = dump(tag + "-hls")
    shot(tag + "-hls")
    log(tag + "-hls-TEXT " + top_text(r4)[:400])
    b4 = badge_node(r4)
    log(tag + "-badge-hls " + (str(b4) if b4 else "none"))
    if b4:
        tap(b4[0][0], b4[0][1], tag + "-badge-hls-tap")
        time.sleep(6)
        r5 = dump(tag + "-hls-sheet")
        log(tag + "-hls-sheet-TEXT " + top_text(r5)[:400])
        shot(tag + "-hls-sheet")
        dl2 = find(r5, "\u0646\u0632\u0651\u0644|\u0646\u0632\u0644")
        log(tag + "-hls-sheet-dl " + (str(dl2) if dl2 else "none"))
        if dl2:
            tap(dl2[0][0], dl2[0][1], tag + "-hls-dl-all")
            time.sleep(16)
            shot(tag + "-hls-after")
            log(tag + "-hls-after-TEXT " + top_text(dump(tag + "-hls-after"))[:500])
            media_downloads(tag + "-hls-after")
            log(tag + "-hls-notif " + shell("dumpsys notification --noredact | grep -iE 'com.alamedia|vaultx|download' | head -12").replace("\n", " ; ")[:600])
            log(tag + "-hls-save " + shell("logcat -d -v time | grep -E 'vaultx-save' | tail -20").replace("\n", " ; ")[:900])
    lc = shell("logcat -d -v time | grep -E 'vaultx-media|vaultx-save' | tail -140")
    save("ala-media.txt", lc)
    for l in lc.splitlines()[-40:]:
        log(tag + "-MEDIA " + l[:190])
    shell("input keyevent 4")
    time.sleep(2)
    shell("input keyevent 4")
    time.sleep(2)
    log(tag + "-done")


def cue_phase():
    log("C0-start")
    paths = []
    for f in CUE_FILES:
        pth = "/tmp/apk/" + f
        if (not os.path.exists(pth)) or os.path.getsize(pth) < 100000:
            local("curl -sL --max-time 900 -o %s '%s%s'" % (pth, CUE_URL, f))
        log("C0-size %s %s" % (f, local("ls -l %s 2>/dev/null | awk '{print $5}'" % pth).strip()))
        paths.append(pth)
    log("C0-install " + run(["install-multiple", "-r"] + paths, timeout=600).strip()[-400:])
    log("C0-pkg " + shell("pm list packages ai.manus.agents").strip())
    if "ai.manus.agents" not in shell("pm list packages ai.manus.agents"):
        log("C0: not installed, stop")
        return
    comp = shell("cmd package resolve-activity --brief ai.manus.agents | tail -1").strip()
    log("C0-component " + comp[:120])
    if "/" in comp:
        log("C0-start " + shell("am start -n %s" % comp).strip()[:200])
    else:
        log("C0-start " + shell("monkey -p ai.manus.agents -c android.intent.category.LAUNCHER 1").strip()[:200])
    time.sleep(15)
    log("C0-focus " + current_focus().replace("\n", " ")[:160])
    shot("C1-open")
    r = dump("C1-open")
    show(r, "C1-open")
    log("C1-TEXT " + top_text(r)[:400])
    tgt = find(r, r"[Ee]nt(er|ering).{0,20}email") or find(r, r"email address") or find(r, r"[Ee]mail")
    if not tgt:
        log("C1: no email option found")
        return
    tap(tgt[0][0], tgt[0][1], "C1-email-opt")
    time.sleep(8)
    shot("C2-form")
    r = dump("C2-form")
    show(r, "C2-form")
    log("C2-TEXT " + top_text(r)[:400])
    et = None
    for n, b, c in items(r):
        if "EditText" in (n.get("class") or "") and c:
            et = (c, n.get("text", ""))
            break
    if not et:
        log("C2: no email field")
        return
    tap(et[0][0], et[0][1], "C2-field")
    time.sleep(1)
    shell("input text uuuuy5283@gmail.com")
    time.sleep(2)
    shell("input keyevent 4")
    time.sleep(2)
    shot("C2-filled")
    r2 = dump("C2-filled")
    show(r2, "C2-filled")
    log("C2-filled-TEXT " + top_text(r2)[:300])
    btn = find(r2, r"^(Continue|Next|Sign in|Send code|Submit)$", clickable=True) or find(r2, r"Continue|Next|Send")
    if btn:
        tap(btn[0][0], btn[0][1], "C2-submit")
    time.sleep(10)
    shot("C3-after-submit")
    r3 = dump("C3-after-submit")
    show(r3, "C3-after-submit")
    log("C3-TEXT " + top_text(r3)[:400])
    # The one-time code never sits in the repo in clear: it arrives as ciphertext
    # (out/ota.enc) and is decrypted here with CUE_KEY, which only lives in repo secrets.
    code = (os.environ.get("CUE_CODE") or "").strip()
    if code:
        log("C3-code from env")
    for i in range(48):
        if code:
            break
        if i % 4 == 0:
            log("C3-wait %d" % i)
        local("git fetch -q origin main 2>/dev/null")
        if local("git show origin/main:out/ota.enc 2>/dev/null | wc -c").strip() not in ("", "0"):
            local("git show origin/main:out/ota.enc > /tmp/ota.enc 2>/dev/null")
            dec = local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in /tmp/ota.enc -pass env:CUE_KEY 2>/dev/null").strip()
            if dec and re.match(r"^[0-9]{4,8}$", dec.splitlines()[0].strip()):
                code = dec.splitlines()[0].strip()
                log("C3-code decrypted from out/ota.enc")
                break
        time.sleep(15)
    log("C3-code " + ("got" if code else "timeout"))
    if not code:
        shot("C3-nocode")
        return
    et2 = None
    r4 = dump("C4-codescreen")
    show(r4, "C4-codescreen")
    for n, b, c in items(r4):
        if "EditText" in (n.get("class") or "") and c:
            et2 = (c, n.get("text", ""))
            break
    if not et2:
        log("C4: no code field")
        return
    tap(et2[0][0], et2[0][1], "C4-field")
    time.sleep(1)
    shell("input text %s" % code)
    time.sleep(2)
    shell("input keyevent 4")
    time.sleep(2)
    btn2 = find(r4, r"^(Continue|Next|Verify|Submit|Done)$", clickable=True) or find(r4, r"Verify|Continue")
    if btn2:
        tap(btn2[0][0], btn2[0][1], "C4-submit")
    time.sleep(15)
    shot("C5-after-code")
    r5 = dump("C5-after-code")
    show(r5, "C5-after-code")
    log("C5-TEXT " + top_text(r5)[:400])
    log("C5-FOCUS " + current_focus().replace("\n", " ")[:160])
    lc = shell("logcat -d -v time | grep -E 'FATAL|AndroidRuntime' | tail -15")
    for l in lc.splitlines()[-15:]:
        log("C5-FATAL " + l[:190])


def settings_crash_report(tag):
    """Open the vault settings and tap the last-crash-report button."""
    rv = unlock(tag + "-unlock2")
    if rv is None:
        log(tag + "-unlock2-fail")
        return
    rl = vault_list(tag + "-list2")
    st = find_id(rl, "main_setting")
    if not st:
        log(tag + "-no-settings")
        return
    tap(st[0][0], st[0][1], tag + "-settings")
    time.sleep(4)
    rs = dump(tag + "-settings")
    show(rs, tag + "-settings")
    log(tag + "-settings-TEXT " + top_text(rs)[:1500])
    pat = r"\u0622\u062e\u0631 \u062e\u0637\u0623|\u062a\u0642\u0631\u064a\u0631|crash|report"
    btn = find(rs, pat, clickable=True)
    if not btn:
        btn = find(rs, pat)
    if not btn:
        shell("input swipe 360 1000 360 400 300")
        time.sleep(3)
        rs2 = dump(tag + "-settings2")
        show(rs2, tag + "-settings2")
        log(tag + "-settings2-TEXT " + top_text(rs2)[:1500])
        btn = find(rs2, pat, clickable=True) or find(rs2, pat)
    if not btn:
        log(tag + "-no-button")
        shell("input keyevent 4")
        time.sleep(2)
        return
    log(tag + "-button " + str(btn[1])[:80])
    tap(btn[0][0], btn[0][1], tag + "-report-btn")
    time.sleep(4)
    shot(tag + "-report")
    rr = dump(tag + "-report")
    show(rr, tag + "-report")
    log(tag + "-report-TEXT " + top_text(rr)[:800])
    shell("input keyevent 4")
    time.sleep(2)
    shell("input keyevent 4")
    time.sleep(2)


def crash_test(tag):
    """Open the codec probe a second time: it throws on purpose so the vault's crash catcher writes a report."""
    log(tag + "-start")
    hit = False
    for attempt in range(2):
        rv = unlock("%s-unlock%d" % (tag, attempt))
        if rv is None:
            log("%s-unlock-fail%d" % (tag, attempt))
            return
        rl = vault_list("%s-list%d" % (tag, attempt))
        row = find(rl, r"codec")
        if not row:
            log("%s-no-row%d" % (tag, attempt))
            return
        shell("logcat -c")
        tap(row[0][0], row[0][1], "%s-launch%d" % (tag, attempt))
        time.sleep(12)
        shot("%s-after%d" % (tag, attempt))
        lc = shell("logcat -d -v time")
        save("logcat-%s-%d.txt" % (tag, attempt), lc)
        lines = [x for x in lc.splitlines() if "ALA deliberate crash" in x or "FATAL EXCEPTION" in x]
        for l in lines[:25]:
            log("%s-CRASHLINE %s" % (tag, l[:190]))
        log("%s-CRASHHIT %s" % (tag, "YES" if lines else "NO"))
        log("%s-FOCUS %s" % (tag, current_focus().replace("\n", " ")[:160]))
        if lines:
            hit = True
            break
        shell("input keyevent 4")
        time.sleep(3)
    d = shell("su 0 ls -la /data/user/0/%s/files/crash 2>&1" % APKG)
    log(tag + "-CRASHDIR " + d.replace("\n", " ; ")[:600])
    f = shell("su 0 sh -c 'ls -t /data/user/0/%s/files/crash 2>/dev/null | head -1'" % APKG).strip()
    log(tag + "-CRASHFILE " + f[:120])
    if f and "/" not in f:
        rep = shell("su 0 cat /data/user/0/%s/files/crash/%s" % (APKG, f))
        save("crashreport-%s.txt" % tag, rep)
        log("%s-REPORT-LEN %d" % (tag, len(rep)))
        for l in rep.splitlines()[:45]:
            log("%s-REPORT %s" % (tag, l[:190]))
    log("%s-HIT %s" % (tag, "YES" if hit else "NO"))
    settings_crash_report(tag)


def lockpad_test(tag="L"):
    """Wrong PIN, press =, then clear with the backspace key digit by digit, then unlock for real."""
    shell("am start -n %s" % CALC)
    time.sleep(6)
    r = dump(tag + "-pad")
    show(r, tag + "-pad")
    log(tag + "-KEYS " + keypad_layout(r))
    if find_id(r, "btnEq") is None:
        log(tag + "-no-pad")
        return
    for i in range(3):
        h = find_id(r, "btn1")
        if h:
            tap(h[0][0], h[0][1], tag + "-d%d" % i)
    r2 = dump(tag + "-typed")
    log(tag + "-typed-TEXT " + top_text(r2)[:200])
    eq = find_id(r2, "btnEq")
    if eq:
        tap(eq[0][0], eq[0][1], tag + "-eq")
        time.sleep(3)
    r3 = dump(tag + "-after-eq")
    log(tag + "-after-eq-TEXT " + top_text(r3)[:300])
    shot(tag + "-after-eq")
    log(tag + "-del " + ("found" if find_id(r3, "btnDel") else "missing"))
    for i in range(4):
        rr = dump(tag + "-pre%d" % i)
        d = find_id(rr, "btnDel")
        if not d:
            log(tag + "-no-del%d" % i)
            break
        tap(d[0][0], d[0][1], tag + "-del%d" % i)
        time.sleep(1)
        ra = dump(tag + "-after-del%d" % i)
        log(tag + "-after-del%d-TEXT %s" % (i, top_text(ra)[:200]))
    shot(tag + "-after-del")
    crashlog(tag + "-del")
    rv = unlock(tag + "-real")
    log(tag + "-unlock " + ("OK" if rv is not None else "FAILED"))


def space_order_test(tag="SO"):
    """Look at the space ordering controls, move a space, then close and reopen to see if the order sticks."""
    rv = unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list")
    st = find_id(rl, "main_setting")
    if not st:
        log(tag + "-no-settings")
        return
    tap(st[0][0], st[0][1], tag + "-settings")
    time.sleep(4)
    for i in range(3):
        shell("input swipe 360 1000 360 300 250")
        time.sleep(2)
    rs = dump(tag + "-spaces")
    show(rs, tag + "-spaces")
    log(tag + "-spaces-TEXT " + top_text(rs)[:1500])
    shot(tag + "-spaces")
    mv = find(rs, r"move|up|down|\u062a\u062d\u0631\u064a\u0643|\u0623\u0639\u0644\u0649|\u0623\u0633\u0641\u0644", clickable=True)
    if not mv:
        mv = find(rs, r"move|\u062a\u062d\u0631\u064a\u0643")
    if mv:
        tap(mv[0][0], mv[0][1], tag + "-move")
        time.sleep(4)
        shot(tag + "-moved")
        r2 = dump(tag + "-moved")
        show(r2, tag + "-moved")
        log(tag + "-moved-TEXT " + top_text(r2)[:800])
        crashlog(tag + "-moved")
    else:
        log(tag + "-no-move-control")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = unlock(tag + "-re")
    if rv is not None:
        rl2 = vault_list(tag + "-list2")
        log(tag + "-after-reopen-TEXT " + top_text(rl2)[:500])
        st2 = find_id(rl2, "main_setting")
        if st2:
            tap(st2[0][0], st2[0][1], tag + "-settings2")
            time.sleep(4)
            for i in range(3):
                shell("input swipe 360 1000 360 300 250")
                time.sleep(2)
            r3 = dump(tag + "-spaces2")
            log(tag + "-spaces2-TEXT " + top_text(r3)[:1500])
            shot(tag + "-spaces2")
            shell("input keyevent 4")
            time.sleep(2)
    crashlog(tag + "-reopen")


def ala43_suite():
    log("########## ALA vc43 SUITE (test 19) ##########")
    log("J0-install: " + run(["install", "-r", ALA]).strip()[-300:])
    import hashlib as _h
    log("J0-md5: " + _h.md5(open(ALA, "rb").read()).hexdigest())
    log("J0-state: " + shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -2" % APKG).strip().replace("\n", " ; "))
    if os.path.exists(PROBE):
        log("J0-install-codec: " + run(["install", "-r", PROBE]).strip()[-160:])
    if os.path.exists(IDENT):
        log("J0-install-identity: " + run(["install", "-r", IDENT]).strip()[-160:])
    WA = "/tmp/apk/whatsapp.apk"
    if (not os.path.exists(WA)) or os.path.getsize(WA) < 1000000:
        local("curl -sL --max-time 900 -o %s 'https://www.whatsapp.com/android/current/WhatsApp.apk'" % WA)
    log("W0-wa-size: " + local("ls -l %s 2>/dev/null | awk '{print $5}'" % WA).strip())
    if os.path.exists(WA):
        log("W0-install-wa: " + run(["install", "-r", WA], timeout=600).strip()[-200:])
    shell("pm clear %s" % APKG)
    shell("logcat -c")
    time.sleep(1)
    shell("am start -n %s" % CALC)
    time.sleep(8)
    setup_pin_if_needed("J1")

    r = dump("J1-calc")
    log("J1-KEYS " + keypad_layout(r))
    log("J1-ORDER-OK " + ("YES" if keypad_layout(r) == "C,Del,Percent,Div,7,8,9,Mul,4,5,6,Minus,1,2,3,Plus,Sign,0,Dot,Eq" else "NO"))
    shot("J1-calculator")
    lc = shell("logcat -d -v time")
    save("ala-logcat-1.txt", lc)
    log("J1-FATAL %d" % len([l for l in lc.splitlines() if "FATAL EXCEPTION" in l]))

    rv = unlock("J2")
    log("J2-VAULT " + ("OPEN" if rv is not None else "FAILED"))
    if rv is not None:
        shot("J2-vault")
        log("J2-VAULT-TEXT " + top_text(rv)[:300])

    # 1) import probe.codec
    log("J3-import-start")
    if rv is not None:
        rl = import_app(rv, "J3", r"codec")
        if rl is not None:
            shot("J3-list-after-import")
            log("J3-IN-LIST " + ("YES" if find(rl, r"codec") else "NO"))
        log("J3-vault-apks " + shell("su 0 find /data/user/0/%s -name '*.apk' 2>/dev/null | head -8" % APKG).strip().replace("\n", " ; ")[:500])
        lc3 = shell("logcat -d -v time")
        save("ala-logcat-j3.txt", lc3)
        for l in [x for x in lc3.splitlines() if "FATAL EXCEPTION" in x or "AndroidRuntime" in x][-25:]:
            log("J3L " + l[:190])
        st3 = find_id(rl, "main_setting") if rl is not None else None
        if st3 and rl is not None and not find(rl, r"codec"):
            tap(st3[0][0], st3[0][1], "J3-settings")
            time.sleep(4)
            rs = dump("J3-settings")
            log("J3-settings-TEXT " + top_text(rs)[:500])
            shell("input keyevent 4")
            time.sleep(3)

        # 1b) can the imported app be launched while the original is still installed?
        r3 = dump("J3-launch0")
        row3 = find(r3, r"codec")
        if row3:
            tap(row3[0][0], row3[0][1], "J3-launch")
            time.sleep(3)
            lcA = shell("logcat -d -v time | tail -200")
            save("ala-logcat-j3-launch.txt", lcA)
            for l in lcA.splitlines()[-25:]:
                log("J3LA " + l[:190])
            o3 = False
            for w in range(8):
                time.sleep(5)
                if "view.main.MainActivity" not in current_focus():
                    o3 = True
                    break
            log("J3-opened " + ("YES" if o3 else "NO"))
            launchlog("j3-launch")
            time.sleep(6)
            shot("J3-app")
            rp3 = dump("J3-app")
            show(rp3, "J3-app")
            log("J3-app-TEXT " + top_text(rp3)[:300])
            log("J3-HEX " + ("FOUND" if find(rp3, r"Hex:\s*FOUND") else ("MISSING" if find(rp3, r"Hex:\s*MISSING") else "unknown")))
            if not o3:
                long_press(row3[0][0], row3[0][1], 900, "J3-longpress")
                d3 = dump("J3-longpress")
                show(d3, "J3-longpress")
                log("J3-longpress-TEXT " + top_text(d3)[:300])
            shell("input keyevent 4")
            time.sleep(3)
            shell("input keyevent 4")
            time.sleep(3)

    # 1c) deliberate crash + the crash catcher's report
    crash_test("C1")

    # 2) uninstall the original from the device
    log("J4-uninstall: " + shell("pm uninstall probe.codec").strip()[:120])
    log("J4-still-installed: " + shell("pm list packages probe.codec | wc -l").strip())

    # 3) back into the vault: the app must still be there and must run
    log("J5-start")
    shell("am force-stop %s" % APKG)
    time.sleep(2)
    rv = unlock("J5")
    if rv is None:
        log("J5: vault did not open")
    else:
        rv = vault_list("J5-list")
        log("J5-vault-apks " + shell("su 0 find /data/user/0/%s -name '*.apk' 2>/dev/null | head -8" % APKG).strip().replace("\n", " ; ")[:500])
        lc5 = shell("logcat -d -v time")
        save("ala-logcat-j5.txt", lc5)
        for l in [x for x in lc5.splitlines() if "FATAL EXCEPTION" in x or "AndroidRuntime" in x][-30:]:
            log("J5L " + l[:190])
        shot("J5-list-after-uninstall")
        log("J5-IN-LIST " + ("YES" if find(rv, r"codec") else "NO"))
        lcf = shell("logcat -d -v time | grep -E 'Settings|vaultx|PmResolve|BlackBox' | tail -100")
        save("ala-j5-filtered.txt", lcf)
        for l in lcf.splitlines()[-60:]:
            log("J5F " + l[:190])
        row = find(rv, r"codec")
        if row:
            tap(row[0][0], row[0][1], "J5-launch")
            time.sleep(4)
            d = dump("J5-pin")
            show(d, "J5-pin")
            log("J5-pin-TEXT " + top_text(d)[:300])
            et = None
            if d is not None:
                for n, b, c in items(d):
                    if "EditText" in (n.get("class") or "") and c:
                        et = (c, n.get("text", ""))
                        break
            log("J5-pin-edit " + ("found" if et else "none"))
            if et:
                tap(et[0][0], et[0][1], "J5-pin-tap")
                time.sleep(1)
                type_pin(PIN)
                time.sleep(1)
                shell("input keyevent 4")
                time.sleep(2)
                d2 = dump("J5-pin-filled")
                show(d2, "J5-pin-filled")
                btn = find(d2, r"^(OK|OPEN|LAUNCH|CONFIRM|ENTER|GO|DONE)$", clickable=True)
                if btn:
                    tap(btn[0][0], btn[0][1], "J5-pin-ok")
            opened = False
            for w in range(8):
                time.sleep(5)
                if "view.main.MainActivity" not in current_focus():
                    opened = True
                    break
            log("J5-opened " + ("YES" if opened else "NO"))
            launchlog("j5-launch")
            time.sleep(8)
            shot("J5-app")
            rp = dump("J5-app")
            show(rp, "J5-app")
            log("J5-app-TEXT " + top_text(rp)[:400])
            log("J5-HEX " + ("FOUND" if find(rp, r"Hex:\s*FOUND") else ("MISSING" if find(rp, r"Hex:\s*MISSING") else "unknown")))
            log("J5-FOCUS " + current_focus().replace("\n", " ")[:160])
            log("J5-TOP " + shell("dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity' | head -3").replace("\n", " ")[:300])
        else:
            log("J5: app missing from the vault list after uninstalling the original")

    # 4) third-party apps inside the vault
    if shell("pm list packages com.facebook.lite").strip():
        vault_import_and_open("Lite", "W1", "com.facebook.lite", [("continue", r"^Continue$", 15)],
                              post=lambda t: type_field(t + "-login", r"Mobile number or email|Phone number or email|Email", "uuuuy5283@gmail.com"))
    else:
        log("W1: com.facebook.lite not installed")
    if shell("pm list packages com.whatsapp").strip():
        vault_import_and_open("WhatsApp", "W2", "com.whatsapp", [("ok", r"^OK$", 4), ("agree", r"Agree and continue", 20)],
                              post=lambda t: type_field(t + "-phone", r"registration_phone|Phone number|Enter your phone number", "+201211961808"))
    else:
        log("W2: com.whatsapp not installed")

    # 4a) lock pad: wrong PIN, =, then backspace digit by digit
    if os.environ.get("DEEP_TEST", "1") == "1":
        lockpad_test("L1")

    # 4a2) space ordering: move a space, close, reopen, compare
    if os.environ.get("DEEP_TEST", "1") == "1":
        space_order_test("SO1")

    # 4b) more third-party apps in the vault (crash hunt)
    if os.environ.get("DEEP_TEST", "1") == "1":
        extra_apps("X1", 3)

    # 4c) rename the Lite copy, delete the WhatsApp copy, reopen (user's crash sequence)
    if os.environ.get("RENAME_TEST", "0") == "1":
        rename_test("R1")

    # 4d) an app that actually has splits (base + config split), installed side by side
    if os.environ.get("DEEP_TEST", "1") == "1":
        splits_test("SP1")

    # 5) two spaces + identity probe
    spaces_test("K1")

    # 6) Cue (ai.manus.agents) runs from main(), gated by the cue-on / cue-only marker files

# ---------------------------------------------------------------- main
log("########## ALA-ONLY RUN ##########")
log("adb devices: " + shell("adb devices").strip().replace("\n", " ; "))
boot = shell("getprop sys.boot_completed").strip()
log("boot_completed='" + boot + "'")
if boot != "1":
    log("DEVICE NOT AVAILABLE - the emulator did not come up on this runner")
    log("########## DONE ##########")
    raise SystemExit(0)
log(shell("getprop ro.build.version.release").strip() + " sdk=" + shell("getprop ro.build.version.sdk").strip())
ROUND = ""
try:
    ROUND = open("round").read().strip()
except Exception:
    ROUND = ""
CUE_ON = os.environ.get("CUE_TEST", "0") == "1" or os.path.exists("cue-on") or os.path.exists("cue-only")
CUE_ONLY = os.path.exists("cue-only")
DEVBOX_ONLY = os.path.exists("devbox-only")
STRESS_ONLY = os.path.exists("stress-only")
SPLITS_ONLY = os.path.exists("splits-only")
UPDATE_ONLY = os.path.exists("update-only")
STRESS2_ONLY = os.path.exists("stress2-only")
LINK_ONLY = os.path.exists("link-only")
STRESS3_ONLY = os.path.exists("stress3-only")
MEDIA_ONLY = os.path.exists("media-only")
if ROUND:
    CUE_ONLY = ROUND == "cue"
    DEVBOX_ONLY = ROUND == "devbox"
    STRESS_ONLY = ROUND == "stress"
    UPDATE_ONLY = ROUND == "update"
    STRESS2_ONLY = ROUND == "stress2"
    LINK_ONLY = ROUND == "link"
    STRESS3_ONLY = ROUND == "stress3"
    SPLITS_ONLY = ROUND == "splits"
    MEDIA_ONLY = ROUND == "media"
log("MODE round=%s cue_on=%s cue_only=%s devbox_only=%s stress=%s splits=%s media=%s" % (ROUND, CUE_ON, CUE_ONLY, DEVBOX_ONLY, STRESS_ONLY, SPLITS_ONLY, MEDIA_ONLY))
if MEDIA_ONLY:
    try:
        media_test("M")
    except SystemExit:
        raise
    except Exception as e:
        log("MEDIA-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if LINK_ONLY:
    try:
        link_phase("L")
    except SystemExit:
        raise
    except Exception as e:
        log("LINK-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if STRESS3_ONLY:
    try:
        stress3_phase("Z")
    except SystemExit:
        raise
    except Exception as e:
        log("STRESS3-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if STRESS2_ONLY:
    try:
        stress2_phase("T")
    except SystemExit:
        raise
    except Exception as e:
        log("STRESS2-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if UPDATE_ONLY:
    try:
        update_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("UPDATE-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if SPLITS_ONLY:
    try:
        splits_test("SP")
    except SystemExit:
        raise
    except Exception as e:
        log("SPLITS-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if STRESS_ONLY:
    try:
        stress_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("STRESS-EXC " + repr(e)[:400])
    g = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|ANR in|VerifyError' | tail -200")
    save("ala-stress-crashes.txt", g)
    for l in g.splitlines()[-60:]:
        log("SC " + l[:190])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if DEVBOX_ONLY:
    try:
        devbox_smoke()
    except SystemExit:
        raise
    except Exception as e:
        log("DEVBOX-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if not CUE_ONLY:
    try:
        ala43_suite()
    except SystemExit:
        raise
    except Exception as e:
        log("ALA-SUITE-EXC " + repr(e)[:400])
if CUE_ON:
    try:
        cue_phase()
    except SystemExit:
        raise
    except Exception as e:
        log("CUE-EXC " + repr(e)[:400])
g = shell("logcat -d -v time | grep -E 'vaultx-appops|wifi.getConnectionInfo|vaultx-codec|launch intent=' | tail -250")
save("ala-greps.txt", g)
log("G-COUNT " + str(len(g.splitlines())))
for l in g.splitlines()[-80:]:
    log("G " + l[:190])
lc = shell("logcat -d -v time")
save("ala-logcat-full.txt", lc)
log("########## DONE ##########")

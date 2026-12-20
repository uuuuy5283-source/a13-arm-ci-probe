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


def stress_phase(tag="S"):
    """Try hard to break the vault: 10 apps, renames, open/close cycles, spaces, settings, deletes, rotate."""
    log(tag + "-start")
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


MEDIA_ZIP_B64 = "UEsDBBQAAAAIANOxlF3Q3Hqy1gAAAC4BAAAKABwAcGFnZTIuaHRtbFVUCQADLTcoay03KGt1eAsAAQToAwAABOgDAABtULtuwzAM3P0VqjO7jjIUhcwIyN4A/QVGLwu1JUFiELtF/r1+oFunA47HuyPhRUdFczKsp3GQFWwAvUEtYTSETPWYi6FzfSfbvNcSyNNg5OXjwq5Ge2Sf6Aw7QbvzFRSaF7xFPf/YGKixOPphFgVDaYrJ3nY3VF8ux3vQ4mCt7VQcYhYHznk3YnY+iGOXUGsfnHhL07Pnu1Px30bwhfmTndLEjk9o98gK2r33mr2ewv9puZAV+NGxktW5xgEbM1HG1xRcvUySTKuQHhHatDpuXsva9p1fUEsDBBQAAAAIAMuolF0nefG9Ro8AAN2eAAAPABwAYWxhLWNsaXAtNnMubXA0VVQJAAMuJyhrLicoa3V4CwABBOgDAAAE6AMAAHy9Y2Blzba2vWLbtu0OO0nHtm3bTjq2bXQ6tu10bNtOOna+9POc99s4e58fWaumRk2Me9WouuaoAAAAQhMndztzR1trAAAY8Of7849Z38WQydqOlQkAAECaOBgbAwCJDtZG+k6f++SCg318ZK4JH3ccLIs1JdMuES6TXFy6MbOzEtIRGto6GBMysbN9FsXoP1cxSMsJi9KxEgqofPvcZmRs+Lnhm62du5WxiRMhMyMjCx0zI/Ofvc2cnOy4GBhcXV3pXcyNjG2t9G3obR1MGf7YpTdzsrb63MfWzsnc1saRi9BQ30DfkJeJ0MHYhJeF0MjYwMrW0JKXiYuRi5FQ30bfyt3RmJfRjYWL0Y2JiYXQ2pjXzNiN0NHZ4LPEQWjn6P556OenroMRLxM94+dBnx+E1uZuxka6fywyfR6h66BvY2rMy8ROaGjmYGutr/t5KBOhk4OxlZW542fpi9sXI0Onz4KhvTUv4+cp6Bt52NoY8zIz0TIxEZroOzrp2jlamtv92eNvA/Z2urYmJo7GTrx0zIROZg6fR/wxZGVra6lv9rmg+491jlbmhsb/WMFIaOPwVx2G5tb6Tn/Ow9zGydjBSv9zp8/1BlbODvruuoa21nb6Tp/Lhp+3yMlB39zm08Tnjg76f/YxcdC3Nnb8vFkGunbun2VzI17mz7K+kb7dn6sw0DUw1/9Tk5G5g/Ff1+VqbG5q5mTwWbK1M7bRNbW1+9z690q7z0Mtjd0/bfMyszH+T1HX2tzmc5HQ0dDYxtjQ2YmXlZHwr9r/3FIHY0ezz8MdDHX//8v9s93BkNfQwYTQ2uDzvv65rM8FXmYWekZC+z8Xw8tIz/5ZtPtj+K9vfTdeds7PgqOTsR0vK6G53edD+nSIz2f4aUvf/vP5/3maAD8AAJ3WODQQwPDxfl/5Okrj5JO46Psx+1E3iUQW9ssw04By8NJbdkVl01adHvk02g5zIcGYpM18M0Rp7y0CyzhCgYFLtaLEUjQfsW3bnPL69JCxnY5Nec8DM7WdarJtQueOUw/DaDQXFo914QEs8DwaIC67b5vBj4W6RMLTGXrI02UofPdU61Bndl4USZHaMjacicb8YBaqLTc0gAh94QBh6qfD1Nt74GUI8nNpuepMjLb0JiIoWN/PFetloHFQkgScRLdqkgD6igyGYPbN+ptc1oW8Zw/Pxzi6zWhQCPn01JdHY/6R3HEq0IBnRzmLicq3s0EJiwCgEPlbeGgKOm5ai73wiEIHix6G2pWYiczTphLpOtYhj8zkBybardVeBUshnQzPtv75u3V/f2T9za5UG7hWeU+oXv3cM6OWboMcC0sL6ve4atRhTaskiUtaZpc40sPagf7WnXPFjkt6+nMTgKo4b3HX8ti4q7H6FT92CO3+NSWXR7YwBvLcaKNs7JGck+5hx3chPimfhxbwKkMUYVlwvWVIyQepQyJvwMsKOMWQTf6poW3Jz92kHaThu40geX09O2KfUJTeFJEi7InfreEQGLypX1cchZf8DjDtFFwMCS1u2X2du0xahr1WKGkCe5WGIZzhk54lL1tAncUgj0xCBacig/2S+jSOlvx2TcOrX+xd84BzDqMINl+hpYArZd7IV0Hhkx9o5YLaoC2yBjRSq1f2Gcz2JTjz/JzgMkazj0qpiL7cWJybZ3X7nudbg1HaSFOR6PBlBl/OBgl3JdBSa1dTIg1G9YZe2LjieibsFCj2fSv9Uboy1aAV7sJPit9h/TseuNvqmf7WxMhWVnY7qSYsjeXoTYT6MniaHorQ8ucPvZrNKob6ZgOHyNWjjv7aY+Qniw4Vc2GIobOI+Lo867YsFmVO/tODtRS7wMN2zScaMq4PjmKEyaaCH6caQvVJtujSWVIwmniYeNSbsQlTCNx+/ToEVRSHX13vf7oqAWxVcvfs9zHZ4AAUQWWSYxuk4EPCsgpL5hCBFTho1praDGLN4/qUTjsy0eMv97xmdwtKH4X+pC82YKqN1YO1tTsc0c+HIaBbPl8qf6SjfI8rMbt2HJRy7xrb0tCrkf+xMHoDe3cogCaJf1Gcp4ZiHsH0gXCnlPFFpbr4wpKTw1LpJouj9nGzBuUCyKFs3t9YV1OJ3hrCbzaTNcWW78BjhC5FbuVg86gw7QOnpEiyD8cxRFsAfncrtcoDPV9gIbYxzfiwUJc8ou0ro009oSR7G3UFWv53BZtZnHlB5koWR4of/XHcdBXHtoHV4OV9xHs7intZZk8R7j9FIgLNrAhX+5rM6YCVmOCjVL7XmXiG3rssDjMCRTRvmRJYxbNw08Tb1p4cMiK67XEfTHj5KVxxtrhGIKonxni72GOwoe6OST9szh36sNA8NRwWTyiN0FrKy/4Klwv5zmeaSMDhA3xz67otfAuBW8PlyLbsz0ryJiqbcdb5gyhLiH14XgIfBdJiQaLBw0vNzl/7qYjmNRECFloKJBOtsgHxeLf0EZ/zspQnJxe93+wUWkvGq+Hq0P+chTQOXNZsarXrKaX+ICBbQJftqePKl2R1KLPy7rBgSP/6wCoDd08q8WqA1avIRUIanSQu/rqUvZnGa10Dcyd/Nr9dwmdrezQPxsd6VJLv6GcCapqzSd0LX6YqF0/fz/c+NMuLkqzIPXZf0Tlck0lNiUlvVfsnBvw8e7QIw8vDmlsXoLMXDhJTF7JlFDN00qJfrvB2wuS2p6kO348jggYF4KlCk6loCRIPs86bL6JF5occoQfkge19fsrtK9FZecc60W1lURxU3vwWoTdGgqZ6hVLnFHIvWJLpkf9lvaRCXXkDW39UDpqESytTFma0bphDSM+KfvNY3278IdBJ/RKLXCa0/GSp86Zf9wLG8CUKpSbVqrAp36V6WhoaQQe0zrzCin1vyqJQ4y3SZTYNph31xaVs3224ioEsfoJAewHhGOa7whcSFPRoWlh+BCp7dkVs/BBoHjLctcCnY2UR3/o7Z81ZYYcJno4BfKEJClBu/6AKEIpQrdclmycf9YIrc/UKMqPc0I50J1DZn3JoaScAQFBmYLa1SKLo2qvvni692P6+LgQXn5JUwgOzk24xPv4glZQldn+KpsHoNeaYShSIPRsOZ6tvKuvZwUkkR0Jyixv8vfDmEcKFEncPVE5jL2wFCEbL+hcoBxFupNcQ8y0UityZEDS05wFazK1Jo12IgZRlGkFMvG2h+px02LzMr3LJ9vbt2PCrF792x0XQfgld+Sj7RyXgNlZB7wNbNujmuZD90MmMhRXJnm0DvsJu+aqBcxitQjIZ6ycbMe1+/9WrSZYa7xX/MTLN1Ls4a1zVNCTPS9nKgEeVOv535T1ViwaKpDqokPXkEI4l4e9T+gB9v6CcxYpk38OCrxY1HfyQQzwhQq2yasI3LAp5g1NndEwWxS6MTyF7gmDsseEGNo5Z21cvCjIKo19JOI5eDaOt1SrKvo+2BjqQZb8NxYc+k47XBe0UT+AcsQDaJit86ZZ0anYeBiiiBVzEpM+VOBiCvGIi0eF+uMeSW+sVW85QzwHv3E1lz4ivH6imHlugh89S6nq+STcXlygJl9HxvsgNEFq6OoRttUT2QhDbzne6bxzNj7PbPmYU7+1sZDbMiwKHhRNlkv6sXKFIdHmE4cYO9UasH5BmxCQz3AmBRcofCdXF25hLkTC41T1b2wsKmwH+yrtHqLIQqEwOW4WK/B7+DGTb4qxB5zAGc1JlA1laiTQVq2ta3yUzcHlIXPFxrcRZAnwPTpNiRNOBtPdCTn9UrYQNJ825m1cMBZxZqckDlQHkyx833XQzTg6khajU25I9xaiWEVvdqi121BkMW7oJYlJMFlt3q8GxsTXL3MPEHrcMNZMIkjjKKCM8vfVdgXM7r5ePQ2sCvm+94RsandzoZoHKrr/xSH8MjRXD9NKtdlyJxz4TPFI+1jsiOHGrV3HkMyXClSqpiapsYA7mD4RNeu7yGZZExN0AyeY5BdurVoHyouKfa0MUSd6rh6i9+x9DA/zt9t/ikqhERTPK4fxwHq9z9MZ01D1EzwjSLIRvRVvqJXdwNBrL+L4/4CDt+vMCEaH11GKvNky4dGE4QqRRpS7AXUlmTxoVzHmZLn87v8kSXks8trdpqsHRY+vh7biSQTYhNpnwIfYe0uMouQgMTnnanz8+tNX5zgS0jcO57e/nPF4DGmnoFyaGlg4R8H4h+wFe/ct3P7r+4Sh6PanLyYyic149atNNiP2FIbf1frPzxdBJANo06Nb5lqsNopapDIYO/1glXVfF52poHsMFjTuvZHzwlNKlOcKIdzJd1ePst0CcUC9gY72MPKNKAMzHgksCrk2b2VTAQgkJDnblzrWRo4nSBpRF8aPtqFuwMeeBJQDv3WoFDUjRf6cNgXDnpyGdfgXcFxwXxVOxSH0FjKPYwIqwFq50cANDrsukZR2Wg8xAm65rfG0cP9Xu8XNZnq7gXbuobyJGgjjelXTwkHxJr3UMcIO6Vo0TH5yvep4BkHohqeEZhpo+Ma4DGpyOl1JEPobbi05TznbvciplZF6wFarCnOOp4ZjpO7zPDOhIBezSqV7MMXr+HzVEd4JLeJPvFG4hE9EFBkoq97oyXcixNIv8Ml0PN92CyjPQhQYGuEXtFw+EE3kraftWUD4GgwJfrlz3UOGsXezOOudq5DFvqv0fxYQnmvnITupv11McVBHB3PDBhnV9vQDDGN1XYt2vst+C6n3NpF53nvqrDYeFpWZ6KTxn9FOB7zV2dzrlTOUaz6tKLJrFEjyWbPzg+SK1tIer7sKZ62cINw+eip0fXJm09ZKXNbgtrlb7sb+7XZeJqYzn694GwuKsDVJ8ZRyBD8gyDWzYVHa7qFqjx9fhZgtlzeYtL3SuqkHkqWDWdFRXKs4yZkph/r0rPsnhnlj0oTBeNkILmVrIZ8RUPvJ4dhPjHAx2mPpRa/Q2jisBa5XNqy3fYnw+2RE1npe+qlQFgT5MCJp4MkeHdeDlkdSy8gxhN5y+Yyt4YF4minMsp22hknxDETqRgldLwWRrec8gmIM/y1br7Bf/pfkX0s+yc0bJ6uDt2q5mIFwjAWCE6IUruNKFplJbJ6XCC8ithgvkH2/QpLdYtxuN8xmpRjtExw+c5TS4jzp5exttIGSWldJ3p5ycGf58AKXhYWqxHul+AXTB3nMEbk2C85pkZVYYIrEnm+gmPwBQiHHz4euqfGDGubvyC/eYvgmjcPotznn61YOu9k35EIJWwBIfpxj/TPqxlqbfcymjrWPu17BDaSLjBjDIchul7URYfgsTbq31F+OCdY+HVhWExS/CxyJvmL+AvNHQWIGXm4jHWF37H/0cipq1dbomYkt8Og1fHapOM23LB+Bie1fxy5+8xw6ts7kNGoq2Bg1DM3vaC9Z/BXThVC5obIJcGJCMylosa/1GtovBLkP1+sYdQsLOjRextH346xppgD4Vsdwd0Uge70hWQAZQP+fmwU4pt5fZ95rqk9DhgLifQPBseRXTm+sPCRNdfwU9CFPQTebf3zVQv+xQXFTfkYt3m4m6vBRhhiqWyvaNpL6NRLbo9IPwddur+Kjp4tuw7kIhgCwS5Qv7uax4pEUfQ4E1tWfMFd/GA9hKFGQaYarmd2879+qNj98VlFpBcfyAplqWfrZhKNYmIyuOkJpv5OCKEBYi+XHNqjXmlMRlqQvCR37euxM3qC562At+b1RW4PBRYkib57xaZLSoQKRcYBhwDFPjI3XITECL8pAjsC1M1rv6DhhJbZ3HkQMzFy8j0akCnOPv5dVAKSY5csAfRGQVIHeQs7Hvdy/s8lgsCC4F3kcjT/x6eriJ61zWVWW6TZKtRegNfU9zNnx6wGJA9Y06+EKbIhoNni7vrfjMB0DrdbNFy8hA85RVjeL7L7xu0kqx/BmcTR9KZ6b8ziqpkm7wdJj62bwEEW+1IFg8SWb+mYqJdZ5E2EcetSjS4MHv8D+6fX9wlFaKKeocXDH57ZGDnyr7wDSck2AhRM0zO/0solOaI7lFwO9Yjv15j9qOwDlso/4TbCHHu+t3j/8qkWmKSjMLnOtXuYY1/iwryddht3WujRAfZZeESj0hVUabEM3GEXjVa1pSnTavtY2E8Cj57Rj2dHp2yWrxKBKW7IAmkUvVj8c8MEk6//BLfhIxYLY6gd9vdF9Je1nI+s3WPbZXm96otBxPJvAUvJ++srqPohSjrftWqkvnzdqaMLz2BPafwlWXU+GevnYEx+yPfBCMJlkufTtF6r9QYykre45Sheo22lUtX4P/Ds6i/V6jnaW4fP0ULmzVY7ZRVUCkcp9NUhwqqX8KBRZrSb3rw4HDtA9TY8COrph9WlADtHqk+IzgqGlT6B0Z0SL7m2ihmUovPFjSGzMUs5XmGG6v8YOvnE8V7nWewPWkwAaD/0nV+2c5hKjwyu7PN/3zxheFopSWmczJrC/y7WUk1ewiWY2bMacwUwge8Ku312mJ0o8azhQiP/qbjT5cUILDFWnl2qAhl7wBl01bG+kcJGe2613FNRlfMckq5cW6xWhcybl8fji66h9djRHM10Hlo8DFaAHhTuNh+ia+FDqJr3TnSDNG3EgIMY+GPi2w/sgBl64yNpQd0EPt0vs4zVvlILUe9gtFVUwSL41HMjwutro9RUaKlHAiV8bh/R0W9CCWEB8j8sAEahHicl+By/bMTL27ms5B3LNqvQBPO8hd/eIczCdQ7c50YdHCJ7QGJfxzzISBRJYJGft6wsLVKyvC0zObZvndU7q79DKbmpYbzCx8yR1juj/3YQ+S3cg5erpvP2Dwi+Ddjfucp4nPo6Ek8y8DlT6RdupcU7vBS/0WUK4vCaJRmhZhAhO9PXVtfQtCR7AaelBVeRJa8fCXVQDPPMc7iTsH2jzmRdLf9d9xiWTJNhG/U4apFlgY6JYWrUhePSz13TAVg/9Uudzr9FxH7r2yg1apkAgLeTYpnjxheB/3gR8vHf+lz2KH23U8ry3eyQpet84U0mPAnVf4RJGz2dl7drRqc8Fh1crIH3wXFw2MXj9pWqO+tb3eGVtgCu8RVsj4PpJilpKycgTlSGraTibff0jm211Zs5tnqn5ixEZUv9uKT+N3Y/2oOXpoE5MER4pyM0Bv+tLCZ9olnK5qfkeXmJQskAu5ah0Rz6YnUP6QpBpsPmy20TuEtUmTrH2Ux5ACwpRZBH7vujehgM33oSBYpeXlrsqI28Rzgj3X6r1al8x6ov94qZhLnHDw9uUQNbk+IMds2skRmKCiIQCJOyK+zD4A7UVaqZhbG2pa9Ct0NWIl1UDoRFBQYRlC7wcjPp4gjBO6KRz0ihbnlRl2AjlQfembpLGJ0Rce1lwXRZkfahOYDoRl46DRkprGNqDu6Bk/y/r93J3fjVZzy3ApbJV+YyK06AF6MAIF+nzDZhDVPBPkrxCvNdCTWti1UmIlr4Uhds9rYuOlhsJ7M5p4n49XTn4+wjeZisgNghfWj6k0SRaCo/cX2oW4rgluvwbAFjm/w8pkvnhJM21Emzi9llMZVQysr6GlMLkGPslIH1MK2ToWm47MkNBnGabKjZrARM5z8eDYvgP5c14Y4NSjelE/ReVvXOo/jbu3BoBDvM96RShk3XvVrRRw05BkJrC9sAlXrNZyv4h92Cn4Hh82fAiuHDHjigTjACIUb3nlpUSdsz35aZJNwqTAMdwzeeLEuKndE2bLrMuwIQhOsVklOYMU39/J3TVMueepLeuLuRKtEhFzIp4B0LGn2h+5DPtna6Iqt83R18Pu+0rvRz8Cu+CLxw4UiEsR72tt8m3TGG9LVykjR6mKLspto6hYHXueeJlOjCsssIuC2clQF/YCVdV+kuAg0DLHOz72YVY2WaqUwfT42v/cADl28NMNsX7E3wmC3cp6YhMwyfkafG0c0v+91FGBo11lhxBJ63dNR9aNQ2JgcG6Wrp3KiG+sWC4z9dTsWElqBLezy/CSheSSsve3G/ZweVzdRdkI0W0a4KCuXZi7BvOEhibfr9fxVjVKs1WS/h15Z+dn4ds5OtmHcZ6YSqMrT7igaj7SXw+f6O88berv3JZ/jTUpT7lYC5KyzDCagtyTeUWJqIcQyLs6L3opdnhR84bgb2pM1gXGynGxH58gi9L1vkmDeTIiAet917fbSryWKfUz3bjKRAd7YBA/jQlTpy19x2AYT0paDIGbZq2RvGHLLW21E+ZEPWct2tuZ3rBOGQXxL3TVspjQhe9VB3bxePRYDNG58KugJRtxMiqVIKRTJyscM9E4fuoEKLxwYvbwxTRoz9fIIJJhWkzVS56LwAY/1JoTD5dyHe2WCLrTleLOnJNGze4jbqKisq94zmEiFE4Ejfq9H/Pu4CO/k9UznpDFKo7hlsFV8V4uJEMnqxEdYzKKQWcD3VQ61ya+HTDQoEdgSi7MVR2/hOmxDE/dEs+GgYEjP9kDt4AWqKTdtYUdvXyLHAve9EEDajSVqBXpHp9HWclwlE346YsqUi1XKFKzgrFrurUUmDYouA8C1FSeNyNGTvXqzMo63gi2wBojqlcDAAAXCqSTWgl+vCeguW0xtb+2OMDZhz39Ig/dyhOCqfBLCYLSAJF8F0PWxYS4aqLr7r4k5GPkLUygpPMlg/FORgn9QinKatFIJ8TwOmR/SaXkfuU9sdHS1SD3ZqGtRjzfGNd2+XsXKDcX4tl93BGWgt28O2MNPIBuL0CzGqiLLWxP5SfXSMpuK/FWEX4iDlQ+bYqxSUZx594rKjC4drKcJpb/AitJQMNY8eCGQgx61NdTmY0uWRMapkIgJAVTrmroZIE2Ssgk3sWGZIGKSL6xTYElfPltpwkLDHAPxVFxfmSSSDd/j0MYMPXvr5xGMLuzS+lW/R6osSACBzf0tyfmcr+/TyK5Y9w6O8try0UcJramd4VeLveO/Jq3HVw6os5Cx/YizmymNi8qsI1VdvlU9/KpIAc8oqZX+pZ90KKmeEZ/MilE0dVhTgyAqD9rxhxmmU/3+aivmee7QRQV1oo7lP4c2e3hzGwFJVEL574s0YFQLgzxg807TfisZV3+Bh5fvV7ckcNdkRzK65cI28cFXe3e+cHKG92qNBr/wRaLCT3c6rTv58oM/Q/OkmKXkW5TR319b9mx4a3VMwquFph1ofAzB1YJXZqrSAi3Sl2veLuwBmvQMRD3Q+A2sG/JJeAVCy1DPO6/d9BssXgi7IrV3/JDZDeqyoXRUGIddzjZ3B2Rpjw9G+ui1wR3+uMtXjPW9ZWLDZ043oa8Cop37wobO0lZDaJcAGyQ/X19L17VlKxLV/Cy8US3cV8GyyRJEgr0S7WTasOOE3Ukx3tDr3RKn/PdgjfhuwuFLDOsqXigOqwNY6kpsJsnv1Tf30PQ7K1i3sr/st0zlmQOL1bm0i8NDb4vcb2q08WuFszYsRimnXnes8EgFH9QTwJ//C4UNXuHuisw4ubUjucHAACcBLIF3YI+AOi0rt82jq+d5ZHcSX5MvA4VP8x28o7DuqzUykemA1tz51NONdaRWFJ4saTwUALEC5d83UFzE+b1yho1tWu56YwUpMUj2Tf7AlFaeJHDIUAwF0ihDmTe6XJAO3kD0lkk8ZQVyTGIgZINXwy6L/w/61UEytZ3EuwCAB+lSjanXkh4pkmR3nzjiIAcTTuCWJ7zV9b5JrmcY9aloz+CLy+SHw52JWjoYARLpGQuAm8NCr6Lbs2n3xkYPimPY9xvTuuLLWIGavVplgco29Di0ywABAAATdEd2TPCkYM/qJ0OiQBBm1eNYQrnWVQAEYg/LClTQoAj5WlVMsksqdcND1DvmAb9gyuRBdLNxH8KmKVJQep+vEdWA1gmfhKqvfdzHvt5Afk+62xLAfFrhre5xhYGuuYbQY8HCu/rwDZbIoKMzHFGcvH7MPuoqY+RB7NZzSkFWrTBQNF/4HTTKZqGNMhnCLe8u5n3Yyr72Ewdcvx+9NP203BlOj3hDkzNzYcSHO6z29dSsxwih5vw3kELgOqVkebIV/2lXAFZSMYq1UIeUtjhoO05EaM+IrqRHc7oWEuSi5JpUKzU+DSMF2wXMjQ3LtX0MakgSYgfu8Jxquu45puyPGEOQVx0UrTg3one4F/AM3evnJtyueaOjuS6ZNkc/Fr7pKtLsFuvUaKGP5disH/4JcmoUbQDe6XsfttF25ufreuaJ2xSaG5B35JYVmEgFNXkpSc1Z/apv9a+pB5uLxkOT2KRjiqoOCCmu12ARD5IaK5Xij8ktiZ68snlwY2XvumHXRrHiKHNuEARTw3XLyIBhhp7WNwpZGOQYc+vVGarl5thx/KEWu/gNrjEaTRDOcIMHvgjlsX8tDWF+l0f2eQNMEEI0Z2wCWKGQ4IuHThiW0+LJK8AltGj7YCNmS1vuBXbygtgrwuAbgrDfGR7MFEs2sMKSUqYfwCQvvzZonsWVl7MOFem3YG7/zVN8dt0LDaj1N5yo4ClKmNwHUy0C+SONcUvJZzKm9G5rwGQyjQLI+V+TakZ7KledromT3AgXZ4/GCe2whOJPr3KWSA7WBiJluGPTCLqb3hyG13AJqjiaiIaGFeHS5kkR5Erat4tDc4r4jFgaYZ6AOMIW6a79yqXwbeC4gSxXyPzijpiu9vjTWQAg1JPy4la44O6bYiLrO0y6r5lD3hnVc+eGGRDuSzi/aD5pa1Ny4pwpXMwQCifFesCZRf9UQmAVjzQChBeRJn5AGk3RAxornp7vbJVOW1d+LCfXYtFROYFVNiSd21c75PutzwcEZoM5rpSPb560EOHdDMOUPBg+OIq971DYHOFG1/GTq3lm59vq53m6vV8VvEVKLv4L8XQKr+eAcJ3FXSgxlMBMuo5aJTgHh2DIMUtZA7IlR7xEIgh8nZDwn1pnjWpNyi2PUOiApfzoouIn6IhEUgv/xSN1f8vmj/qQ/FzGNcXtClEapRrlNgBok+4N/eTnmQhz8khtRDHjnxdRpQQfPQCW2VoJTWSOTCYCw9KCH1fgraWKeseeqvwd7zyalw2vaC26ctdl5Dcz7I53X7GU16eaN3H8p9H36c5v4BnLQm0Wbk26QTBPa7a9SDcn8GPBMq+FGe1Si69l/1xmO0Kdm0TYfH1w8bg8IzSBfgrXS7fM34UG8svHQJThRzc++/IEKCU+hXJ2TeWnuE6azCsK9dcXyykBV7yGuEzmFI1pZhRGrm6NIvluUdhHs/oqfwm4KLygxbzJNVQB0c3Bty0xcHz0U7w71c8nm6j9/o+UGWz7Yyaxe8nXKaqiPjjv6Cp2qekKoKoe7pQJZMiCKGANv2+acwJXM34gHc9VKqNovy9FngJcOEAL/AN+q4Uu59HD8Lc3wknls08nGwn/SbCPeejD3dfdtAEKWPxhD4XKyG/g3zhMI0GLoqn7XFFWxzyC2+8aTpa2Hcvt6+X/0u5p4Q+AZxki1IOqg0rZuSQCGdfroaWPUybpEhWCKxbZxZByH3pBq/bM688jDyRSrVqoBIqwAKR6benIkuqgILIHekltuimGXGZcaF3U4/rQd2nK5nwzt8azugklWetx5SXlMC+0wbZOpwdWnNKx+Y3MqZALgj5trt8Y/x5w3J3znMt4r8YtDbQ8lPPQkEV0yxjQtmXATtbap7a0ba1+dPTtAWyR4TR/n8VSa2cweIqUs90GctlCzMuV7MS9iJA87PAMAhLWZt3uBqZOK86KqEqJ87vLnDfjY8eVHn65NJv0Z1rmtbtWWItaCV8K6b8rRNjcwrV5OEm9seVpYCyj/9ZLVS4ME4ALJq3xFbOs2y824zkiik32pyNuqC4FeJnzpVRkxmGdBYhDKCHKgV97/JxxMDSn5AkGszsv3TQNeA/7WkBZZ/+izTWSeyzPRoALyN+hoZAfCXC8cZolEKKFukRhrJ5KLd+7c4/qvxAFuexNFxIkyznGaYIRF/UpLNHG9BiJQ15H8f7cf2ZZXrLRHAC16CWPnWDIpB+9Z90s22ANBMNDd9gXhLcg78HkPv1ml+3ofkDpwfYquDeKliuPPYIGubY83YEXKwgFPHZeXrUjzrvUZYs2VnCOf9ieHeHnyPXIDYm6vIH9damfGinH3dHeDra12VXnROAYiT4gjdUIVhyYdpBi+4Xaias4c4XPsP0o98FwuBer1CGeSUq67Ji7jzGkPNGOIO1Nle3e114D52iQvfs33gjzClm7mqdozPxp/h7HMJVzAjLGG+4fodCqo4ZoLpf5DgIlsMDIUrG9c5ujjss1cadFgj+hlpxrXpxpnjYN7/y8X+qc5SfzUJMZISuac6L1Esdz9BFZjX+IOjt0e56MtKWfy/YOQvdPNo/S3XlTiV9N2OxKnDiQhnvN5qUStKXVExvHkcaf9qCUr3vSquwcXwon8bxezBl7v1OCmPXi31g0v6ckoNFV2Bqw7TCZDNmpBaMFkqG6e8cJXJzooBztvtGF2lIQ5HxvToV6BjqrPat+msl0ntaUvNkvwo0TkJfO0pMRFgB4REy8S1iw1WpqZNjTbBFlkfzR5jc0xeUny8eb31+DJJgGoz5BVnGHdr90JjUHerdIb4hmInR2XQahIlPhRQbQpCkCN01MkOYHukrLKYkNVFlBeh2U5z9aBEc/mkjWL+dFdsVDA7sIN4kflDUYlz25DEBNd2lRzbR8ThO1cROf7qdsUAO/H/Tid0835Ixz0R4rkUuAfg04zCkAKUdvD418KEDi8FeMNPL9UUkKJKT6fQTeqSTt5kpWQhoUBhnrRU6Ew2IqmO5N3QvxC/VKiWTmag/MZgkUA7dv+il9Yl+GCr9p0rfKEDK+enQHsUcHfjC1lNbv6o0LD0vaWOuZxxHqbHnqTv3S+HbUZlkU1DPNz61A0mAxB/5CQPlMPyzXBQ1I2ciqLcv2p6e6m5FUxtyGZnBv4z1ilMpsAX0Ch6HXHeuuFOrroY+jSun7RnyBdfGQekW6n3qAlEgg/U/6kJf0Mhxrs8PqPoS+3d9a2bPtrmYV1reUez5nKJBV75z8kxGuMcjbvA38du0NcMnIC7VaQc3jvsiHY9fN1rTd+gYIMlKoiWC6w5WeISRzXJJYbmpZidPjgIS3T53P4BKB8RVND2Y+G+bR6uqeSbkw89saBipuqzNdvLRizyp1pg9a35WEAicbJNnmNAhxbDvnzOkm8S/qDn5KTdnbDpPGfA+T6MV9XuT423oHnwPvEwSMFUb4IwyzcykQXuou4IWHInu5p98deVve5t7efFKh/n5dGuw8+uqpJW2Lk5M1Tmpuz4/Z2z+232AHqfbcpOLPnREB1uTS73uBPhv6FkKK+6gbUmClJ+rvBbYkV3kF3aDuhsgeUN35eO2jaj+o6Ogdl9MbN3UYeRWCnvDhI4XlJG/0Wjd1PFeyTMdEPphWMjOcPrvxITDF/io5kiTeNFQ59f1XgZ/awc++0b+1SQ8wfJe9vWRf3/IZf4gVpUNsenrCmXYGoes7A4Qm6GMsFS867drLcIqJEymb3zuD1OMQxxC5VsU5NNBXBACJMYyBdmRwy9WaAr3lVDMRRNOhuGO5IG+WPe7MOSUrV7lDhMzCHH+8ZxsJ7EA+AztDuFtYO2HrohsLZ/zsnhBs+9SIMyTtK9EIVDeN6OjTugQxYwetJTBQD8Y+33IttEZCT+dy0sgR+G/iUIROidhVbHr6pXc7LUWKPUL9/R0dWWv6BuUc2XfmslyAI1q00kgmZ22Wm0iZFiQLhX5QPVPAfYkra2JkIEcYsfOkYD2Lq77cO6rM3ZLK1j8SvrRfbseYZjvSeYcUK8vfht/tKIBlGP/z1qh5kFkAkDxYQROWUDGQKfA3fxyimFFGaUKxUYP1YyvI98MC5hrfrMz0iseKMbF1pleCsS0/FlvqHOgIghJ1Y7z9V4VHP3utsyyZmfr07o6UI7jv0in7i/pHBOBx64eGkJIAN2dX8KeznblS3OMBIX12roEtrKXgWS9+zKJEeKqcDr/NrE2FQSeLuHzGMxDFSHYYbh+QvGGryCvOP6UE4hAhtt/DM8+m5lI/+OKZoCQ0kCugil45PcFSAzpIzgZXxxruxOOiZ9ZXnGW0Ncux6cQQNdHXK27zoXOcOZNLsv6JOSn7lu/MG3Tgp+tPtJhUUKYADq5fbDzS9ZxB6TNXlXSUZYZoxUfh1sDRTRuxwjvdXNr8JskNPtMkGSJSBnAhADgMH6zhD7wwQJlxFsf0YPTDsnuVsrqs/sZAntBexJQpFla4gT3o4J3d1g/H7imZq1xZ1ruNtVDwhaIcFVjTDDHuexslGpwenBb3ZVrXQfK0qqrTYkg4O8RX3reci8EWFiangYBZ2ZTPVrRCBx4j9SwmUa/ercJDy6Wg063yUEgFns/CtAZ4zM5f9VGaYCIpL/uN13+6DCimC+oIDT2izQ/pQP7lQZVIEczQVJeIXy9rbY0AfFD7u5b+MQTx1Re/NUo/6bHqh6YvQVkG0yAkpjoqKcqbjIKQ3//lx87p0Mlxez+5C9BP79hAsGupdwyEAfAzshZCgLr02L+9BwadzID7YA8GPLf7gXQ4zq21kzOt65sr7tHuddjfYTKLxmuTU30QgAjNk64/26h3GfhBxpmXl5xC1en6yNisPKSyr8TC4W2V1tlZFDn+TX51S07U1qngk4BACFlbdjJo1c4c18vIQe60LF3IVH5VmzJfXGxDfnHg8MEcpL/m4JUnnNGh+OS8DfkpiK0IoJTCeF2OS/KfcQUPgOZSqtXGsjKpRR5/wDQZ7qpw25YpiaTFXPhK6WsN9uNSRR28sJDpD5AfHvoC6P/HFvAgb2RM6OWSro6J6LL6NDd9DmRpNPaLEO86qENrBEhClIC3+fJ+ALlNPyLnMZADbv9Ykd+SgoPLYQFkiMqdTh9Z2DAZsfh9TKWw3bBkEsUz3zRg7IglaXj89tp9zdPakXZhQeXUt1AExaZMPEkNxqfeQs071qZmj9kRrjTcPM8nt+sVEymWYgjW7wvPWUoJ6lJlFDmWetMnPQDp/srustp+mfNKSGVI+VYAF8BEony7XZcdZHDGnLgRPfQ4PeKT5iPnpVy+2cE+smq6KSSbCvGS3o1DUwP1bKMQqvqLE/YRBfRAk5NnkkQ8VCmD0T14JI+ZSclkNH+r7KDztBr9AXA5Pl+tJ/kaHrSNawVOkNsyjRppcqNNf8e11dnnsNRy5GqI1VQyprpbdFD96nhNu9LMAfD/PKsioLe1ysqKSUTJy1bpZK6dYoHAvxL68bYkws8PwLJcjXZJno1z5LptzUd6hcdUT0xRUEGmksxfZdTX2pHXcM8yraV4cr4Xqdg6fnSOzdCiIcBlAnAB+yyEhCCeS+PMNOXKfrM0NNfEYd83QAy4VKHcZ7LEQXfppxxrygwKmMKbJmLPSZQpsQD/JWZQMhA4JTmX3bBHBJoZNXGQ7DNcBPv5Xq/4Efl0UyayeWSY2s+MmwFPTkEswOa0dOYJsKPDRdBMXrKL378FIHUIbMZpXt5CpbzNPM0aZ5NL/Y2FhGqRQzWDCuWyVXdRNW/u8qo30+eMYb9abkqeYIBrwDNryHj6zkKUyTFZ9s/MPO7edOrlmOh4IbsmYzSYAGg1YBX2cn3qBOQaut6Ukfqnhx+xFIwkxNXmTEO8RT4rtWOrViSGmV9l8ZPt8wPJJ2zzJdMfImeM7CrabMJyvMDYlJnfJelKcmZ2meKORvc78tSzp7s71mUaa0jRITsGBidjiYrmcN44IRb8XCT0jrv9HBe/DIn6m5rhGtdf5MD05beOeuIQ8xDgc4oJR/O1okppf6temrMV2EV0TFSJSu+on0myvoo8YW44XTrRkGZWQ3S3gkuENJwAfHkLGvF92ya7i8m1B/z6RW0q9INaPlm5HgLkl/M9EmoSD+ox5j9B+77wCwsnoU+/dVeIGfl3/RruIPbDry+qbVkoWapmaGj6w4UtZZWMjIyZ4nGS4sEGBMDDY6QXvoBc5pAC9F46W4Bm1GDj1zc6lrFx6NcWlILrF64dTMs7lb3VqkHHqp06AUxTQnXPdnWjz88TxUVrPy3Tp/+n04rFKhfrqxFMO1brZqlDBkTrzd11+Smp6ELZUbLoUHJHlrZ2oy6QTdWVtS4s2qHPxjGpU1odfpKjwtWuQiCrzfnGB+T5Q/9tDjcvTk9K4D0EH1p7Q6NhmpoO+XogZVar8GBTfNO1dVRrGiEi8FZn+9h8RkEuj9PQQgo5+WfdSob/TO23w3jwYCHANtku9XPexfoR0adwp2bumv18FoHOZHzclqEia2Iej+a9m7M6ZHPI6HoZ3gKzCaQsfVfokqRQqQlOMcCQQDOYTVBpG0Eim6/1hpGcG2eiuHRtJrTBSJ7PsiNWJRRwSFCc3rfVXe6P/BJGVNLRDY7NW5glmQgpvkaBe9ZEbipkKbux3fhh2u2iZWkwRxMw8sqWHzIYmZplYtXbyRD1Rq3sskeqG06E9f5InlKJg+R47IG+SFcF6K1m1fUzeReU6ZrZVFJQu+aDyjsHK9HWQTJnIb5umdbWlxfsb4SOqYy1Z3xhFHmL5coDSg7SEMaFftlG6f3qu5j8riJtecTOvO8qv4SiL1KsoRfg35pa66VZTWDLG6wLiiLOqueYU72cl/SeM0t9DnIXW19k41fkokNOB3X30DMSx8R8jWS33XwG7+4pXi7pBWF489rgRO3XCu/kU/vyiXJYRF02Ii3Jmi/nPSVJyfDRiZG4qLeoTmE4swUxbQbnCTE+rh8FUdkVovCN8XInLCo1mF5OjWb6pe4tP+hy5lrTTkdFqcOgDcj5Uz24c4RrdVSrFn/MtbFc4NKHqVEQwMOwQoBNS0KjcrHwggxoLzNhKL6FhE35EsVRnal59dyAoRReXdYVZCIK4n6xNaiWETrJYs4OjBHRqUjJMSVxy/SIS8EQYIwIegdva16QlXke2jk7IQ4yFX0UrdzYmte0Cyw572fynqrrVOtujrefiPHxnv8Aq1qEEMYW80wxtyWopjEi5MfpXGkJF7p1csfd+m4kAwN+SAq44j19KdfYyWQjf/fGk6ROiW0PYFw1u49RNhRdn0DJxTn6cpC4F8iRr9me4jGIaGEQO3AD3Qflc4Mx22qIZTx0x810pvAJPGuZB5tuXst3FJwguFOHM1JXA0lfUE/OCI/65MAyub9l0E/3Afgef4bhOgSBtxNwD1II8kG8va0Ye1Tpg/HrgWrHa+PRV92dKcgYvxAwx1eExo4//lC3JhKrV+G31/yyf76L/JZvQypofUDkEkYyvmgMoesNzg6JfNUPRSwtLb4NmTMybwPLXobNBxInR6kxl4EdxJcxIN+NpfA8ALppP8uH6AjyCMkP09jgeE4x4ozI5QE0tk8530d9AnDT/9D6xCmnDR58rbrCj21J8lDKVXMPiyyZ3zbEQGVsie4ZecFRfs5H8bhYpN57B1NB7Kz1gJjuQuqjyQUSHQ1KW+kdSCrx437Nt48ks2sCOy30HMQNkx4OkgzyK9j7qWWuccwuCuyhR5WXAwJcnhyYw9rwj3HoAS76y7dtBZSfYaeCVwDjoof92RdloWgQAgjtSJiPlcoDxBM0Q+cz1UsSxiZ9B7Udi8XeWC6VcmAjZ8rOliT2XEjGVF7i28cqUT5kVlAUmkV9I3TQmz4iSs4vCTCybJEKwiRsfZbY/shUDzRifTXC98nie89RSdBj+XP2OQzFCZ9xyf2Dlcm45A/R6FfQMD0gFy6eDu43jhuQOS7jvjo5Ou4HR+cAl2SfcMVlzYOIB9TVpR8m9tz0jbi66z7JRsDsFC7Pp8UYUuGena4AdiNc6wXHhyS5LeK6TqDqmlVeeiy+9h5ThyR/Fbh8+NGYIWDRBm/08K4tsjnb9xj7NLytGCKyi0q29xiFqdvm1Adht/mIbvLfNHXmzl+hGF6I6dqSjawxkhw4wU4nTRWnlLzt9ULCrktpPAvSJ3TOSCQp7iPakTA9j4UKuc2Ob2B36w23tbp8KCkEgu7q8+QOrZyT3ztqs7yaBYOszYRe/x7VFzwv+mCi1Ee98JOyykLvt3tDlfnTGULolPdC1v0GrSj3oqfjMg/sK7ST9jIImrI2kb/sYRPm4Hu6q4WnZGaiv0AuulnoijfPAHIoB2s2V5lzcPY/BhhTbkk+PJjI23GZ8Wq/8OO/p9AyHCPLcfixPakw/QIyXXwr+QN510EaKR8NWu+PNtG+P0gHbXbVF4n1zqEJ3C/rQGL9fJrDhVspJrRGJgRDCoc3bLmLWL4DHu2/hrD+B9+9D9qsRnukIWoWj/5ufl9k3AYkiuxNvrKzQUsKFBGIoVrgopDz93BklGuDD0n+cnbQMJN/RsRPorIZ7QN9PI3SPpfrc3dX2PiDbPx/aBeOAysukvf8DpoVu1Okd+eajpqED1BZu+yrNGImX9+q8PPJ2pMwBcOpJeb9VjQHt1hIL8hS38ErmQ9GCRyYHOWQkk8L2ubWHcR7dcOGP5Q8ooKu/hJZFObYkgK/VM1XoOPkFy3uXAhVITdSeT0ePAe47YNBkTALorY/WrmLAxDiXgMuhy92tAakMdS05mJQ6g7x982MGyIAFnvEs3nXTkzP5PcOLNyKF7OdHZuv9KHxOglTJTrA6+BXYFbmRZjnyaZVIMqfGc5DKoxc1JtPQdIjuKAbNxgO9vRJFk+2pstJi2bKaHx8iQLsI+wIEIrqLLs4NPvrj9qJPp5lHf6CsYqqZhCDZvigFuKAiA057BI8+L/ZoFvkbHfRd+P6083bQ2ToPtV6UsyoHeRQLoXrNslFRnhBBvYRQ58TmwRBzUo3cKma0NZk1Q5ueu5q8uOIba4ymYnd7QGZn47CE6CPvorVgoGM4Loo+Gcry0uwUf8qiXqYqBHZXmVghtSVK2BxWWuTN/D8EKdWa17Y6CNhrR6C/RowTMEImJKaUUQVzGNBGj8UhHd8ZYOohKP6vjdo8SkrX2bHBDV4hZ/JVnUq7+fzO4O/Qvdjz6jF1PhLIPSDG4HDl8FiiNKOPdPP3L4Q4z+iza48y2+9bZOWCnfjuZX7fGCIYSXL83wg9CIDr8VwdbvEfslGs6ZXctZNV5hglq1hLiBTZFmQx2+nk8dwY5/3ZUrOyWNSxkUPauSpPOUqEt2ihsiFoDRxvrTxdP5N1xEVQ6w2T+7X9Gr/hn781osi80HxyBZDlqz99Hykb9aNfXn6RL/IjQ1Yijf1SG/CRQymDaBNorIGU/b3l5hxztsNoBgRGJKyGmQHak6qiTz+O8h8X+hReq/GgchxvwA3OapeUlG0qP5JrQMy9rcTSo0HrCCpRAwAW2rU8khZD/FrYglk836B3L9If1VsTVk1l6gSNxM3+eWbFgaRyW2x9lMyakIP1sZ+v+IkpLCO778npI3kUoCsN9fXITwysikOMSv35sH9OQHmTndRXo4rs5ifnsu40hb5sbsd1EEISLSSsegK0hkAQDSb6YqX83qi74/OX/csRVOOM99pw78cVnIt0OQYq9bhRlJjEQ/aQekPPLSOooLfsibl6Y/lqsEbX6p0cYqN8wzrMhuoP5VI0Xo1Y+zLKvDH+Y37vMR8eudw7LBw3h3ZqNN+OkGPbIarvc20NxFh2MU822THNgmmjGR4cVxpw9p4TqAVL4vLw1jWl0KVZzjGxZ4lsEd2NZj8gI9hHDUjPsrsIXgZO9duAEdCUZIwBsX+IkX+/gGHzkC92Rt4+s5SJjQFuNmTJ8lFVn31KAXpkerzYfDHek6sUXUZGWGMKRdqk1OTbGuuJY5zo8zqoQgFNMTyVgUzW8qgtBSSk+rWSRf+IKiMMJtTrWzIG6KVAsPWLZaywWG1LuUZm2lDbQ1yFDA52XPu3mFJbx+HnhQ4GcSjkExIsXF3LUHAb1yuoqysXJvpOhZH8jdf7GWy/OD8HoXWiDZUc2qyZ0vMhe3n1q+cL7Q4sX/gndMsiH55XJgixlyXnjvvTulzAIYtD0AZ5uFIxsa4Jt3+nF6OGZGsa9SusSxKfvM0c4lDa9znlDWBHiAPmqYrrUcgDQIqePirgbNMYaGX9kDkagwS2oYcziu8zGeD7UzTF5n38NAUnvwV/ZrlEx2vk4ZaiVqbeT/00P5P6iSInSK5TzUW4hAMB7aWLqnYULi1BEg8+thygNerQ37+STXi2JzfhquVb5hxIooSYeAyg1tzb10yurh/hYOHQbDhE7lXc74PvwaJf+K4W9z45c4M1hidRHa3zIc3pWDrKvIILMPsp+nYPBv3Ila4vaVsIJs/ma7S/E3c+/yJD9joHAsh137vQiwA7f/fk35ub7BoMB8lZtpOPUSkARkXnVKzUcS8l3nCIwtXkgBm/EdzePvnXqriGciy80YNPXzPyOgLv9Go0rppOL4gCXD7mLP9UD8CLlncyETXoYrxwiI1lG+a/DjDIir7phBbEDSZU+M/nCNiDUyCRLlzjuLwQ3Tx8oxBTX8NrPvfOC9mnabwECaVmTUQKm5ADXeBMfgSeta5xG48B7Lcl8FFv55i4Gp/hun0hcMKESmzu8GicIZC00PICy7dZ/+cFzQ1FMc6juG2bllmEWVOYoM6DJyhJdtdDxonk9bGbkpxqCbKXsWNMfzUvw+KjF3oHe32YN/Z1C4AF6s5z63xE5agp+qAm/m1xGGvdwgbxJhOoH/HrupJZFUhLiUI15sjM+gNh+RqiTtiejlp+JqP000rBjBBirfjh2YtuwJhc500I2EFE7/AsVlr9ctMjKn8LvRXpMI/bVwbu1RLoEUsS8juo645DtkFJ1Sx12bdKd20mVsuHcjpUOIE2eXzxc/rGTWwj4O7aXeJHGrpeUd1bj8j6rhJwKmg3AaQiI+i7jYPs7vaNb6v0xJcClo1KblRKDgLD1+utxL5iDfnTUIfd1QfxIrLmDVSFzdoXCCMYaxEMvrKx1ndmIdSMf8iZ1egXCtv4bWAzW3kAZxrkKX7d2UoP37xg+sXA4hg6dFWIfMz82Ixwj//prSHPXrRr3+nsAJedhymHxbkwsoKBKtpBu635WrNanzXKQSOaKlA5zGKTCa7Dhj+o9MptAEdlSDJDSbxO+brr8v39gOTQk0o+JJUsrXNSr1vRPcSpohMveZgmPnoS3vwHTnRQt5x8b22ajLtI0gIVtec21Q+4fyGKZkTDKg6wZKjTNdZhvEaHMIHYGot+hIYoCud/NBUX/YST0bn+1lOL/4uZ5N9IuecxyV0v16+Wp9TklIwF7/h17F/R/0yifx4zYMyLW+bRXRJAm7bhnyMGaqss8+NSDczwcHMsHsMpxBgf3jMP0ReWZyoRhgRa3pjCA85LDVhjaZoAujss6af/tmYst1kDwLwJcBs4o0rkrDrb+BimiKTr7Bmh7Szaa8uzIdmz/ySZgB0lY30N0r1dIS6PlLO/9Kur4DR4crM6kRWLJ69170gjD9CFpanOi07OH9jlNw70WlWjP4Q+tn14kBGjIPNwd1UCd6/FybJlwQ3XsMf07caF9muhNu8JrfuM3Z1VU8fFFyD6UT8rudZcucoYSItTVN7DeYhBdyP+mev2LVf4VibuPGcEwSmq6du61kIOLrIAYrPQYE8pnd0m+bwLomN5I/4NamcrC2JTHRpKA7VtxEyiivP1g4LpnMJW3sJzq9AjaHASp4VQifPTtg+f+FyaCTFOYdAIEVH7/ByZnL6kEWWATBk7VSdgLXexzWqEmaUIye9Ud/759H2D+FjbQSP6y4tuP6IZZsfT4dlzTXlruExi0eUnaRJ3n4Xwm/7ktqrNCE5LAqoVs1WTFi4A9EjTKQ8jbKntCKgH5QjbNNZK/MDtu8Dn8IW854z0FiWkYFhekr3YX/7l9PP8vLJmhCBkaDXCxV310oZaLZhef7IidkMXJzxWePegPaqgkEaMWDYa0p2r42oAT/WnyWhkwHR9yl5WshnaBa8dkgOtIiHNTapvlkNtISQDKFnol34DPBzId8exxnR1w0vtcMNPXgYz69aGosYMvwdrBntVGycS5059UCDumDdZLb6+mMMTw9moapKeWinebhp25euuDvxv9mXg9O3YoBg7TftHL9s3BtZzs1xr5X13E3CxWSlQyH1J5w7T16CdPQEd3pA2FEefuXFtkx6IbhnOOK2AFHn0VlVaxMAUjZNkgUhTU1e6ERW8EoqF0q663V5QPRu2WpM08mvaBafI33hSu6t5h4Z/RjCG/S0kuiaAUQWbiG0po6fhLMSRGLukWzrpd7lM6E7zsUiGFGXqXapSKhjc2SRY0atYWPGdu8vFOIGA5eLz66HvLBYAn+iha4U1RvAJgmaBLuGwatCm44MmAj8Nb/GuLi3Vgr+fGYh8axbJjRyQUzoaYv321Iz9WP3geK82rwJb26w+nLqPwdFTIzNKEAR+6kkSQponcLVb/S1yzxN56i38HIlBHrHe95w/P0xjoQsH5/y/ffOdv/jDIa+EZccxXn7cs/okzEtibN6iB+eBPgA7gXRTGYv5n0AOtoL9BQZLh0SV5QtsTKd03wcPxiaBDpbWriW9PM7DD3B+zg6hnbEiDf/4TGw5xN0kPFFz5Jx1XD6pGTf79piKXl9KadXqwOlhyZE78Ao8r80rOQBqeNifEnrrX/J/hW4SlxBqJTLvWlB3bMV4cqZRWBGwYgC7FDp/vlsQrTL80XbinCFZvoHkzdj7tW7ndcWe1Mel2Daf+g/26bQ/n55kn1gZKrkctFHgJOYc9vlnb3uvMklw0CaxEnRKEkkiq3bz+eFb/+GXfk/Bcmp8TVucjWRXjALzVKPgIs0yPtL7s/71ysHzB1xjzmfIBU884S9INVFqWbyO5PHIvwH5gb0Lqm/K+QcnZmqffFL4shJpwArcWvXBmW3fZlXc7KpNxAwqwZEEFE7vQZzSOqdRYl8STwDRHSPypfhW1S5KWC6zc1DHciaFjJWSGNOlCaKGZjmc/56/WQ8R70Og1REovZtSKN8ZYjZjYEwLkoZfTSsKp3zUwIfaFRDYL0VlkpsRPD99SZ1mFtR7SP9OXVRvCRKUSPL42nrqiSVZ13LemzTtdKDxwWO3LSfsGD09G4FBtscE8nUHhH9/nCRxVM+fxCrXe20YOCRLTSsLN1HaSUgl0bXPJOnTiWYaS0b8HJRAPb+fbyO0jLNvqyYjDyFyDjCLFmM2nt1Es1hMrM9kScrEwc7qcNa+mvGWnngL1ymJ0v9YNOX+N96BEjMjh5P77aLQWWU2n/vqRUks1lzrdFSyzBmlB1Hf7yGo6dJ+rryZDl9J1kRyx0qMYCPydt7hU8MJtD3CC3G9S+wvq1fgS78UFdpRNa6SzblqOLG934Gf3S6npZCYBaK1BlfVyyuslXE0OEEvT9hkhma2ckkj6B6pQ76D5vxaiUueKMsMxCITRY6P4LN8ij94q6wqz1CAj4SHw7k/RX/2fhLvBtofcoxIe7XpEHx/e01DWETWOecsehyiwHlw9fjP4dRNBzmkQzNw+aQ/bHC/9L5rPwvdk6USbMVwW9X+KHavE2DSfbn/7k+X/wNx2rV0EmZYbc5iEoxYuwrJ6kD7wH+7ZIRNjhuhP1ywmya8W41o5jqFPiFO+WOUlu0Txoo2GLmVIOfWndyNjXpIcRN0QY+kdM6+Y81d1VWoOlhK3JWIYxjm9Wz8eJ+Gwbf4Qt+C/EjaxV9vTqZElrkTeX0XTC6tl6SvlyxGc2tSmN0u1XxEFdvUft6MtxAENC2PrUBlAen/eNQKz9pxXpf4FmVnSdC8cbuoUf4l8l2ExM5slJ/AiRk39a3czIIxqnV7sho5W+N8hUeB43RDDAjQ0BrawgdpV35XMeMPsMvndXfEobmPh/UbI/sWUgnbZaEZLJKNbwEsBquxLQJdRPGlZERSt0i1Nxcw0q1apoBm6f454UF7ou0Q8kFStOeBS1KnMcr696qcf//FsauNjM7vCmvV87flPK1lEP3zW89UM42LZD77fXWUP/kQ/H+3AjR1/mF0+pIlXDyDIV4Ud+p9wPWa4UptzNvd1VwMJ5V+7g4/GsSgm/tzkjHGJ0t0S2lHXfIpf3hcmB0q9xW4IBDvw7cOqgNg85Q3yiOmJU5hzD3VmBA01jybR8c+ys66UdP9Y3TDVlOvNV5+eI6Zwmoj6M/ADj55B93534JQ+kcZwgH+K1rWCNG787TaNxYx0jK10Ij2N2ZmNeWPKRWf6PYcl4iuY68w2tyVjQwNeVLYDwj3IKXjFpKnTPb19DBi3B4UeG0wb8+FdNr3u1TQ1DSiPlg4OQN2X8wpUQen21pcXHf5uv05D3Zhw058kHI/GALjJXRh4EB7BQPooOlDTvmBD1bTS1E4jUIk/ovGUEDuHHaljM9gvVqam91bT5cC+LdMEg5qiQdOFTizXSgQN/ANGUAyM4MAOQkVxooXMhmUUbt8eBSn6eVag3XDm236ACT5vA0HYWe8xtJYsEKLQmeLPN/3b5mZzfxFlkSa5JrV+RfmhfeHiA3p939KaotAQVYoTNZK9wQDTfTN03mWzA++N2jYkyAYx7jjkEqsqdHz4/E0O8TW4pdPUP+3L/3+zr/9eOwcYIVctKYFc2Yc28+/bxAEYnOj2m/2UkoZ97RCUO/xBIyrkLOVBNjLPqyEfMireJChd3ykBZJ9U6r/V3qvokIp+fycdyLxmz2kKnYszB4XMZh3qhkSO8kuVg8InMf1of/n9iYFYA8h9NYkZvcEdAt1loC0yaVnTGB3zWdFupbofEoeDxqr1fb3YClzLEbW7wBtdzlqpRWGr0Pm3I/BvEUigLC8HeyWU6GMDJ/j7QFwLAkzi9tajsmIoMkbHM+VqIUyH6IUOLXRbrckUKtyvGBtKnWmTnviZ0rqSS+cuH6VM4lP/AWaYf79mIfwtHHoGi7y2Mt0PFD11FIKWP81QUGL85chYN4wfX7IbHFeHOCCk1+deojGC+UMehBt6y4DW1sMCgjO6pl31AhiVapbc7PFoDMzcYxa1ZzPBz5/Z6ma0zeG9gw8u8eXF8qpDU19KfJNnGUN5rubC55m5aOvgBVO/lZ8YLtubDle4clbKVXWC2uCcnQ6JNF/KF8r4Yhq48CGHtK3OwWDYy/MSKL/rJ2hU2+P21N+KBZvLcbcjqmDx5h56/mIoEzhEM4p+LNWCiqX9OaUFZeqw0a/NUpP60yYLCw2r1uqcDXsIJhPEimwMWQTr/qDEh04CWvxoLS0/BRMuxsk9AV89OjxK1Syvsg1Ou/4ZJw/SLobyqm3Rnew8A8NkI2orYKvESvzZ4Njn1v5fur2YiaLkR0pZpxK0FcXoDmkEpTA6JObQnk4VO6BGRbF5HhMsucGX2HRNM9DWT7Nz/5ueoTK7Uy/QqHHf4ciTLRE2abK7pHMSiq3kbayAJWxKlkquj3Qp1PiU81wRigFXrfKm2YRqJd2S/+QEB7/TsO7jaE92Tturpm0qK2NSOojJK/HEenrgFAVZlywGAZPwIoC/iUcVxi6+2mU+Cd8Yep1yEwGMWk8OYaSqlASThKjRuAfTtS0y9DBdwwtm7VENM6HKhTXfHKX+1bEBl2EKfBpS9uqnVFavSonq3BdgB5Khw/ToYY8CEpOfD003wPr3P9v8gWFKgo8ZezU/LTFNy8G/9QSYRnuBeocQQcHzl9ZG3SOMZHG9iIlAITVVaa8lsWjgM1aDXbaepcIsMvre3wveovZWpN49jSZi2hg1ZMWn439AQ88br5T6rFPk3iEWWefu2SoiaizfsC+OHKc1Pl49oFajbDp+KSQp33onr2Q/mYqdLR7y8G48IJIGQxpJBCxf25Lv1d6bIvwAsRXgob5fDQ7ZoX8d7SksbezXQlA4h0BEMIAZqNn4WuRuKQOVGkr6djMAcSCHvkxQqvxX/BFFlDIXenJ0fZReBBt2Viy2f+uH6Dzzrz6BGi74gvuPcspsfkVe5ABZrLHJFxktIqkYX2RjqRFv7YsyM7jn7CrLwYuZv76FifB6UdWqgMFVr0e+GLMKbQd0BO7XcIN5bRvFYros85E5FP4bsaqiq/as2/Q5nOCvxU8aPo1reb1iQp26f9tdS8Uew2raQnpetFI4vseqK+xB+kEARb86G+hr3mC4HaC0lweURI0QXr5nAfbOG2uljcVOO9h6xdLJb8Jfh3zmokqreCtR0OsVDD99zzIHM7iJHTS0xioyJHppIFLRwrNjBuzIq1Ow/80a1Hv2BhR7qfBtqfFCFw9m9gOqSqSb0/SdmgjdTfcp9vN3rzim8hZeehKlJkB2OslByLxcm0VCQ1VKiScl900J/gvl4cgr7fDnBud8vTCVHr8DvV5m//asBSCUdGLc13bAw782U9hffy6FJVOLACSXD25Eu5ylEBnRQd7Nf6D1qoFLv3UF/TAYNv/SX5387nuVcNVxjk5OBbIHfEgQN23Wybxo3u8u00ei5m/A+F/2it3FsPkC6D8cmDFcbdiUxb/VbgXD26zrpLj9PQ/HTpvHmnaHOHEd3NYSnQPsJ6SzEg/8xyQmbEQ+MN/LjKGiTQa+mmXI7jmI5CfYY1lgfFP8hAJT5g4luDzSqX2+utwwbVNbP4biwhzpdtOO3rUDdXA99d0u1QqniVRUNCUhD7pwUx11p8Gt2pEA0N1DK0OkFzbaLZI2LILaDuHa3VfjNduqfUUe3/4N9yYLOeVkhScHL/6iYQ1N91AOAiH3lwKo8mhGfrpbyoRaHPGmpzSwbYKJJdtaDWz6NFq2gs2awXlZ4U3hod0pjSSNZbQxQGjYc16u15ktDhdhcPQJGlxUiQdb/QkME9neO07/gL3LEng+Ng6EB55ZnAIXeLMNRrhBd91U4P1OkQibUzMObRUQQkm0L8ANG9/fE2L8iwX9lXIr65YWkg0Ig+pi5BM47nqFKhWu23+suEuwsI5Qek+yh6Rb7QiBNxTPHSCA9l7UHeruZ9D/1g/kfAVcQuvTbSGtAOPKIXLFvsGSW2jj2L0LkNFo3/Fc9kvLB0lQ9qEoQ4j6SXyfGuaUKv7qy6HNDaIRX18KpPHDvrYqEpSH8+UvvvrsQR8ltiRC/rRzK3KJr1vs+q4Ircv+CkfgGsZltRPTIFb2Hs7G05M2Usly7TOAtoa+tjI9c/aPKBVsjXRfS1jB8QgErvH2Bp20jSSQJ2izvYCm7FY1L8rjKWtHd2fZ7ZQOceEkx/JyZDrawUEtzB+jU815gqsJDOKxwNFL3MXA+qtdvRDDFux9TvU2UdojHrjqxlVcQ5I+d8pad3tgx+lPRZMKGWI084lNTX8JM1U2OfaPHrBYW70Ps6ZDuFD0465ZL0XfBGY53tgLJWX9jC4P7oalvJKJpLSGI1vYMOStmxMXvm6wf2yxP8ng2FE5mg0yvE0YrqoUyWz8SzDPAR43qVaWx8MIrEJWiAkFwP0eOH5PxwWwzKrNutrdcDnaPQbKIkcmTPlLXiFwFDoPEvZ5mtIfaZ0wr6FYM3afxbUINXl5TfnWegmN1cr4MM86+7uabctxtANKpDOTbFNRJw1g7aX+ABqTY4ILrL9LMMys2N0fIB3Uxt+ycjJy3a3GcnxwWQIpvDdtkuYYNSOoqeK9GglYJvFvx3i6KQVKxebVJgnupA9OPHbph0zlAvoIT10r88MaNyxkazRRZkvzT1fn+f9AvbwWXXPdfA0M1kvuK4DnpNPel+fdlabcTiQDW9Jc7IDGbp5BWhbtv/dy98nD9CVbyjUi2cHoB7grJmNK/4kjwnF4vwtL6cUHXoPbI137Z26sMpEcxZxhudj0Q2g2N4WuJsKpOYuWmrgr83Qb9Cw6jXrm+h3R57w1gobaOWAJk+hVKvliJDNDcMOQR4CWsXT7GmTnVU1XqiLk9ABfqrq5/WXzo2gFS/LSk8m/YS16b6q0WQ+b88keLD/xFA5asTniLO6SfCSiR/ne4vgUwiiz2yPyIVCyugpTyKSmT7BrDxrFsBcF8DEd1wAndR1AgPewvAG3up4yE/gPwoi0FKTIyz8e3NmJMGt1CT/p4J+xIPsq1Lyhnx0kzaQRD1GJXpYxZF7bQafab1HIjTNF8jln9OfJB/Ir4dcahc7D3w46+gibqgSUrgmE5U8G7LudOy/r82H8ulX2+vavG/X0w0L+CrZV5kZYke02SZKr+tcG4rqN+nZOL7JUR2EBZm4PeBId+gZMsN9MvVyH5IuiE39ANgnw/56KpLBZLA6RTxhnXkWLQWLWgj2eHwE2YB96VvZSPpCM3glBMTMt8FWmPb8RW3BNIN0lGJofpa7NqncRJJAEEKEBw7MeTFSIBX5SRJ3v+BVDYM83bU9tXLkNCYWRe2K+mUyWDq2xtoCtj8fukbNVg3UccQ12W/PxQ6Udp3PIm/TiF73V9uCFVljCYG4SawqhjMeewK4vM0ormSs/fSinCfc/7NMBVMAZUe0MVCdbjMR6/1N8nvi8LwVYxIJx9/mS1NC3q9sfGmXnKYVa/I0yoZci0ufrG5UbIdtR1JtfJt2pMgPsXcVWB/JoYGcQBUld+2IFulm+08YWIcwWj2+msJmwBNiBTxzWKwjqgroTwr049hmTRemx0MxjuQOcc2EBwvjsKtKCowBJ9S1E/jza4lV4GEt812afBBDQs6ooBQSuwOqSb065ZjkqTAfqrYwHVI5RaOkjz/HAVkBq/SmLuFcqi8SzqZVmkK9CUntzbPOtY25xZXjszceKGIKefBcSesrrHwEMOr5vTg42x978RzqaRcNvIcvg60X96aMx/xGAv9gLfOnzqOdjb/PN4xU9bceA2Q6eMhKIobI8ZAQnrKFYPqFlKnlerzWxsqc09Gsc4aP3OvgY/5zKX3Th8NeYlOwTgVRdRIn9de6eieTo3RbRWcYi8vYssM2V04/7EPhgmDerptYjUY0as8DZXnTIwVG2GC48LZQAQ/vkVkPs3LEZjcaONR41vBjJki2/SsdWjhpt8FCpma43H/NKoTlYyyRXYNESY1cfFVbWmUk9zJr4mqXoO936S2mB6GGXV40fyR4ja/wTBztEsqnkQCE1EexjgYtOnV7RpVnLX0xn0AKm/Z9PX1FlCMQkKm/kCxd6CLY7AeBn5102zox4RbuozXLztwHIBbsbgsaH4feXRZmQhk9W9WL7An/cRGOO/sK7PsNCm4G4ZuZcqZsxPtJcx3Owb/+0RG41RMyNIpb4sJx+7S9XAQUnBbR9m4NC22mWvBgjWMFvLFip79+QYjNFxxsfm5h7/Qx16UOtBXUOzci3Ik41xhQyQLpmoKVakpy2Q9cSmBkKcQvGUPbKD2rduxysLdFniFL0S9GztF92vq7x+GbNtskJMD7GwHnOXLupzcp1PGA7MhXLkmutVFbRJedoNnCbueWozKWLnPLMIVkUsGhXQWfDGmyUUJ494RYhdR5tf8Susua8bLKuR58Pm9fTphK+4w5IjGBuhDoAeVDsXrYjoXbQ48vPUsy87wSPMkobnERcMiWXYA+eIlodUa0TF5Br9VLI5ihIqHApWNX5DYST209oDvBXIGxUtFNzXqQBN5x63A1UW7bKuYXMykQmWbS4XtS8tDRS9CArmcfutRx6GDTdohmVHyWM+C1/8ilDoMzlj41aJBOikQn4eAphx1myABZofDa+2BjxVkx3fMZHo48WUPQzO+qHrq0e4dlz77pz08C7QlGnCPGnM+YmCjYjx5Lv9b92uPnKhHRJvw65yTNNPdbVt4A1p7oNJaunJJCLp3JozKDohYycaKQgfh3Z2uF/G1B5qo874CnYaeMnaQJE8mMKdpbpt1fZN1rBATbR4gdp2E5/TC67BnXQp38uY2TAKREvT2PlabT99L/D/IFu6B7+CfMawLDZ/VyHnTngl4Y4iVGo5Q4KbVOpfU95mHULw1PqeG/2qxrawlIi40ukRQ+vT4nXYYR6R/Fh5yTheUw8KB2eu0LzOIoQnISAgWMjQ5emq3e9TPL71nOU/jddxPt3liD7S52/7PA/5f4NZxrmtbuvBbG+LNN5X8ERlFrQAKCbLAeebXtiZFcjTPuqYLHRwtQfYbSZarL1EmPfh4RidiLsAxiLcvgyqO6VkRbCiT6MK/8ap5N8o2H9C+EnRu2jQgnr+DP0K43L2cuLzJVoZCFij8jD7KVu6StHtl5odjnMJQGZR6vmQSz4z3BTojbawUrtogQ6L8epTTdT/KZOLOrvvN7GllvJVlQo8OyHqPRC3UszOckhc1K8ltiy/HhFSiCUaIXDdGtIzhZLHpTKQRdjgWTE0LbMNud8aOWf8GJWbgBRzRii8rNKRGvxdTmvHyrvCD0dB8YWUYYKpNRq7Jj5S2DnzrHr5uEzrxSyqMWrq+4iKSxu07d5EsDMo2ANUSKmc2eiRWQRhhes4hGxsEcKOidl4uyaTVMGSFElN15aITBweqEDoWfEGPVlaCupi2s6YIvSS8gXCW+RkqExgucemwQOIV/plvLHVk7CVBGylclgkD9KkKrkGa8oOUsA6kLJBkEnOEz6/11gre5+UW5qcJbg2VxTGjcMG8dDUOcXXZITu+u7XaA64qthmi894MxN+d/Y7ub96KkBuTCBMliVISa4AWb4s55pHN47DP2yoluIQ7xS6BoGCmdPVbG6KJ4luc64yT/dUnjZAQluOag9LLhp7/cliTRD7dYlUmFvOPNBud6q+YcFWjKhf71wdROdsSiLZRhNU1GCbiBaGtGlRIcnmQsVkAXv113Em0anXfoVPdBDkOarHsB7KMYmrwi+1eWtA/ptV5QbEGvDYMPv4FABY3G1MbqOkc6+6wqO3jYyD3AWTqlDPdPOQzsmlWm9Jre1S7P2Oc5oG9mDjkmWL56Je9CSv0nFGSJSd4cXidjKkBWm+v5W21yDd2Nfpuj1KOvhtW14jxMMmI8wnMYbxZ1fsXy8U/vccLyPzeGPOjhM+2PYt56g1wyFjHH4qoxQTAeFrS4tffA8V1iHeekuXo2ZCYWddyhaJ8F4XPN6ABrRykkGPD2v4fWPEnJ+iNlVJWTUcrzynHp0yE1xKqxKWko3Ls3+/Yv4vyV2UsT0f8iZvyOZ2rTLbCR2AF9Vu8Srz3PYtAg8vllTer19V4VvnfhytTQKDzvMWFz4MfN3L/zNUYfhvaVwK6sUfcvBHWWbaFWidhPdWud8ILNSaHMazlCcOBMV9mVEATJhkWuiG/me2248Tmnv1IlOH8zvzpy16iPRbwYT0v0kxppEqJMBAjky5PA3jrIW8CXA/VYX7XxK6tvUF3QqRluARMH1DQe0dQSowmiqmfss1HY5XbGVz52Y/NVdgb4fEPE0/NCPRlNS4lnkC4KeDKYwPie/t0+m528k9+yCKD8po9BaHvy9EpoXpVnPYQyaR2jcoIfxS1tTnpeCt3FdsQL9xMC3EOueJ0VKl2/k5FWrp4+U39lzOL/pd7X15ru/wtleoDxhZSj3/25o8ihSXFkeRXFqd9Rc7aaoJ2H11K3z4CPtD+m5k5Qfyrz/Nb3sqk9H7UGPxJs/N5FYbcxiaheU9SPenZLwuNWoJRicce/k8jmY5tThjuuL5WzAbrc/g8+dx9UWJdt3W0B00gvAHZwRdg8GOg95ie0Np0wTTaGApvSlEzWoz7niBum11C8kHmDmzFJ/fS0wvFBS4OmU8y/TIrrBRTHEsN5jRQgIN+qWKsA3Vo4TiiMrQ21F7ao/pof2GON8zOcShzlkrBLgdfCkSCFDFnlHu9gYeg/fQ20cG9rGmrUo6HpuCH8mCVWjXKODotwJ26FVAE/cZ7E2gSUJswb5bRA1HHRwvIdixC0AbP+MgXYgY5pdexYYcH0f1z5gxWHbrrN2e55srkDwAuY0Rj8nP4Qbrc8p7PW6PoYkQgS4xZr0OqDobpN5SIi4v0z8lRG2WSV2qVVMfpl1tCvIUVmOlCQwVXK6+L65lIx/PolU+qzYWqpAFczmrqv5558Dk/yBNUnpl1j4ghjpJhYQRM3cxitfscgAKSvfZj04k4sP5khqnlCkJ+p4+sSl1eJ5Wvmh4vztkFKETkLgNvw7RaOF6II51DHaKTSH0l+83f+Oghn/NuMdQcKRo4acxDs2XU3/P0IaTp6CcxM3MQRaLwRnKPmYrkND7esHMCnHQAv7lJiWc5Y3o9y7i6G9ZTb6GuKG/27Z/ScpShCr/4al4e2Wj9NUUO58FAIAa8qM4J4i3IxleXuFXOZcy8A1iozqztzloOxEiBQ4fVs914sdOtOX81vvFf3poCf/PXEwM/2BM/xgqpwbc1DErlgSRcD774aItJyq7ehXdUIWYYd0KCth5VhSQYXZvTiMQCmwPE9N94y4m5ePdlkcET+8fFg7ZAR6851APhQu80NYH39ual9ZaryRI92M1awjhLVwfnr4dWl0lvBUrMhO5G6PTKAABHToTD00yp0CXPr+z5KAiQ+XQ0m2bU+StmDhm/cYa/aYRmUVNAIbURwI6vUXXdoi6DxYKzL9Y00df77cQvXFuzbHta1u9E1aPM9kXWVjNf4ZHp/4LGJNnxxyedZK1le8ZQ6kXTj6N5UJTLm039rTF8H2qyPWLN1CPTKg+QioLjciP8QpRYEyb2ZUKPsNko/cqDcqJHbHe/ei4BgCBOrloEhaG3CbzgCpRz2P4SjErKv3Cypq4N934VBgq1/UdCZM8oV15o54SKE7MAtVvI9GEHo2s/mo2TE2Ot9zh+UUwWjmbPZ1UMTjSdKs3/mWC2vhngtru0Mp4vgi2/GEShVG30tibX5omp754ZAUyOMWL1wU6pYUzNBSh7QpMmgWrIlqQAlyEinUeHjxru2fZ3DC5EKwLOCHqtnT+3TBgoSIVijm5G1vmIVQpHucybU1oqPFMcsNf63FsnEoPGjDKsZj9hZdxnxlYSJO/ToAsQXem3wF+GZKAFCh73Q6iCPUBdM9309loFRo9Gr9Nzr/mFwGVLMOdcxGYFBbKCTZz/SZdlwj38TIV0AbEOSAwu7nXyCn8oaU2/wdwck0KVAjSmrEMBJf52C2Yc9b4bJ4LvlKCjLJumGRHo8xoZpu9T5h/ND1aD/YxgSjV5P6iWuhNobdLhH+4b1c7adyFFMBRnoIoeoWfx2UVks7xA/P+rFH2XyjTn3d3oSMKk7pGTEm/OG3Ao4jnEnjbwEw0mrIrH+AfOq0/58qprU0Jd+cedEsRDKhui25QkWS1hBTvTEYVhgIMzf+IyfjfoJPR8BCJf/DZVbATyNnADOk3bjH9Tpqz4b6ismyw8X0P7mbgpcJhPBzr+1EjzUC2yf2qDaXbXjr0gxVri5KAQfPpy4c2aRKfSwwWkbJIYn5nTufIeerSP2OBgv8lteqz02SL5Edq0XqyffqjKx7TiiYMU/pnjVaR0VjG61e+eeJxj+fC8OmKMM8wa1H8+8X+Z4TVKpd6dTR4QKwtHBO2XwBlfeoueB1teYp1s2bShsMkPcZxO7f2y8UE/WtRh5fQMs31E7YSW+f4oXhLp0dpA/KR55u6h4ZCSJJXYXfpaqUEpUbsep4jzSUCx2Ed87mMaTopD5cGIXarKgqZ8qILFFLs+1d8aJE1ibTljJdjtV7PcCSnPTiBZGnXNqlUVQiQfovh9+xSFFh7fAoJZBIBhI895Ea1onWXYdSzWunM1/4SNt4hEjC3ocB0Q/47tCM8s3OTbs0mEV8JEq8aMQTHLQCwx8+nlvZJ6mvgZ5xI8eBjw0XwedJd92P3K0IYm37nVkrYSnabjzdMyPWFoN60yIaHMQD4fItQsh5EU8bXsuyywJRdO1U9krFiMdsIQEEe8MqX4t9maojrcHhnCPMXZPSkGz5kVnKlIE4gUTDmT1587dovU2xtKSIfnfSb9zLMPlntsiTf0npjaUcmuOg80v1cAF84Bh1AunKFLj0XZ5hUJw2LqdEsiEzY800mQJIi/AUV2H2xWdPNZ90jvHcuaH7EufpTtUTbq2A5cpJ6kbkt34c1eZAjk5Oscx0Vf5A+9/Kc1s1aFAwVvd+FXZbQH6GgT+zXQ06w0hcSnK5ttYwS3bsLWq4Ury6M/nRfvy6FmewsIMC2l+A5IA5sTV3oMvyKvc7jv26Y+vqHswb8H5TKd9weqTElBfmGCAZeQ/2nJuLpID5rHgN/DT3T4iUAjlE6cLLgSslKn32BwgFz4o3tEn4Q3bNhrPfoV35gJsVhFTEetJ4eKCL+E8tghwjaPeLNbm3KdxJwxrbYzBY76NKeKsEVFJSe+b9HLXj/9WXeExBCUjG0TLqJOhHOR504IkYtF/xMPJfRKWkedSITj+mz9eYucQymbj7+V59LpSgGuKN0Jl9jd4ac8nEhVLrcv4T4rwjLZHiIGGIRGlNzBtgoJ95Z3NQzeM0ABw+48GtcujqWG3DpkaNWhkzBe+RvnwSp37xukN8XqnzG0cpeFPf3sKU8kZAnJnDi4/zUgWKpqNdJCUOCX9VBibc/hWj/v6AWdAbsBdmwKWAmnrdVtQUcqCHmYwccsyDA++uRarzIi9ru65DsvCUlIdUFlpW4Bv0uPlOZ2YAF5NbBjedcg78mNTaKbUorOS++QiSbbBNnHk71qwhBqrR2rqSvyba5OxRxRY1a3AWAXlFLCm2fUTX+xH6nYCs8SK8l04V55dmborpSbVzF86ioB3lkNTk3oYvMQOqFCzQ67HzmgMJ8O32QvUKbc6yp30cas0bndomn11ZW99vuwuhuHHHeJWizLF95t/Tv0WEcyVgHlZ/ZR5HH66etzq+LZvgN9GsWp3SrmL5QS07hECu69jVCxE59WLIxANlQZkUuDqV66l0B5nxuetTWLyvKZpIN0Qkeez85tG3gFKUu5eQ+WONmQDg9Wd8ydMsJemj9uMTTQWZFDNDPG2oomxWK19x+/UCMRM9bFuuPkQSDPS47cirHv+sTesdOJ8Dk/KIATqK9rnPjISG6tI+u5qzJntqEUixHDiVP3pby8rGxMyzM6ckRyy0zsR206tqqFhaFB0YqT7EtzHxOycdcDdMdmdCn43q704TRgw+cZi7QPTi/N+WmcC1lyccz1Y/Jk2wJ6RFLJhKvw14J4gqDbjyleKdSc540wqgXDk3LdaVS8zFyrOFiEYKpV8y+H1PJutucKAdG5Qq2ZwlXQWzYojjrilsCbAIBzzJfmFHf06znJJmI813Yv92F3JUsAL+9oFWrnzr8rmUtylwEkCM1FDXjUT9Y7v/tK5UzVJDjBpFRcfYdLwm+gnlUR1a3JFfij3NskYqIeTMo+CpHVc7xmUuG8urIOy8m6Hs9mymvT++O/N8szEhJqJfP23L35MZQ8onskN0NB2El/bRAJQqJhi9cE54iJsvsUT+1mzXXRvgRQrxmXGy9Iw77BqSFUuoRMOu888v7HI5JUWrvS2r+IA1bHpKld7MYOTHmNYfz7qn9sVptnvuutczCkx2MpzFRJ1ijPz/SqJgp+yhEQODTP00t+P8ULIrZ3COrtXpUzAaocFwJajrpJMe+nPShRJ3eQgt4foDiGa49P/aK0IGN1jQMxfeTIXgt04Redcoa4hpk7HWAlFH5whz/JyT4BzZ7o7O3t3o1x3wwzGrHokZMt7JuKezJwx4GxHeDFtAMTDcFLO5KwvUm5+j9Sqw+w1Lj2vwFFipws5P6aiT0uuahNLRHBKjY9EqIKQr+UAFt7spEEiO0zFJ6E1BO0BS48qtjPQYD+1Qz6X/JIfPW/+wEIDVF82Nvi17nt1DEppBRQszoSzCW/voYFh54erVuWC0aOP12yWAF2tOIZn66/9E/pV0lKNekGliedNBSYMYfFG0nCbarMA6bm4Q/zHIo7dol/Z0PM7bNfVU7jv1F+LDhrmj5juUYFJVsqqjYhv5QTD3xvL6nNu9D3VZcpv+xPKK4wWoaIl0OpBHh0tqAqdvJH8cFggiyfvoeUg0e6svBMPAXBm+hFH8zbybeDIgA46WGoriILzoDbDeItXN4+ZMCEyWbXy21OdFpZ/Oz3s1U+JZlyRgInaXKeYkv0IjohJ2GzEpDykTl9FOqEsg32Hyd05dY++QNSaTe2rtFX3y5flf52fuZo7+e14u7Oa4mltmVxtqwZOUZIEwucSioKUzKKM5ZDXEWJXafYRndCJ4iRHjjdC2B8rCKHsgwqj8XN/USstIQz3slhWfRnfOuLcF3fT3OFDVZpFY+Fk74TWpBDEkfTslgDPURDWmDboz+vf7HbXwqMH9EZCYTniada0JU8sntoyTZKrGEXc9T08pplKJ50qH5DW+meM91mSlkDF4ubaR0XKgBioXK2aQwzxvJxb5booJoicdk4njz6rYTU55RgCcIC9u8vQiyCqelD3etkNOOOPWCVyIDAiDxVGXIObzmRnBqZVGQ01kAW7ULJ2pj4TBjaikqBfgEbP/3dxCppiV3Bo0DnkLzT8/0/z9w2zelrB5euF75W/z1ScvjdLVhAIi4mUO+OfMIVrBPlAvkvaa59I+KgrAwzcVkQsIHhCRt2offDF3YsV2LAqM/TcFrZrMXR1hbpAQZeQxZI/eVF2OhmfV1DJcWZLouDrtlvbLQkbre/3Q6lf9X7hlGFABq+JmPKyLCVmHV24HcbTja5bHJaswY1NLkRls54/uR2h6db937Grsi2iFyurzq9lH9KLFyUAgzUzSQZ+Ciy+nmn7BA7N/Ym8WhdQjXVwx9MzERU0hICUf/2p08ITYz2uS8S7ltQeKo4vtNxA/Dcm50qmd+vrxEI6saSNjT9kxSxk9FQf+XmQq3/56p8OuTLCwMEMiNHMBFYrJAJtiute3Qq38SstBzK8OHI0ORFuv5RJUSUggoKMQVnEsi8LbmeNo2H7WqUjUtddFu3GY7V2GMt1WXIAVJf28iPElBjHw5UBWQ7spAQmh1QaPm+DMa/SYQnJuUXYp3vENI4vlKtSdhLzxSL6JXksOUmLE8PofLUiYkpj4SqWczoL3Id55nkWlas8snovbXWeISYgvqHU7HppHCAgUdYGXH0rq4jkhHP8YIQj/rxpG2njqNyCMaKXdCSnytyNpQjMhSZDp5TuddjGFsy9ZIxQTsC65uLLh+eHa7ZRQY8pmHC9YM6tZII0rajtCjVwSwN8RWWj7OFxtiz0ddT6EV2ffjPTRkU4TVgKLCvLz1Ete2R763ghSZmWiwtjno+YvcnO/FsgxE/rsodJ4FkGLayUNPRQTTp5pPT5igMRfm3S0kYNXIp0JLXuEWGh/kY/RbbKQ7MKE7Nzzc1a4bkki9XltpYQGa4qJROUrQO4Kj25xEibZWbxukghg+v4UWfKZjqJwy30MunnKQZMqzzi4MzdBES5sSiSQG2ofSgegRob175m2ajrB1jrrobqhPz39TySTUcz3xKvDgwrCFLCmNLrNrdPVebre2R/SbVcm0ywoYCxLirjtlcj4IIg2ru7Lc/unk+f3X1LE2AdugzpUB/YXicjugjR6Ezkg11B/0w2qDXTrNJgzueoc9CnLdlwVsR4NmLwv45kogtBB6z+uV95VoWMMu8/sXvIZ9GnwtWBcBmTg0JNSC5GsTXeJrCJZMdFHeZ0+2kLDAQQVFhXZ/0mXM/w2ScS81Q3CRoxunQZHVqKBM2RQ7zgKahFhBLr/bz6ATabMgg2Wgu7jq1xNBrUfyCLXX2DqAQKzEzNPCaD7qjiyB0dYbiHxgQIPodp2FxWHPUca/6ySwx34dWu/u/jtx+h8pZEBwg/Mrz2+agWhW2eUI/CCNNDGOJNsjRjG/6332mYvMLKq/n8IlDrbLCWlmeu975KWwNeDb9gXcsbLkuiQDIri22nX5JQ0W+C4RdwAAoM3/niNmVIhU3vnmBy5vQwIm99I354DYOKnW7/cC82qURAR/vUMpHKsITk7SFhDmaVzP/nskhXfnrqDwxLxkBOOEjrTdRM1IcDBWeMRnxVgiG5Z9gPwNlixmra6V/nSrJSP8nOEmTGgB1HXsWm5KJkTZKdmlmsVfJW3vtn13+DezJr327pBIRKaCdZfGsbsSqYbS9V1fa7FewgvWpUuZhpbhmsjOqKhVcmpGFOKJ+mrQ96Sl1+9hR9U1Ignw6ifc7uW6jisonVYBvanjYbtZhL4kMIYWaZUkb1lEm7/eybD5FDrj7dvQB1r5+DKnsCbUGjDhraHbkjp2q8Cd3slQ+IJqOJ0JfvuHy8H/EMrttaz0ztAhwtyVys2JjJAVuhuoXY5HiJc2LnE/nDNJY1GPOQxt9/fmduvRiCfNfG0fModJY3dlcvsQjINd8xyKkyUdcJ5BaAfZxZgSDs13ph7SgOGrjrMgB5P+wFmuBxghaTShAZ8KgxAM3yW2P0L2OX3t0WSLpxUUECuu8DuX27Q6R6LW/RLz7OyUOSu3s8CkSRghOmWjeDR1z7d4H2i+HeR46ZAKdty+/k3gwoAqwML+G8c4LVzlkPtJNQx93d9jIv+Ff7VRW2e3FPJ4O7N4T0+Em073Q0BMbpetZE8MA8HoSCZxY8Vbe8nPfhlxxAc2xFGH6OTOp8WYfQ2qpjn7NqH9SpW8rnPq6PlTwk142lX9evXoEYe9e8T/30kXEJxEitYBQtIz1V3gsVjJCdA9+9xxGG9rEScdP/qSMUjN9WYF/b7eAtWPtvCOKznyHY0ih9LdkoJdSB7t1DHSZivE6O4/RpX+mXT9EcEqTFZXpMUVKwBb5BaZbBCLyNB0++XOaRqyXSABDS3jePNou+FHNfO1CKseMq5XEKO3+7hRL/FciGfbQUKrOXwbfMV0yV9TR//nWQv/ngW3oZJ4FLv70c9C0w8WGlxj1njz6XT3LcAcydtM7Xx9wWBv9rryTfdgBDY2KIGAxPAxjJuk70OYyVp6pIqEz4lkoeNFf7DeT75qdi1mKGjRtYALlh2SvikEVKuDoOi6y2CuK8zdpwXW5EIUuUwU9V04tlWFvQvI5yGtJPL+yEDyYHX2BKoy/KhePelSzMfSIpgpp4jw9NIEL6cXmYc/WpuCxbxySSHEBp8Pn0JpywpNP1WQw4Flc1ts6Ft3naQsFD1cDSr2SZHb3jnH4exPcihVLB+Uxy43PAQVWTJSjUnUBIItkLOQtwSGcvOCbo2+9YdI/yClk4GhQUzikQZ9PTanqgosYo98yr7EOfUTZi1A5woRm1+HfdXIU5C9MNTByxxA5GTFBjhkD0yLA3FRmJZo0iyvbA6tVmESucTwNvL5xWkPH25a53vFWh+Qdfep7TQz7MTNLTVw7LcgK8NJk/jgYzsk5+95THzoM9TDPeNe4B3geBQZl9bk9URMjonBAraFtixlpp6B+Wvyi7HAAiCfvb+FLJ+0oF8pcgLmy7N42z+3ZuSiHSwlBLa5Bol+nxihm2Ik4oEfu6AS2UJqq3OMdOM+1f8EEA+d55T7ICfyJ8fBu2KStCDdoUVirv2ORdB300q+7tD9ce26xkD0EQ3CmvGATSop9ddEAP+NaXUCK6VYNsRTgmV+zYS2UMLsj/VLx4pKCVHpTFQrmBVbecx8j+E2Tz6tb152LbV+lNsXtDYne5a7mjXyxMLOMvRDkSGFMnj0E668atSgorm3R2ixw8CY5Ifk/KsL9E9A6y/hzCK665xXYCBMPwjnEniHmpvLKKj3YAQCkWC5YVJVhN7k9hItQjcnOAS8wWFIdRC8MlU9XU2TsAk7+XnjSUZjHVcc/c3J/sG3gPCGHpWK7BFL3J1w1mUXpyeIJvy8nYCFXW+hglWK5nuCkH6d6Pe85kI72NLMs7YOIOjRlZBPgix8Nha3/wVgxf0BWMg0sYgg+jJkiMbeQ8I7e+7PLRgzLh3YH5MgIjlvKKZj1kk71I9OBcouAw7mh/v8UcolEP02u6/qj6sSa6P+7sMqKeD2S66g8jSXakIsTolnOg/zNdGBLRtodkYcye6dzAwucZq4FNF6jF0ZsYZX6G40IwY/oB0YJ3BdwQa1N9RUMaCloy9GdejWV7wBkZWaMkCujmld5hj6X6431dqibijht4H1N+yAbWr9CfTBzEHh+8ds8BtkTVxXyBSRc6zW+ZvTS1QNzrV80mS876nnjUwzaBzOUUu5iNmqU4lPW3VM5bZf3BT9cdvKl41IxkJa1GyHYQ64CIMIcI30MLQwQHNdIQrpF3cirCufPVClkT2ZwkeCq+pC/HMgIxB9sTGaBMOW23HwM3AeC69jQvSP+MCkGzH2wxAevrCg2DRSkGYE24b7FqAWHABJp1ARpdL3H1Pry8pcAtLmILZLA1RGkJuIYHy2FtyH8fb82Ceql+O7w0FerEC7KSJdFyUFPRrIP1wZgRadiki7K1qI1Zy3vQMs5NbOGmL4j1JvVbhdJ01/2sM03w+WhzRb0gzkg6DyXEiujkMzBCTF759JgFoOpVLSPetbumOhsMgH4UwKAKWkt6GVnidTAkH99c8G/huY6jKkRbSaw9IvRX4ptcHUa5r9igsF2fvLARQYyW3wUj5E0c4bZmleQegYajZOcFmG9MD6rQeMnOhMUTnwRR57f1v/Og6/+4aCZ0iF2I1P79KOjTf0XmOg9+1Ayeqvrvs/YSogPCmCqxJg4A/6TX5DYkhGdt2hceYEYdYGl4QyQ3i9QVVw5NZNHfHzrjlaxcNNbwZKap+eQ+8q3936LteKiUn/7dxXTPQtfqVKW33iYUJ0hBV46VGjRctJfxrDCWjODgAIxmeN4v/MsYDIBoaVM093AoLPYlhn+IEKu3bFDFkzxVpMiY592fvSVz1HpC9HkGLhLlzTFVvxK9S1359ByLS5MHLk4I//lst/yJH6Sy6lf+bDBS7b7jHjl8D04xr9xs2imjeb6c4W2mIABR0VJhprt2bpaEjrkDNZyw0/Seip06lyMadNU3RFyrQiUK0WKMj45u2JTYKDJsxePQ1SocROtGDbtYVBi4tPC7bSWXWUOrkpko55/LKT05v0WILoZGDOa/+g+ECf4DjmtJtEsKIEsC5L0490JpIkGC23i1bitv+osDRRQHCN7DkhlD8LpfHPRa7QyN3IjelpMyzaPc3JeteMgwgeoxFwzjOMNAIv5pyoh5hg+C0eJJF4sJ8rfat6i1CfyyUXmUjiD4QjgY1UHji9ezH+XKRTTFTUvU6HF1rrTPXrHK458eeZ55qOYjseN60sYqSeQk4lBHgjlNjiUv9eSDFZA+Smlv3xmhrkyCSOaYj4OjhFZvRl/Z2Fsnzd2wVO5gZCaUtado2p3NueODMsmjuOzneuizMkJpjWc4lzlP7t5fthsaJUNPvRQKhwJbYN9IGXFIVQl9uCZntXJCR1Fzg3MfkPftB44xi214ba8xf8Vf2wR4B2SbUWhPi5Pool7A97DNCHe9aEnaZi5aL5aHQGH/95eG6GL4xeT/Z1yCA1bMCzYDo8qQyrDR7WkZYMJH2y8cwENrZAIxFWhXpUUrWK+n9PbfHfIFSXFKWWtZHAYB77E6Lry3a8ga92LUfICNxv2lwNf5aM1Q5EKGkPVmNcbjTXnfhx2ry5hF0MPVK9ajAfAa6UGbIEgWtbkyppyI5MH5ZQ9u/frhUNrgO+x9wIKShhqLhQPPjP8DwP5xH8/UbDP6gUEJlYdT4Gk79RWJ8MXACb2XsfxCFyIj7itywh0Ghe/npbQjmgNbenTtHr8IA6EYKKBAxPIe3GPXAqU+poGe/Z9IfbLc2QTGDMX9keiM8vByF7Ry/5kcDsf6dYvfwvuQR/wWkO1ZKRcnvrMNrrwKnqlga8gHckJ4J29+xEoQCh94yUStbxUDqNEkb8ySSk+F8QCjqZhRCsyPcjlEEPTTtCpSYdkSYjZ8mqe4NVEHEf08LQ6uu3wTYsFLCP77Ocz0cXorQNrGTXJl/E0AmNXtV7Lz8s+3TE+GbQrV6i+eMSRTR8qF7MXnsdeaF17akvxUE6vMDYlfQlj5OOvuzJ4t5eeTTMK0EEQ36rhVAYPrImZy5+URzg3PSElmVBNB3GVjV4uy2KnWib7ZHT1LJnkkgop0J51qivlkS/vNvBqo7IC3Dve3RMA2M3P3CnwSps5F0JDXG0gfn6AP/b6rzVKYIywYQqHZ/PV2vOYTehwJRbOYwpis2jiZuRb73yuYDiECsx7Nk+1MQgMYqxrpjhOr9oVo3qrXlx3/bBcoA9AKRnT/ourrbk5v6AOs49rFw4tHv8oENh7YUGKmJJXV883fJrYE3Tj/iHm1WzbD8Ug4vGcWp/EhxSRxb/L2Oax2xYCHWJhcVmpQpsx1Kiat8nDeBX35cNRNAYD6mfhcLLPGm+PoE4m4ZhI2O+i47CdZkajQFl9XXypupxd9nMqGk5hy0ocYcwqAsavBwo2+MFxSjLgDSBacQczCQ6bBhOi2PQhyXZfMcECXzymYCzYDVy3Vk94G33Ayu0v56HPvkiKyXyYrCbnKIKrF5+kCD4XNvUE10r73v7BpaM0guz+y0db0QUnylsnuax8gECQ7y0+nQl2LsMKUXwlouzMcm7zdUteCxVD1iLQMkVTdb4091c/zdp+ivJfY4TODyw08NUgsYAUdFjIP4LWTyNJ33kDn8oVHBqciHmwes0vzBuUx4KaWXZiZ84NLb3BuoUK7yZxuF+z2vmCpLV2vttzujMy4Uzi3rwM9lsJ57vPZDofdBwhOioDUrhn7wo63/CS39PqEnMV2iVdNOo1B4H/xUdPK0IgxkRT/nXrTHpD6b1gMFvH8X5Gd6Ved7fA8H9m4TJnKm7Ca5lTiCBe+0+lFh7YvAcgLTM2S+VFaVvIIl4Fq3EglEjpnVnTazUzP2e/P7KPPwn9vT/pBUaLN2W6NbIL7YAOOIrhT2RO4pCd0OV7oGiaNDk1ao25RatHLdw/mYr3/wOAzH5Fc8dr0vd1Myf//cfoXH8p8wpBvyDEKZVdcVkT2hOzwSaNT9q2qId+PmQorV8Si2gNop+2Oi7x3QRCxc7bPSjnFARWh9VPEf3++PvGHU9ghuTRocOr5n3UHApiqhy9FcIufRDKR/vaQ91KhiXiXBg37ix7h3WsfZ8Xb9FdEfxZlhDKCuD+VikAQ/TLXgTSXGeXpaGvH5tyKzhy41LnLXXmEDKcztJzX6e6iHwwn52jXTaonhXtuZ++hqYBJGMZ89YdMtmhjTkb3NEE2XoFkN3Q0xiwKAXSmrMxN4j2D8pSkz0q+OXsuKpkojkNCa/hX/VlGwJ/gf38vq5p1IJicoIu+ZoyJOVjc87zCtvkZbf1Y7mLKBKHje6LKSc2GDm47l15+HnmSEcJ3WyIwlMPf8PfvANrS2le9DZtdaNUPDnKXUSd+5ReOwmQv/fsAFBgw04ouZoV5hfLT976+GjmZiamyyuLBjGlIrE2J71kM3diqtfRHRPX5Neu2nbFiDPtLkzpfmUpcyF93whieP0HvYH8c8LeqXlLoPGNzrnLH92fNxP/v4Fh88K9pt3Nt7RWERm7uV7DLHSubTRoObp4YJx+EB75odIXEOgA/tDNweV/orfywaMgnB7lFo0AOfmhsUD0tRjNhj/ktZ4Bong5gu2vhdoUq0ydI4c0nGXfFyzmxJBOcVDgpsy6bccw9dOku8ulb59NDnfriG6zqmDnTrEFBlRVTjt5aj1ih1vOiVWCkfFYNhaDcT/tGih/zVtqodTNOm8io0wFwtCloLR7m2be6zQYaeY3g6IH1/py7q1+lRbed/aF+VJMKa9OwX+bgwxkt+j7CNqw6wi1Lsk7FnlI+sl+2e80p0MoEtwC/IqF4ZcWzZwbsheZJYt2ARjmt8Un+C+Hw1jKjfATwA8ev564/WfMNH/NG12JBCyxkq1c/stKfz3aYkCtKly/oEhrbhrLaEKMuAtibgPg5dfsHT0sMSlDHxCc31+8AfBweGditiMiOghItn9PUHaP5KrgOiGHvVBUuwO81nsX9e8KwE/wcytpn8SGqTIQOUaG+ZxlGIKKR+u1VExLAt/Hxa8FLCPZkIbJB3vg9uzuuFL7vlOEcBq1q4++DWqIEIrFO9P2i/Mf2JCjDrRiB5jHapnGUV4Bn7Y49wcRgzefA3fqEuRYL+vIypQKCGPvYk93EbVdDKWmclxRLKLTmvs5vdn9UbRmpR9p8Z16psSnjV/6o6UzCsFXAxDG8OId4bfr3n5wp+5YPNxOGGAffNjhQyhFA1xqbbs7NZURLK1DSvW61DHb8rJBN6oenPjcUXF7UVdmUf/bomtP8TGKzR7AoBDYYJbb4m0a2bChNJzv0rRHutNniOChZNOHzpU1/vGT1vP/GskmVI/xmNletk234LuagcZuZDTNCbrGn9GAm+lw5x4TpB6Fug6H6qqKmU+mp335zRjl52YjFIXXYgaZrcv9nJ/0aQi+sr95Dn3xdlZAJpvgR4AmTrVyAqZH9ZRl51vYCOpmmIm1RxS2wQHFwSMoFekf9YAi5iB53GVQQ6YobyH2CbAFyCGH0O5N0lrrHikdjFGSKnqVJviKEdIs35rUI2MlesZvbzjY8FGzQ3Dbtjfl2w2UMbOKfjbPUM56qc4+5mJffnkZu3PjCP+KyoJYVjCVQ1gg3dXInthzc3Ac7VvNNv8pejuRynmoQqxSzsf+jQNMcqHt9ESlP56ZiHj5apefql708B7qIJZ+ELSAS6eWh2S4vEDdnJq8fW4/gu4kFVApbu/tT3qCFaCcih/V9YEfTtPySSVrm16UMwp+fudif+CfnpUrcaF9uNqS9EcZ1elF1ekehFSGpNmFwKBFQhzsSmjOEx80DIriOP3H19NCZmbMKCp9N7B2y0naC9mH7f7NpEttVmI5Iuv90dxnTqqeg6xOfd6layauIr3JNvE1jswVEGiYtFW33UX/2Qkqv0z+wGikyIEDXY5rlDYCSZEzgcetEZnKuCqMGv9CMCv50CuN74hRHy7rSemGbm4ZDxndYyESCHk/Ilj0AEWDC4xOMWDbgImkpL8aN4cXSH+N80t/rcxB0eV6Xp+GXZkGTIbvybr3pkdETDvSEpXxsSZWLie1qPzDtD2wNho0o+ajYjNUIil/aX2j00yQZXIw5BQbg8miFS1zz7V6z9I0D+lzyvxT6ypzD6x3yOCYYEL4BMYQKlnSQ1OklV3Hme4defkB1Q2BcWqJrxqQ3gI0H04EGMkMf7mH1KVH4BJXVfmOU/bHapF9y35UATil7HEaFN7zFZglIhiX9r9/9o7zrCmluVJQJBepDcBaVIlKoIC0lREQEAgiBRDAtJCgISi14Z0kA4KIkWaCIIgqATpIgQLKgqX4sVYKI+ugoBe5O1J4id6n+97/94f98tkdnZndmd355zdZM7ZdU4g8VHqUOlDKm7XdkBsZvfTHD6Re6zXdQt4nYgmS0647G9o67hSP8R17LAXJjKuzPbLleBLrRpKmgcoDkopZSy5/iWdjZ8pDdXKhLoONyzr8hUN9VMZZn2xlaesLLTmU+v34K4NlHI3JJTNzM55ku7d/FN0KApBcXaJs2j+HIy2LzuRk5f9MdeMyGH2WEtycKia70kTLj+3jTf8k5F5r85x9mWx0dYW5t7bDw9uannbJE6BmLZH5HC/rfgie0uAOegpq0nRE/mXXzH8m7OuJlzTIZWmpM1Sa2wND/fcOterb32m6q7yxQHl0ZvlK3HtkyWDqrieS3ON0rduZr4LtwnXEgnZ1excGVap3HgntM/oY1REKqs1Umrbu+loUQVfi9hU5kzlgB6Dbq+kicsv2wNQ7XXYi+LlxYkPrNsJEaEDuh2rxfeyEkeeG9TuOMcy1eQRyOv7AW9Wxf1BqF0sisNG7PhSmZG5lmN4gh7aUWMvodgrKddk5ZWryUC6/snV8sHdeQfHfG6bElSNjbjJf0GWPE628I5gv/T9NE5aXfT5wLnrcqjh1rLZ4QzdnPc2D/ZHPIa4FCtYWdSzO4f6Ts1tTl/Kb3FgSh1u2sSuTnzTacf1d2Kg6aq37vmWqrBsgn257cXVm5GZzqS8pxewz/c8+iixUWNMQlD0590CGX9G8N0SMi6475qcbyWVsqxs9jE3WcTAPNFtUbATzy3q+7DM1Kr0PFEEQ1rQ6xwfXldJGJneiVJxwmd3OmqPWdrgpOqm2DxGbAs9puM5S3eOGdBOFFnr6qFdNv79/a8lpUXPBZiMJNyT6qjjCeHu+Ver4UeXpi8B1AvJxCear6I8PCR2ysep5CslrqDtHo6yzWS32ceiN/YvTYluCN0qpm7LSgIXT9Z/dPZEqJ11ULpxf0cys5rTtJW2bU0WU/4NNp254aKJfBeqd9jfcprIF3OzXdH6/Qbas+N3DnpRZvXOYZ/J6a1mFqNipj6dYxWeqlzv9JQfPz2dppe5EuDpI7miT7bOWqcU6ilsOlMy8MmFZZHMr32d6dmCk20bU9oE6ybzEoccu8ppb/xVxZUGw3gOoYq8gBJFhP/GQWNt8+u6NgMoysWiCM1ncS+OOvJeHE2H1MseNA/EBMQMXn1E1lQQccXqy9tw7Tb1u/2YK4K38SCb5OuRqHNyNQp7df/FMbV9qXjJFX2ma50KT8akRKIwWce7o3k6bdLjLidW/7T6hG61kR+/5UKKFH9JY8G6JxcL3zfMpipzZ8k03bGPPM+UK41qXsrlUuvscjbz7PqzAIXYu2TZXzEunUdZwnSsdj2eWzafxcr8Idld15X/ekVetaCWLT6wyCaOXHZDu3hiz+lk1NFqtbvbinCtus3Gh8hvliqPWiQWWxvmCR1xr9COfzZwJ41DMG3D1a7L9lCzL2U/7dX0X7lpaJa9xMkXse+jCu6pTcGZXd3jp5+64o+YKrUwmd50GX6sVpiodlja8k5BK2TgU//pbIZjjfuMODlMat/CkZdBBohXn2UXTmpQB/VXFjEYf4ndtbcfYA9mmXPLdBqcgX0rR35w2NBtW4BNH4VL9jsbMvxHlpfhpwKiVWWuetuVZZzXwCEV5pWhZ7WOO8NXkAvWG+RU9qubaIiWN00HRk5SDcanHxydH4iwU954iB+neuXnl5QYRj0oQkXHiSz0eWifGNuYYAV1FbcqNeExHDw4aqFdg9WurYQ284W914hJoyEP1bmzkraFbN+cVPjlmrg2wZCqeRRYc8J3xw169au2Ac2aD+jhxEY8uaYXFQZ07owSthg949qdiRA7FsrTaeetYlwlvmhZ/rVfXIO7sTS5ld/MXZGzluX6e76298Sl8fchvk4eVSVc5g+y4zAWzhrx2NeowoLFGq4ddiHiChZUQwLTX/GGcQFaASnH0cfOEpLmDDxTvTr1Y0tqnIq8TyazTgptjkwkPcI6ji2tJh3IqFRvTPssI9Pee4hvyP+45Cme2A7q7Fy+7CIZkvBDL1wymS8RT2y4p6q6Tj7hUdSlVcLzSZMxz7PoA9wz/iPXuXbPnF96pFOdRSwPF4h9ZfI35dgyqcBhWKOew/XRvO6EukT18cyX+Gxh9919bBs0ZqpiumJWnt/ymfdjKkjxjNwi7kbqLtTa4n5LUf6lc/IOU0pAY28vFuF2V4FNuwrZiziew32fMs8zK1wleCAiRiDVe3g08vXe/r6p+t5ayikV+4jRL58v5w8ZU0lJCWxq/liNUpVbesZyRkXdyW1jMwXhDTJSHulh9mKBJ7Q2TGyvoz3P8iufCWzBvlxCXDZ8B2LajTuuc6D3GyC2Oxri+zi7+Zi1lSaRVLahQmFPayciB0qnaDMU3NXyKt7lqg/a1F01bU+H3SZro8Y9Jnq5gpvVv26omGfl12EzlqaWJJPfcOziEGzexrEYVKN4/jDtNr3WhUIzZb48gUQMq5tYS4UsJJk91rUqvp43/jDrsNlyxikXroJ7E+vr9eJLc7m0T75891BQrAUftG3jpJBqT66bA2vfzk3jUv0rovWfv3o2RFCUqPOdj+jOyJ89Kv49OVR07KDP4o0oZQPmEhP1WiYbovgqjo8thz2j2l7Fr8zzRppJpnXGKCr38Fff3rbw2oVLFd5Xn55uCmzZ0yYvRwU2vcEwO+ifNq3bFlqrUlqaZ9pw96aEbOVexXnxvGiFCMMPHmheJPtlC04d+7+i691La5FqlC/W+0hj/G2ZNQ8KyDtP4VITnXzXs+XxDuVankhmV2XZpbEx/JJsS1qHduAh0csrc7Zb01FRMem2VZTDrjZH+lNbSxuu1mVo9ZKn0p2WHcJLa8oxNtD+4xa1kdWXk0yno/3FRFQ2u/i8y84K67Lao4g9bXVDK6RqhJ3lxc7QPAFB8SAXWfmpmIXVGZeUqncne8RKnnovzEyjz53fpKWr0LYS9o6za6A75IyAs1HozkFuvQ8V3dGaYYMh+/a/Wm4n5UYjG3l6yWooGWxAgXjsCVXdKTLJB4LYjfEEQjB8pAM+2BMH/RCYxiFI2B9CQPDne0D8yPUzbQD914CEIDY8KRDjA/8yJPnQ6mT6Z2nC/v+Q/B/qRZ4FyVQaKeeOIxEBlnD3JZK+S8DlMjNk14/gcV4YEJHG435uOwrwqEJ27TRCzRPnG/gtJ9gL576W0x7QBFOMH87XHeZZn4z38vMAEYFgPK3QtWrK4eh5ErhAd481zeAMCvSVpsfXWxFJbrCHpoVIIuLW8FRhgrGav+gK0HDQbFMQMf3GIWgO+LVQ6ihtdc0tW6V9vdxCUVrb1oiIrK6Cby3AZYzAQVKrryHRYwBfHzDI16vio+3OCH+heITULiAgFs/Jtw9lW1aW4GMOIF5/DNGfoQcMAm6kQEYn33/zrXwiiTYA3/S9QBt7wAvatTYdAHML9jvvBUYaI58d+pH+Jof8nf87/3f+7/z/cz4tXQLc07Df82jAuI8hwfRDPAF9DyBd5AVILwXxUABoiDZ3IYUAhs/JgMsxhp13AGMAwC6So/A2HADDjzbD2+uDHzVIAYDPAnAB4AxoVoATAIQz+GG5IAYNZgUk/BAMfM+2ZND8jPqO0MtDwLMBvBBwY8ijGLLwPAX0R8IHBGbQ47AM0o5Bw3XowUc3A3wGwF4A1oBWABh+iw/erNIG0KoAw/d4M3qbkfCZhyfpbYdlkBIARzPyHQENz2RpAGzp/YAUBzgGAFyvPXwuBkN/mO8YoKUB9qbXDfMgtwIMT8iH6P2GhPWKYpQH07DeyYz+D4R3jwQ4EgC80jWHT3cCOAIAnt5exFtGeXD9DozxCmbIAx0QS4zxhHksGHQ4XTe4D5AqAP8BIIDRH7sAPk9vC62/eRj6OTH6B2L0tQd9fBE5jP5ypcsgUhj6etD1QcD2AeZWLIFhZ7ANboHHMwhHgu3IEe9Ow3CQWbugAYugQIy/vy+0Jqh50VdN8tdIBLhASRyGJky7AMDKwgOsLDRR8Mri31BLAwQUAAAACADLqJRddFPp+u4LAAD9MwAAFQAcAGFsYS1iaWctMTYwMHgxMjAwLnBuZ1VUCQADLicoay4nKGt1eAsAAQToAwAABOgDAADtm21UU0cax7G+xJdqal3LWl6yPR5LXS2xdREkkLutullLJbZWowfh6toWPRQC8pIASa42x7poJauocQWSKtWsaInUFgjkBcSSIwipIiAGEmKIAUxIQhKS3Nzkbm7cT/tld8/ZD+LJp5lM5vnN/OfO88ycO3fKtqdSFi98c2FYWNjirX/e/GlY2Lw/hoXNuTn/lUDJ2gNLW8PC1t/ZuvmDz5hV5qFD98QMttbjYrO+zWvtWDtL+knnmdduP/nL/Pc+p9b+NPHx+yl9H/y9/PJnO7Zkx/Xe426t2fVRha7t4InHMdl9/7hYu1N0aHvatRPvbKt8df+i/QsWbEh5dO9L67wNG8rbvGwVVy9oMkaW9myuyCe/Lh5YqVXkpyssFmiYh/Q7FfiJdwIdCttdiIxcODI3kGuNnbUokBw59Mob2B+9c9ZiydUFu7Hk42U3seTC2/tmBZJ121oxNfsuPjf8w0tpaJbOvcFD1fwqvgQrRk6zlZCvLB94GBGsXfWD/cyZ5/Y95/8reK3/ITUdkvOwn9buyU2o4+L6ukW7CwUCrIdhmZtafx8E7LtwZGcQ0bpu1vUg5Mj+V3Y9x7TPufF6sJffLNi9KtjPV5fd/Cgo8bdv7zsX7Me6j19mUG2+8zec0S0qtEsseSpCzeJhNjq7D3WG+7tQHSgzlIk36rrpbptW4mlQeCddQrdNrPDHDaSzf4nQINf7xFKdEmAb02P6IWNKo9ygF3IKDGNj7voDijy9UesfJFa9/8yxVCyDTwCuM+E7tbYfVIibNnmDY64QeoSga2JHEadtfaz35IDU5K7nUsrL/bpSyHVMxYLHGTLX1UqqYOK7WLn1drzW6iVIPf0VOHcvEa4Api4bgcMFDieOAF9xoZpqbZNlVMnqrIhFUgbkT36mgbZwtC+tlsvlKgrMazIc90TAYabbpfW2NGq9TrrEehsdLxTLHZdjhu2tXAhtBNynjkcnsg0OJaezoQ8vs3oAx20gz2bTo8gmgkzXr0YPqrHxM357ZKdxYrUUru1CfaIcVt9OFdubCaDMfKriasmY1dqZIixpmxsVHRX1MF8Inz2+BE8d8lp1Oi1HTaJmFOea8LTYRA5ilFsK8ZFkRFMpdzzaI+K5W7vjoZGnldchvxEyjeZATutOkQkZqGuZhiBj6STSwdayneeAYnMXqinVQHA6TlliuiaABns5k17Q1aIo6SqbLZ2SqDhme507DXWRojcmIeIM2AyZm2kym1lRePiOFjn6jOO9SmQP9NGqEiZ4cvdcF4D8qkVONSqma9dwph7zFePDFp+diE7zIMMauueOCDKtIvrp4HQ2+uQbnkB+GD4AfKFOITaP4UCrVAipSeKm0WuAVzbgczb6YUJ2WmCURqqW3pyoSjp2MrZp5K6SyFRnAq5lYuYgiYxK1vck6+NiWJN1LRnIjS5yoZGGjvYSW8azGKDzp5RUTSmso95IYrp/VTTp2gFnbZbGdYUo2Mv6eqnIUtTZQ20ZuxwTBRTlmsa4jZrDKq4LaDsXQ8tpNk5SlvBSEVdbfQ3BW04vtVPIJY9W4pSwM4KOTGcm6zefI+V1aX1mV2Ca++jMXxiCJr9XADkBJmqJjCTBMnWODHkgio4klfQtV7H1JC070EgyiDzRwn6Lz8BjjTrOoU7ngMxuBwPPqxFxZNX5AvOZOWBU5HY28DNYOqjJ1rFkiUWKRvD3Or6/NTSdB4kxHyUAs6733N3R9PSEcS/kzW7k+ASZgCEtNoljDcyN8XwVs3tB/BBHHccHjL2M4eJug0qim1ZnuKTXUXD2rsJewhDbs0N4+EdCsu2vvQzSF0bQM0bRuNsB66U0OntgWzzb1AWSbT/2LRPqDCrONNCigytwTfAhvqZANRzDkaLWS/G+6dLEsZGR+2ny6RF2zHRSXttyfpIzjpbun1hT54a5eP+tiJyEhKKCwQoi/JjriookNXvbvLGlU1sy93pEA9AYnaVysZxHvQLnu+EK71UVIZJUqE6blBnPl1o2JvQXqlqmGHSJYW0jWwquCQjPXTJ/d2Gq4HZWnfSJh59eNLyTRvY9OamwD6pgK58OsCdXBIJMOygxU0DHZchexpOZNqr8TtUwc0qjV5b7buOR1rIsjuEAwf+wmkEuUuvDHdb79w/M7l/2bYIOb0nONjI0DgleU2TPqmuaEtUVG3A5Eg+I+pWpimf1rgxmW3042beC4OvkQ5aGSure/LZ6LvcABRflCyf6G7KIiqkfYwAP5HGCJN+eauQgY8jlBFkDarDUsBMyxIk5+haNbQyIiqo+mAG5JdG3pvpwcttkJRm9JYZ8KoU+W1Q1UQ+QjaupPhsdbQjYknqa7q6gYSHZvqW1FvCLck0jI1MpsZ4IhYdwnUY2SgYy8jyUySbzWQmP0b0AhNxHa8oFzrMn8YnN6GkcVYNFDHQ6TeG5gJ8SsqvCAfs4iFDpSYEnUvJkKXroOMWS/IVRlM66ny88fFckL1GS6LDpeI7Csw1AMv3dMeQSOF005JWmCKcXaV3tMfjcZzKXv0wEmNcz2M4fhJ5RUg5sIvoGCYC+Aqh3/4ybREeywcSEIkebWu7gg4XmgCOJk3PRXqJ8rM5rKe34hep/PNslzLtSMnVMiectIcqtXysX7aaSOUim3NsMwjKth3t8Ekjo35ODrVBVxFd2+WzAMX6SfU/8cP5A2WohMsGHppZDE/X0Lcm2uBgqs51PZ7cz5MhKxhCnU8ZzOWWive7vhczBNZDBRU8o9i3jJbAbUROIL+c8/Vns9TB8HdUutv7MSUGBkq1NqFQcLbS044f8p0qp0SPxilw9yBzv0jj8DCzg1xBZ9/dTqK/dJBcpzURffybbVE5UOPZo4WOBtS7g3JtAudNJA339KtZUIQ2wwGr6Rn2ngSobDfhQj7ZY28KZuJildafRSYnZai58XcwxpwH2MhXLXL5MZvmqIdn3N8y9N67c10dAdzCdy2kcUw+lvZdLwWvtrT5aesld2wElx1YKue/MDciPCo8kJfguVlpkxtEFYrSzGx1OAW35FreLt3i3khfl9Vg8l5YNsOA6kgaxRaTeiOyzcbmNQ24vAZ0wx4Bdifr3UssTDJ9Uye1ocTuO8zRODFmtp9traiCWzyv43b7kkm9qaiaELPfsGDwiqAQYhlV8fzUBWc8YhrR09rg9BpV7V6eu9T+jskdFoCcd7U7JKGIy3VTy1NGAXyhK9BS0M07rS6ftdeLwZCuvDtKuoPmVNDncLWzyn3RpCu2EIR9XBbWp6fC91WoO2kdkGm4JS+9WCBwrVZDOhweQq3ip/asGH4qswQUGyI/mZ/i1yEiMf5go9F7rI6ISYYIehtB+qLiciq2rrauvPuiOH36+IUROexbun+GbqxcENL3tjZvRmTeCsFz/u1ci6MEKuQ0zSkUIFAKFQDMe9Kh4azyOctzIGaupUEk5Bbk5Ksyk9dD5B90fVAvjBeXRmaajnGCskm+7Uml3L7+9HtoLvjUH4607m/P8PUBq/NkcZCkDy/acf+FEhkAhUAj0MoLYFXNvKFesCcKqoJTxjn+9vnx3RqkIgUKgEGjGg4oyHnS33ddJCPDY6HoxIapKnY/VzL14pSB/u9F4SlSjXFH6HRiMVfQd40+TOMes9wgDtPlYybxXr0Q8P2HpXXwlAroThWVvrXrhRIZAIVAI9DKCtJ/PepbXsTAIM2o/bbbNC570ZqbMKBUhUAgUAs14UDW/ID+3gDl5nJzoufeMgjNOR2LlVV+uHo586CnWj4/ldUSPYQd6YUb1Z80beeBbSXalc/mHGG/WpvE/BVsfKdg03kHIw847Rr568USGQCFQCPQSgh7F72ktqap/DvM0ns2RHg1+Qzf4+kxSEQKFQCHQzAcZVw1HRkYJvJd4qWQ7fL9NkoxtiMJEez6KxxVyNMzEQKjCwcsxI8+Gczk9etp8FZLHPvYaxmvd3rw02HrC8PZmG2UIaz8h7cUTGQKFQCHQSwj698+lKiXxN/3T94lVlpWYRe6XQej/ck3iJ/uZM0v8vEzEJBFiN1nCMu9G/GerF/o6x//ZEMWXMDZ1l7956RZWd+uW1M11H+77+p9QSwMEFAAAAAgAy6iUXQmOUwt8AAAAlwAAAAgAHABvbmUuaHRtbFVUCQADLicoay4nKGt1eAsAAQToAwAABOgDAAAtjs0KwjAQhF9lDXis2VjwtF3oURB8hrQJaSA/RQOatzcaL3OY+fgYOpi8lrpb2EoMTP+02jAVX4Ll+TbDPVm4Ru0syV6S7MiSTW34yLkR/ktATqG2eWTy0cHzsU5CBz0s3g3qgvhWZ8TTnpyAlzdlm4RCPIpm7C75e/ABUEsDBBQAAAAIAMuolF26NFh+cQAAABkBAAAUABwAYWxhLXNtYWxsLTEyMHg5MC5wbmdVVAkAAy4nKGsuJyhrdXgLAAEE6AMAAAToAwAA6wzwc+flkuJiYGDg9fRwCQLSFUAcxcEEJP8kse4AUg88XRxDKua8veAoeECB4YCBA++/UAVuUe1+Va6quenvD36/9rphv4FVUsmRFx0XBRcru7n39EnIGg4ZgZ3f3BnPaKVOVwL6lcHT1c9lnVNCEwBQSwMEFAAAAAgA07GUXdTlyCr/AAAAaQEAAAgAHABobHMuaHRtbFVUCQADLTcoa2YnKGt1eAsAAQToAwAABOgDAABdkM1OwzAQhO95iiU9hyQFocpxIvXGoQcknmAb24mF/2RvoAH13cmPuHCa1Wg18+3yB+F7moOEkazpMr4JHyWKjltJCP2IMUlq84lUcco7TpqM7M6XM7xe3uENB8nL3ct4onnRqxfzj/KOCoVWm5kldKlIMmrVXLH/GKKfnGAHpVTTe+MjO9R13ViMg3asagIKod3AXsLtPtZ7UtLfktWL87d2DDeo7rzcKzNe7sxr93pG/Y9wMTL+qYX0kGLf5miwSBQl2kf7NJ1ywIl8MDiDnUgKWMekndFOwpcWNLb58bnKoV9gojep4+WWtqSGbjQJ9jAIW1tYgTaUpXl77C9QSwMEFAAAAAgA56iUXaHuxoFcAAAAdwAAAA8AHABhbGEtc3RyZWFtLm0zdThVVAkAA2InKGtiJyhrdXgLAAEE6AMAAAToAwAAU3aNCPE1DuVSBtK6EbphrkHBnv5+VsYwgRDHIHfXEJfQIMcQkLgJTNzX1cXTUTfYNTDU1c/Z1coALO7p52ZlomcABjpciTmJuhk5xboGeiXFMG2ufi4+nsEhXABQSwMEFAAAAAgA56iUXfz+jQSmZgAASJcAAAwAHABhbGEtaGxzLTAudHNVVAkAA2InKGtiJyhrdXgLAAEE6AMAAAToAwAAzbx1QFzZmvVdWHCH4Bbc3d3dLcHd3V0SLFiAENwDwd3dneAaPJDg7v5V9fTMkOm+951v5t6+c/4gRVG1a+16nr2yap9fHUkhVBSAyDE5AKwTAHgCewKA3QdgSKGBvZCQsHUwNYdVNXVyszQ2ZWJ29xEdevq/dUgKAVAAgArE37QDwI4BNJWQVf9qUf/NQ1IJqB28Au037euAYwAe6Admq7zGv1rZ//uQFAYwQSsBAN4IfqD3fQ0ACOiAYwbAomSjAqDnDUH3wR6DfpqbADBLFoTX2n90iAEAEABI0I8Bvtd1r0F/tdjbGH7VAbzxAurpKW1JfKf154JUfQLdPPEC6eGRBwsHGzE9sbG9kykxMwc78KYUA/AuRnklcUl6NmJhDVHg30xMjYF/ELV38LQxNXMhZmFiYqVnYWIBPdrCxcWBh5HR3d2dwc3SxNTextCOwd7JXBIMgMoIGpvBwsXWBvg4ewcXS3s7Zx5iY0MjQ2N+ZmInUzN+VmITUyMbe2NrfmYeJh4mYkM7QxtPZ1N+Jg9WHiYPZmZWYltTfgtTD2JnVyPgLU5iB2dP4FOBP/WdTPiZGZiATwL+ILa19DA10QeNyAx8hr6ToZ25KT8zB7GxhZO9raE+8KnMxC5OpjY2ls7AW1weXCbGLsAbxo62/ExACYYmXvZ2pvwszHTMzMRmhkDtaM4u+g7O1pYOoEf92yCODvr2ZmbOpi789CzELhZOwGeBBrOxt7c2tAD+ov+f9znbAJfyf97BRGzn9NvrGFvaGrqAtFjauZg62RgCHwS838jG1cnQU9/Y3tbB0AX4uzHwbXJxMrS0Aw4BfKCTIegxZk6GtqbOwDfMSN/BE3jb0oSfBXjb0MTQATQTI30jS0PQKwG1o5tYOpn+Nj93U0tzCxcj4C17B1M7fXN7B+Aj/u1OB+DTrU09gePzs7Az/X5T39bSDvgrsbOxqZ2psasLPxsT8W8KQG+tk6mzBfDpTsb6/zFl0N+djPmNncyIbY2A7y9oasBf+FlYGZiIHUET4mdi4ADedAAN/Nu/hh78HNzAG84upg78bMSWDsBiARsDWEs2JqB2DGJDR2AvgCoLCAA1r2lYEID36fFKoR08Va2LBiKO7s4ZPVUIamJC6nCCyC3n9YUQ68MURZZJas89JwScubgi95a4kYIDdQ1FvwXq1twq/URKlEPfKCR9ZLvzmLGX9jrJboy8IwRt+wk4T1PA2Gr+XRnbwmPEyvhOiJ7qVi+VA8N4lKFpL66HrpfKBceq5mje55Vz5tXXSPLWF2BaDMir/J+VhZmI1N39voZxIpC83efmIbGwfwvUjnkHe0N3V+c2yKk78dPniNZGyKPLJJm17rH96aDd7fhHX9QJb0a4Q4Sh+C0ZlKhJg9m7uvOPyd1BXCIRzCwBBgSEr8pKnFCvRL8QwLiOyN+3jtR2NKMJltUXdmcrMRizlWQIFBWyjaVW2Bt6+XZdmH9oRLy2FkFnKanGHlIcZ5KtktFd73txxxyvBKFYgYlKC3uhdprR6ihrMv7NKarf1fZlszDDpjMVngxW6XxoAzdW5aUH7cJ6b8Q+GlD7y338Y8P5c63w3a9bY/fYuXr2RAaUceGhDiKfezvGoiJ6I879LgjXD9Y1Stxq37+TMJYKFe1xlS4LYIW66l8exd0CLMvPv+uuugrt2lWFMRj5IhtPgbklDFA/1BW0pLfvWcgf4xxVf9dN+3KFydjRccrxp7YZnUgRIexY3iGCu/XWlu3ae/pxBnrefLnHnXiwm2DXb429T8e613o1kdJRNnoouJ0XLrActQwNjPMvKBatO+MGcecT4RgagdqxCtsMRcIHAetKHX7Lu76BpHJJrZ8qtfcldmueNBKbkjdb+6UpM5Lek8Uyayf6xoUJUdEoTmksFVP5vn3R5E+C1SAya0zPIh0taUZ20kB2C32qk175aUS6W1NUA2zvkmx4Y4j7LRIghZGTeSdMzzVVzYGo/CaTy1Ih0CnydAlZg4HZaYp6bOH9WXqTUodTQbKmP4U4IMl/8YH2CamZL2jcrJ7PiYVpr6CAuGbWWcQyWsrzfmdKhlZ9dhKoHTv5GJIPXryuaxN7ws8BsBhaW1SfNqh7Iarcn2afD60MFTxYronh2NrMyG2WgfpRNS62KxSv7klMKqc4vRxzCf81OfNGdOOlGgFRogh+/OhnWyECwxyNZqyxBNmk5hC2zxVMD1GIu7xM3Kvb4Ro/eqXlIW61c6RHRnnbcX7Y8Iqhx4ohXmso5Lsjc5hzup5hJnMQyn2eWPUQ9HVRu/KEboVzfMLoGxm6XKUrdevuLpeFRiHAu6wM+ebxAqgdZx87tT/4a/2gbBUMUyulB0/tbif3ZUzcEC43bZt3Xvn1uOI74vtAoaaHkK9kHezvn1Bv0+3T8tfutEx036NhtMeNVe3Vbsai6vSk7DkierKfwy1+h9D1VhSfXtV8LU6K5HGQDYCcjVfBY+eiW3G7aCE3d7UP73rNky19wriQM6Rn8Rk/+E3CS27nb+3RGp6BzPhC4z2fKlo9XWEzGEWvFowENxRF5qd3YYNZA57ii8+mkSKyze4spgLHgNpxH0+SDtAzVRHndFRz/Ze/PnK+bM4UNhN1aM9068Y0WjZOc1lDZfKOg4pkERJdE7aVg6m6Q70/xMPAcB3gbXjSeDE/caNp81j15lv860fRxUyrFzvL/gxGeoyKXwd5PVfQo5sdrXFGN2EvWz08RNff4jgzHXSRU+JaklQgM2KmEpzV+fc1fOhkjP8MHj9UJ5LWpRMeedngTbMjinyieyILAbVDKaHaEFUFN+xytMh+6nSZH1n52ZO5oewNUDsexdBQkZ+r195kwrfVxNN5+wHGANjNHSvWAr0D0nKN0y7SCsycDAgj4zh236+LQwXe7hT7oTTGMs0A8+lmAnvdqi+6OKunTMrgqHxYP/HEvTSSLinKL5BnbqaG8y/3qS6GinGUPylQVuWvRfoylmmps4K1upQeFLnmXXzODoLiMrJeml91QUXIwegOXJUav6tLOOvUgH3V8/3elTNFFmq0zxxjEH68u5UGi4QPfV45Ycq5qe6z5PnMuAtQO/76y1Ww9bNdJ/GFUL0FxGbH/A8riwr7SbG3DRmxyTElEicJOlontww8VsiQHNfE5pFyE9RkuiOHHDIhX3M0uK37Uj5+HOHlGBe6uc7g6y6qJ8baUNN/0SSyZrKybrePhzEmI7b6M1FxATN4hDiKy90pSSMK3Zqk4YhiOr31kQsHV08K5+oygGuEVj4CDyV/cXCHPi2MGpZze281cFLxU+rD/KT/ogVih4x/+GjpRgYmfivkA+agARy3NFA7gTk/XGArf7dzBgGeY+eakvagAFZd8BScRzYKQos6ySAUxOkRc2UmUoHRinmyy/cipxQYduncifN2GO1qvqJbR4S4NL8Fl0yjEUwxp5bc9P0wq++fMIuyOBJV67J20Jk6xcAy8Ws3OeW90dfr4xbNWNS35FbnrVszDQ3K0WqGsXlOLnzEoor2A7Ns2cQmOSGRDUw7rheRDkIi5eU7eBH0noIC2pw8JSwD0BrrIoIHbop373CImmE7GLiB2gn9Brhb/V/YKjn2fI9v5zBxZIy8Kg9bY2TK4hbdyKK2uH79wJ/t9HT3RNdrl3YH/jpiJL6RZqPsXguOIt9Q/j0HTBm/E/vlnn667fZwSTF5YWb3vT55TOVGdMgyTbBVw7nhuc2O3CvGzAKRiUwshIw474tKgpctCJ++YTVsLMsZLkWyQhwbcHrwVJr6qNikjP6cPD3JeTP0Lk0X6rC5CdElhEcB9VEY60kjMCvRK8+1DjxD6CzFs7l9SxSonchnzkjtdpLPP4KCQbaOjOu8JUWrPLP0kW8klLDnux/iLK7/eKw1fXOQclSpIQQGe70/oqFBowvz2iJ3lNZJV/e9j9IUQZXdFwwBrY8vNoTTUdSRNSvc6bbqbXRw6vzEoro6PvZv5/MF8JetXXlV4tMcFW3DZRRircOz/VzgrO3N8m6L7bluXlVGYms37sLMYhYyXC1yfkp52J3rdqL44dljuI+nt1SDWV87WMSUDUgXcse8vsdChdjQBWpHMVF17zsOcZCj8FvlnVOUYhTAfYsY1yPVLXDBKxxAOEIwfhx/3FQaf3uO1XS9xSetYybHd0kR/x3vm89ro2KSbNt0ZhpJyA+iuZeZdKGGCkQLSQXF42TzTAqYn6L7lHXJdQ0Ztig43Ofeefwwy/Qo9xcZvcidDFP5CUANxzw3JSQw1AgSZeIRMr6+C0HS/5LONAp/ZMieibhhU7EQ5TT0iSeZXpDwsSamn6XGU28rnZoMudtsYhyKPqsBlN9XENa53B6ZT0t3oRiSV/reCohHMjYW29VBbSEkQo6cEoRVb/h9cOKHm5kR6zUyyHuxBOW2qG41HS5nWLB+cjGGjX+VeMbzonAuofVusntSnMd4AXtqDtyNiWbtvfv3mtRBLMzy9Q/jLCVlyb4m0AE8PaHCR5+2k7kwSRDXtKLyPcynZt0iiRTViPEg+trI7v0kBdwohokkvrNKjgwbyXWcftXeSzuassZEisu5qWDAUXChMokUJSdtnAHld9Swj863mWLzrBxV0Z7fo9dQAoxEFvBLyXvb98CbV5Avw+l+enq9ZfjR2WPAZigSc9kjcTyrES940KZB6AlHoY2URVmv6sDY/onyicKNmELc/cXeq8QSiG3K0ePq9sZlE5PWGauoFX+iU8YCacM9G31+MciM5gYO5ltXq5xs7dVA4Tbu/kmmGmXhF5ar+6V+Gw470aW3Sfao/OGnc1bbVZkf3/suRyhz1PczZjr0y5W7yaIrhvth8hT8AOX35v4P3fjorRF9OCX6WsyQF3PUqY9LYTCXopV6Qy/GqO4Yv0ZASKWhHh480WVTacVf7RUEbkXo6HA7X7H6K7Hnb7y5hlbcYMws7xI16CCvKibyv6LqyiIxrMQTvQ6Xq4zNj3wsYXCZpmfDcLul886U0Ldzm6r5+eqUp6ZOp1VhPjuSwoOV5Ros+HDTW9R5t/31nJnJU5OID6mcTne+8iLn7rQDLztlZL8R817oSHu+bp1vG3bHgluc4DEov48iFM9bFUZfZu5UdfHY2gc1xkwq+J4rP/lqLAXODdE2nV9JX2g1qruwm6tTyD/0mVy+QzSo9+9ZjNNueQwgdJh2Vt/oHocaa6Jrd10tkJ3E9PNHinTTrhnTal/9WOST21hbiX38ssDWoholKE5GkqMZOewAw8zJg/fkiF5pOU0HdnK3XMAePAtSx4IWhVNA8JalgIcVzVozDe+mvxWf7yfzJGHgy7UVZU5lr723YwmBJKQXNlDHmZGboPzOwqVFGZ9b/EXek13+Jen8Dbhv4Ss2NSLBqyRJejqtTfJPd2xmWJlyEktYcI3Vn0qF9O6x1dwZML3c5iLC18e2xeH6b0fhXPMdhg5215kDuM/Iw7facE++yBFH6Wy8Ve2iQA2NQokYgZoPIXcdHK5EG/y6wJouBV0opWmpk5N0CahptqZJvdFEKWXOouafyISa8oNThC69c6b6ol+5ua+nmjJWH3q9lc7LnGqjh6Y90QmHy/dzxqnEjw6U3ytm4xamFqx+5sIY2krf3fGviFwlJ9I6CdVMvdaIPbH0ktkVuY9KdAidnwugM9/WE6inP/EzZ0+m/+jcjzpHY6nqdRBVbYqicNkh1G9aDPUWTjUe/HqokIPDK+284qP3ilMtR06ilUfVdLONm5eqMouGyMLPhXo5f++rYb2gtwkJ+uI6O7Zvgo8EImYZXWa/i9DbRQW5paHC7euGwlNIBERTejSupyNsEov1UxJval4sjGUQYn57RXZuCsrviUWv9re2p2nYjeGPAmD3uyRWaYtXEmcIKsqSLpZa0Xa33Nkkp4/fsHtQxX4zEx6t5K3aStCFf21dVFgC8FMbZSrSqpZ8eZF6lrVL8xnyQ0jm7Xl7ww0h1vTrIydie2sBNMTCDawOTim+IbkZfBS7hzURgzxA7c57SOc6Dqe+JJJ5Cw558g2EH/B607TgS6PufYxUVfWzO9WbyxA4xv7cBQVE+srmHPs+YHJ3DKNyV2ipkjeRzOIehbGg/F4yjMcu9HZHqCZQYIOQWUapN6/8AtVd0gbf/Mrb+/TYpxVli4md70J+h3Fn6LRiaZGcAj+x7kcbvc2I9Jvsz/N6xmtUS2uBB0gMq2zfAnfLzwnjTU9scVXpdJDxqeY5XLbDdwa8SKx36md0oN8WD66VmyvonnY2le5cMQTK6ZyF239KrVOD2K3Y59SCWiGr0VSQNfLJ04P4kZbFbQHgzOYuQ8zYb1eS5aB8j0Y90MD6hde8fLQoKM/nHpTfD7kuvgvS74QeJKv7WfUP4vILlXJpPg1KcQrUB1+cB5tDP134p1FB/uz+2EQpsJV4Gm1U+FZZCWd/JV2nGW+4ZgLZwa8+DnWHTofLg5w/dRZsgZnF6bYJysdCvs++gOcDNDz0Y5wS1ND5x5lEK6OPjw8fPkJqoLRJRdt2g5XUvRn2GQ22sddDgSqyH9NH9yLOMAKrFRQnq1TL33h6+eNa8Xzcsvtce6OEph837HoEZgRhbTiH785LbtEKlN8xiTVb+9c+BYRbVaT1r5lESBYPutn3s/f7PCBHQhT2RZwjN+lNVq6rLMoqqCGH+3g80BVcoq0W+f4kcWHDvT6I6ZLPhh1Vb3pY5znzZ47jIquXZLe3mPk4OJUXjOPNfPxCAEGAVJA7yDm29TT1+hw2bGdhGPoMT/1lFP4s+Z58wlvtmTz5xkqvHyS9bymc7jvm+d0/jTnl2PAY+t6+HtWK+PbSRgdW9zZ7xFMSppqTHWW98I3aVN+YPw0ov6PTjJxerbvkzBL+DEmOXU56sXtWnHtICoG8RWTpq3iyceaGxEK3pYacpR7AMDqmWs9lC/z4qMNXB/VhiLcH2dNoQ3ZpgXKiLfE1rroj7Q5dHIPTmlK5xrS5msrbaayAUvkEBEr07968UUcR/UTIaThZ9RUbszqky1RC0xYuAHAGxNyx9pm8iWFIU5EvnM5RL8439ZmOxA3KN8XisqSXtvTLLjRlHBltSkhOHej8xWSuQ5WiugjeKavggfJ7Wz9cOLosK2a4vpSWL6aJ8vsaFuGPusxfQyMtEXGDGS1150q2s7kxh0ScViEtUZKal4w+NQwTTOGzw3yw7mM2w/B01jpEM1zLc4uBwpIpDe2qRLs5wOo5VhWW8LalDdwWKfOSmzy47BZ4pwkmSBumP9P1dreuXlg6Ij3XhDlJoLfjo1KnVA9zWuTrb9rfgm5cPq8tYB6DRdsJDTJCSy1gckMcf77b/dCQgmIaQKan39eUjBuQTOPgmHAJyu8fr86Ft40ZzzaZNwL4elYu+hxsBmprt3zdGuZyD7uNj+ikpgeN9UZlrvNh0iQae768vckLjXrvk0/MOfzhobx7Js+7HA3OnOAceuTItbrjh6KC3YzC/dzoC//M4SjsYNPhpfpNrh52P431iTbFu9sipYbzElXA7Xafk04OTPhOvrQk1gIBEl2tnTnqC4JPtZSfnJuD3kMuuQl+uXB3b9iBCbnz+gxjdkvMMYbUZ1RnEUM8Rn9XJpQ9HgXULsAP+N/sJOvG3vWupG+reVMs6mxarrn1Q+oypCxm/lxhIW7KGKwPfKK7Ko+O6VXj4b+/uErYhcWhvo5YgvjSI0gPCQMQ0SmUHuygMxy2K+nM/fzt8htYI2rCSnNYjmBROfvVU+GH+2XyN9ZtzlWSqpYp/SgjlZlf/X1D4PBDVZxn2iWFAYLQKADAW4xf97ADSVAB0OeB/7mHLZxCZiPa/lg4rPtjSLV2G/tVFgltG0sAk7xCnMqM7CaYf2MrWHBZwrp0uIaS8GhBa7ENq7ZrNJTita3nKQr7wUBeIr1NzrAWZMba0RMbmjCFIMkNuhUaa+MijRiXxqhVvlCvuPdsdbn0vPwlXgVB535eWo4GIo8k7pWrhOnySuiwa4N4SyycpOvoxpl++rk01QnGHSi/v1pXUR268iq6CFkb/6qUUu2Bb8WyHCdhcAw9eDjXWojER6GBrHAXLn9jmdGmlmwoZpY2wBZLLFOLrvztixS7dqMTd0M8XWf2z267dVrlr8imMEdp+ad9Hvd13evfTBVUrD8IYHvnM2UPTl7MlJVrq9URlFmQw2jRWy4Pc7FnROIZbF4ywAfiTuV+1++uN+1ajomPZT6fS6RjFsTGPk2XVTgReCH8Ezk3d/tz9CGSFdNY8us1RO0M6DHQPgHqICe9VrOjk/9I4aVD2wHPns24f7zdo4YU3OP0q0TyadEXWLG9gJNI78Zl+C0s9kkEUuynVSr8UU7N3NCfoar70gpCKN+6AronspGTwli7gmneWFMxT3e54m05vxUvlEoU9wKv9ZOU1qq986rfP5GdbiAX/UCnx9UndCPMHRMo22rkrsDZr+vAg9QgwCXuVd/XzSXu+TItviZNIEtTUmh3Tb6rv9lHj+zcdb4qX5vo1Hgg9U6pYG76ABGonUX4f9XvoOOcwyxEBnlhNSbxpQH9NzLwclv627w1l7PQBqqVQGtb97jhQBUGrVL0LwNvBwRlqi4/Z5W871y95NqsqfcUOkWqg+eme2cn3TjpXR9F1h3cXWLpM7X45fsSc49qUlD265lcahOh3F2qn4FxjG9/Bn9p2f36c8NIehXY76wcwH5/j+/3/3cGz5eH1Doq6DzPs+WRIeIR/IRSOkvFlkr4JRoWEFORy9His8p4R0KdVCfgJn4OrxoJphDUjgKNMAJAzPB1TsAdvZ+XaimYbYFmIbhToPAJI7ohKDg2krX3IfA4LQjxnt3bRh7KTrIItY0PdAx0c+sEamczAmqPIfv/rf1/MM8AKBIALF3nf04RLMPQRaQdA6On+zpZfkamuVKpfm9xN+p4kTDXGR5HwrjIDHscMEl6mziJ6MLxw6693dXEmMdF7FNrVqFcElA7uxVQeyLdP1X7f5nDb7UyBUMFFez5RIytRNoBGF6Pld5jJdxqg3akN69Hinc8A482BPXwNdXAq/0uPyf55nzGZUwkng4EaucAeWQG268eeZKNChr9uUdaSBcIWyTLwbg/PRYmABDq697dQmXpbU5fWpmH489My35kCc3adxTCr7QvWcAaOfThc2tCAhwVFB7vFvrmfdTlf7tMOL7+gJuS9RIrhKXHDVt44GW82VbwJMxygk0Lnzg3+tKZFguj2niXtrjHLa9xRhGVacyaJxPXnZR3GdIp3+vqj1TzfBZpR4yq1jQ+Xi068KD8Xkl5FcOYu+ZHtdQoBM86CvYKXxe/7zszC2eligYtU9tKJAJucOiTExauIN/ZjMfBK/27ZO1HuToTDsqpaGoalJG75AoYvFxEdgkRPrveJbpZjKIu39P07jpsLzPxmeaMKMPCrA9qlt2QU1Re5VDcXzzY+/EC1W3i6VMl5yNhOjIv0/Oht0riUe/7yw6+bqBSdXuoGLyyInUwlnokfXfrSNpSBqk0HPam1u79NiwKwjfsuvkv44wfclCCQfm9mEZhW1DFHq7YwMWHTtscH3UjP9ZiUm1/jfhVKJiOq+0j3VoECoXYeUfc3Hn/6qbVTBiai2NCdRDb+91+JVRA/x46xEue0t0ZIm+M/exR3hBSMVdBCtzjca1bW5ooNXorjRF3tbdzWI63BO82LkmMEV52h3AEXWN8XvTp5Ck1//JdzawN27D1nRzNuEtFTuLWVDbFYvPa8LditT7fvT41T6lmUzC3OxW5rBoUC87v30z2LNb9BTXZL5eB2rlN/4pOf7pwHHBxeJkX87N8Rm4KUoOZxu0lvEv3rDvR2aQg6kdDPl6COXY5o3mGK2zYICTZjUpGdWlJmXKrJZoPmj+Qv66tu8odcNnQtaLKBgmFlJ6VdiDaAvudRxzY73l8/9u1+ny1NBqigmLFc8sMEUelY3wChNyMYHJGfCCN9GIiBcOBgbQKJyRvEFd0357A1dGc3xxt4guohIH0K6A+TEU8/8aJFd49Umb58U3vG21NsL420beKh2TfECByektfE68DtfNaArWXiP0VPvPcKtOFnztMngvIYVy6WN/0ZG+dw4eztC+WeuEkoeJAi1tu7jabiYVBaE7qpthOhphTffSTT9J++Qqknc8WqL1a7i/xyKdf6zMTiAoq0vNJ5INsEizNpVJ+ph46RCo9CKBAVw8LTth6Ncz9KOmRCi2tPUqKHsKS2RgA1M4P8sgmtV88Et4ImCOBQz/3yBKgR9r8h0cC4I46uD6NZqusWmTd+zqJQ1ISw4P3IlThpD/NDsLfWAWssYiNLPB/Nd30ExyJqSZkxFccDdgn9BEO84x8N7VgV+21fhJZLaTXkC+VnhpbY4bgHums2IHGtzla1acb8rha0tIE//Imn2dqEHwyncQXvR8aOfEQ6mHEpzi64cusDQPFFSFo/11DCgnLvZFq3KITRXFoaWUDEqYdISfJoXgXbZbyAIFAf/FLauOKWLwJL7124MfFImJ/kbsYMd4qqrV77qb0qRvonmTXvmjPVl2ZTJOaZViGCm6dlzOjTHJ9/HGWDHbiYE58ehNzry1/Njpmi4wYTeVIyHf2zS9R/wz0ZZ4ibeqCEAiVBSTeczbgwVarStSL9m4H6ty8xxXkF0s1Wflx5hRAkWphzI/OvX/EpvFD3Ks/rTU7S9+YlP7cArT/vhQ/W7XNaKfd5SvJRTkFbVs3T9UNzRz76qLKH7kX3VMNynXBhPdKK+Wp4uEeaj8h4i04Peama6gsg3fIwWTImouXa7OsRVlxHL/elH/zFbhl/OiQQADBQEyhOzanDiI8RGN+RiD9gJYJbO4EBvkg8r2joRY9pGDdR08F/CJV++WKJZG2pbtOsOYoRLk1oo5NLObOd7Jh5KoZamzqgSVslwkXeOgl9ma3UHz7G6qMrh0yhqGGUFXcaCFA7Uypf1Gn/0+OZpbOkRmWotqLuOZD1I7NaAJLG7oyv2GhYrOeIGC/M4sB+71T53+5Vp8vFmpQqjz5JVUOiWP+m0UOlxwNymfndOXh0doV94AL8Ggxy8GPzdv3uuRNlkBhhhTsitXZE8AgRGR+d0Jaw7RcQGDzxaVKdRhJQrtUJGusjkVAp52ibYLoOAPlGRYdoPYBk3+SzzyzRXjEXxLkDsgWwVIfS2Xis7w3+/IOcZdgYEns7mroYdDuAH1gkUECOLKSdRGjKGK1OUSq5GB2dQcfwKC43k0M/zxSiHr7EpTfdYHax2z+WR75vCASwOgIrMrzGez9uyeqqMlDesraN8Xce/LCpdSisbxIFwjgC8osvNS5nND+Oh4x97iJW/1+7P3gbLERU3DekhIov4M8ctblV4+cBOZI4Es998jjXz0SAgybqrfxQEQCIUgyC6CqXLmmZlkoqcJ20l2dTsR1x0w5uvuFI6z7DZE9YcbCC9PYsfE7vC7sXbQBm3kZB8ye8PXVc8ZNNqdzRgO6vNgwCpG4Vnr6bI+TkOlD+NJAxJvTkRBpK2w24oeOYczbK48K+0pHp1vCz5g8AR+VE8U9yVQWGUD77xI3AsTJ7p8JxsVwGgQHJjequb/4qNNjUXHvtYR6FLBcrA1l6JX4vfHErRWwDsn/jlFIkWcsAonhwUQzblJplI9JxUu+Fftpv+NIkkzEgSZepsAegWbzh8SGaB2FCd+sVCrHcSz9pipkPB9PPrRH7RjTtWmq5zHH3doBz0YToSFtWLHH1oczpj6RjFdDeYuaMT6vkTwEFMSYw+7ifFrjx8ZKpM0zzRwQdT7wyB7ZZEGHX66BkfjV4xsbgfbfjYS17M3Bwjz5rP11OqrK+Y4waqrR1AlEwGvAwfJFCwPcUpqrJQdXGkaO8x4qPxC1hoveqz68cf7ojkKtKa58IHst7GrQKGLEQL0j8f7+cWAhSLPr4HMcZHH5ZOtKnzgZ3Yr/+YWjoDYjQ3BZVkvXkRAWUeR5ByQt+9TJUixhC21xl+fQWHtd+OgyILHjy/SbUPs4L9RwlYjZ8lIYNUgU6GPLo7R0e7oT8N13gjAOrpUG4806uwWSYhBA7Zz/lz0Srl0ABd0CPBZLlvPzpJBx+MewcmQukzmIE3TUfGC/c8kB+33Z5x+0Vp8vmhRgnASmi2eLJhPpuVeKvJ0mG6hzmfNbiOXTM9/KQmZtg2SDXu7HgTCiq3xLkg+OcJPiJjcmuibZ66p1Wpwtpfi5we9bbwLij7mVCk/QZ21uc6D2zaB/fhZ7bpd+z1NkJv3vdllM1PTYv/M2yGG+7TzACG/O9e3Dt6AITjwK7feIF8kSF/2ZmaLjg/3Vq9A2ZYPcoPzuDNS+F/lX5chf5vFbeeqAaRJYo+eTYfx355RFfeFuL1mx8aIGYtNUB16a3XmORGFcRgasowaUI3lBHnka/4tHIooCcyRw0GflTmX7g0cqqdXPrunvjbuAId0lKjohvx14NUvWt4iofTZNtK53rX8w1klFtn5aCK+DG3GBJRGdy9hG27aiCg2ZVVKhQq6ujkUiKWn8VL1Rt/etH7MTo6Wp+Ikfi1I5rbz1fBRmXoSNtK/FXygaE9mTfUr9DfSVO08g9vrCV3rOw2G0btV9JdD+ux48XFBuPRrto979ejJxScw5/4QHMlPxA+2eXrr8UYFxpNI1d3jfu/sBXlUZ0bgZ2g15qFH4ltmyQO+CrwqdL5vvAhO4MfPB6qPj2/dNWO9DYmFZfq5g6Lq+TJHiDcFzUfhM1p3N3VwfnSJ+SrssEvRuu/UB0k1mcCd9+8fHurd0080f4rwd31F1XhfSvEqkSQjkHcSge2kypyT0VGrx/kue5Qtkgi+FPV+OKgNoEgVwm5XQIXyHZ1z7lEH771bKfg0vl4TkSu5k6tioEE6dfJeJSdpuZJWcoTsVrj5TaRRAZsevXYmywn+hhefsCE14q7TWzK/uL7d6qTJtrusO1heaIaskmIh6pFps4CBwbiiN7/A24DEzpQi9N93HhjD0Wz10rwFBWZvFfDDUVyJ3izUWmdkFIfGgAbUbyeLXhyuGx/vM2JqwjX7WSbxL79wg+cFvVyvb63+0vk2WQ83Qb7n/hrih8vBaq41I+AoXBaOhLvtKMzgCHLT/XvN/2CP/5hHm4A7af1cB9vtN2j90rT5fOnDAVAnMGM+dUuUXpwxJLaQBUMS5ptbR1qq0YyetfEcbHbZXXB0xGnO2aH6nXH50gO4CK1kg9eYsIJdhVpHYxZzbGreAAMS/O6EAwAC5f6nPPLfLw+fpMtPx3+0ScarTSgm5tbRHZzfiWiHW8ajAj1006vXYBH0W4yKC/byXASi/WwO1Q5f8NdqfF4QSmCqBVXmu3PnfvVGDGtHVACw+pp4Ay75UHeuodU9s4VXGPfWx/hJJzW0EiwOvqysovwM9Egyp5lePrAbmSODgzz3S4485cjHiQERaIyasFUArC5ir6rMNI7LHJtTLYq2odT72GaY8TsEctezIFo/G63p39N0j0Ug0d0umNsjnrkBubYXKbQfw6Oxcfi3FSd2GRFr64ay31rTj8kS2xd34B00kNETfbOlxAY9N7lBTlBcJwV1grrgnB2Lqk+cA112siqmYAYifQejofzUJg0bbf/yBh0w94xYCXxBva4n4uEp8fEyTmHn7ELaYKdfHojz1HSl/cGqvBbmv09PjZSYP/ScnEbrjJqdj1pC47ldouCy+hHiWlCW36YRDwvBvCjsjqaMHVFNJ5HCN2XOESBFv5mt5USpY2K9i6GCaiLegTT+YvzFVbkgT7zbI1mFINTXwbaR27w0TiFPkEUXpzPesPTOEQ5wUqqW4DlnPDzTuFcouk6pmiEjSllNdreY/eJQH8TNjakW0ggMiH37e/MB9F33OnhPXOAybKFZGg8qztXmjIC+5kwjhZ+LgeQAuYV/SKPwQdrWxl6p3UOITrnDOsbl26+LnkVGdamaZUbBNfpPDi+8G4T1Gv5r2uqpW2pMDggVyyWqAXCk2Ks+CACrzO9GutIutm/IV38rHW8UVsgJZeQsT6Rk3Nxwn9QZAP/HqtlK7vhCxachnt11jEg/PN9j3rlMwba3noelPDnTS2nxQ6U0BeWxpFHYx74Da2aP/b3kkRJvJ0YNbhsxQohtCXyxtA/INSSgq1DAFkzgHHSGBPevOShxTmJBS7XvQ/rsasN8xW/7Ba/X54vEG5klgynjukgm/uGQlHkprOXAJQQSHGHpoE4w7Wfh5Tam/89ChRUB4V8nrAOVp7WKoSZDokWfDUnEImXkPeUQTDMoznMZA7fg9/1yfeWaKiPq/ZMjafzdFPIjx5IGQMqwD0XcWgmM2rpYUcoz8ureL6j9jP/vF9izNwp3i+KyPygnhDhLz2L40AWVgLlOgdtKRf7ZHPi9EIjA5AqvxfAr1/+6O6hllSG7x/SKnmpf07T9cKqRhXuiSmDESbqjmnIuYgm90F/VtmHTThr9RBuV3kEfSTP/ikchkwBwJfInnHtnyi0eC4fzwTyPOZoKU9giFjfuet5tzCAUPbcE3UryzSgj9aCCkTNj93gmpHg7UCqxDVNxVqa3RYMnob2yM6CwoHky5BNtT7qrjT4Xee7RVv8xSiPnYYKpp/Cb06RhOxLQfK9O+fetBUnOQXWWMHBaJ16zpPLgA9WP4njCLSFfPpV1c8PGGGYifwbLmvQ4ujR2++1A6yzLLtSfCXY9h9omXK67ZcKFAO2URfoCg1SDuBtBLzeepAnYZSEvOXZr9sLdISHv9AvXKgi1xGuX2x0FZLL8DDtG72kjPtRZk1HS0rL4f4aqR/B981aHtjDATvhrgnHyBOc8wZwsVteoLBb8K2thw1iUJTUae3Y/Z/KybRHRDuDWs44+qkJIP59J5SuJ6pva9OPMOIcoB2uSONCdgc8uq/35J3jkQVuSF40/msaMuED9DBRc4BFtd6N/Sdq+i/WH3PvRr3/isikZ0mLcv1qGHSiAVZ/CZNitSPfw5aiPx/FOf6puM4yvPlW/X68vklrX3lBCdr+6TY7QOZYwWmr9YeE0tCYENvfiAw2I6YxZUOfBqLpjCiDYn+0SfbaeI17QZMLxUOdrJb6Ycb563vCYSNKuhDq+0W3Nnu76sHv6ot1M6M2D8tn0v+V6FgjaMiQRQcfHSYqrbLVIzlFrzSHenKqeCnUd3AlkDUgeone/Fv3U6lJSZDkf1FiQCbeXMRaEsY/b9qk55HJ4K6otFB2RqlDnCmLO47pQWycxv4HnEVvsFYLD1n3yydsj0+afjDY28GwKbSqJY9m1pP3iW04l4uAnwCLOLphLisUp0KoZnvbcsL4BxqsIUdlcgjLmHz5V5qnfaOngA8+JnlunzwfiAeG1EY6ozY+dJNz+llyKNGBqy0PjIzLxjFZewDc0cwqvcZHHnLAXBiiw2mBXKV1cEpU53D9p/pwP2O/PSf3OtPl9ye8CECEwPz73v2394X+mprwVYw/EBJdQHHVYs4/kIG+FEWhZqWxHlXX8hDanUs2rqGcRMi5oebQyekgCegrgQXXo85FPtwQa3kUnLgsey+o66Y76A3GwqW4ilXn6q8NDucfHeo3K7pCBDAbkvpi4gnxFQB2rn2vxH+8xzVxz7JSre/OaK4yGCzCl3OtfDjyoRP9xMABdMyplFJjZqcum7QkHYAYaPcT8sFQ6iisU0EF7EarjFbuZ9WwXUpCRru5RlMkMRP8DTgPK7N1C74P5f+1n7v8zwN2+DAeXKvV9y5d1vztlrumTY9dH6bkRmBmmVJu7Omy+Pehvm82/fXwVqlzj/1SPjgTkSONhzj1z71SOx1XZXi/ABP/SIzx6Jr9+6JJ6TURx9F/XO5mDjdH8Hlk4kOcgiuScH2OzzSFo0LB3qv+nmwIixvh0npOEcMvGmiT9Yr/zEdR79Mh8N+qkV7qMq28ix6Euru11qUsMwfno2TyTvOG3fR/8GXMSBHtxEnLryHNxe15/n12CaBMnvj4tbVEH8THl55rCMo57AVEscvPTupzSdeY+NAmZK6x9MdO6f377gnUwxzimAEXY2DiomFo3p/yp477a4kY5StnBrwUs+E3Ivcq5D4GLdm5E782WjlIhpLVUtSwF+Y0a5L3aFr/KuyNzg8tpJ6PW9o4px+JXlm2PJgnq7n5yzhJ/iansdke3WXXd/NiYQXphrkeV+0G80cfpGnF34RqG1JK67D7YNmsszSqg7n/l7ezVN72bQGeZQNZroQ4mlA9kt6Pt8aCubSdDXePLsF647r5LpwZ0VhT5rlyol4oANaeTxeiR6C+wpGFM3T/tFr1+rwxVjf+RHjuFikKV4xDWiuygXsQlOCToildv76e+Zw9K0ThxjLDb5anhPoO4pp7CbgAvfRf3YSPHyw/kQoQxYBwpMf7jzeBDNxlRQK7rIKeM308yW+5XDqckjlvZR/1MT+qbJF8gmW6UyBiGN117HhnO4MJEcPaP0koLtEirRb9zvtrq0dJm+YS6poo4GArWzev7LcqR4DN0t4We4EgvC61LTniP+hVLy17XsL2dHHhsuqKYHnM4SF2VH+MRleJGb1RnZpSRg6cD1lOtqDUzv22aHTUH773LAfpe//8fvRyLrAPMjMF08P3dD+B8eWsZfNyjn8j1G9NIJSr4RktKGRNWogvU9wOokwVqVG2K5ESpTEWxf5E5crYmAQ8vYsJLS42U65lrG0ehPn3cidCmZKCB+BvR5VR3yL/28CnJOZKFfzmzz/+acPWtEjl0QvUQV9gOwpFgG0KMkIhIH9OnRIYcRUUNz8j8XDQhb0F6bfWQoewfKwBzuQO06CH+9Rz4vkQcwWQLr9HwygiB/BEAATk8K2FstD/V6/WQJbQdfdUykHniNByG9TAbld5BHGv/KR6JCAXMkcMBf+MhfP2u/YJ3j8DtyIfvgXEDkG7YaWA5NZI0pfFp4z2x8qYjcjet7nVmnl8qK/bJlqSRjQjp4JQDivVr7KyekJyS8bS82uXmRdTUVv077QUq0d/640K7EEaKmVALrmek+hyYPKSWUFKJLxx9O42n3PikEXzYs9hcjBrFUoFdhcIuU5iQomqk07IP4mUhBhFdfD3AoFl9+uRKL+HBS9y1NUJCYbvX+GCC348WPHWl68yBtbI4CFok+yWFovbfz6if8CmQdYaEdvala7PZ4Zczi7SzketEMwIBs9qPapGfsz5h5lwf/k8rN8nbZEOh3PE0Wa07SabpeySOm4Xq3+563DMv72s2hbE6f2F9AZdKfJKZ94Nhu6Jxe79bkAods2BknpdyjsRAXX+KKyQU/laPYBzfboJ/gOFNfo4e+fMeU7pCV9r0NxM/gXFsySVC6IKWTF6o7N4pT1CkK8+ck1eODUZUnFFCEzhytHvcORxiveXKv3i0x0pp4s8VFpUvDOCGaTg4ETxpyYJDNr67HF43Zc+O/4460n1DVlYgMiV+0fF2GFCCCpMD+80E90oQKkSIjy/G9cPz+IrEGQyLuIEG6aQ7bzo2LPr9xYC13chF5DMfh595gw4YfdCM3fHqdipX0YKsjlLy50Ma8stAYTYjwDXY/NARTN3dnhrtTbBGn4BmB2nkc/upOn1z07O9HQ4cHFx8aiepJ494iZpQilvfRQfhO1PKIYjA16kmN+NnmondqkHsS15bv1XQytjBKj7Ld6wtYFA5BoXoBZm62o9Y20P47yCOt/v/zkX9+PF+AI8CcCUwXv1CT/+mRAoUiB7qMsZ+TnRFKXF6IdcIg353IPygowXV3tAUFfNIQsHlS58660sehTKv3tbbyYzJMI6x5spGaXNARsCMYYwP5O58DULvjP5eP/NP5/WaUFX+gJUHeUjKvjM8F+MS0VmK0s0q9qx7K+rPbgkE2uq9hu3smNaGxFLuRfh6U3x2B2j3+Gj7yV/G/FWcHmB6BFfoDJgmAAKsg8fWAwrKuFr/67G4uDxanBukAYPNzphBkrfE+3mMG5XeQR/r/ykeiuoJy5M4f+Mjn+5Hgee3rKA10IrS368J47uI/BhpfOuOORLC/dMtVylor0qDqWoyzPhBlS5VuUOZT7Pa0NMRiYrUderdGe3A4Whon+ZOEzenxWjsfaSqeZ9JwcD4CuV2JLfD2HWTJmw2f9W3rUTH+16+WaBvN7k0MVaNHiejYKDmxYnQjZXSriiZ3VTsdQPyMdqQMEUILb1jYcQlNbVy8CWJGhXKMyk1K79MHd2kcD2ocSwXKcnqI9JDOtRsRyFfGPvu5yRVsF8p8KtKGJ4WykFJXhpHcMZFQ/uP95dzOpI2diVUwcxvR9bzcuNPQYGoPdbXS8Qhn8DipR+RITmNrGiEQaS+VvgtviXFdCl7WW/EfkHxe6elSYjZmWvGeUkKkRosDyLOlhg1GzMUq3kZkqqBMVpnpkMO5H9FP8SmVon9xEkAvaG0mJwXx70GSiYb9G8UuY3lpI2xWyznos8nfYS5t8mjNTUP4tudxlQrLV6oZwtJuQthhvGJqRAgOY4xOE6E5VVbWoHeMJLszDSTgZHjMOl7jahjOn0c5CHjJ9LJ4+Zk4CRIKgWuf57c92X6t7yPoIk8prTaWE/fuRkdE9sKOfOxJ24Opx+D/gnK7FwI3KkIdOoX94Fygc7peT2tcB/fN5xo6tLYQK6KReGX2czU4v1+biFPIrWPmU7Xa95yGJttWoHbmf80npv84xp2O4PJydxIh/LtQaIKGJ+HYJdGXOw8d3Bx7TyARbPFgAILZV4dfWwY9KrAZyfQQws23tpmr1/nNQfvvII8M+V/zkb8fzxcNPzBHAtPFr5jkc4/swR714paa9beSfhVyNiDErMi3aiyG+FA+6vxyQQpyhTZtlh+LQDL+ohpJ22Gk1qAwLcCfLnSfGavyLN+ciR7Ez7gBtUf9JXzkn80S5JSoJH+EJYE+0/jYSWlH+qrCczBdmrb0m3O79HsNWZGojkKSaaJBK2lQfncBao//y/jIX5X/Vp83wBAJLNIfMEmg0af8yCe9qH2lmMmQhdHVJQPu+v2D1WdGk2i864FrUH4HeWTqr3wk6k9gjgSO+Xf4yH9jf9LUbUdhwHfTqSN3ZV8OX7KYGKS1waavZjuyUNPUpr64O4Twhc7Ez+B352hLT+kmUNlvHisIxL1yEp+Vf2N007xrbVIjbGPxI3YzzVAusLvFQXeiJYC1SuloEuL0NHaKHeENo+B3uoQsrZpxJitTsFpzsR0lviCiw4+nyQ+pIH7GRgrqhwPkgWxffntvHiHZVxbFB/UWbkmpg5cha00MgYmCZV/Jv4VjQdKu1KuJUExsovKN9gynapJc/Hi7XRr4jQQy8CP4DbJVKJHhbg69C7/myZVGZmPNlBt6VotvhVnSsJ8cvzC18ANBey1C91ay9Hs9nHA7nftKVxEapA4ixdDLJOkG75HzqcNk3l71rYYca/ho3oJUMbYT2wBTfHR7i6GfTe80fPzkbXp0tjPXXh13poeAW8TcUuuB+HeYN/6bqnFzmCuYoxI86usKETErvEXEMLXWpOQUbcSd537qccedzRVxRdIPnsWUy8V5LZQXsDYaq2nnQojxuk1H5H2I6ojoxsXkxcfYw/07XGkKmR6CpaaW+1iaUlfDJ8520vveokKYK8hUnqFgthKZHKMW0jumST74X5lHGHt5/XEKTBpMoOmmEeyqsspCpsi0xPZYyZX0QtITG6N4ZTW79xFQVEm0vrRcT1oteAt1UfGJveY+g34lAdTO5fGv8shBJ+uCD54oo3Bm/FOyJgKdAvLI2PtP79sqXt2Ma32YfrL/+PktJoOH8SKFrEdbjLFtovaDe5d/NkMJbjlyjRaIdeOWB/Z7zv+Wj/yP4/mqKQUGSWC8+HNQEmSSD0sHcS1rml98Rix0JwkBYFSvcV80twe5QzziXXmBNTPkB6aNM0G1z+CopZdKPQrNRmFafBJ/ATZL/waJE8Rh84A8svCfxUf+Pyf5m0fG/pGcBJpMJRE4AgCPI2g3BDpQ/OYdWAVKL84XHAXXek/dqNefK0D53RmoveKfxkf+XeG/VWcImCSBJfoDNQlUX5v/kvRTEuJXcsiLc7I9DZNr3mDrjvdZSFOhlg6gc/J8II+s/5WPRNcA5kjgoH+Xj8Qxoun6cfC2A3rLvUnOhhGjqJ3gvIDz0ltz8PAwNzk6E0ebSeR0w24aOVa6JC5aGjrJyMBui3u+cB+jhune1+fGiE2bLwbRg09PmeWD9PZhClUn63jQkTXZD42AIWzXI4LvQwqXFP5tc+GSR8elfHr+gYbsHz9wZmqJs51bnW0PxIH4GRXV0wo72VZ2LUE9ldUIsluIVvnoL3XLwZL9uRzkfYTu6Dfmo+mar7sNZZyVHjq+ag4shqT6FWdP9PV9uKjkwtAGALRpaOIWKfENW7UN+ky7sjKx1Pxe3NxzY0G8a0OnMTOfB8fhPNxFHFQcCwhbbFx5SRsylfIpkm8MqzDiyz00QX1gHZjmd9SOjApcu8lVzZPPMMX1iG4r+wxM1We8GM5FGIEEamovti6+nh4M1rTckhBC5Yv6wdaD9iMJfaVx4tHjTVe5cErVD7qFY9qNPliy8IcUfcxHE8TS/Uj2aqnAGjVH6P1nLI+61+PNCNsNNvxan87Lo+e+avEERyVA2/QcMJY4dedqXiT93J++6srXpTPz7p6yFpT28ImXQgo46bo7tl2XjNEh6N6/lKh4xLV+wtXf/1786szw4iyS54n98/6mR/y3Q9FpG9N+WCj95LwQwkjODcPv6gjgLIvrgSwBiZ/MWV9IkzrOSW6W2IV9ZWVKCbcAsT+C7v8ij7Rg2wyC1nqb8nGKW6fDQbbcaNpCeWlzatLQo0EDErCFNFd8I9xEshxQ4ig5GZB/IoNerGZ2ttKzaaWg6E5bHp0N2n8XB/Z72/+aj3y+WghBAfLn3wAjQd64jf3FWvHivY5KapGJR+ieDE/FZ3ald64BMW2paXVr2iZJNFUVWga4qmMeU0wv1TU+ug7npngx+sjgq7S4K5EvJwmoBlCDztkwg9if3r+Aj/zjREH+iA7+R1QS5DDzdgZhc/0I0qFPBI8/EGIZ4dmr2vYpmte5pmDRYG7OnXNB/s5iC9Q+8pfxkc/rwwMMkMAi/YGMBGpvokBJAqSVVhRh6Y5s1df1fi/HWMLrnEuK1hn2qY/zCBWc8QDld5BHTv3KR6L3A3MkcOi/zUeCzmvHSH18DW7hEVq3vdzVx+kaKVztaGVSWpzmGC/YdZKGhpWJVH4qq69dU8j7NCvStG7kLPmmp5/ycQCrefF9gUomPSwOVhJ+RgENxDq5IgajuYDxzqzLZmUS5vpDFWTibixnb3YjhCVE5j1AK1kcPrdwpPlYBD5OeFhzHXb5m8/bGBA/o1dB6VDhoVCJWUJNcOT7dkXXs/1kVXQlzeA6bYImJ4yFlfmQ0uV7FEHibH8os4g6m3KAASGS3LZZH8FnA160H1tEoVyZRoWFSFdVT7zNNWrnjUsTmmuPr3Nh+gW57ZRyI/oX9hYAtQsRIWTvBGLB5JyoLV7PeCCkuCleUP0sFmhfikFujKgdqDw9d+sK/JFEzvKmqSVMRi0xYNzl1VB5Io122NWwcFQytRnKilUS9cjYJ7IGdtvVt1cIIP7dVeMCWiLHlzSvYdw+aBvHSbHZZBHK5ocLeoY3auYtuwLHQh59CHL5D5+sV1zBysTxGGzH+Kf5Y2dMNIKtS9bdA5bbWhxMNOc2IXmVrytDi73Q3Q0WP9TOQc9HQYofvb88lIswDC72OiMGCxvbnguXY8mQBPc+0Wyxm+4P2xsZiU6gK52U+rK0F/m+dWzi2xJniCUnRjPOOGJRhpuCdkT0Rf805CLxd4Tdr08YYfGcwRx3C6RHzlsTfd2g/D798/1V7FKhv3YXmihSM23Uo1VSuvaivFzumAatQTKtI9c3FYsByxbXxB+NfqKo9mngjRmqHjQwAheorw/asTFV2518HPZoNF4btyKUfi863N0aXl9PGrhFz5A6GjKsJHZMwIiGfLnNVrF1ar4WS7/Qk/hmsfuKw7zfKkOGvAC6CLddvnPpHMn4sAZqzQQNuUBzO6bkaH05WAkvNtia80WsSs4CNiLka3tsP1bVV1fGhIu0ASTpVtWOGyD+XeOfs0rpscYLYnMo0ytfDXs364XVK4UpS1/QeNOmEWhh3IlDDsRwb/5QDI7sbeQWexhY6YCcLbF9gZU9CrjPuEJCZue5c0WV/vajMt2ZGcfGhIN5LSgRBm9l/IW1EWWhpBQvVp7YOIifoQGu1W//Pbbz+XKOBgZcYO75c2azTOCLnBxAdIZzwqARcYvq1Z5vdFKoTvhV/QCrr6RG6fyEfG7b9n7caNqB2JtbXLfVglNED23OkxajPFQXTlJLFU1KQHRJ5MMrWvKk7kI1r4+fwOdkGDFTbqCQU45TmoedxgSHq0H53Qaoff2vYjufO7vTn1CdvSEbTqVfhbzIldSR8kWfdqbr8DzKCE1rXN9uRXrGEY52ExdSFlgGWIRxrYHyO8jft/8itvPX0hUD0y+wfn+kO3tNPqF8ohEfVhs1lPwaSQdBzUk9kZa/vI13fzCu9qVFCbEJ083hd/4d7OhXthOTE5iBgUP/bbYTDFt9XQj9rocQj40V3z7VsYr1zJkwwQMta76vp1aAQdG4jlnzljROobPnSfsNR074V2PXVEyuCP/adRFyl+VaezfIr5dC0zojcqeP6FEdODSQ3jsUJuDYfTElegdYCTMFdhb0d8piWQ9qZ9RyrzU0+t5E60FJVx/PwHWH4Vp2C9nxcoLOe+D7GmBQvPKI8lOY3G4RQJpDgtM8Qki4vX1d4l6SNZEK54NTX2emdjqIZBVJZj3ZJrXo0Rj5tCYgnTfQ7XFT3oLUJnjHRyR1PKDRL6EsvQyobXEpEYE/z4AryoQqrKHuNrkb3EpuM8eth0jUsfOY0OSeyYqxe0O+sVK1y530M+HGvXzMtolmUDfGxsoEEtzcm8WotkTD3iNwR+28IwSFDHtM7WAawGWJ9E0mc7pl1vcQS0mYp0HhKqtYEZTfoR2/LyTznZsjJBdDo3Q59KA/3SGxybXFXhdDEi2+uiBq/DJVCSPd6Hj5cYdimJ6YjzCQSrsWnLoIytKRxrPuYs2P5A3ajv+83MqqHR3RSMIBTmlWm8s0/sQRLE/121ZHs4OvVzyPQ9qGlN4VX++tXMws93cKK3W/qWr356WM7mext95KNATtRJHSpo6aeCwxUb59YLM/L6ngshmQjzYv89NuoJ0s8Lk7vX6H88PzJFVLwbUh0TkU8RR0rVcBu782A4PtrmpXBw/zlZ26N/WlK/GfPmlZ8ecgxi8C0IiPYPbyBAUe9qmwwkwR8NkMtH4Ed7d75QrKbqqZTd4pEaPkcyphi1yLMtO19H0C8TPKwH6//Ieync/X4xMwDwPj0Z+DnUArpfMzNzUThiDahgwIq4ItED/1BrNNoLlP+I7OMkymZICYkMhWRcplvo/pXOd7g1yj/MT24VtiB0u1IiiLMYE88uGfzHb+12n95pEbfwJ59qxqBOmPNpO7rOOqAiwAeMxyfel3qiG6EwChMr9Z+cCWcIoLYnP7EJ15KFB+N0cBgEP+09nOX6qBiQdKv09/pDuB6beAooRJ+rpROD8GoWttWiBFmaYr+20bQu8bEoOhqvvp6UKM6mDlyo2a2N/5d3D4X9lOzAJgBga+wN9mOwEQYChUtS6IukIoRy9dunewyeN6Y0wG6t85+1tsvx7adTfOwjA4ImJniD7Qv9U7vPHvMzfVVlgN4O0tmD1FTeJ9rMbpksWVX23AIULe/k7qU3aoE71u1rk7mRgqZFJtrLbx/uyTaVRKpnO9vvgTu3zwwxy7hHbKhEsQk1I/c4DK5oMY6Hp66PcqCj5QIcTNXLYntuJD62zrkj98wIbnHRo4PDBdGpoyx5BxKhzijcrWwBMH9Qk5bcm8fI6SGmZQneT603dJ33R/V1LChICel+wMRIT5mfhJujj0LjI3vu90gXU0rffA9CzN7m1kD/QTAM/Mjm80hUBjnpQnOO8Dm/1dRf5XdQbIDBYTxuEo5RPGXR66lkqH0cqm9qpX7e5X7loRy++nRRe+sGwzCZ+chpw6t1N+a22ASYoi9e8Mx7y0BeX3+Syn5UtmzdLlguAjI1XKMf2SyOCrG/XIMWtq5c/EXatSxqOpOeK+CUHVET9kNh9Vbr6+XU48i7q95RDWzBfjwTSDX//MloMk0WwFzw2PoFaxtVvbwImV0acpeDLyRLI1TdL5CpoDDf3T3ZSxrplV7mlc7wV4LXpCy89PeD9KFFsbm08OLG/yHpninC0QqIbm8BZQIyKRUt5kfQwDmHOuH3FWf+ZuDVRHJttc2CVahV/l3q3GrM9gARCB+HeDf3anm8Of8ix5H38LKGjSWkptws3T4w/f1flBIsGB94DejNnXvsO/1h0R8KMdm358T1mQjIT5LqL0cCakRewlO+UWxr3l7ZizLJUsFDMrQhlvoA+y6f2blKnp3/gZoEeCo/132c7/1vF85dgD4yYwYvw5AFomUOhVk/hD5HWrKIesfowLALZA2BgpdXaDhUPnRbTP8it68zw4LJF31m4PLPGAs7JJPafltJW2FxUYu4OZIH7GEqgd5x/Odv6dOYEMElP1j7wn0GS2jnXxD/0QORuxrnPAEg/5EjCLFrxzqOdgLC9jM31fFlFFvxBuwmwcuZLiA+VILpB24r+E7Xxej0hghgQW5Q8kJ9DAjKzQyC+NMfYNsykAuCylGfxS4ljfResm6c30gzvHKn1Dv++rJGQG/s6/g1P+ynZiYQNzJHD4v812AvAUIqnQRn+q0/UuMg5+vKer14iyRSntW47qwfR10xkcZ4pFZwjG0RuPfmK5EWv5Rr9ee2Al6elz3OlVogBDytdsmzTI1j72PVqwXm4M4sWYRevLzlyOJq2Cw0Gqmv7DF2bMfpJluUaxkgf+LjVCplFNNbq9oS+HMaox4jdHzswVmSVA36PENSHyFSKFZbyxjKHe88XA+jkmBzN2F2QHnQaYk6CfYlW6CeL6uHTy5RNStvQNd5gkRqCxOtL5UukrPq33llBO8Ufxnqrnwgq1TYbOklYn2D1jOxTBHeyCi1WtUstHqslvnszGTaBSIStxl+mYp9UAJpPJMfVPk0Mj1OltS1sOPIU/Fz+ObGgbDkhov0fniSGSbPoS/Dln1ziwMgFry06MRmoTrQ/jizkc3lM6pEVvHFnxmqDc8c4cbgQoR+KNr3b4B71L9o4tOJ7PfzLpJ1ghR378ei1f3RJq5awSn4JurF3JpPDRj4c+68vJ66m6AywuWHNmztqzO+peqtdH4EWutp2LFw21bRSV2HHaDDs+GRjHXMcv5vPNWezLA2sJWegxvI6SDlAVTaTLlvO9zome1rxbPHbbjhFwn7rJaEP7d3DuDebpcvFYcOhJNJcGWiw6st7h4MpTVGobom8VhhO7xZpzaN6QYNz9nLk0LWF9aTRQHoPeuQri383+miTTVQq5NhFEzBQZl7jv9fITEqGmm/u3XGLacob1q4VbzxtlsHTRkAgiveqCxoqqAD6UgnyC3bmvg2XE4OsDjh7rNAIxJAe3dCQTga6ZW+37gbvCIH5GAdjvDP8otvPXBbkGDJHAfPE36M7fDHJDNtGo8WMwwicZZA6yIQcmnMToCa4AmShemQryyDze/Dm0d12rmEMb5TZga+v9fWT042uMSyKkXejHIH7GAaid4y9iO5/P7jer7Pkj4Al0mp6DjqAfMNlpM0gqMSJSItMBsfWfvmZj3NhiC60rE0hsbuT6JIPOawsCP2uD8/9lbOfzstwD0ySwNn9GdDpfO3NQwKiB1zX0o22d7jTg7nafx8OvLYv2kDqidwfXxHcF/s6/g4v9ynZivQflyPu/x3ZCgGHrkW8Q+6UQQ1W15TIdbQTsR0mgz6ms7W1BLyF652CrEiXn0uY/zahjCA0rr6jZdGVv9jR6pulBUiG1HEu8k02Y3Rl/ReFzQYSAveIhGmu9a8CU8bmfU+/dRvNVqNtJVClc8O4jnveIcGMyrKp2OZwPWbFPAHzj7u1EupEUM9Jb0HUhUCuVvux2FpIL66RZvMrBFoQTKWEdq1DsLgmoeJrTjwbY3sFL+35GjD98O5flPI73BrzgpyN+UBFCQe5sm2zsxh5dxMqFDTiqKZalCpe1848UE861PU0Tca7i/DwJFOmP3q5CrWFrHvh3RDAbIQispf4y2ivESvRQq53gyjPcVYZfo/rldfWo7AzkGbJqbgiKsfr3YJ24w0zLlIaQFHa0j/uMOxYHuYv2OQOkmY40OPHO4MHGxfFOCpFA2tGqicHFhdp1Qz59JPMLwyO8satUl/Qtz6Acwu4FP2sd5Hto/5a/vwPw9CNtayb/Wn4YuYLdKOaG9EYH+2lS+yab6eLl5He2Rpzo72fmTs6JopRWlx4bjR8X+zwnZ8RrGoKYQs8wPgVHvfcc+F43+PH2AxzPm/DQWbWty2iDvYNN/1CTIstN+siyHN6Ddawq5W6CuFNs+ap3WwFz7JoLyK7ICaFcUq6NX7aGjfG4QnN5XWk6FhR6IDwe0B1B/DvH/7DThW9kna83FwyI5uZ0TcGxzKTlbJuLNN1sCmXUY/O/qhXXRsu9iYx1EDAy/oSmSOYVeP9yBZeu9ppAzLUGgXsn0Ov4dUJyQbvgt7qk60YbY8FPHI3Be7ueCh8rniYWaWUeiAmooM/8FfhdNkK1gunnmm1DZFo6qvyFItPBbyHYXW86QPyMJLDfZf8BbOfz9aIETI/AYPE3sU6QOR5Av9OhhgGQw0T0v0vmhxq6HFqwik515N/5iIVSTZ1E2umpfTXu4ZMaelKOKICXUoAz3O/9+v39Yr+dMvvYAmoriJ+xB2pX+QvZzmcWicX2p2hnpWiXIWFhYYLbcbub43vhd0fxFsGFAGpo5JnXMESpQnTQhT0xKCB2nwPkkW/+MrbzeXVsgVkSWKI/4ToBtV9KkD6aLVy2hSQa3gEY3yOFerOLAWIc6L5MpUBTIq3Zm2b+zr+DG/zKdmLdAHMkcOi/x3aCYVNtQxwgnJW2ACJJL6sG+Uoq7ov9bpWttzdoHH3QfryYQ064XJeXeFiZjkIfqVbyG9PX2OK3FO5wX3VgmF2HFWY5K3FwLTeQIOrhtJbTZMQj0CqkWb0+20/TV6/C30ET3kr3WzygMLJqFmHSEVUe4FpK11camfmYiONzLd0NIQbKkdgZbtbcaCkOGb0oiXkISpiTmUE4vDGY4LxuZY4tKd/X7sp9EOHZ97BKElBQvw75mo2wxJVJ9fMm7EWfqhpMY2rw7OLRakFczvRsL5rtiH3Advi29YD9Cjce/GlTKwif9DPvom+d8zokfoBfrwE4tTizrLpw2EQFIQAbPm1QgCunHtaOrJo7xSYeFi7KK9v3cHR0MQg1z4EN5XtPvG6Rltj12vn88d1yUb/QdeqOPOLmnIcPbYWgWP2RIIh/r2ge+uowAujeKwt0NshXGSmN6kvt0ioYPvU0o5IYxlcWhm+YLE8coEx00YcVX5T3+aaEX1ay/1nZ/crmCD52sGqHdkIACUwsz7cehzFodKBQDrO5dTT/Eu+stjnJfwqaWOnLUVKIlBvYm96G2nO3V6mVUKKNFtM7ZzqXKtmxhO5tgLdPfYMm55A+ZkLkqCW4JAReFLpvYJYS1DnsUxhU1k9sVhg1BRYeEKEXG0vnXD+9Ev9Sd/Tm5/QnEP/+r/uOENKLbc7RaAWBE05ayRrCHvCyMBGKvWlov4jzC9wYrsKDiAj+EP9DqApBt+NHVUZBBSkxVhmuRWW18Goa6khQjuQVAPa7+f+c7Xy+TDqBuRGYJ/4mzQm0xgfa6MwHLRWw+DKTH6I30aVzcRBNhDGx20ednvW04nnVZnhhXqvuSqdb2BSjTW3NDnmfQ9lWZRx6KSmHxh4vRz7T0sj6HOtZSPmAtPO5AbXb/UvZTqy8P2M7AQcOUgm14oAvmGyJrnB22nN8rKVgJYvuUT5e6j1mAiSg/A7aj3T9C9jO5wVaBiZIYJX+DOec0hDh3nPScaLb831yAFi+GPH8jjWsuCdvEXrpmUOCzpxXs6ZD8xZ9C+F3/h3c51e2E8cKmCOBL/B32E68dR1iAzWAoz3K08U9dBTlauThHgH9ZsRy6QjWvM2JTIGIFOFpqGrpNDHPWOMsvvqQUtVFCSW/OC+UoX/+vWM+D0/1Q+W3Pv/c+kBJgZZ9qhNrEkg/W8O7A7GJQffJBWx2piqbkJYv8EJv5CkftFhC8NFPnGYZ5Ct4EDeowhzmdKzVQPz7K4JGWLoEjqGrQNFoB2sKz0NDlnDUlAyofpzemPcYep7BtIt7pZ8VPl0xu7+rM9jsVT4gSXY6EPWD6wzINqKZQtfNxnAhyoLmXy24gOTJCjzHE6BtDouKrbSA1IZ2I02KPM5i8OLXh7eHkJJxTD5n3CqVj8w0QM+zUYRDnJXWLLPKa2FU3qNwNvA0WlJXPBoP6aAw0ZOQgNoZQ8UjjhpD40vxGjGne2o63V7H4PEvuCmYBARJTWR/uAbx72c2CS+gWQr3LOs92VbFmb8cVHDg8FfZaukmurZU/eT7hHLKHx4qriRNIIFKGj/+gjLltGmyWUL2oGuESe/bazeEOSdFSzGz2QYLsA6vUkxPfEFZZX0v5XbKiWzmHT2qQa0fH7eJPQeoVN/3sLpOxhBWvbM/OujvxqUUPcgeb00wPEV4VRCnq5QjysKYRzYh2meDhLaj1RdbRMFsKB32xDdrHxVuTeC0mtxHQspickYLJtrDXq71870zPoh/R/1Dpzdw26QI+YzpXly+8av9tK1Cf/s09gltNU3lUzBjcZ1LBFkp7YYSxc3ez8YPndToDwvyePm8eBKPzerDkaF8KQ0DXHV52AtZeoNIuQhEX134l5ujIH37OW92VNWc0++TSmiItiApAZxYjZnH8kF0fU7LzuG9vNm6CzJiTIJM8F9Z3svU9eo2mtlaX1KFnvaPq2AmoDI5ze3uilzO8u9GyD/28GkrXR6B9iNZBIH9/u5/wXY+XyfMoPx487dpTq+ahLEOCSwW48APOjE04yUGDpEBYKzOKroviLxXtul8sCctt1wt0hkktm0v3k4KYTX8NFKpWCT7HDwRm/jE+XLvNNP+itu+tRSqYxzELbE6A7WH/8Vs5zODxMH8M7ATTEnOpeM6XcgEXOA+PN/jydx71WZrOp8IM1A+ipk8oWAKB3RumA3kkbF/Adv5vD4KwAQJLNIfeU56W+vKQ9gB7nKI7epiDoKY+0twGlcUhFpa440PY7urewfxyvzGkPHU9SKEv/Pv4Em/sp0434A5EvgCf5ftBPHv++/1IwLwXz+UVCnS0gnSrLbFa91yDaWOqWl9eptRsozD2JjMPk+ZbJYZThA9EIb+ivzWREO1jCJcXJ65V4xjpS5FY0QegiIc98gqE/prAJMfHJ03I0R/+OZlDx7SYF2Lr19SvkMNRIgb84XNlvZXsUGsCUmfzwaQRmjbjg8gfqayyCTviar7i6+SbXVcDg6VMy8WM5FzPzUYZf5uTeISolcGybpizUj/bdvMJFP3GRY7yrXdqi+vFNqVtcNpxeMU46ScnYEK3Evt7z/1XGbnf0oi5ResRn1+6I45FkAa2tDAMm7k+km6hN8nKiFBO2w0Dk5TCmGg+gVmq7tdQMt6G5dQUh79G/hTLbMbqaVdlq23P09Iqoe1f8Z7gqT18UPN7L0chUUVriTITQd+H0aB8B4d1OTJ3oSvIH4GS0G/L14N1bjq7epizxOmJpOJZuFx/9c0cg6pRajOItqaZncAxvDa4FdL3a34Tgn012sHMS2SCB0RolKF1XZZZVQAnolWzNwPy8RxAujmxEHX4u++YenPDMDHfphXClN31AsoZ9aGGOwuRJJhjEjM6CvhcjzzVTmIzOsyYHIYg+41komY4P8C9fB9Y+AoAvrdTXWdj1v8B5eGXjqc6OSbz7Eemq/9Q/TqjOaCGcgU586xJ+WtrMZLOmfhQPy79V+4StMiI26tJHjBDNvJYxWW/MiC14Sq/AIbVrTmZero3GRXjBMaHZvrRPnAgtMB8r4YZvij/QDJ64KyBVGVhbPoEzJXylgptFfYknP5zb/tv4P2IzP/Ude+/HVJ5gBzJTBf/E3I06smJe/8zcs8cstrbaiYI7XKYADmMWv9I84pZPE8w4e4TMXUYYZXEt5PK9qEWANlsPrbDrE7DxOdUIc0gyDtPK5A7V/+Wrbz6VeXDPlTvPPAgWFd52NAsYQSGl1+pWox9qdOQA9ULF4H9LXxJ0EC0LXreUF7qaV/5bUvn1emDRgogeX5M7yzHYz6xe38A6D0XW0zmDEc1RIGeD/v0WcFsvs1/luiW+zf+Xfwml/ZTjxZYI4Ejvu32c7frn2p3rlCJdKBDQYghfndJc2mF77ToMnhLClYNVi94yq3faKzubBpkqDaQfTuZ8frD1RkfpMAG3A30h3SkvYjCWZuweFQ9P1EkECK6zcXAxznXkra7w0SntS2DwCBuSEczbxkLeTSE6WDXB5J7PVy9nidio/vZz+ruAzYO0OC+BmqV7vmXeEu2vJDn39CWn5zESzLoYwgdJNTY3Z2iiZCy19oH7xVog3OHEYIpBDHk8lI/txv8mOaFNZK4VV99ZilNvHS6bbXF8bg9sRThan2lCjB9WmO8YDMyoXtXkNF60S0sAaYD69pWpk6MPbRjuJXitlrmgJjEnvn3ArvJpkoNRxaplt5Gr5Qb7ALhHM4HZREr9V7l5toBHhiyj6iNOeMNUmnlb78+i7XxDfJwXVi2EZYbrudTf4g/yeIf5/6YIj5ykru9f3aTDbT5mOam4cRllodkgNpmEEbfOf2vl+SHCFurpsp6RsxTveyzlkWDS94BdYOfk+M9My1miuGiXKh0EScivclH+qEh/iTN3HN49vAv7wRNl6AVvVS/2IgtxQBNRe5068BwfS2IxO1SWZzeyVuznitsW+JLhWTFOUqW2yrFZOavBmn5+lJpBq9LYW3cwzTH+NzkXutTv9RzeaUgUHovTQLz+A2u4jQKxYTuEdY2BPZmH8l/544CceRa723ldtGpMXg/WlYL/FAhJXsYfh1rPuMpj8YOc8bR/S2rymDBvZPJ4jm7SnzUT+C2pS/MsIqSNKEjXRFgvbfpYD93vyPuPbl8wWDBgyUwGTxt+hJkDt+yZgq53vlWmScbfmpBXy6swDiRGhpW4bmi70Vk8E1D07LRBJVpFu3VjLX8fhV/pafeV8TQmWEb7AdhTastqajLIif8QFq7/prr335h/n+ZpWXf+QlQXbDkwMTYPqUOIiIXZhI51xZpYfw44UUAxnovDaLIVD74D+Vj3xeEEZgggRW5Q9MJFBlDxjljW0//s6TkxJyM0mtc5CycqurB8PEstzjRQRlg6xw6UaM5kTWy7EHSOyG3oDf+Xfw8V/5SLxmYI4Evszf5iOfe6QIAEZYxeNi3U/Xc4ZaYm6iT23F842wyCrd3QYGO6ofrEZdUGseBZuq/RJ8Jhn+V2qtQdwWn3OZk0hdk02oN4GYt/6qIu9xALLsPMtvKFD6K2EjdBmF97kc8n3V4x3AStKf7s/QNkmLa2aYayGixbl731N/omkkGAbxM8rp2SM5bFAorUjXeA0xM8eZVxm4EihkJLxlrw9h+9D75A/2JDfkjq8La1GJ2trW1nxo1Q1gjnzsi1f8/A4bj7qj2UoUX14uegDS76bvKs6JhYrC2bvS+JylxwYRUDnO1dwGtI+hrVmE6pnP7xjCGZN21irajxt0ZQoyZE6hNVsysjFjUUlhDn+MFo6qfnV7of/awmp8DTdA8anAQDFPy5SvQvqmIbR9B69tUPg1P/8WhIhEYTXWPbw3iH/vEfJjNR2cCYkhrKCSpfk0Z8z8fWgNxqGf4+7bBzy5gixHDxla9ZOfpc6nDEeGL8BL2t4byYiTovPC+h32YXy1baxUnjbwf/8NSpEGifZbHL8PNOQw3kWL0U6QUrvCd+HNjzHc9Uonmmp7y7C27FfGzJXFjEIPgaRBttykn+WBlsFDNfX4AoxUfRTemiOWZwkRUwU71kGnMqQRe8dvssmBdKpy7DDYwFfNyM0XWvuaM6XmilKqDIohZAKonSP7/9a1L//kmC4omHHkrIqrO1UNX1+ah4t7WhTfRwXtv3MC+33uf8BHPl8f74CBERgk/hYF+W+WOK0o8tO1KDnzRlmQ0+5jolAjEcqLsnenlM05D4LpDSML/fUfkkpfQQuY+/N+8oXaiODAmCx/u35VreoeF10Gb/WQG888NeSipfuGROwlcRdorXI5ArWv/FV85PNZg4wRz/yPkCTQB3yfJAmsoFTfK2ytX9SrCfb5eqMLKEucN0o+XBtdwohUH57s6IPyO+h804+/gI/8L8p/q1cmMEYCi/ZnnKQ5LfGEriRubWg2CkKHSMJLLwN9kgFztxLHNTOxSLkI5t++vwryyP1f+UgCOmCOBA78Z3yk/dNjfhDoehw0AkgeU5be+ikA648H0ierSGm4nKqFZY681mKflzH0RHsUfDfxb5vKCAserMzBfPZ2SrXx3x4RQe4f0Ny4GVS5fR8TlWVpysPy7ZgL5GiBcBlaGgUzbio624BJMsidQTqNFU32EyTTQLARf5y5UoQYu6DJd5GSHxXfC3rospOW0gbxM8IVVaSqZGjKR9DYPunt+TWuiJe63fk6KaILRpZgFOpy49tIJhYH91neMMqpbUUHJs6lbNX3RLOb1tertUaV2IbjE1Mh88K98mEYyiobqqkSOl1YXgkaE50DY2YffaQ/7RX6XMaTmHZ+zGyaZWiRkVCYM8lkZlpLIt+letXfonW5fx1Mu+K0o6/wEtPC6DWmD7mLmsSN5erqJDfc9Dw8v0h6+LlNjwovYvaThTn+Ogu0ZNr+FQLUGvgFiH9vjM4dcVFNoTJm5Zhw0gKzFSKZUIXtzU81rpHPLVQQjEQrjQwPnhW0vRS6PvxS+AhVTJ5vAdt1xF+TWsR0o2iQMgkVuH3JXxhu7MLyk8meEY1jJglbDKqyNeY1oljRux1m30B/WFnLMYM74WmL4h8n0NBuoSLLbneZLUXvjF3ni3qmHC/qqGlE/Xdgm3wJXmol8bAPl116vILPshLwqpTERjRZQ4NZ1JHOjEu9eg+WTZ9pynncp7X1WAXUzp/1f90jLfdxkbUKU65tebud0MEe8z2jbW5p6+lA++8MwH4/++/zkc+X2hkwLQLzw9+BH4HWOLq5bOaB3K+n9sOEGIfBtbk8Iri3MlzodQ6yaFFiQHQdnr5hiIIhTNL15pxaB9g0mLGG5Rr5OuRpbNmLyh1IRrmjx3z2FLOFamzZMaIfn4wNDW6bX21dgPOC+BljoPbbfzIf+dwV5/6MjAQLfTxPleL1E8MB8OWASwXkVU9igp/taWL+dFzBwg+A3D8czoYVEzZLdNCOfFh+S7OlSQzK76YowKf+0/nI5y6GAsqSZ3/KRoaRJJDn18S3GkeBW63R8aMzuMLouyWpI7BeosIupVchZDjkRDl8k4VFkv7t+6tAj4SA+ZWPJEgD5kjgS/wZH2n+9JiBAgDAWIQgbl04h43DgBnL8E13xU1b5r+k45slK1uV3TQBJ9i7CKP8WTIvUGszdIK+Ptog3OmImmxvb++/6XUodAqrxqnUXZjrLGzlw1OCcZtaYyMbSOC7tfdCDm8Kh+arIDyxo4yOspvsE/7QOK/TF9wvs+WRGuJHeg0+bAbTh3hwytskoGujoR20EIpncFoa4Qn4lXwq0q97LXc0HECpJaeyhWMrWtNhhiS0YzX/iLkZ8+nHOWt47zXybtdqVeXZpGCLxnUFo0WVedu2Ck6aBVwcvbguZBMhHOM8CwUEF74mWKypjiFpI/1Frw0Z/8nraO1iB6cFZb13rrL45ewTyjXvxMhYyOjIhREM9BootyVwCL+NXlyE3C8jd2Nl5PAS0ETRnl754ylx1aqxWfvEdNipkOvfuBWFBBPbNrDcM1CWgvgZjD/rlgFYHDvkcz4GxUHT+Jau19liNYk5bMy1KpD5+6OrXG2b75PQVJaburNn8IJfjw1rXQ5m8lPPTpJFnRSN2h61nMdNslJ6tbF1NX9c5m/56QWwKh2cYOvCg9jRx0///JkuHRG3BvM85+3x5aIjcnbpSryFPJxwtZna/NfmIG9fM/lRyBaUzRI/is1lQSpNJgriFd0ihiMnbCGnK5QvuW/BElaqHYUMQfvvfMCeQf6fMobPG80EGMiA/yP/HaIQ6DpzAd+FYBXvLKQG7JgW7o/ZOTYTFMdv+/UCNIzHvlCx/aAKRVSERiY0uMrnRdQfsrPTD3/D/iK9iDqPnV8IcCj5VKTgqd5C9v0JXAC0/24D1I71VzGGzwyHQOrP+EJAJuFRydNDyXWA4WMfg/W6bdAaTj9y35W0+SEaq8W1OdchBUZLufjnXhC3xAHMYhCEf+H1I5+XKgCYxYD1+jPKcBSMmlllREvl9KiGCsr6wlBIYnkDywQTrnggwrjEsByO+3d+BoL8V8aQ4AToYsCBn5/3IP3dZzSfHrmEAADijMyeIdFskwDkWPlJ1Xz1ZF9x3wD7w+7burOXLR4eJEIhpdz0ppJT8VyS1rq2KcnMnHvvs4rI7J+sB1cb3SaKB9ppopLTHZGuZw8sheBiOsbBxUJsbxWkqY5w2c2JYm4dWYQ0WD3EJlSmwelez1JG4iYz00+hPJxq7GOMcd1R7b7VB+2/E/0/3vFUMy2wpBY8Ho66zrvT6h1Iz3ubIcjrjfxvKQMjngdfdTQAFqImSW4DFcw/xZu57wzZ+oxChT4Fl5RdK17jYrI1sunBsNK6GtOcy/O7nUU5v9GnRe6EmRePqABnJyaFz4wKKmQvENWS+jAzbmsBtVmU+IA5s0Uqkf7uLXtI6LzrSjWlzmOr1EGOFNuwFLsjoyCtRUzMsB0FF+izB7cS8H2n+0ddx/C/NkVDJyrof4vn61cYuH5pnwBNTqbGES5M65rcLxZzu0+chQhli4q/Uh8nkfeSuye2iXwiQOobcU8NOC1/lz00kStAaSs4ZMeJH0V58p6Ul2spcBmU3x2A2ln/Bdcx/G1u08BEBJzg84Y3+r3hP+dT87SfT6TysZIyhpWDlZVM46XWoTJv7iy3QJB7gA/9f1BLAwQUAAAACABFu5RdV5Mp44QBAABtAgAACgAcAGluZGV4Lmh0bWxVVAkAA/JHKGsuJyhrdXgLAAEE6AMAAAToAwAAbZKxbtswEIZ3PwVLz7IkNzBaihLgIcjSFhkydD2LJ+kQiiREOpUa+N1LSgjSFJ2IIz/8d/eB8pOybVgcsiGMutnJ9ZADgmrkiAFYO8DkMdT8GrrsC29koKCxOX87s++oCNgT+sAeoUeZb0876cMSz4tVy2tnTcg6GEkvwoPxmceJuuoC7XM/2atRYt91XdVabSexL8uyGmHqyYiicqAUmV4Ut6Hccjz9RlGe3PwGHd3Mittub3AOr4q807CIi7btczUg9UMQ5bGI+N/tCije2qXO78GfExliUgaaeiNaNAGnSpPB7EPayihs7QSBrBHGGrzJfNt6J/PNXlo/VsBI1TwNyNkwYVdzF10dD0k0b37c/3xij+eHe5lDsl/+X2y830kae+antuagIbtQn5WnopjjSMXBmZ6zX6TCUPPjXcH/pf0IWmcRnb9ucAReSKF9R1pNLjv5w+juOINrsMklG68BFdPWOpZqTybp+NBK5mtSTHQNGYUzc+vMLqlYJcT518/1B1BLAwQUAAAACADTsZRdujRYfnEAAAAZAQAADQAcAGFsYS1leHRyYS5wbmdVVAkAAy03KGstNyhrdXgLAAEE6AMAAAToAwAA6wzwc+flkuJiYGDg9fRwCQLSFUAcxcEEJP8kse4AUg88XRxDKua8veAoeECB4YCBA++/UAVuUe1+Va6quenvD36/9rphv4FVUsmRFx0XBRcru7n39EnIGg4ZgZ3f3BnPaKVOVwL6lcHT1c9lnVNCEwBQSwECHgMUAAAACADTsZRd0Nx6stYAAAAuAQAACgAYAAAAAAABAAAApIEAAAAAcGFnZTIuaHRtbFVUBQADLTcoa3V4CwABBOgDAAAE6AMAAFBLAQIeAxQAAAAIAMuolF0nefG9Ro8AAN2eAAAPABgAAAAAAAAAAACkgRoBAABhbGEtY2xpcC02cy5tcDRVVAUAAy4nKGt1eAsAAQToAwAABOgDAABQSwECHgMUAAAACADLqJRddFPp+u4LAAD9MwAAFQAYAAAAAAAAAAAApIGpkAAAYWxhLWJpZy0xNjAweDEyMDAucG5nVVQFAAMuJyhrdXgLAAEE6AMAAAToAwAAUEsBAh4DFAAAAAgAy6iUXQmOUwt8AAAAlwAAAAgAGAAAAAAAAQAAAKSB5pwAAG9uZS5odG1sVVQFAAMuJyhrdXgLAAEE6AMAAAToAwAAUEsBAh4DFAAAAAgAy6iUXbo0WH5xAAAAGQEAABQAGAAAAAAAAAAAAKSBpJ0AAGFsYS1zbWFsbC0xMjB4OTAucG5nVVQFAAMuJyhrdXgLAAEE6AMAAAToAwAAUEsBAh4DFAAAAAgA07GUXdTlyCr/AAAAaQEAAAgAGAAAAAAAAQAAAKSBY54AAGhscy5odG1sVVQFAAMtNyhrdXgLAAEE6AMAAAToAwAAUEsBAh4DFAAAAAgA56iUXaHuxoFcAAAAdwAAAA8AGAAAAAAAAQAAAKSBpJ8AAGFsYS1zdHJlYW0ubTN1OFVUBQADYicoa3V4CwABBOgDAAAE6AMAAFBLAQIeAxQAAAAIAOeolF38/o0EpmYAAEiXAAAMABgAAAAAAAAAAACkgUmgAABhbGEtaGxzLTAudHNVVAUAA2InKGt1eAsAAQToAwAABOgDAABQSwECHgMUAAAACABFu5RdV5Mp44QBAABtAgAACgAYAAAAAAABAAAApIE1BwEAaW5kZXguaHRtbFVUBQAD8kcoa3V4CwABBOgDAAAE6AMAAFBLAQIeAxQAAAAIANOxlF26NFh+cQAAABkBAAANABgAAAAAAAAAAACkgf0IAQBhbGEtZXh0cmEucG5nVVQFAAMtNyhrdXgLAAEE6AMAAAToAwAAUEsFBgAAAAAKAAoAQAMAALUJAQAAAA=="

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
    """Unlock the vault, dumping before every digit so a reshuffled keypad still works."""
    shell("am start -n %s" % CALC)
    time.sleep(6)
    r = dump(tag + "-calc")
    if find_id(r, "btnEq") is None:
        log(tag + "-no-keypad")
        return dump(tag + "-v0")
    for i, d in enumerate(PIN):
        rd = dump(tag + "-d%d" % i)
        h = find_id(rd, "btn" + d)
        if h:
            tap(h[0][0], h[0][1], tag + "-k%d" % i)
        else:
            log(tag + "-key%d-missing" % i)
        time.sleep(0.6)
    rd = dump(tag + "-pre-eq")
    log(tag + "-display " + top_text(rd)[:140])
    eq = find_id(rd, "btnEq")
    if eq:
        tap(eq[0][0], eq[0][1], tag + "-eq")
    for w in range(10):
        time.sleep(2)
        if "view.main.MainActivity" in current_focus():
            log(tag + "-VAULT-OPEN YES")
            return dump(tag + "-vault")
    log(tag + "-VAULT-OPEN NO focus=" + current_focus().replace("\n", " ")[:160])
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
    # one tap on the badge -> download + notification
    if b1:
        tap(b1[0][0], b1[0][1], tag + "-badge-tap")
        time.sleep(12)
        shot(tag + "-after-tap")
        media_downloads(tag + "-after-tap")
        log(tag + "-notif " + shell("dumpsys notification --noredact | grep -iE 'ala|vaultx|download' | head -8").replace("\n", " ; ")[:400])
        crashlog(tag + "-tap")
    # HLS: swap the served index page and relaunch the app from the vault list
    log(tag + "-hls-swap " + local("cp /tmp/media/hls.html /tmp/media/index.html && curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/index.html").strip()[:40])
    shell("input keyevent 4")
    time.sleep(3)
    r4 = media_open(tag + "-p3")
    shot(tag + "-hls")
    show(r4, tag + "-hls")
    log(tag + "-hls-TEXT " + top_text(r4)[:400])
    b4 = badge_node(r4)
    log(tag + "-badge-hls " + (str(b4) if b4 else "none"))
    if b4:
        tap(b4[0][0], b4[0][1], tag + "-badge-hls-tap")
        time.sleep(12)
        shot(tag + "-hls-after")
        media_downloads(tag + "-hls-after")
        log(tag + "-hls-after-TEXT " + top_text(dump(tag + "-hls-after"))[:300])
    lc = shell("logcat -d -v time | grep -E 'vaultx-media' | tail -120")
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
CUE_ON = os.environ.get("CUE_TEST", "0") == "1" or os.path.exists("cue-on") or os.path.exists("cue-only")
CUE_ONLY = os.path.exists("cue-only")
DEVBOX_ONLY = os.path.exists("devbox-only")
STRESS_ONLY = os.path.exists("stress-only")
SPLITS_ONLY = os.path.exists("splits-only")
MEDIA_ONLY = os.path.exists("media-only")
log("MODE cue_on=%s cue_only=%s devbox_only=%s" % (CUE_ON, CUE_ONLY, DEVBOX_ONLY))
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

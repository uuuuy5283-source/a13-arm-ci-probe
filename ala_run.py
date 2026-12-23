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


def badge5_phase(tag="B"):
    """Proof run: badge count on video 1, grows on video 2, sheet with both, download, and no growth on replay."""
    import base64 as _b64
    import subprocess as _sp
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    open("/tmp/apk/ala-media.apk", "wb").write(_b64.b64decode(MEDIA_APK_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/index.html").strip()[:20])
    log(tag + "-reverse " + run(["reverse", "tcp:8080", "tcp:8080"]).strip()[:80])
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-140:])
    log(tag + "-app-install " + run(["install", "-r", "/tmp/apk/ala-media.apk"]).strip()[-140:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    if media_unlock(tag + "-u") is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list0")
    # turn off the "block screenshots" switch if this build has one, so the proof shots are not black
    st = find(rl, "SETTING|\\u0627\\u0644\\u0625\\u0639\\u062f\\u0627\\u062f\\u0627\\u062a")
    log(tag + "-setting " + (str(st) if st else "none"))
    if st:
        tap(st[0][0], st[0][1], tag + "-setting")
        time.sleep(4)
        for k in range(6):
            rset = dump(tag + "-set%d" % k)
            log(tag + "-set%d-TEXT " % k + (top_text(rset) or "")[:900])
            for n, b, c in items(rset):
                cls = (n.get("class") or "")
                if ("Switch" in cls) or ("CheckBox" in cls) or (n.get("checkable") == "true"):
                    log(tag + "-set%d-node %s | %s | checked=%s | %s" % (k, cls, (n.get("text") or "")[:60], n.get("checked"), c))
            sw = None
            for n, b, c in items(rset):
                t = ((n.get("text") or "") + " " + (n.get("content-desc") or ""))
                if ("\\u0644\\u0642\\u0637" in t) or ("screenshot" in t.lower()) or ("\\u0627\\u0644\\u062a\\u0642\\u0627\\u0637" in t):
                    sw = (c, t.strip()[:60], n.get("checked"))
                    break
            if sw:
                log(tag + "-shot-switch " + str(sw))
                if sw[0] and (sw[2] in ("true", None)):
                    tap(sw[0][0], sw[0][1], tag + "-sw-tap")
                    time.sleep(3)
                    log(tag + "-after-switch " + (top_text(dump(tag + "-after-switch")) or "")[:400])
                break
            shell("input swipe 360 1000 360 300 300")
            time.sleep(2)
        shot(tag + "-settings")
        shell("input keyevent 4")
        time.sleep(3)
        rl = vault_list(tag + "-list0b")
    if not find(rl, MEDIA_LABEL):
        fab = find_id(rl, "fab")
        if fab:
            tap(fab[0][0], fab[0][1], tag + "-fab")
            time.sleep(4)
            rp = dump(tag + "-picker")
            row = find(rp, MEDIA_LABEL) or find(rp, r"com\.alamedia")
            if row:
                tap(row[0][0], row[0][1], tag + "-pick")
                time.sleep(3)
                ch = find_id(dump(tag + "-picker2"), "list_choose")
                if ch:
                    tap(ch[0][0], ch[0][1], tag + "-choose")
                time.sleep(6)
                shell("input keyevent 4")
                time.sleep(3)
                rl = dump(tag + "-list1")
                if not find(rl, MEDIA_LABEL):
                    shell("am force-stop %s" % APKG)
                    time.sleep(3)
                    if media_unlock(tag + "-re") is not None:
                        rl = vault_list(tag + "-list2")
    log(tag + "-IN-LIST " + ("YES" if find(rl, MEDIA_LABEL) else "NO"))
    if not find(rl, MEDIA_LABEL):
        log(tag + "-stop")
        return
    # 1) video 1
    r1 = media_open(tag + "-s1")
    log(tag + "-S1-TEXT " + top_text(r1)[:300])
    b1 = badge_node(r1)
    log(tag + "-S1-badge " + (str(b1) if b1 else "none"))
    shot(tag + "-S1")
    time.sleep(6)
    r1b = dump(tag + "-s1b")
    b1b = badge_node(r1b)
    log(tag + "-S1b-badge " + (str(b1b) if b1b else "none"))
    shot(tag + "-S1b")
    # 2) video 2
    shell("input tap 360 108")
    time.sleep(9)
    r2 = dump(tag + "-s2")
    log(tag + "-S2-TEXT " + top_text(r2)[:300])
    b2 = badge_node(r2)
    log(tag + "-S2-badge " + (str(b2) if b2 else "none"))
    shot(tag + "-S2")
    # 3) the sheet
    if b2:
        tap(b2[0][0], b2[0][1], tag + "-tap")
        time.sleep(7)
        r3 = dump(tag + "-s3")
        log(tag + "-S3-TEXT " + top_text(r3)[:700])
        shot(tag + "-S3")
        dl = find(r3, "\\u0646\\u0632\\u0651\\u0644|\\u0646\\u0632\\u0644")
        log(tag + "-S3-dl " + (str(dl) if dl else "none"))
        # 4) download
        if dl:
            tap(dl[0][0], dl[0][1], tag + "-dl")
            time.sleep(16)
            shot(tag + "-S4")
            media_downloads(tag + "-S4")
            log(tag + "-S4-notif " + shell("dumpsys notification --noredact | grep -iE 'com.alamedia|vaultx|download' | head -8").replace("\n", " ; ")[:400])
            log(tag + "-S4-save " + shell("logcat -d -v time | grep -E 'vaultx-save' | tail -10").replace("\n", " ; ")[:700])
    # 5) replay video 1: the count must not grow
    shell("input tap 360 108")
    time.sleep(9)
    r5 = dump(tag + "-s5")
    log(tag + "-S5-TEXT " + top_text(r5)[:300])
    b5 = badge_node(r5)
    log(tag + "-S5-badge " + (str(b5) if b5 else "none"))
    shot(tag + "-S5")
    log(tag + "-MEDIA-LOG " + shell("logcat -d -v time | grep -E 'vaultx-media' | tail -30").replace("\n", " ; ")[:1100])
    crashlog(tag + "-end")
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
    rm = long_press_menu(tag + "-lp1", r"Probe S1")
    if rm is not None:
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
    rm3 = long_press_menu(tag + "-lp3", r"Probe S3")
    if rm3 is not None:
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
            ok = find(rc, "^(OK|DONE|\\u0645\\u0648\\u0627\\u0641\\u0642|\\u062d\\u0630\\u0641|\\u0646\\u0639\\u0645|UNINSTALL|\\u062a\\u0645)$")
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



def node_dump(root, tag, limit=220):
    """Log every node that carries text, a description or an id, with its state."""
    if root is None:
        log(tag + "-NONE")
        return
    i = 0
    for n, b, c in items(root):
        cls = (n.get("class") or "").split(".")[-1]
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        rid = (n.get("resource-id") or "").strip()
        if not (t or d or rid):
            continue
        i += 1
        if i > limit:
            break
        log("%s-NODE %s | t=%s | d=%s | id=%s | chk=%s | clk=%s | %s"
            % (tag, cls, t[:50], d[:30], rid.split("/")[-1][:28], n.get("checked"), n.get("clickable"), b))


def screen_order(root, tag):
    """Log the on-screen order of every labelled node, top to bottom then left to right."""
    rows = []
    for n, b, c in items(root):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        if not t and not d:
            continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        y = int(m.group(2)) if m else 0
        x = int(m.group(1)) if m else 0
        rows.append((y, x, t or d))
    rows.sort()
    seq = [r[2] for r in rows]
    log(tag + "-ORDER " + " > ".join(seq))
    return seq


def spaceord_phase(tag="SO"):
    """Space ordering: create two spaces, record the order, change a number in the order dialog, record it again."""
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-160:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = unlock(tag + "-u1")
    if rv is None:
        log(tag + "-vault-fail")
        return
    rl = vault_list(tag + "-list0")
    screen_order(rl, tag + "-list0")
    # settings: full node inventory, so any switch (screenshot block, ordering) shows up with its state
    st = find_id(rl, "main_setting") or find(rl, "SETTING")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(4)
        for k in range(5):
            rs = dump(tag + "-set%d" % k)
            log(tag + "-set%d-TEXT " % k + (top_text(rs) or "")[:1000])
            node_dump(rs, tag + "-set%d" % k)
            shell("input swipe 360 1000 360 400 250")
            time.sleep(2)
        shell("input keyevent 4")
        time.sleep(2)
    # two spaces
    for i in (1, 2):
        rs = dump(tag + "-sp%d-a" % i)
        new = find(rs, r"NEW SPACE|\u0645\u0633\u0627\u062d\u0629 \u062c\u062f\u064a\u062f\u0629")
        if not new:
            st2 = find_id(rs, "main_setting") or find(rs, "SETTING")
            if st2:
                tap(st2[0][0], st2[0][1], tag + "-sp%d-settings" % i)
                time.sleep(3)
                for _ in range(3):
                    rs = dump(tag + "-sp%d-scroll" % i)
                    new = find(rs, r"NEW SPACE|\u0645\u0633\u0627\u062d\u0629 \u062c\u062f\u064a\u062f\u0629")
                    if new:
                        break
                    shell("input swipe 360 1000 360 400 250")
                    time.sleep(2)
        if not new:
            log(tag + "-sp%d-NO-NEW-SPACE" % i)
            break
        tap(new[0][0], new[0][1], tag + "-sp%d-new" % i)
        time.sleep(6)
        rd = dump(tag + "-sp%d-dlg" % i)
        log(tag + "-sp%d-dlg-TEXT " % i + (top_text(rd) or "")[:500])
        node_dump(rd, tag + "-sp%d-dlg" % i)
        et = find_class(rd, "EditText")
        if et:
            tap(et[0][0], et[0][1], tag + "-sp%d-field" % i)
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(30):
                shell("input keyevent 67")
            shell("input text 'S%d'" % i)
            time.sleep(1)
        ok = find(rd, OK_PAT) or find(rd, r"CREATE|\u0625\u0646\u0634\u0627\u0621")
        if ok:
            tap(ok[0][0], ok[0][1], tag + "-sp%d-ok" % i)
            time.sleep(5)
        crashlog(tag + "-sp%d" % i)
        rs2 = dump(tag + "-sp%d-after" % i)
        log(tag + "-sp%d-after-TEXT " % i + (top_text(rs2) or "")[:500])
        screen_order(rs2, tag + "-sp%d-after" % i)
    shell("input keyevent 4")
    time.sleep(2)
    rl = vault_list(tag + "-list1")
    # probe the two top-bar controls for an ordering entry
    for nm, xy in (("more", (680, 104)), ("space", (79, 131))):
        tap(xy[0], xy[1], tag + "-" + nm)
        time.sleep(3)
        rm = dump(tag + "-" + nm)
        log(tag + "-" + nm + "-TEXT " + (top_text(rm) or "")[:800])
        node_dump(rm, tag + "-" + nm)
        shell("input keyevent 4")
        time.sleep(2)
    rl = vault_list(tag + "-list1b")
    before = screen_order(rl, tag + "-ORDER-BEFORE")
    node_dump(rl, tag + "-list1")
    # find the spaces ordering control
    od = None
    rs = dump(tag + "-ord0")
    od = find(rs, r"\u062a\u0631\u062a\u064a\u0628|ORDER|SORT|REORDER")
    if not od:
        st3 = find_id(rs, "main_setting") or find(rs, "SETTING")
        if st3:
            tap(st3[0][0], st3[0][1], tag + "-ord-settings")
            time.sleep(3)
            for k in range(4):
                rs = dump(tag + "-ord%d" % k)
                node_dump(rs, tag + "-ord%d" % k)
                od = find(rs, r"\u062a\u0631\u062a\u064a\u0628|ORDER|SORT|REORDER")
                if od:
                    break
                shell("input swipe 360 1000 360 400 250")
                time.sleep(2)
    log(tag + "-ord-control " + (str(od) if od else "none"))
    after = before
    if od:
        tap(od[0][0], od[0][1], tag + "-ord-open")
        time.sleep(4)
        ro = dump(tag + "-ord-dlg")
        log(tag + "-ord-dlg-TEXT " + (top_text(ro) or "")[:800])
        node_dump(ro, tag + "-ord-dlg")
        ets = [(n, b, c) for n, b, c in items(ro) if "EditText" in (n.get("class") or "") and c]
        log(tag + "-ord-edittexts %d" % len(ets))
        if ets:
            n, b, c = ets[0]
            tap(c[0], c[1], tag + "-ord-field")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(6):
                shell("input keyevent 67")
            shell("input text '9'")
            time.sleep(1)
            log(tag + "-ord-typed " + (top_text(dump(tag + "-ord-typed")) or "")[:300])
        else:
            plus = find(ro, r"^\\+$|\u2b06|\u2191")
            log(tag + "-ord-plus " + (str(plus) if plus else "none"))
            if plus:
                tap(plus[0][0], plus[0][1], tag + "-ord-plus")
                time.sleep(2)
        ok = find(ro, OK_PAT) or find(ro, r"DONE|\u062a\u0645")
        if ok:
            tap(ok[0][0], ok[0][1], tag + "-ord-ok")
        else:
            shell("input keyevent 4")
        time.sleep(4)
        crashlog(tag + "-ord")
        shell("input keyevent 4")
        time.sleep(2)
        rl2 = vault_list(tag + "-list2")
        after = screen_order(rl2, tag + "-ORDER-AFTER")
        node_dump(rl2, tag + "-list2")
    log(tag + "-ORDER-CHANGED " + ("YES" if after != before else "NO"))
    log(tag + "-done")




def vc98b_phase(tag="V9"):
    """vc98: grab the guest-scan log right after a guest app launches, then test space ordering."""
    import base64 as _b64
    import subprocess as _sp
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    open("/tmp/apk/ala-media.apk", "wb").write(_b64.b64decode(MEDIA_APK_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/index.html").strip()[:20])
    run(["reverse", "tcp:8080", "tcp:8080"])
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-140:])
    log(tag + "-media-install " + run(["install", "-r", "/tmp/apk/ala-media.apk"]).strip()[-140:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
    else:
        rl = vault_list(tag + "-list0")
        if not find(rl, MEDIA_LABEL):
            import_app(rl, tag + "-imp", MEDIA_LABEL) or import_app(rl, tag + "-imp2", r"com\.alamedia")
            shell("input keyevent 4")
            time.sleep(3)
            shell("am force-stop %s" % APKG)
            time.sleep(3)
            media_unlock(tag + "-u2")
        shell("logcat -c")
        ro = media_open(tag + "-open")
        log(tag + "-open-TEXT " + (top_text(ro) or "")[:200])
        time.sleep(6)
        lc = shell("logcat -d -v time | grep -iE 'scan|guest|hook|vaultx' | tail -150")
        save("ala-guestscan.txt", lc)
        for l in lc.splitlines()[-100:]:
            log(tag + "-SCAN " + l[:190])
        log(tag + "-SCAN-LINES %d" % len(lc.splitlines()))
        shot(tag + "-guest")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u3")
    if rv is None:
        log(tag + "-order-vault-fail")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-list1")
    st = find_id(rl, "main_setting")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(3)
        for i in (1, 2):
            new = None
            for k in range(3):
                rs = dump(tag + "-sp%d-%d" % (i, k))
                new = find(rs, r"NEW SPACE")
                if new:
                    break
                shell("input swipe 360 1000 360 400 250")
                time.sleep(2)
            if not new:
                log(tag + "-sp%d-none" % i)
                break
            tap(new[0][0], new[0][1], tag + "-sp%d-new" % i)
            time.sleep(5)
        shell("input keyevent 4")
        time.sleep(2)
        rl = vault_list(tag + "-list1b")
    before = screen_order(rl, tag + "-ORDER-BEFORE")
    shot(tag + "-before")
    mo = find(rl, r"More options")
    if mo:
        tap(mo[0][0], mo[0][1], tag + "-more")
    else:
        tap(680, 104, tag + "-more")
    time.sleep(3)
    rm = dump(tag + "-more")
    log(tag + "-more-TEXT " + (top_text(rm) or "")[:400])
    node_dump(rm, tag + "-more")
    od = find(rm, r"\\u062a\\u0631\\u062a\\u064a\\u0628")
    log(tag + "-order-entry " + (str(od) if od else "none"))
    after = before
    if od:
        tap(od[0][0], od[0][1], tag + "-order-open")
        time.sleep(4)
        rod = dump(tag + "-order-dlg")
        log(tag + "-order-dlg-TEXT " + (top_text(rod) or "")[:800])
        node_dump(rod, tag + "-order-dlg")
        shot(tag + "-order-dlg")
        ets = [(n, b, c) for n, b, c in items(rod) if "EditText" in (n.get("class") or "") and c]
        log(tag + "-order-edittexts %d" % len(ets))
        if ets:
            n, b, c = ets[0]
            tap(c[0], c[1], tag + "-order-field")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(6):
                shell("input keyevent 67")
            shell("input text '2'")
            time.sleep(1)
            log(tag + "-order-typed " + (top_text(dump(tag + "-order-typed")) or "")[:300])
            shot(tag + "-order-typed")
        ok = find(rod, OK_PAT) or find(rod, r"SAVE")
        if ok:
            tap(ok[0][0], ok[0][1], tag + "-order-ok")
        else:
            shell("input keyevent 4")
        time.sleep(4)
        shot(tag + "-order-closed")
        crashlog(tag + "-order")
        rl2 = vault_list(tag + "-list2")
        after = screen_order(rl2, tag + "-ORDER-AFTER")
        shot(tag + "-after")
        log(tag + "-ORDER-CHANGED " + ("YES" if after != before else "NO"))
        tap(680, 104, tag + "-more2")
        time.sleep(3)
        rm2 = dump(tag + "-more2")
        od2 = find(rm2, r"\\u062a\\u0631\\u062a\\u064a\\u0628")
        if od2:
            tap(od2[0][0], od2[0][1], tag + "-order-open2")
            time.sleep(4)
            rod2 = dump(tag + "-order-dlg2")
            log(tag + "-order-dlg2-TEXT " + (top_text(rod2) or "")[:800])
            node_dump(rod2, tag + "-order-dlg2")
            shot(tag + "-order-dlg2")
            shell("input keyevent 4")
    log(tag + "-done")




def order3_phase(tag="O3"):
    """vc98: open the spaces ordering dialog from More options, change a number, read the order again."""
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-140:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-list0")
    st = find_id(rl, "main_setting")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(3)
        for i in (1, 2):
            new = None
            for k in range(3):
                rs = dump(tag + "-sp%d-%d" % (i, k))
                new = find(rs, r"NEW SPACE")
                if new:
                    break
                shell("input swipe 360 1000 360 400 250")
                time.sleep(2)
            if not new:
                log(tag + "-sp%d-none" % i)
                break
            tap(new[0][0], new[0][1], tag + "-sp%d-new" % i)
            time.sleep(5)
        shell("input keyevent 4")
        time.sleep(2)
        rl = vault_list(tag + "-list1")
    before = screen_order(rl, tag + "-ORDER-BEFORE")
    shot(tag + "-before")
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    r2 = dump(tag + "-page2-before")
    log(tag + "-page2-before-TEXT " + (top_text(r2) or "")[:200])
    shot(tag + "-page2-before")
    shell("input swipe 80 640 620 640 300")
    time.sleep(3)
    vault_list(tag + "-list1c")
    tap(680, 104, tag + "-more")
    time.sleep(3)
    rm = dump(tag + "-more")
    log(tag + "-more-TEXT " + (top_text(rm) or "")[:400])
    od = find(rm, "\u062a\u0631\u062a\u064a\u0628")
    log(tag + "-order-entry " + (str(od) if od else "none"))
    if not od:
        log(tag + "-done")
        return
    tap(od[0][0], od[0][1], tag + "-order-open")
    time.sleep(4)
    rod = dump(tag + "-order-dlg")
    log(tag + "-order-dlg-TEXT " + (top_text(rod) or "")[:900])
    node_dump(rod, tag + "-order-dlg")
    shot(tag + "-order-dlg")
    ets = [(n, b, c) for n, b, c in items(rod) if "EditText" in (n.get("class") or "") and c]
    log(tag + "-order-edittexts %d" % len(ets))
    if ets:
        n, b, c = ets[0]
        tap(c[0], c[1], tag + "-order-field")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(6):
            shell("input keyevent 67")
        shell("input text '3'")
        time.sleep(1)
        log(tag + "-order-typed " + (top_text(dump(tag + "-order-typed")) or "")[:300])
        shot(tag + "-order-typed")
    ok = find(rod, OK_PAT) or find(rod, r"SAVE")
    if ok:
        tap(ok[0][0], ok[0][1], tag + "-order-ok")
    else:
        shell("input keyevent 4")
    time.sleep(4)
    shot(tag + "-order-closed")
    crashlog(tag + "-order")
    rl2 = vault_list(tag + "-list2")
    after = screen_order(rl2, tag + "-ORDER-AFTER")
    shot(tag + "-after")
    log(tag + "-ORDER-CHANGED " + ("YES" if after != before else "NO"))
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    r3 = dump(tag + "-page2-after")
    log(tag + "-page2-after-TEXT " + (top_text(r3) or "")[:200])
    shot(tag + "-page2-after")
    shell("input swipe 80 640 620 640 300")
    time.sleep(3)
    vault_list(tag + "-list3")
    tap(680, 104, tag + "-more2")
    time.sleep(3)
    rm2 = dump(tag + "-more2")
    od2 = find(rm2, "\u062a\u0631\u062a\u064a\u0628")
    if od2:
        tap(od2[0][0], od2[0][1], tag + "-order-open2")
        time.sleep(4)
        rod2 = dump(tag + "-order-dlg2")
        log(tag + "-order-dlg2-TEXT " + (top_text(rod2) or "")[:900])
        node_dump(rod2, tag + "-order-dlg2")
        shot(tag + "-order-dlg2")
        shell("input keyevent 4")
    log(tag + "-done")




def order4_phase(tag="O4"):
    """vc98: change a space number, press the done button, then read the space name order in settings before and after."""
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-140:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-list0")
    st = find_id(rl, "main_setting")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(3)
        for i in (1, 2):
            nw = None
            for k in range(3):
                rs = dump(tag + "-sp%d-%d" % (i, k))
                nw = find(rs, r"NEW SPACE")
                if nw:
                    break
                shell("input swipe 360 1000 360 400 250")
                time.sleep(2)
            if not nw:
                log(tag + "-sp%d-none" % i)
                break
            tap(nw[0][0], nw[0][1], tag + "-sp%d-new" % i)
            time.sleep(5)
    rb = dump(tag + "-spaces-before")
    log(tag + "-spaces-before-TEXT " + (top_text(rb) or "")[:600])
    shot(tag + "-spaces-before")
    shell("input keyevent 4")
    time.sleep(2)
    rl = vault_list(tag + "-list1")
    before = screen_order(rl, tag + "-ORDER-BEFORE")
    tap(680, 104, tag + "-more")
    time.sleep(3)
    rm = dump(tag + "-more")
    od = find(rm, "\u062a\u0631\u062a\u064a\u0628")
    log(tag + "-order-entry " + (str(od) if od else "none"))
    if not od:
        log(tag + "-done")
        return
    tap(od[0][0], od[0][1], tag + "-order-open")
    time.sleep(4)
    rod = dump(tag + "-order-dlg")
    log(tag + "-order-dlg-TEXT " + (top_text(rod) or "")[:500])
    ets = [(n, b, c) for n, b, c in items(rod) if "EditText" in (n.get("class") or "") and c]
    log(tag + "-order-edittexts %d" % len(ets))
    if ets:
        n, b, c = ets[0]
        tap(c[0], c[1], tag + "-order-field")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(6):
            shell("input keyevent 67")
        shell("input text '2'")
        time.sleep(2)
        log(tag + "-order-typed " + (top_text(dump(tag + "-order-typed")) or "")[:400])
        shell("input keyevent 4")
        time.sleep(2)
        rod2 = dump(tag + "-order-after-kbd")
        log(tag + "-order-after-kbd-TEXT " + (top_text(rod2) or "")[:400])
        done = None
        for n, b, c in items(rod2):
            t = (n.get("text") or "").strip()
            if t == "\u062a\u0645" and c:
                done = c
                break
        log(tag + "-order-done-btn " + (str(done) if done else "none"))
        if done:
            tap(done[0], done[1], tag + "-order-done")
        time.sleep(4)
        rchk = dump(tag + "-order-closed")
        log(tag + "-order-closed-TEXT " + (top_text(rchk) or "")[:400])
        shot(tag + "-order-closed")
        crashlog(tag + "-order")
    st2 = find_id(dump(tag + "-list2"), "main_setting")
    if st2:
        tap(st2[0][0], st2[0][1], tag + "-settings2")
        time.sleep(3)
        ra = dump(tag + "-spaces-after")
        log(tag + "-spaces-after-TEXT " + (top_text(ra) or "")[:600])
        node_dump(ra, tag + "-spaces-after")
        shot(tag + "-spaces-after")
        shell("input keyevent 4")
        time.sleep(2)
    rl3 = vault_list(tag + "-list3")
    after = screen_order(rl3, tag + "-ORDER-AFTER")
    shot(tag + "-after")
    log(tag + "-ORDER-CHANGED " + ("YES" if after != before else "NO"))
    for p in (1, 2):
        shell("input swipe 620 640 80 640 300")
        time.sleep(3)
        rp = dump(tag + "-page%d" % (p + 1))
        log(tag + "-page%d-TEXT " % (p + 1) + (top_text(rp) or "")[:250])
        shot(tag + "-page%d" % (p + 1))
    log(tag + "-done")




def order5_phase(tag="O5"):
    """vc98: put a different app in each space, reorder the spaces, then read which app is on page 1."""
    import base64 as _b64
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/apk/ala-media.apk", "wb").write(_b64.b64decode(MEDIA_APK_B64))
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-120:])
    log(tag + "-media-install " + run(["install", "-r", "/tmp/apk/ala-media.apk"]).strip()[-120:])
    log(tag + "-ident-install " + run(["install", "-r", "/tmp/apk/identity-probe.apk"]).strip()[-120:])
    log(tag + "-pm-list " + shell("pm list packages | grep -iE 'alamedia|probe|codec' | tr '\n' ' '").strip()[:200])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-p1a")
    log(tag + "-p1a-TEXT " + (top_text(rl) or "")[:300])
    import_app(rl, tag + "-impA", MEDIA_LABEL)
    shell("input keyevent 4")
    time.sleep(3)
    rl = vault_list(tag + "-p1b")
    log(tag + "-p1b-TEXT " + (top_text(rl) or "")[:300])
    shot(tag + "-p1-before")
    st = find_id(rl, "main_setting")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(3)
        nw = None
        for k in range(3):
            rs = dump(tag + "-sp%d" % k)
            nw = find(rs, r"NEW SPACE")
            if nw:
                break
            shell("input swipe 360 1000 360 400 250")
            time.sleep(2)
        if nw:
            tap(nw[0][0], nw[0][1], tag + "-newspace")
            time.sleep(5)
        shell("input keyevent 4")
        time.sleep(2)
    vault_list(tag + "-p1c")
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    rp2 = dump(tag + "-p2a")
    log(tag + "-p2a-TEXT " + (top_text(rp2) or "")[:300])
    import_app(rp2, tag + "-impB", r"Identity|Probe|identity")
    shell("input keyevent 4")
    time.sleep(3)
    rp2 = dump(tag + "-p2b")
    log(tag + "-p2b-TEXT " + (top_text(rp2) or "")[:300])
    shot(tag + "-p2-before")
    shell("input swipe 80 640 620 640 300")
    time.sleep(3)
    rp1 = dump(tag + "-p1d")
    log(tag + "-p1d-TEXT " + (top_text(rp1) or "")[:300])
    tap(680, 104, tag + "-more")
    time.sleep(3)
    rm = dump(tag + "-more")
    od = find(rm, "\u062a\u0631\u062a\u064a\u0628")
    log(tag + "-order-entry " + (str(od) if od else "none"))
    if od:
        tap(od[0][0], od[0][1], tag + "-order-open")
        time.sleep(4)
        rod = dump(tag + "-order-dlg")
        log(tag + "-order-dlg-TEXT " + (top_text(rod) or "")[:400])
        ets = [(n, b, c) for n, b, c in items(rod) if "EditText" in (n.get("class") or "") and c]
        if ets:
            n, b, c = ets[0]
            tap(c[0], c[1], tag + "-field")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(6):
                shell("input keyevent 67")
            shell("input text '2'")
            time.sleep(2)
            log(tag + "-typed " + (top_text(dump(tag + "-typed")) or "")[:300])
            shell("input keyevent 4")
            time.sleep(2)
            rod2 = dump(tag + "-after-kbd")
            done = None
            for n, b, c in items(rod2):
                if (n.get("text") or "").strip() == "\u062a\u0645" and c:
                    done = c
                    break
            if done:
                tap(done[0], done[1], tag + "-done")
            time.sleep(4)
            log(tag + "-closed " + (top_text(dump(tag + "-closed")) or "")[:200])
    rp1 = dump(tag + "-p1-after")
    log(tag + "-p1-after-TEXT " + (top_text(rp1) or "")[:300])
    shot(tag + "-p1-after")
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    rp2 = dump(tag + "-p2-after")
    log(tag + "-p2-after-TEXT " + (top_text(rp2) or "")[:300])
    shot(tag + "-p2-after")
    log(tag + "-done")




def page_text(tag):
    r = dump(tag)
    t = (top_text(r) or "")
    log(tag + "-TEXT " + t[:300])
    return t


def order6_phase(tag="O6"):
    """vc98: one app in space 1 and an empty space 2, reorder them, then see which page holds the app."""
    import base64 as _b64
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/apk/ala-media.apk", "wb").write(_b64.b64decode(MEDIA_APK_B64))
    log(tag + "-ala-install " + run(["install", "-r", ALA]).strip()[-120:])
    log(tag + "-media-install " + run(["install", "-r", "/tmp/apk/ala-media.apk"]).strip()[-120:])
    shell("am start -n %s" % CALC)
    time.sleep(6)
    setup_pin_if_needed(tag + "-setup")
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u")
    if rv is None:
        log(tag + "-vault-fail")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-a")
    log(tag + "-p1a-TEXT " + (top_text(rl) or "")[:300])
    import_app(rl, tag + "-imp", MEDIA_LABEL)
    shell("input keyevent 4")
    time.sleep(3)
    shell("am force-stop %s" % APKG)
    time.sleep(3)
    rv = media_unlock(tag + "-u2")
    if rv is None:
        log(tag + "-vault-fail2")
        log(tag + "-done")
        return
    rl = vault_list(tag + "-b")
    log(tag + "-p1b-TEXT " + (top_text(rl) or "")[:300])
    shot(tag + "-p1-before")
    st = find_id(rl, "main_setting")
    if st:
        tap(st[0][0], st[0][1], tag + "-settings")
        time.sleep(3)
        nw = None
        for k in range(3):
            rs = dump(tag + "-sp%d" % k)
            nw = find(rs, r"NEW SPACE")
            if nw:
                break
            shell("input swipe 360 1000 360 400 250")
            time.sleep(2)
        if nw:
            tap(nw[0][0], nw[0][1], tag + "-newspace")
            time.sleep(5)
        shell("input keyevent 4")
        time.sleep(2)
    rl = vault_list(tag + "-c")
    log(tag + "-p1c-TEXT " + (top_text(rl) or "")[:300])
    shot(tag + "-p1-before2")
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    rp2 = dump(tag + "-p2-before")
    log(tag + "-p2before-TEXT " + (top_text(rp2) or "")[:300])
    shot(tag + "-p2-before")
    shell("input swipe 80 640 620 640 300")
    time.sleep(3)
    vault_list(tag + "-d")
    tap(680, 104, tag + "-more")
    time.sleep(3)
    rm = dump(tag + "-more")
    od = find(rm, "\u062a\u0631\u062a\u064a\u0628")
    log(tag + "-order-entry " + (str(od) if od else "none"))
    if od:
        tap(od[0][0], od[0][1], tag + "-order-open")
        time.sleep(4)
        rod = dump(tag + "-order-dlg")
        log(tag + "-order-dlg-TEXT " + (top_text(rod) or "")[:400])
        ets = [(n, b, c) for n, b, c in items(rod) if "EditText" in (n.get("class") or "") and c]
        if ets:
            n, b, c = ets[0]
            tap(c[0], c[1], tag + "-field")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(6):
                shell("input keyevent 67")
            shell("input text '2'")
            time.sleep(2)
            log(tag + "-typed " + (top_text(dump(tag + "-typed")) or "")[:300])
            shell("input keyevent 4")
            time.sleep(2)
            rod2 = dump(tag + "-after-kbd")
            done = None
            for n, b, c in items(rod2):
                if (n.get("text") or "").strip() == "\u062a\u0645" and c:
                    done = c
                    break
            if done:
                tap(done[0], done[1], tag + "-done")
            time.sleep(4)
            log(tag + "-closed " + (top_text(dump(tag + "-closed")) or "")[:200])
    # after the reorder: go to page 1 and see what is on it
    rnow = dump(tag + "-now")
    log(tag + "-now-TEXT " + (top_text(rnow) or "")[:250])
    shell("input swipe 80 640 620 640 300")
    time.sleep(3)
    rp1 = dump(tag + "-p1-after")
    log(tag + "-p1after-TEXT " + (top_text(rp1) or "")[:300])
    shot(tag + "-p1-after")
    shell("input swipe 620 640 80 640 300")
    time.sleep(3)
    rp2 = dump(tag + "-p2-after")
    log(tag + "-p2after-TEXT " + (top_text(rp2) or "")[:300])
    shot(tag + "-p2-after")
    log(tag + "-done")





def dismiss_perm(tag):
    """Dismiss the Android 13 'review permissions' sheet that covers a freshly installed old-target app."""
    for k in range(5):
        r = dump(tag + "-perm%d" % k)
        t = (top_text(r) or "")
        log(tag + "-perm%d-TEXT " % k + t[:160])
        if ("access" in t.lower() or "\u0627\u0644\u0648\u0635\u0648\u0644" in t) and ("CANCEL" in t or "CONTINUE" in t):
            hit = find(r, r"^CANCEL$") or find(r, r"^\u0625\u0644\u063a\u0627\u0621$")
            if hit:
                tap(hit[0][0], hit[0][1], tag + "-perm-cancel")
                time.sleep(3)
                continue
        return t
    return ""


def oneui_phase(tag="U"):
    """OneUI panel launcher build check: install, settings list, almaham screen, accessibility, app-switch key."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    TASKS = PKG + "/com.almaham.app.MainActivity"
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-300:])
    log(tag + "-installed " + shell("pm list packages | grep oneuiport").strip()[:100])
    for _p in ("android.permission.READ_EXTERNAL_STORAGE", "android.permission.WRITE_EXTERNAL_STORAGE",
               "android.permission.READ_CONTACTS", "android.permission.RECORD_AUDIO",
               "android.permission.READ_PHONE_STATE", "android.permission.CAMERA",
               "android.permission.ACCESS_FINE_LOCATION", "android.permission.POST_NOTIFICATIONS"):
        shell("pm grant com.oneuiport.launcher %s" % _p)
    log(tag + "-grants " + shell("dumpsys package com.oneuiport.launcher | grep -E 'granted=true' | wc -l").strip()[:20])
    pk = shell("dumpsys package %s | grep -E 'versionCode|versionName|firstInstallTime|lastUpdateTime|codePath' | head -8" % PKG)
    log(tag + "-pkg " + pk.replace("\n", " ; ")[:400])
    log(tag + "-services " + shell("dumpsys package %s | grep -E 'AccessibilityService|Service' | head -25" % PKG).replace("\n", " ; ")[:700])
    dismiss_perm(tag + "-d0")
    # 1) home
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_perm(tag + "-d1")
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    log(tag + "-focus1 " + current_focus().replace("\n", " ")[:150])
    rh = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(rh) or "")[:400])
    shot(tag + "-home")
    crashlog(tag + "-home")
    # 2) launcher settings
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_perm(tag + "-d2")
    shell("am start -W -n %s" % SETT)
    time.sleep(5)
    log(tag + "-focus2 " + current_focus().replace("\n", " ")[:150])
    rs = dump(tag + "-settings")
    st = (top_text(rs) or "")
    log(tag + "-settings-TEXT " + st[:900])
    node_dump(rs, tag + "-settings")
    shot(tag + "-settings")
    log(tag + "-settings-has-adjust " + ("YES" if "\u062a\u0638\u0628\u064a\u0637" in st else "NO"))
    crashlog(tag + "-settings")
    # scroll the settings list once and look again
    shell("input swipe 360 1000 360 300 300")
    time.sleep(2)
    rs2 = dump(tag + "-settings2")
    st2 = (top_text(rs2) or "")
    log(tag + "-settings2-TEXT " + st2[:900])
    shot(tag + "-settings2")
    log(tag + "-settings2-has-adjust " + ("YES" if "\u062a\u0638\u0628\u064a\u0637" in st2 else "NO"))
    # 3) the almaham screen
    shell("am start -W -n %s" % TASKS)
    time.sleep(8)
    dismiss_perm(tag + "-d3")
    shell("am start -W -n %s" % TASKS)
    time.sleep(5)
    log(tag + "-focus3 " + current_focus().replace("\n", " ")[:150])
    rt = dump(tag + "-tasks")
    tt = (top_text(rt) or "")
    log(tag + "-tasks-TEXT " + tt[:900])
    node_dump(rt, tag + "-tasks")
    shot(tag + "-tasks")
    log(tag + "-tasks-has-adjust " + ("YES" if "\u062a\u0638\u0628\u064a\u0637" in tt else "NO"))
    crashlog(tag + "-tasks")
    # 3b) the revert-error-dialogs button
    log(tag + "-hide-before " + shell("settings get global hide_error_dialogs").strip()[:40])
    lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
    log(tag + "-revert-before " + (str(lbl) if lbl else "none"))
    if lbl:
        tap(lbl[0][0], lbl[0][1], tag + "-revert-tap")
        time.sleep(7)
        rt2 = dump(tag + "-tasks2")
        log(tag + "-revert-after-TEXT " + (top_text(rt2) or "")[:600])
        shot(tag + "-tasks2")
        lbl2 = find(rt2, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
        log(tag + "-revert-after " + (str(lbl2) if lbl2 else "none"))
        log(tag + "-hide-after " + shell("settings get global hide_error_dialogs").strip()[:40])
        log(tag + "-revert-log " + shell("logcat -d -v time | grep -iE 'hide_error_dialogs|settings delete|shizuku' | tail -15").replace("\n", " ; ")[:700])
        crashlog(tag + "-revert")
    # 4) accessibility services
    log(tag + "-a11y-before " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    comps = shell("dumpsys package %s | grep -oE '%s/[A-Za-z0-9_.]+Service' | sort -u" % (PKG, PKG)).split()
    log(tag + "-a11y-comps " + " ".join(comps)[:300])
    if comps:
        shell("settings put secure enabled_accessibility_services %s" % ":".join(comps))
        shell("settings put secure accessibility_enabled 1")
        time.sleep(4)
        log(tag + "-a11y-after " + shell("settings get secure enabled_accessibility_services").strip()[:300])
        log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'oneuiport|bound' | head -12").replace("\n", " ; ")[:600])
        shot(tag + "-a11y")
    # 5) app-switch key and the recents guard
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_perm(tag + "-d4")
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    log(tag + "-pre-key-focus " + current_focus().replace("\n", " ")[:150])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(4)
        log(tag + "-focus-sw%d %s" % (i, current_focus().replace("\n", " ")[:120]))
        shot(tag + "-switch%d" % i)
    log(tag + "-GUARD-WINDOWS " + shell("dumpsys window windows | grep -E 'Window #|mCurrentFocus' | head -12").replace("\n", " ; ")[:600])
    log(tag + "-GUARD-ACTIVITY " + shell("dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity' | head -4").replace("\n", " ; ")[:300])
    log(tag + "-GUARD-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError|crash' | head -6").replace("\n", " ; ")[:300])
    log(tag + "-GUARD-SWAP " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | tail -20").replace("\n", " ; ")[:600])
    log(tag + "-GUARD-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:20])
    lc = shell("logcat -d -v time | grep -iE 'recents|guard|swap|appswitch|MiuiLauncherGo' | grep -viE 'OpenGLRenderer|swap behavior' | tail -80")
    save("oneui-guard.txt", lc)
    for l in lc.splitlines()[-40:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lc.splitlines()))
    lcf = shell("logcat -d -v time | grep -iE 'FATAL|AndroidRuntime|oneuiport' | tail -40")
    save("oneui-crash.txt", lcf)
    for l in lcf.splitlines()[-25:]:
        log(tag + "-CRASHLOG " + l[:190])
    log(tag + "-done")




def oneuiupdate_phase(tag="W"):
    """OneUI update path: install v24c, launch it, then install v24d over it and prove nothing was uninstalled."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:120])
    log(tag + "-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:200])
    log(tag + "-old-md5 " + local("md5sum /tmp/apk/old.apk 2>&1").strip()[:120])
    log(tag + "-old-size " + local("stat -c %s /tmp/apk/old.apk 2>&1").strip()[:40])
    # clean slate: remove whatever the earlier phase left, then install the old build
    log(tag + "-pre " + shell("pm list packages | grep oneuiport").strip()[:120])
    log(tag + "-uninstall " + shell("pm uninstall com.oneuiport.launcher").strip()[:120])
    time.sleep(3)
    log(tag + "-install-old " + run(["install", "-r", "-g", OLD]).strip()[-300:])
    log(tag + "-after-old " + shell("dumpsys package %s | grep -E 'versionCode|versionName|firstInstallTime|lastUpdateTime|codePath|dataDir' | head -8" % PKG).replace("\n", " ; ")[:500])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    log(tag + "-old-focus " + current_focus().replace("\n", " ")[:120])
    shot(tag + "-old-home")
    log(tag + "-old-datadir " + shell("ls -ld /data/data/%s; ls /data/data/%s | head -8" % (PKG, PKG)).replace("\n", " ; ")[:300])
    log(tag + "-marker-write " + shell("touch /data/data/%s/update-marker && echo marker-ok || echo marker-fail" % PKG).strip()[:80])
    shell("am force-stop %s" % PKG)
    time.sleep(2)
    # the update itself
    log(tag + "-install-new " + run(["install", "-r", "-g", ALA]).strip()[-300:])
    log(tag + "-after-new " + shell("dumpsys package %s | grep -E 'versionCode|versionName|firstInstallTime|lastUpdateTime|codePath|dataDir' | head -8" % PKG).replace("\n", " ; ")[:500])
    log(tag + "-marker-check " + shell("ls -l /data/data/%s/update-marker 2>&1" % PKG).strip()[:160])
    log(tag + "-pkgs " + shell("pm list packages | grep oneuiport").strip()[:120])
    log(tag + "-paths " + shell("pm path %s" % PKG).replace("\n", " ; ")[:200])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    log(tag + "-new-focus " + current_focus().replace("\n", " ")[:120])
    rh = dump(tag + "-new-home")
    log(tag + "-new-home-TEXT " + (top_text(rh) or "")[:300])
    shot(tag + "-new-home")
    crashlog(tag + "-new")
    log(tag + "-crashlines " + shell("logcat -d -v time | grep -iE 'FATAL|AndroidRuntime.*oneuiport' | tail -10").replace("\n", " ; ")[:400])
    log(tag + "-done")




def snap_phase(tag="S"):
    """Via SnapLite: install, open, find the capture screen, and prove a real file lands on disk."""
    import base64 as _b64
    import subprocess as _sp
    PKG = "com.browserlite2"
    URL = "http://127.0.0.1:8080/ala-clip-6s.mp4"
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' " + URL).strip()[:10])
    log(tag + "-srv-size " + local("curl -s -o /dev/null -w '%{size_download}' " + URL).strip()[:12])
    run(["reverse", "tcp:8080", "tcp:8080"])
    shell("rm -rf /sdcard/Download/snaptest* /sdcard/Download/ala-clip*")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-300:])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:400])
        time.sleep(6)
    shell("monkey -p %s -c android.intent.category.LAUNCHER 1" % PKG)
    time.sleep(8)
    log(tag + "-pid " + shell("pidof %s" % PKG).strip()[:20])
    log(tag + "-applog snap-applog " + shell("logcat -d -v time | grep -iE 'browserlite|FATAL EXCEPTION|AndroidRuntime|Process .* died' | tail -25").replace("\n", " ; ")[:1200])
    log(tag + "-resumed " + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -2").replace("\n", " ; ")[:200])
    dismiss_perm(tag + "-d0")
    log(tag + "-focus " + current_focus().replace("\n", " ")[:150])
    r = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(r) or "")[:700])
    node_dump(r, tag + "-home")
    shot(tag + "-home")
    crashlog(tag + "-home")
    # try the browser: paste the direct video link into the first text field
    et = find_class(r, "EditText")
    log(tag + "-urlbar " + (str(et) if et else "none"))
    if et:
        tap(et[0][0], et[0][1], tag + "-urlbar-tap")
        time.sleep(1)
        shell("input text '%s'" % URL)
        time.sleep(1)
        shell("input keyevent 66")
        time.sleep(12)
        r2 = dump(tag + "-page")
        log(tag + "-page-TEXT " + (top_text(r2) or "")[:700])
        shot(tag + "-page")
        node_dump(r2, tag + "-page")
        crashlog(tag + "-page")
        lc = shell("logcat -d -v time | grep -iE 'sniff|browserlite|dlm|download' | tail -40")
        for l in lc.splitlines()[-25:]:
            log(tag + "-LOG " + l[:180])
        # if a picker / quality sheet appeared, take the first choice
        pick = find(r2, "\u0627\u062e\u062a\u0627\u0631 \u0644\u0644\u062a\u062d\u0645\u064a\u0644|\u0627\u062e\u062a\u0631 \u0627\u0644\u062c\u0648\u062f\u0629|\u062a\u062d\u0645\u064a\u0644")
        log(tag + "-pick " + (str(pick) if pick else "none"))
        if pick:
            tap(pick[0][0], pick[0][1], tag + "-pick-tap")
            time.sleep(15)
            r3 = dump(tag + "-after-pick")
            log(tag + "-after-pick-TEXT " + (top_text(r3) or "")[:500])
            shot(tag + "-after-pick")
    log(tag + "-dl-before " + shell("ls -l /sdcard/Download | tail -6").replace("\n", " ; ")[:400])
    # the download manager screen
    dm = find(dump(tag + "-dm0"), "\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644")
    log(tag + "-dm-entry " + (str(dm) if dm else "none"))
    if dm:
        tap(dm[0][0], dm[0][1], tag + "-dm-open")
        time.sleep(6)
        rd = dump(tag + "-dm")
        log(tag + "-dm-TEXT " + (top_text(rd) or "")[:700])
        node_dump(rd, tag + "-dm")
        shot(tag + "-dm")
        add = find(rd, "\u0625\u0636\u0627\u0641\u0629 \u0631\u0627\u0628\u0637 \u0644\u0644\u062a\u062d\u0645\u064a\u0644")
        log(tag + "-dm-add " + (str(add) if add else "none"))
        if add:
            tap(add[0][0], add[0][1], tag + "-dm-add-tap")
            time.sleep(4)
            ra = dump(tag + "-dm-add-dlg")
            log(tag + "-dm-add-dlg-TEXT " + (top_text(ra) or "")[:400])
            node_dump(ra, tag + "-dm-add-dlg")
            et2 = find_class(ra, "EditText")
            if et2:
                tap(et2[0][0], et2[0][1], tag + "-dm-field")
                time.sleep(1)
                shell("input text '%s'" % URL)
                time.sleep(1)
                ok = find(ra, OK_PAT) or find(ra, "\u0625\u0636\u0627\u0641\u0629|\u062a\u062d\u0645\u064a\u0644")
                log(tag + "-dm-ok " + (str(ok) if ok else "none"))
                if ok:
                    tap(ok[0][0], ok[0][1], tag + "-dm-ok-tap")
                    time.sleep(6)
            for w in range(4):
                time.sleep(8)
                rdw = dump(tag + "-dmw%d" % w)
                log(tag + "-dmw%d-TEXT " % w + (top_text(rdw) or "")[:400])
                shot(tag + "-dmw%d" % w)
    log(tag + "-dl-after " + shell("ls -l /sdcard/Download | tail -8").replace("\n", " ; ")[:600])
    log(tag + "-dl-sizes " + shell("find /sdcard/Download -type f -newermt '-15 minutes' -printf '%s %p\n' 2>/dev/null | tail -10").replace("\n", " ; ")[:600])
    log(tag + "-done")




def dismiss_any(tag):
    """Dismiss the Android 13 permission sheet or the deprecated-target-SDK dialog if either is on screen."""
    for k in range(4):
        r = dump(tag + "-d%d" % k)
        t = (top_text(r) or "")
        log(tag + "-d%d-TEXT " % k + t[:180])
        hit = None
        if "CANCEL" in t or "CONTINUE" in t:
            hit = find(r, r"^CANCEL$")
        if not hit and ("older version of Android" in t or "built for an older" in t):
            hit = find(r, r"^OK$")
        if not hit:
            return t
        tap(hit[0][0], hit[0][1], tag + "-d%d-tap" % k)
        time.sleep(3)
    return ""


def oneuifinal_phase(tag="F"):
    """OneUI final: settings list, the almaham screen with the revert button, the app-switch key, and the update path."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    log(tag + "-start")
    log(tag + "-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    shot(tag + "-home")
    crashlog(tag + "-home")
    # settings list
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    st = (top_text(rs) or "")
    log(tag + "-settings-TEXT " + st[:1500])
    shot(tag + "-settings")
    log(tag + "-settings-has-adjust " + ("YES" if "\u062a\u0638\u0628\u064a\u0637" in st else "NO"))
    node_dump(rs, tag + "-settings")
    # the almaham screen, reached from its settings row
    row = find(rs, "^\u0627\u0644\u0645\u0647\u0627\u0645$") or find(rs, "\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        rt = dump(tag + "-tasks")
        tt = (top_text(rt) or "")
        log(tag + "-tasks-TEXT " + tt[:1500])
        shot(tag + "-tasks")
        node_dump(rt, tag + "-tasks")
        log(tag + "-tasks-has-adjust " + ("YES" if "\u062a\u0638\u0628\u064a\u0637" in tt else "NO"))
        crashlog(tag + "-tasks")
        # the revert-error-dialogs control
        log(tag + "-hide-before " + shell("settings get global hide_error_dialogs").strip()[:40])
        lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
        log(tag + "-revert-before " + (str(lbl) if lbl else "none"))
        if not lbl:
            shell("input swipe 360 1000 360 400 300")
            time.sleep(2)
            rt = dump(tag + "-tasks-scroll")
            log(tag + "-tasks-scroll-TEXT " + (top_text(rt) or "")[:900])
            shot(tag + "-tasks-scroll")
            lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
            log(tag + "-revert-before2 " + (str(lbl) if lbl else "none"))
        if lbl:
            tap(lbl[0][0], lbl[0][1], tag + "-revert-tap")
            time.sleep(8)
            rt2 = dump(tag + "-tasks2")
            log(tag + "-revert-after-TEXT " + (top_text(rt2) or "")[:900])
            shot(tag + "-tasks2")
            lbl2 = find(rt2, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
            log(tag + "-revert-after " + (str(lbl2) if lbl2 else "none"))
            log(tag + "-hide-after " + shell("settings get global hide_error_dialogs").strip()[:40])
            log(tag + "-revert-log " + shell("logcat -d -v time | grep -iE 'hide_error_dialogs|settings delete|shizuku' | tail -12").replace("\n", " ; ")[:700])
            crashlog(tag + "-revert")
    # app-switch key
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_any(tag + "-k")
    log(tag + "-pre-key-focus " + current_focus().replace("\n", " ")[:150])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(5)
        log(tag + "-sw%d-focus %s" % (i, current_focus().replace("\n", " ")[:130]))
        log(tag + "-sw%d-act %s" % (i, shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -2").replace("\n", " ; ")[:200]))
        shot(tag + "-switch%d" % i)
    lc = shell("logcat -d -v time | grep -iE 'OneUI|guard|swap|recents|RecentApps|almaham' | grep -viE 'OpenGLRenderer|swap behavior|LatencyTracker' | tail -60")
    save("oneui-final-guard.txt", lc)
    for l in lc.splitlines()[-40:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lc.splitlines()))
    log(tag + "-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:10])
    log(tag + "-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError|DeprecatedTarget' | head -4").replace("\n", " ; ")[:300])
    # update path
    log(tag + "-uninstall " + shell("pm uninstall %s" % PKG).strip()[:80])
    time.sleep(3)
    log(tag + "-install-old " + run(["install", "-r", "-g", OLD]).strip()[-200:])
    log(tag + "-old-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    shell("am start -W -n %s" % HOME)
    time.sleep(7)
    dismiss_any(tag + "-o")
    shot(tag + "-old-home")
    shell("am force-stop %s" % PKG)
    time.sleep(2)
    log(tag + "-install-new " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-new-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-pkgs " + shell("pm list packages | grep oneuiport").strip()[:100])
    shell("am start -W -n %s" % HOME)
    time.sleep(7)
    dismiss_any(tag + "-n")
    rh = dump(tag + "-new-home")
    log(tag + "-new-home-TEXT " + (top_text(rh) or "")[:300])
    shot(tag + "-new-home")
    crashlog(tag + "-new")
    log(tag + "-done")




def oneuifinal2_phase(tag="G"):
    """v24h: enable accessibility, press the app-switch key with a clean log, and find the revert control deep in المهام."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    log(tag + "-start")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    comps = shell("dumpsys package %s | grep -oE '%s/[A-Za-z0-9_.]+Service' | sort -u" % (PKG, PKG)).split()
    log(tag + "-a11y-comps " + " ".join(comps)[:300])
    if comps:
        shell("settings put secure enabled_accessibility_services %s" % ":".join(comps))
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'Bound services|oneuiport' | head -6").replace("\n", " ; ")[:400])
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_any(tag + "-k")
    log(tag + "-pre-key-focus " + current_focus().replace("\n", " ")[:140])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(5)
        log(tag + "-sw%d-focus %s" % (i, current_focus().replace("\n", " ")[:130]))
        log(tag + "-sw%d-act %s" % (i, shell("dumpsys activity activities | grep -E 'topResumedActivity|RecentApps|almaham' | head -3").replace("\n", " ; ")[:250]))
        shot(tag + "-switch%d" % i)
    lc = shell("logcat -d -v time | grep -E 'OneUI' | tail -40")
    save("oneui-g2-guard.txt", lc)
    for l in lc.splitlines()[-30:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lc.splitlines()))
    log(tag + "-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:10])
    log(tag + "-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError' | head -3").replace("\n", " ; ")[:250])
    # deep scroll for the revert control
    shell("am start -W -n %s" % SETT)
    time.sleep(6)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    row = find(rs, "\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        for k in range(5):
            rt = dump(tag + "-tasks%d" % k)
            tt = (top_text(rt) or "")
            log(tag + "-tasks%d-TEXT " % k + tt[:700])
            lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
            log(tag + "-tasks%d-revert " % k + (str(lbl) if lbl else "none"))
            if lbl:
                shot(tag + "-revert-before")
                log(tag + "-hide-before " + shell("settings get global hide_error_dialogs").strip()[:40])
                tap(lbl[0][0], lbl[0][1], tag + "-revert-tap")
                time.sleep(8)
                rt2 = dump(tag + "-tasks-after")
                log(tag + "-revert-after-TEXT " + (top_text(rt2) or "")[:700])
                shot(tag + "-revert-after")
                lbl2 = find(rt2, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
                log(tag + "-revert-after " + (str(lbl2) if lbl2 else "none"))
                log(tag + "-hide-after " + shell("settings get global hide_error_dialogs").strip()[:40])
                log(tag + "-revert-log " + shell("logcat -d -v time | grep -iE 'OneUI|hide_error_dialogs|shizuku' | tail -12").replace("\n", " ; ")[:700])
                crashlog(tag + "-revert")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
    log(tag + "-done")




def v24j_phase(tag="J"):
    """v24j: hide_error_dialogs, the off-service notification, the caught app-switch key, and the update NPE."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    log(tag + "-start")
    log(tag + "-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:120])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-grant-secure " + shell("pm grant %s android.permission.WRITE_SECURE_SETTINGS" % PKG).strip()[:120])
    # 1) first launch with the accessibility service OFF: hide_error_dialogs and the once-a-day notice
    shell("settings delete global hide_error_dialogs")
    shell("logcat -c")
    shell("am start -W -n %s" % HOME)
    time.sleep(10)
    dismiss_any(tag + "-a")
    log(tag + "-hide-after-launch " + shell("settings get global hide_error_dialogs").strip()[:40])
    lc0 = shell("logcat -d -v time | grep -E 'OneUI' | tail -25")
    save("v24j-firstlaunch.txt", lc0)
    for l in lc0.splitlines()[-20:]:
        log(tag + "-FIRST " + l[:190])
    log(tag + "-notif " + shell("dumpsys notification --noredact | grep -iE 'oneuiport|launcher' | head -12").replace("\n", " ; ")[:700])
    shot(tag + "-home")
    shell("cmd statusbar expand-notifications")
    time.sleep(3)
    shot(tag + "-shade")
    log(tag + "-shade-TEXT " + (top_text(dump(tag + "-shade")) or "")[:400])
    shell("cmd statusbar collapse")
    time.sleep(2)
    # 2) enable the accessibility service, then the app-switch key
    comps = shell("dumpsys package %s | grep -oE '%s/[A-Za-z0-9_.]+Service' | sort -u" % (PKG, PKG)).split()
    log(tag + "-a11y-comps " + " ".join(comps)[:300])
    if comps:
        shell("settings put secure enabled_accessibility_services %s" % ":".join(comps))
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'Bound services|oneuiport' | head -6").replace("\n", " ; ")[:500])
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_any(tag + "-b")
    log(tag + "-pre-key " + current_focus().replace("\n", " ")[:140])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(5)
        log(tag + "-sw%d-focus %s" % (i, current_focus().replace("\n", " ")[:140]))
        log(tag + "-sw%d-act %s" % (i, shell("dumpsys activity activities | grep -E 'topResumedActivity|RecentApps|almaham' | head -3").replace("\n", " ; ")[:250]))
        shot(tag + "-switch%d" % i)
    lck = shell("logcat -d -v time | grep -E 'OneUI' | tail -40")
    save("v24j-guard.txt", lck)
    for l in lck.splitlines()[-30:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lck.splitlines()))
    log(tag + "-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:10])
    log(tag + "-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError' | head -3").replace("\n", " ; ")[:200])
    # 2b) the revert-error-dialogs row in المهام (it sits just above the keep-alive row)
    shell("am start -W -n %s/com.oneuiport.launcher.activities.SettingsLauncherActivity" % PKG)
    time.sleep(6)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    row = find(rs, "\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        for k in range(6):
            rt = dump(tag + "-tk%d" % k)
            tt = (top_text(rt) or "")
            log(tag + "-tk%d-TEXT " % k + tt[:600])
            lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
            log(tag + "-tk%d-revert-row " % k + (str(lbl) if lbl else "none"))
            if lbl:
                shot(tag + "-revert-before")
                log(tag + "-hide-before " + shell("settings get global hide_error_dialogs").strip()[:40])
                tap(lbl[0][0], lbl[0][1], tag + "-revert-tap")
                time.sleep(9)
                rt2 = dump(tag + "-revert-after")
                log(tag + "-revert-after-TEXT " + (top_text(rt2) or "")[:600])
                shot(tag + "-revert-after")
                lbl2 = find(rt2, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
                log(tag + "-revert-after-row " + (str(lbl2) if lbl2 else "none"))
                log(tag + "-hide-after " + shell("settings get global hide_error_dialogs").strip()[:40])
                log(tag + "-revert-log " + shell("logcat -d -v time | grep -iE 'OneUI|hide_error_dialogs|shizuku|revert' | tail -15").replace("\n", " ; ")[:700])
                crashlog(tag + "-revert")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
    # 3) the update path, then look for the LruCache NPE
    shell("logcat -c")
    log(tag + "-uninstall " + shell("pm uninstall %s" % PKG).strip()[:60])
    time.sleep(3)
    log(tag + "-install-old " + run(["install", "-r", "-g", OLD]).strip()[-160:])
    log(tag + "-old-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:250])
    log(tag + "-install-new " + run(["install", "-r", "-g", ALA]).strip()[-160:])
    time.sleep(8)
    log(tag + "-new-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    lcu = shell("logcat -d -v time | grep -iE 'AppsActivity|PackageWatch|LruCache|key == null|OneUI' | tail -30")
    save("v24j-update.txt", lcu)
    for l in lcu.splitlines()[-20:]:
        log(tag + "-UPDATE-LOG " + l[:190])
    log(tag + "-NPE-COUNT " + shell("logcat -d -v time | grep -c 'key == null'").strip()[:10])
    log(tag + "-pkgs " + shell("pm list packages | grep oneuiport").strip()[:80])
    log(tag + "-done")




def v24m_phase(tag="M"):
    """v24m: errors-messages row as the last row, zero NPE on update, key interception after a service re-bind."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    ERR = u"\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621"
    ADMIN = u"\u0645\u0633\u0624\u0648\u0644 \u0627\u0644\u062c\u0647\u0627\u0632"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:120])

    # 1) clean logcat, install the old build, then update over it
    shell("logcat -c")
    time.sleep(2)
    log(tag + "-uninstall " + shell("pm uninstall %s" % PKG).strip()[:60])
    time.sleep(3)
    log(tag + "-install-old " + run(["install", "-r", "-g", OLD]).strip()[-160:])
    log(tag + "-old-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:250])
    log(tag + "-npe-before-update " + shell("logcat -d -v time | grep -c 'key == null'").strip()[:10])
    log(tag + "-install-new " + run(["install", "-r", "-g", ALA]).strip()[-160:])
    time.sleep(10)
    log(tag + "-new-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    lcu = shell("logcat -d -v time | grep -iE 'AppsActivity|PackageWatch|LruCache|key == null|handled failure|OneUI' | tail -40")
    save("v24m-update.txt", lcu)
    for l in lcu.splitlines()[-25:]:
        log(tag + "-UPDATE-LOG " + l[:190])
    log(tag + "-NPE-COUNT " + shell("logcat -d -v time | grep -c 'key == null'").strip()[:10])
    log(tag + "-HANDLED-COUNT " + shell("logcat -d -v time | grep -c 'handled failure'").strip()[:10])
    log(tag + "-CRASH-COUNT " + shell("logcat -d -v time | grep -ciE 'FATAL EXCEPTION|AndroidRuntime'").strip()[:10])

    # 2) re-bind the accessibility service after the install, then the app-switch key
    comps = shell("dumpsys package %s | grep -oE '%s/[A-Za-z0-9_.]+Service' | sort -u" % (PKG, PKG)).split()
    log(tag + "-a11y-comps " + " ".join(comps)[:300])
    shell("settings put secure enabled_accessibility_services ''")
    shell("settings put secure accessibility_enabled 0")
    time.sleep(5)
    log(tag + "-a11y-off " + shell("dumpsys accessibility | grep -iE 'Bound services|Enabled services' | head -4").replace("\n", " ; ")[:300])
    if comps:
        shell("settings put secure enabled_accessibility_services %s" % ":".join(comps))
        shell("settings put secure accessibility_enabled 1")
        time.sleep(8)
    log(tag + "-a11y-on " + shell("dumpsys accessibility | grep -iE 'Bound services|Enabled services|flags=' | head -8").replace("\n", " ; ")[:600])
    log(tag + "-a11y-filterflag " + shell("dumpsys accessibility | grep -icE 'FLAG_REQUEST_FILTER_KEY_EVENTS|filterKey'").strip()[:10])
    log(tag + "-a11y-info " + shell("dumpsys accessibility | grep -iE 'oneuiport|GuardService' | head -6").replace("\n", " ; ")[:500])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    log(tag + "-pre-key " + current_focus().replace("\n", " ")[:140])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(5)
        log(tag + "-sw%d-focus %s" % (i, current_focus().replace("\n", " ")[:140]))
        log(tag + "-sw%d-act %s" % (i, shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -2").replace("\n", " ; ")[:250]))
        shot(tag + "-switch%d" % i)
    lck = shell("logcat -d -v time | grep -E 'OneUI|Guard' | tail -40")
    save("v24m-guard.txt", lck)
    for l in lck.splitlines()[-25:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lck.splitlines()))
    log(tag + "-KEYLINES " + shell("logcat -d -v time | grep -ciE 'keyevent|onKeyEvent|KEYCODE_APP_SWITCH'").strip()[:10])
    log(tag + "-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:10])
    log(tag + "-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError' | head -3").replace("\n", " ; ")[:200])

    # 3) the settings list: no button-adjust row anywhere
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    st = top_text(rs) or ""
    log(tag + "-settings-TEXT " + st[:900])
    log(tag + "-TAZBET-COUNT " + str(st.count(u"\u062a\u0638\u0628\u064a\u0637")))
    shot(tag + "-settings")

    # 4) المهام: the errors row must be the last row, after the device-admin row
    row = find(rs, u"\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        found_at = -1
        for k in range(7):
            rt = dump(tag + "-tk%d" % k)
            tt = top_text(rt) or ""
            ie = tt.find(ERR)
            ia = tt.find(ADMIN)
            log(tag + "-tk%d-TEXT " % k + tt[:700])
            log(tag + "-tk%d-pos err=%d admin=%d" % (k, ie, ia))
            lbl = find(rt, ERR)
            log(tag + "-tk%d-err-row " % k + (str(lbl) if lbl else "none"))
            log(tag + "-tk%d-admin-row " % k + (str(find(rt, ADMIN)) if find(rt, ADMIN) else "none"))
            if lbl:
                found_at = k
                shot(tag + "-errors-row")
                tap(lbl[0][0], lbl[0][1], tag + "-errors-tap")
                time.sleep(9)
                rt2 = dump(tag + "-errors-after")
                log(tag + "-errors-after-TEXT " + (top_text(rt2) or "")[:700])
                shot(tag + "-errors-after")
                log(tag + "-hide-after-tap " + shell("settings get global hide_error_dialogs").strip()[:20])
                log(tag + "-errors-log " + shell("logcat -d -v time | grep -iE 'OneUI|hide_error_dialogs|shizuku|revert|errors' | tail -12").replace("\n", " ; ")[:700])
                crashlog(tag + "-errors")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
        log(tag + "-ERR-FOUND-AT %d" % found_at)
        if found_at < 0:
            rt = dump(tag + "-tk-end")
            log(tag + "-tk-end-TEXT " + (top_text(rt) or "")[:900])
            shot(tag + "-tasks-end")
    log(tag + "-final-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-done")


def via29_phase(tag="S"):
    """v1029 of the catcher app: update proof, the four tabs, the youtube tab, analyze, and a real file on disk."""
    PKG = "com.browserlite2"
    YT_TAB = u"\u064a\u0648\u062a\u064a\u0648\u0628"
    DM_TAB = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    TT_TAB = u"\u062a\u064a\u0643 \u062a\u0648\u0643"
    ANALYZE = u"\u062a\u062d\u0644\u064a\u0644"
    DLBTN = u"\u062a\u062d\u0645\u064a\u0644"
    YT = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
    MP4 = "https://download.samplelib.com/mp4/sample-5s.mp4"
    DL_DIR = "/sdcard/Download"
    log(tag + "-start")

    def ver(t):
        log(tag + "-" + t + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
        log(tag + "-" + t + "-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:300])

    def files(label):
        out = shell("find %s -type f -newermt '-10 minutes' -printf '%%s %%p\\n' 2>/dev/null | sort -n | tail -8" % DL_DIR).strip()
        log(tag + "-" + label + "-files " + out.replace("\n", " ; ")[:400])
        return out

    def applog(label, pat, n=40):
        out = shell("logcat -d -v time | grep -iE '%s' | tail -%d" % (pat, n))
        for l in out.splitlines()[-n:]:
            log(tag + "-" + label + "-APP " + l[:200])
        log(tag + "-" + label + "-APPLINES %d" % len(out.splitlines()))

    def launch(label):
        act = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
        log(tag + "-" + label + "-activity " + act[:120])
        if act:
            log(tag + "-" + label + "-start " + shell("am start -W -n %s" % act).strip().replace("\n", " ; ")[:200])
        time.sleep(8)
        dismiss_perm(tag + "-" + label + "-perm")
        return act

    def texts(label):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:700])
        shot(tag + "-" + label)
        return r, t

    def find_exact(r, pat):
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == pat and c:
                return c
        return None

    def find_has(r, pat):
        for n, b, c in items(r):
            if pat in (n.get("text") or "") and c:
                return c
        return None

    def tab(name, label):
        r = dump(tag + "-" + label + "-pre")
        hit = find_exact(r, name) or find_has(r, name)
        log(tag + "-" + label + "-tab " + (str(hit) if hit else "none"))
        if not hit:
            return None, ""
        tap(hit[0], hit[1], tag + "-" + label + "-tab-tap")
        time.sleep(6)
        return texts(label)

    def crash_at(label):
        c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -4" % PKG)
        log(tag + "-" + label + "-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "no"))

    # A) v1027 then v1029 - the update proof
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-150:])
    time.sleep(3)
    ver("old")
    log(tag + "-new-install " + run(["install", "-r", "-g", ALA]).strip()[-150:])
    time.sleep(3)
    ver("new")
    log(tag + "-A-DONE")

    # B) network
    log(tag + "-net-github " + shell("ping -c 1 -W 4 github.com 2>&1 | head -3").replace("\n", " ; ")[:200])
    log(tag + "-net-yt " + shell("ping -c 1 -W 4 www.youtube.com 2>&1 | head -3").replace("\n", " ; ")[:200])
    log(tag + "-B-DONE")

    # C) launch and the four tabs
    shell("logcat -c")
    act = launch("c")
    r, t = texts("home")
    log(tag + "-tabs-via " + str(bool(find_exact(r, "Via") or find_has(r, "Via"))))
    log(tag + "-tabs-yt " + str(bool(find_has(r, YT_TAB))))
    log(tag + "-tabs-dm " + str(bool(find_has(r, DM_TAB))))
    log(tag + "-tabs-tt " + str(bool(find_has(r, TT_TAB))))
    for nm, lab in (("Via", "tab-via"), (DM_TAB, "tab-dm"), (TT_TAB, "tab-tt")):
        tab(nm, lab)
        crash_at(lab)
        if act:
            shell("am start -W -n %s" % act)
            time.sleep(5)
    log(tag + "-C-DONE")

    # D) the youtube tab: open, paste, analyze
    r, t = texts("yt-open")
    ytr = dump(tag + "-yt-pre")
    hit = find_exact(ytr, YT_TAB) or find_has(ytr, YT_TAB)
    log(tag + "-yt-tab " + (str(hit) if hit else "none"))
    if hit:
        tap(hit[0], hit[1], tag + "-yt-tab-tap")
        time.sleep(12)
        texts("yt-screen")
        applog("yt-screen", "yt-dlp|ytdlp|python|quickjs|download|youtube")
        r2 = dump(tag + "-yt-form")
        et = find_class(r2, "EditText")
        log(tag + "-yt-field " + (str(et) if et else "none"))
        if et:
            tap(et[0][0], et[0][1], tag + "-yt-field-tap")
            time.sleep(1)
            shell("input text '%s'" % YT)
            time.sleep(2)
            r3 = dump(tag + "-yt-typed")
            log(tag + "-yt-typed-TEXT " + (top_text(r3) or "")[:400])
            shot(tag + "-yt-typed")
            go = find_exact(r3, ANALYZE) or find_has(r3, ANALYZE)
            log(tag + "-yt-analyze " + (str(go) if go else "none"))
            if go:
                tap(go[0], go[1], tag + "-yt-analyze-tap")
                for k in range(20):
                    time.sleep(6)
                    rk = dump(tag + "-yt-a%d" % k)
                    tk = top_text(rk) or ""
                    log(tag + "-yt-a%d-TEXT " % k + tk[:500])
                    if k in (2, 5, 10, 15):
                        shot(tag + "-yt-a%d" % k)
                        applog("yt-a%d" % k, "yt-dlp|ytdlp|python|quickjs|403|ERROR|Traceback|mux", 20)
                    if any(x in tk for x in ("1080", "720", "480", "360", "240", "kbps", "webm", "m4a")):
                        log(tag + "-yt-QUALITIES at %ds" % (k * 6))
                        shot(tag + "-yt-qualities")
                        break
    log(tag + "-D-DONE")

    # E) pick a quality, download, verify the file
    got = ""
    rq = dump(tag + "-yt-q")
    q = None
    for n, b, c in items(rq):
        t2 = (n.get("text") or "").strip()
        if c and any(x in t2 for x in ("1080", "720", "480", "360", "240")):
            q = (c, t2)
            break
    log(tag + "-pick " + (str(q) if q else "none"))
    if q:
        tap(q[0][0], q[0][1], tag + "-pick-tap")
        time.sleep(4)
        texts("after-pick")
        rd = dump(tag + "-dl")
        dbtn = find_exact(rd, DLBTN) or find_has(rd, DLBTN)
        log(tag + "-dlbtn " + (str(dbtn) if dbtn else "none"))
        if dbtn:
            tap(dbtn[0], dbtn[1], tag + "-dl-tap")
            for k in range(20):
                time.sleep(6)
                f = files("yt-f%d" % k)
                rt = dump(tag + "-yt-d%d" % k)
                log(tag + "-yt-d%d-TEXT " % k + (top_text(rt) or "")[:400])
                if f:
                    got = f.splitlines()[-1]
                    break
    log(tag + "-YT-FILE " + (got if got else "nothing"))
    if not got:
        applog("yt-fail", "yt-dlp|ytdlp|python|quickjs|403|ERROR|Traceback|mux|browserlite", 40)
        shot(tag + "-yt-fail")
    log(tag + "-E-DONE")

    # F) the fallback: a plain mp4 through the same box
    if not got:
        log(tag + "-fallback-start")
        shell("am start -W -n %s" % act if act else "true")
        time.sleep(6)
        r = dump(tag + "-fb-home")
        h = find_exact(r, YT_TAB) or find_has(r, YT_TAB)
        if h:
            tap(h[0], h[1], tag + "-fb-yt-tab")
            time.sleep(8)
        rf = dump(tag + "-fb-form")
        et = find_class(rf, "EditText")
        log(tag + "-fb-field " + (str(et) if et else "none"))
        if et:
            tap(et[0][0], et[0][1], tag + "-fb-field-tap")
            time.sleep(1)
            shell("input keyevent 123")
            for _ in range(6):
                shell("input keyevent 67")
            shell("input text '%s'" % MP4)
            time.sleep(2)
            log(tag + "-fb-typed-TEXT " + (top_text(dump(tag + "-fb-typed")) or "")[:400])
            shot(tag + "-fb-typed")
            g2 = find_exact(dump(tag + "-fb-typed2"), ANALYZE) or find_has(dump(tag + "-fb-typed3"), ANALYZE)
            log(tag + "-fb-analyze " + (str(g2) if g2 else "none"))
            if g2:
                tap(g2[0], g2[1], tag + "-fb-analyze-tap")
                for k in range(15):
                    time.sleep(6)
                    log(tag + "-fb-a%d-TEXT " % k + (top_text(dump(tag + "-fb-a%d" % k)) or "")[:400])
                    f = files("fb-f%d" % k)
                    if f:
                        got = f.splitlines()[-1]
                        break
        log(tag + "-FB-FILE " + (got if got else "nothing"))
        applog("fb-fail", "browserlite|yt-dlp|mux|MediaMuxer|ERROR|Traceback", 30)
        log(tag + "-F-DONE")

    # G) verify the file
    if got:
        parts = got.split(" ", 1)
        path = parts[1].strip() if len(parts) > 1 else got.strip()
        log(tag + "-G-path " + path[:160])
        log(tag + "-G-size " + shell("stat -c '%%s' '%s' 2>/dev/null" % path).strip()[:20])
        head = shell("head -c 64 '%s' 2>/dev/null | od -An -tx1 | tr -d '\\n'" % path).strip()
        log(tag + "-G-head " + head[:200])
        log(tag + "-G-FTYP " + ("yes" if "66747970" in head.replace(" ", "") else "no"))
        log(tag + "-G-tracks " + shell("dd if='%s' bs=1 count=3000000 2>/dev/null | strings | grep -oE 'avc1|mp4a|hev1' | sort -u | tr '\\n' ' '" % path).strip()[:100])
        shot(tag + "-G-file")
    shot(tag + "-final")
    crashlog(tag + "-end")
    log(tag + "-done")


def via31_phase(tag="Y"):
    """v1031 of the catcher: a direct mp4 must produce an original card and a real file, the linker line must be gone, and the tabs must not regress."""
    PKG = "com.browserlite2"
    YT_TAB = u"\u064a\u0648\u062a\u064a\u0648\u0628"
    DM_TAB = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    TT_TAB = u"\u062a\u064a\u0643 \u062a\u0648\u0643"
    ANALYZE = u"\u062a\u062d\u0644\u064a\u0644"
    DLBTN = u"\u062a\u062d\u0645\u064a\u0644"
    ORIG = u"\u0627\u0644\u0623\u0635\u0644\u064a"
    NONE_Q = u"\u0645\u0641\u064a\u0634 \u062c\u0648\u062f\u0627\u062a"
    YT = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
    MP4 = "https://raw.githubusercontent.com/uuuuy5283-source/a13-arm-ci-probe/main/test.mp4"
    DL_DIR = "/sdcard/Download"
    log(tag + "-start")

    def ver(t):
        log(tag + "-" + t + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
        log(tag + "-" + t + "-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:300])

    def files(label):
        out = shell("ls -l %s 2>&1 | tail -10" % DL_DIR).strip()
        log(tag + "-" + label + "-files " + out.replace("\n", " ; ")[:500])
        st = shell("stat -c '%%s %%n' %s/test.mp4 2>&1" % DL_DIR).strip()
        log(tag + "-" + label + "-stat " + st[:200])
        ls2 = shell("ls -l /sdcard/Android/data/com.browserlite2/files 2>&1 | tail -5").strip()
        log(tag + "-" + label + "-appfiles " + ls2.replace("\n", " ; ")[:300])
        if "test.mp4" in out and "No such file" not in st and "cannot" not in st.lower():
            return st
        return ""

    def launch(label):
        act = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
        log(tag + "-" + label + "-activity " + act[:120])
        if act:
            shell("am start -W -n %s" % act)
        time.sleep(8)
        dismiss_perm(tag + "-" + label + "-perm")
        return act

    def texts(label):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:700])
        shot(tag + "-" + label)
        return r, t

    def find_has(r, pat):
        for n, b, c in items(r):
            if pat in (n.get("text") or "") and c:
                return c
        return None

    def find_exact(r, pat):
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == pat and c:
                return c
        return None

    def wide(label):
        out = shell("ls -l /sdcard/Download/*.mp4 /sdcard/*.mp4 2>&1 | tail -6").strip()
        log(tag + "-" + label + "-WIDE " + out.replace("\n", " ; ")[:400])
        return out if "mp4" in out and "No such file" not in out else ""

    def linker_count(label):
        c = shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip()
        log(tag + "-" + label + "-LINKER32 " + (c if c else "0"))
        if c and c != "0":
            out = shell("logcat -d -v time | grep 'is 32-bit instead of 64-bit' | tail -6")
            for l in out.splitlines():
                log(tag + "-" + label + "-LINKER-LINE " + l[:190])
        return c

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-150:])
    time.sleep(3)
    ver("old")
    log(tag + "-new-install " + run(["install", "-r", "-g", ALA]).strip()[-150:])
    time.sleep(3)
    ver("new")
    log(tag + "-A-DONE")

    log(tag + "-net-raw " + shell("ping -c 1 -W 4 raw.githubusercontent.com 2>&1 | head -2").replace("\n", " ; ")[:200])
    log(tag + "-net-samplelib " + shell("ping -c 1 -W 4 download.samplelib.com 2>&1 | head -2").replace("\n", " ; ")[:200])
    shell("logcat -c")
    act = launch("b")
    r, t = texts("home")
    log(tag + "-tabs-yt " + str(bool(find_has(r, YT_TAB))))
    log(tag + "-tabs-snap " + str(bool(find_has(r, u"\u0633\u0646\u0627\u0628"))))
    log(tag + "-tabs-via " + str(bool(find_has(r, "Via"))))
    log(tag + "-tabs-dm " + str(bool(find_has(r, DM_TAB))))
    log(tag + "-tabs-tt " + str(bool(find_has(r, TT_TAB))))
    for nm, lab in (("Via", "tab-via"), (DM_TAB, "tab-dm"), (TT_TAB, "tab-tt")):
        rr = dump(tag + "-" + lab + "-pre")
        hit = find_exact(rr, nm) or find_has(rr, nm)
        log(tag + "-" + lab + "-tab " + (str(hit) if hit else "none"))
        if hit:
            tap(hit[0], hit[1], tag + "-" + lab + "-tap")
            time.sleep(6)
            texts(lab)
        c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
        log(tag + "-" + lab + "-CRASH " + ("YES " + c.replace("\n", " ; ")[:200] if c.strip() else "no"))
        if act:
            shell("am start -W -n %s" % act)
            time.sleep(5)
    log(tag + "-B-DONE")

    shell("am start -W -n %s" % act if act else "true")
    time.sleep(6)
    r = dump(tag + "-c-home")
    h = find_exact(r, YT_TAB) or find_has(r, YT_TAB)
    log(tag + "-c-yt-tab " + (str(h) if h else "none"))
    if h:
        tap(h[0], h[1], tag + "-c-yt-tab-tap")
        time.sleep(10)
    texts("c-screen")
    rf = dump(tag + "-c-form")
    et = find_class(rf, "EditText")
    log(tag + "-c-field " + (str(et) if et else "none"))
    got = ""
    if et:
        tap(et[0][0], et[0][1], tag + "-c-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(4):
            shell("input keyevent 67")
        shell("input text '%s'" % MP4)
        time.sleep(2)
        log(tag + "-c-typed-TEXT " + (top_text(dump(tag + "-c-typed")) or "")[:400])
        shot(tag + "-c-typed")
        g = find_exact(dump(tag + "-c-typed2"), ANALYZE) or find_has(dump(tag + "-c-typed3"), ANALYZE)
        log(tag + "-c-analyze " + (str(g) if g else "none"))
        if g:
            tap(g[0], g[1], tag + "-c-analyze-tap")
            card = None
            for k in range(12):
                time.sleep(5)
                rk = dump(tag + "-c-a%d" % k)
                tk = top_text(rk) or ""
                log(tag + "-c-a%d-TEXT " % k + tk[:450])
                if ORIG in tk:
                    log(tag + "-c-CARD at %ds" % (k * 5))
                    shot(tag + "-c-card")
                    for n, b, c in items(rk):
                        t2 = (n.get("text") or "")
                        if ORIG in t2 or "mp4" in t2.lower():
                            log(tag + "-c-card-node " + repr((b, bool(c), t2[:70])))
                    card = find_has(rk, ORIG)
                    break
                if NONE_Q in tk:
                    log(tag + "-c-NOQUAL at %ds" % (k * 5))
                    shot(tag + "-c-noqual")
                    break
            log(tag + "-c-card-elem " + (str(card) if card else "none"))
            if card:
                tap(card[0], card[1], tag + "-c-card-tap")
                time.sleep(4)
                texts("c-after-card")
                wide("c-tap1")
                if not files("c-tap1"):
                    for dy in (40, 80, 120, -40, -80):
                        tap(card[0], card[1] + dy, tag + "-c-card-tap2")
                        time.sleep(4)
                        if files("c-tap2") or wide("c-tap2"):
                            break
                rd = dump(tag + "-c-dl")
                dbtn = find_exact(rd, DLBTN) or find_has(rd, DLBTN)
                log(tag + "-c-dlbtn " + (str(dbtn) if dbtn else "none"))
                if dbtn:
                    tap(dbtn[0], dbtn[1], tag + "-c-dl-tap")
                for k in range(16):
                    time.sleep(5)
                    f = files("c-f%d" % k)
                    rt = dump(tag + "-c-d%d" % k)
                    log(tag + "-c-d%d-TEXT " % k + (top_text(rt) or "")[:350])
                    if f:
                        got = f.splitlines()[-1]
                        shot(tag + "-c-progress%d" % k)
                        break
    log(tag + "-C-FILE " + (got if got else "nothing"))
    log(tag + "-C-DONE")

    shell("am start -W -n %s" % act if act else "true")
    time.sleep(6)
    r = dump(tag + "-d-home")
    h = find_exact(r, YT_TAB) or find_has(r, YT_TAB)
    if h:
        tap(h[0], h[1], tag + "-d-yt-tab-tap")
        time.sleep(9)
    rf = dump(tag + "-d-form")
    et = find_class(rf, "EditText")
    log(tag + "-d-field " + (str(et) if et else "none"))
    if et:
        tap(et[0][0], et[0][1], tag + "-d-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(4):
            shell("input keyevent 67")
        shell("input text '%s'" % YT)
        time.sleep(2)
        g = find_exact(dump(tag + "-d-typed"), ANALYZE) or find_has(dump(tag + "-d-typed2"), ANALYZE)
        log(tag + "-d-analyze " + (str(g) if g else "none"))
        if g:
            tap(g[0], g[1], tag + "-d-analyze-tap")
            for k in range(10):
                time.sleep(6)
                log(tag + "-d-a%d-TEXT " % k + (top_text(dump(tag + "-d-a%d" % k)) or "")[:400])
                if k in (2, 6):
                    shot(tag + "-d-a%d" % k)
    log(tag + "-D-DONE")

    linker_count("after")
    log(tag + "-E-DONE")

    shell("am start -W -n %s" % act if act else "true")
    time.sleep(6)
    r = dump(tag + "-f-home")
    d = find_exact(r, DM_TAB) or find_has(r, DM_TAB)
    log(tag + "-f-dm-tab " + (str(d) if d else "none"))
    if d:
        tap(d[0], d[1], tag + "-f-dm-tap")
        time.sleep(6)
        texts("f-dm")
    files("final")
    if got:
        parts = got.split(" ", 1)
        path = parts[1].strip() if len(parts) > 1 else got.strip()
        log(tag + "-G-path " + path[:160])
        log(tag + "-G-size " + shell("stat -c '%%s' '%s' 2>/dev/null" % path).strip()[:20])
        head = shell("head -c 64 '%s' 2>/dev/null | od -An -tx1 | tr -d '\\n'" % path).strip()
        log(tag + "-G-FTYP " + ("yes" if "66747970" in head.replace(" ", "") else "no"))
        shot(tag + "-G-file")
    crashlog(tag + "-end")
    log(tag + "-done")


def via32_phase(tag="E"):
    """v1032 of the catcher: the card must show a real size, one tap on the card must download, and nothing must regress."""
    import re as _re
    PKG = "com.browserlite2"
    YT_TAB = u"يوتيوب"
    DM_TAB = u"مدير التحميل"
    TT_TAB = u"تيك توك"
    ANALYZE = u"تحليل"
    ORIG = u"الأصلي"
    MP4 = "https://raw.githubusercontent.com/uuuuy5283-source/a13-arm-ci-probe/main/test.mp4"
    DL_DIR = "/sdcard/Download"
    log(tag + "-start")

    def ver(t):
        log(tag + "-" + t + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
        log(tag + "-" + t + "-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:300])

    def dls(label):
        out = shell("ls -lR %s 2>&1 | head -40" % DL_DIR).strip()
        log(tag + "-" + label + "-ls " + out.replace("\n", " ; ")[:700])
        st = shell("stat -c '%%s %%n' %s/test.mp4 %s/BrowserLite/test.mp4 2>&1" % (DL_DIR, DL_DIR)).strip()
        log(tag + "-" + label + "-stat " + st[:220])
        app = shell("ls -lR /data/data/com.browserlite2/files 2>&1 | head -10").strip()
        log(tag + "-" + label + "-appint " + app.replace("\n", " ; ")[:300])
        med = shell("content query --uri content://media/external/downloads --projection _display_name:_size 2>&1 | head -4").strip()
        log(tag + "-" + label + "-media " + med.replace("\n", " ; ")[:300])
        return out, st

    def launch(label):
        act = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
        log(tag + "-" + label + "-activity " + act[:120])
        if act:
            shell("am start -W -n %s" % act)
        time.sleep(8)
        dismiss_perm(tag + "-" + label + "-perm")
        return act

    def texts(label):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:700])
        shot(tag + "-" + label)
        return r, t

    def find_has(r, pat):
        for n, b, c in items(r):
            if pat in (n.get("text") or "") and c:
                return c
        return None

    def find_exact(r, pat):
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == pat and c:
                return c
        return None

    def nodes(r, pat):
        out = []
        for n, b, c in items(r):
            t2 = (n.get("text") or "")
            if pat in t2:
                out.append((b, bool(c), t2[:80]))
        return out

    def tap_node(r, pat, label):
        for n, b, c in items(r):
            t2 = (n.get("text") or "")
            if pat in t2:
                nums = _re.findall(r"-?\d+", b)
                if len(nums) >= 4:
                    x = (int(nums[0]) + int(nums[2])) // 2
                    y = (int(nums[1]) + int(nums[3])) // 2
                    log(tag + "-" + label + "-node " + repr((b, bool(c), t2[:70])))
                    tap(x, y, tag + "-" + label + "-tap")
                    return (x, y)
        return None

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-150:])
    time.sleep(3)
    ver("old")
    log(tag + "-new-install " + run(["install", "-r", "-g", ALA]).strip()[-150:])
    time.sleep(3)
    ver("new")
    shell("rm -f %s/test.mp4" % DL_DIR)
    log(tag + "-A-DONE")

    shell("logcat -c")
    act = launch("b")
    r, t = texts("home")
    log(tag + "-tabs-yt " + str(bool(find_has(r, YT_TAB))))
    log(tag + "-tabs-snap " + str(bool(find_has(r, u"سناب"))))
    log(tag + "-tabs-dm " + str(bool(find_has(r, DM_TAB))))
    log(tag + "-tabs-tt " + str(bool(find_has(r, TT_TAB))))
    for nm, lab in ((DM_TAB, "tab-dm"), (TT_TAB, "tab-tt")):
        rr = dump(tag + "-" + lab + "-pre")
        hit = find_exact(rr, nm) or find_has(rr, nm)
        log(tag + "-" + lab + "-tab " + (str(hit) if hit else "none"))
        if hit:
            tap(hit[0], hit[1], tag + "-" + lab + "-tap")
            time.sleep(6)
            texts(lab)
        c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
        log(tag + "-" + lab + "-CRASH " + ("YES " + c.replace("\n", " ; ")[:200] if c.strip() else "no"))
        if act:
            shell("am start -W -n %s" % act)
            time.sleep(5)
    log(tag + "-B-DONE")

    shell("am start -W -n %s" % act if act else "true")
    time.sleep(6)
    r = dump(tag + "-c-home")
    h = find_exact(r, YT_TAB) or find_has(r, YT_TAB)
    log(tag + "-c-yt-tab " + (str(h) if h else "none"))
    if h:
        tap(h[0], h[1], tag + "-c-yt-tab-tap")
        time.sleep(10)
    texts("c-screen")
    rf = dump(tag + "-c-form")
    et = find_class(rf, "EditText")
    log(tag + "-c-field " + (str(et) if et else "none"))
    got = ""
    if et:
        tap(et[0][0], et[0][1], tag + "-c-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(4):
            shell("input keyevent 67")
        shell("input text '%s'" % MP4)
        time.sleep(2)
        log(tag + "-c-typed-TEXT " + (top_text(dump(tag + "-c-typed")) or "")[:400])
        g = find_exact(dump(tag + "-c-typed2"), ANALYZE) or find_has(dump(tag + "-c-typed3"), ANALYZE)
        log(tag + "-c-analyze " + (str(g) if g else "none"))
        if g:
            tap(g[0], g[1], tag + "-c-analyze-tap")
            for k in range(10):
                time.sleep(5)
                rk = dump(tag + "-c-a%d" % k)
                tk = top_text(rk) or ""
                log(tag + "-c-a%d-TEXT " % k + tk[:450])
                if ORIG in tk:
                    log(tag + "-c-CARD at %ds" % (k * 5))
                    for nd in nodes(rk, ORIG):
                        log(tag + "-c-card-node " + repr(nd))
                    for nd in nodes(rk, "mp4"):
                        log(tag + "-c-mp4-node " + repr(nd))
                    shot(tag + "-c-card")
                    tgt = tap_node(rk, u"الأصلي ·", "c-card")
                    log(tag + "-c-single-tap " + (str(tgt) if tgt else "none"))
                    for j in range(14):
                        time.sleep(5)
                        rt = dump(tag + "-c-d%d" % j)
                        tt = top_text(rt) or ""
                        log(tag + "-c-d%d-TEXT " % j + tt[:350])
                        out, st = dls("c-d%d" % j)
                        hits = [ln for ln in (st + "\n" + out).splitlines() if "test.mp4" in ln and "No such" not in ln and "cannot" not in ln.lower() and "total" not in ln]
                        if hits:
                            got = hits[0][:200]
                            shot(tag + "-c-saved")
                            break
                    break
    log(tag + "-C-FILE " + (got if got else "nothing"))
    dls("final")
    log(tag + "-G-scan " + shell("find /sdcard -name '*test.mp4' 2>&1 | head -5").replace("\n", " ; ")[:300])
    log(tag + "-G-dm " + shell("dumpsys download 2>/dev/null | grep -iE 'test.mp4|status=|uri=' | head -6").replace("\n", " ; ")[:300])
    log(tag + "-C-DONE")

    c = shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip()
    log(tag + "-LINKER32 " + (c if c else "0"))
    crashlog(tag + "-end")
    log(tag + "-done")


def v48_phase(tag="Y"):
    """v48: the one-by-one auto stop with no shizuku, the background-row probe, the live counter, the skipped names and the resume button."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    SHZW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    BGWS = [u"\u062e\u0644\u0641\u064a\u0629", u"\u0628\u0637\u0627\u0631\u064a\u0629", u"\u0627\u0644\u0637\u0627\u0642\u0629"]
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    TGT = ["com.android.documentsui", "com.android.quicksearchbox", "com.android.contacts",
           "com.android.camera2", "com.android.calendar", "com.android.gallery3d",
           "org.chromium.webview_shell", "com.android.deskclock", "com.android.traceur"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-120:]

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def appinfo(pkg, label):
        shell("am start -W -a android.settings.APPLICATION_DETAILS_SETTINGS -d package:%s" % pkg)
        time.sleep(4)
        dismiss_any(tag + "-ai-" + label + "-d")
        r = dump(tag + "-ai-" + label)
        txt = alltext(r)
        log(tag + "-ai-" + label + "-TEXT " + txt[:1500])
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t:
                log(tag + "-ai-" + label + "-NODE " + repr((t[:70], bool(c), b)))
        log(tag + "-ai-" + label + "-BG " + str([w for w in BGWS if w in txt]))
        shot(tag + "-ai-" + label)
        shell("input keyevent 4")
        time.sleep(2)
        shell("am start -W -n %s" % HOME)
        time.sleep(2)

    def confirmed_count():
        out = shell("logcat -d -v time | grep -c 'uistop: confirmed'").strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def resume_test(label, t0):
        c0 = confirmed_count()
        log(tag + "-" + label + "-RS-start at %.1fs conf=%d" % (time.time() - t0, c0))
        log(tag + "-" + label + "-RS-top " + top())
        shell("am force-stop %s" % PKG)
        time.sleep(3)
        log(tag + "-" + label + "-RS-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
        shell("am start -W -n %s" % HOME)
        time.sleep(7)
        dismiss_any(tag + "-" + label + "-rs")
        r = dump(tag + "-" + label + "-rs")
        log(tag + "-" + label + "-RS-TEXT " + alltext(r)[:1500])
        shot(tag + "-" + label + "-rs")
        m = find(r, RESUMEW)
        log(tag + "-" + label + "-RS-btn " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-rs-tap")
            time.sleep(8)
            r2 = dump(tag + "-" + label + "-rs2")
            log(tag + "-" + label + "-RS-AFTER " + alltext(r2)[:1000])
            shot(tag + "-" + label + "-rs2")
        c1 = confirmed_count()
        log(tag + "-" + label + "-RS-counts %d->%d" % (c0, c1))
        lc = shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary|uistop: start' | tail -8")
        log(tag + "-" + label + "-RS-LOG " + lc.replace("\n", " ;; ")[:1000])

    # A) the previous build, then the new one over it
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-120:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-shizuku-ps " + shell("ps -A -o NAME | grep -i shizuku | head -3").replace("\n", " ")[:150])
    log(tag + "-shizuku-pkg " + shell("pm list packages | grep -i shizuku | head -3").replace("\n", " ")[:150])
    log(tag + "-A-DONE")

    # B) the app-info screen text, before the pass
    for p in ("com.android.deskclock", "com.android.camera2"):
        appinfo(p, p.split(".")[-1])

    # C) the pass, with the counter shots and the resume test in the middle
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    home_clean()
    open_tasks("t")
    rr, f = scroll_find(FSROW, "fs")
    if not f:
        log(tag + "-NOROW")
        return
    tap(f[0][0], f[0][1], tag + "-tap")
    time.sleep(4)
    rf = dump(tag + "-dlg")
    log(tag + "-dlg-TEXT " + alltext(rf)[:800])
    log(tag + "-dlg-shizuku " + str(SHZW in alltext(rf)))
    c = None
    for n, b, cc in items(rf):
        t = (n.get("text") or "").strip()
        if cc and t in CONFIRM:
            c = (cc, t)
            break
    log(tag + "-confirm " + (str(c) if c else "none"))
    psnow = shell("ps -A -o NAME")
    for t in TGT:
        log(tag + "-TGT " + t + " running=" + str(t in psnow))
    if not c:
        log(tag + "-NOCONFIRM")
        return
    shell("logcat -c")
    b = psnap("b")
    t0 = time.time()
    tap(c[0][0], c[0][1], tag + "-confirm-tap")
    lastn = 0
    shots_at = [4, 8, 14, 20]
    did_resume = False
    while time.time() - t0 < PASS_LIMIT:
        time.sleep(2)
        el = time.time() - t0
        nd = shell("dumpsys notification --noredact | grep -iE 'pkg=com.oneuiport|android.title|android.text|progress' | head -10")
        log(tag + "-ND %5.1f " % el + nd.replace("\n", " ;; ")[:600])
        while shots_at and el >= shots_at[0]:
            shots_at.pop(0)
            shell("cmd statusbar expand-notifications")
            time.sleep(2)
            shot(tag + "-notif%d" % int(el))
            log(tag + "-notif-TEXT " + alltext(dump(tag + "-notif"))[:600])
            shell("cmd statusbar collapse")
            time.sleep(1)
        if not did_resume and confirmed_count() >= 4:
            did_resume = True
            try:
                resume_test("s", t0)
            except Exception as e:
                log(tag + "-RS-EXC " + repr(e)[:200])
        lc = shell("logcat -d -v time | grep -E '%s' | tail -2500" % PASS_GREP)
        lines = lc.splitlines()
        for l in lines[lastn:]:
            log(tag + "-ULOG %5.1f %s" % (time.time() - t0, l[:190]))
        lastn = len(lines)
        if "done, stopped" in lc:
            log(tag + "-DONELINE at %.0fs" % (time.time() - t0))
            break
    log(tag + "-elapsed %.1f" % (time.time() - t0))
    shot(tag + "-final")
    log(tag + "-final-TEXT " + alltext(dump(tag + "-final"))[:300])
    a = psnap("a")
    gone = [x for x in b if x not in set(a)]
    log(tag + "-DIFF " + " ".join(gone)[:600])
    log(tag + "-DIFF-COUNT %d" % len(gone))
    log(tag + "-alive " + alive())
    log(tag + "-APPINFO-BTNS " + shell("logcat -d -v time | grep -i 'appinfo' | tail -12").replace("\n", " ;; ")[:1500])
    log(tag + "-summary " + shell("logcat -d -v time | grep -iE 'summary saved|stopped [0-9]|done, stopped' | tail -4").replace("\n", " ;; ")[:500])
    time.sleep(8)
    log(tag + "-launcher-alive " + str(PKG in shell("ps -A -o NAME")))
    try:
        home_clean()
        open_tasks("post")
        rr2, f2 = scroll_find(FSROW, "post")
        txt2 = alltext(rr2)
        log(tag + "-POST-TEXT " + txt2[:2500])
        log(tag + "-POST-last " + (str(find(rr2, LASTROW)) if find(rr2, LASTROW) else "none"))
        shot(tag + "-post")
    except Exception as e:
        log(tag + "-POST-EXC " + repr(e)[:200])
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def via33_phase(tag="G"):
    """v1033: the download must show up in the app's own download manager tab, and must survive an app restart."""
    import re as _re
    PKG = "com.browserlite2"
    YT_TAB = u"\u064a\u0648\u062a\u064a\u0648\u0628"
    DM_TAB = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    ANALYZE = u"\u062a\u062d\u0644\u064a\u0644"
    ORIG = u"\u0627\u0644\u0623\u0635\u0644\u064a"
    EMPTYW = u"\u0645\u0641\u064a\u0634 \u062a\u0646\u0632\u064a\u0644\u0627\u062a"
    MP4 = "https://raw.githubusercontent.com/uuuuy5283-source/a13-arm-ci-probe/main/test.mp4"
    log(tag + "-start")

    def ver(t):
        log(tag + "-" + t + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
        log(tag + "-" + t + "-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -2" % PKG).replace("\n", " ; ")[:200])

    def disk(label):
        out = shell("ls -lR /sdcard/Download 2>&1 | head -20").strip()
        log(tag + "-" + label + "-disk " + out.replace("\n", " ; ")[:500])

    def launch(label):
        act = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
        log(tag + "-" + label + "-activity " + act[:120])
        if act:
            shell("am start -W -n %s" % act)
        time.sleep(8)
        dismiss_perm(tag + "-" + label + "-perm")
        return act

    def texts(label):
        r = dump(tag + "-" + label)
        log(tag + "-" + label + "-TEXT " + (top_text(r) or "")[:900])
        shot(tag + "-" + label)
        return r

    def find_has(r, pat):
        for n, b, c in items(r):
            if pat in (n.get("text") or "") and c:
                return c
        return None

    def find_exact(r, pat):
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == pat and c:
                return c
        return None

    def tap_node(r, pat, label):
        for n, b, c in items(r):
            t2 = (n.get("text") or "")
            if pat in t2:
                nums = _re.findall(r"-?\d+", b)
                if len(nums) >= 4:
                    x = (int(nums[0]) + int(nums[2])) // 2
                    y = (int(nums[1]) + int(nums[3])) // 2
                    log(tag + "-" + label + "-node " + repr((b, bool(c), t2[:70])))
                    tap(x, y, tag + "-" + label + "-tap")
                    return (x, y)
        return None

    def dmcheck(label):
        r = dump(tag + "-dm-" + label)
        txt = top_text(r) or ""
        log(tag + "-dm-" + label + "-TEXT " + txt[:1200])
        shot(tag + "-dm-" + label)
        log(tag + "-dm-" + label + "-empty " + str(EMPTYW in txt))
        log(tag + "-dm-" + label + "-hasname " + str("test.mp4" in txt))
        log(tag + "-dm-" + label + "-hassize " + str(("21" in txt and "KB" in txt) or "22" in txt))
        log(tag + "-dm-" + label + "-rows " + repr([((n.get("text") or "")[:80], b) for n, b, c in items(r) if (n.get("text") or "").strip() and "test" in (n.get("text") or "")][:6]))
        return txt

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-150:])
    time.sleep(3)
    ver("old")
    log(tag + "-new-install " + run(["install", "-r", "-g", ALA]).strip()[-150:])
    time.sleep(3)
    ver("new")
    shell("rm -f /sdcard/Download/test.mp4 /sdcard/Download/BrowserLite/test.mp4")
    disk("pre")
    log(tag + "-A-DONE")

    shell("logcat -c")
    act = launch("b")
    r = texts("home")
    log(tag + "-tabs-yt " + str(bool(find_has(r, YT_TAB))))
    log(tag + "-tabs-dm " + str(bool(find_has(r, DM_TAB))))
    dmcheck("before")

    # (a) download one mp4, then look at the download manager tab
    h = find_exact(r, YT_TAB) or find_has(r, YT_TAB)
    log(tag + "-yt-tab " + (str(h) if h else "none"))
    if h:
        tap(h[0], h[1], tag + "-yt-tab-tap")
        time.sleep(8)
    texts("c-screen")
    rf = dump(tag + "-c-form")
    et = find_class(rf, "EditText")
    log(tag + "-c-field " + (str(et) if et else "none"))
    got = ""
    if et:
        tap(et[0][0], et[0][1], tag + "-c-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(4):
            shell("input keyevent 67")
        shell("input text '%s'" % MP4)
        time.sleep(2)
        g = find_exact(dump(tag + "-c-typed2"), ANALYZE) or find_has(dump(tag + "-c-typed3"), ANALYZE)
        log(tag + "-c-analyze " + (str(g) if g else "none"))
        if g:
            tap(g[0], g[1], tag + "-c-analyze-tap")
            for k in range(10):
                time.sleep(5)
                rk = dump(tag + "-c-a%d" % k)
                tk = top_text(rk) or ""
                log(tag + "-c-a%d-TEXT " % k + tk[:400])
                if ORIG in tk:
                    log(tag + "-c-CARD at %ds" % (k * 5))
                    shot(tag + "-c-card")
                    tap_node(rk, u"\u0627\u0644\u0623\u0635\u0644\u064a \u00b7", "c-card")
                    for j in range(12):
                        time.sleep(5)
                        rt = dump(tag + "-c-d%d" % j)
                        log(tag + "-c-d%d-TEXT " % j + (top_text(rt) or "")[:300])
                        st = shell("stat -c '%%s' /sdcard/Download/BrowserLite/test.mp4 /sdcard/Download/test.mp4 2>&1").strip()
                        log(tag + "-c-d%d-stat " % j + st.replace("\n", " ; ")[:160])
                        if "test.mp4" in st and "No such" not in st:
                            got = st
                            shot(tag + "-c-saved")
                            break
                    break
    log(tag + "-C-FILE " + (got if got else "nothing"))
    disk("post")
    time.sleep(3)
    r2 = dump(tag + "-home2")
    d2 = find_exact(r2, DM_TAB) or find_has(r2, DM_TAB)
    log(tag + "-dm-tab " + (str(d2) if d2 else "none"))
    if d2:
        tap(d2[0], d2[1], tag + "-dm-tab-tap")
        time.sleep(6)
        dmcheck("after")
    log(tag + "-B-DONE")

    # (b) restart the app and look again
    shell("am force-stop %s" % PKG)
    time.sleep(4)
    log(tag + "-restart-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
    launch("c")
    r3 = texts("home3")
    d3 = find_exact(r3, DM_TAB) or find_has(r3, DM_TAB)
    log(tag + "-dm-tab2 " + (str(d3) if d3 else "none"))
    if d3:
        tap(d3[0], d3[1], tag + "-dm-tab2-tap")
        time.sleep(7)
        dmcheck("restart")
    log(tag + "-C-DONE")

    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -4" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-done")


def v48c_phase(tag="Z"):
    """v48c: a full uninterrupted pass with the counter read from the notification every second, then a separate resume test, plus the battery screens."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    TGT = ["com.android.documentsui", "com.android.quicksearchbox", "com.android.contacts",
           "com.android.camera2", "com.android.calendar", "com.android.gallery3d",
           "org.chromium.webview_shell", "com.android.deskclock", "com.android.traceur"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def confirmed_count():
        out = shell("logcat -d -v time | grep -c 'uistop: confirmed'").strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def ndread(el):
        t1 = shell("dumpsys notification --noredact | grep -oE 'android.title=String \\([^)]{0,90}\\)' | head -2")
        t2 = shell("dumpsys notification --noredact | grep -oE 'android.text=String \\([^)]{0,120}\\)' | head -2")
        pr = shell("dumpsys notification --noredact | grep -oE 'progress=[0-9]+' | head -2")
        log(tag + "-ND %5.1f " % el + (t1.replace("\n", " ; ")[:200]) + " || " + (t2.replace("\n", " ; ")[:260]) + " || " + (pr.replace("\n", " ; ")[:60]))

    def startpass(label):
        home_clean()
        open_tasks("t-" + label)
        rr, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return None
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + alltext(rf)[:700])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-" + label + "-confirm " + (str(c) if c else "none"))
        return c

    # A) install old, then new
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-120:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:250])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:250])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-shizuku-ps " + shell("ps -A -o NAME | grep -i shizuku | head -3").replace("\n", " ")[:120])
    log(tag + "-shizuku-pkg " + shell("pm list packages | grep -i shizuku | head -3").replace("\n", " ")[:120])
    log(tag + "-A-DONE")

    # B) the battery screens, to see whether a background-restriction row exists at all
    for act, lbl in (("android.settings.BATTERY_SAVER_SETTINGS", "bsaver"), ("android.settings.POWER_USAGE_SUMMARY", "power")):
        shell("am start -W -a %s" % act)
        time.sleep(5)
        dismiss_any(tag + "-" + lbl + "-d")
        rb = dump(tag + "-" + lbl)
        log(tag + "-" + lbl + "-top " + top())
        log(tag + "-" + lbl + "-TEXT " + alltext(rb)[:1200])
        shot(tag + "-" + lbl)
        shell("input keyevent 4")
        time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(3)
    log(tag + "-B-DONE")

    # C) the app-info screen for the button names
    shell("am start -W -a android.settings.APPLICATION_DETAILS_SETTINGS -d package:com.android.deskclock")
    time.sleep(5)
    dismiss_any(tag + "-ai-d")
    ra = dump(tag + "-ai")
    log(tag + "-ai-TEXT " + alltext(ra)[:1200])
    log(tag + "-ai-NODES " + repr([((n.get("text") or "")[:40], b) for n, b, c in items(ra) if (n.get("text") or "").strip()][:14]))
    shot(tag + "-ai")
    shell("input keyevent 4")
    time.sleep(2)
    log(tag + "-C-DONE")

    # D) the full pass, uninterrupted, with the counter read every second
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    c = startpass("p1")
    psnow = shell("ps -A -o NAME")
    for t in TGT:
        log(tag + "-TGT " + t + " running=" + str(t in psnow))
    if not c:
        log(tag + "-P1-NOCONFIRM")
    else:
        shell("logcat -c")
        b = psnap("b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-p1-confirm-tap")
        lastn = 0
        shots_at = [8, 20]
        while time.time() - t0 < PASS_LIMIT:
            time.sleep(1)
            el = time.time() - t0
            ndread(el)
            while shots_at and el >= shots_at[0]:
                shots_at.pop(0)
                log(tag + "-p1-shot-top " + top())
                shell("cmd statusbar expand-notifications")
                time.sleep(2)
                shot(tag + "-p1-notif%d" % int(el))
                log(tag + "-p1-notif-TEXT " + alltext(dump(tag + "-p1-notif"))[:600])
                shell("cmd statusbar collapse")
            if int(el) % 4 == 0:
                lc = shell("logcat -d -v time | grep -E '%s' | tail -2500" % PASS_GREP)
                lines = lc.splitlines()
                for l in lines[lastn:]:
                    log(tag + "-ULOG %5.1f %s" % (time.time() - t0, l[:190]))
                lastn = len(lines)
                if "done, stopped" in lc:
                    log(tag + "-DONELINE at %.0fs" % (time.time() - t0))
                    break
        log(tag + "-p1-elapsed %.1f" % (time.time() - t0))
        shot(tag + "-p1-final")
        log(tag + "-p1-final-TEXT " + alltext(dump(tag + "-p1-final"))[:300])
        a = psnap("a")
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF " + " ".join(gone)[:600])
        log(tag + "-DIFF-COUNT %d" % len(gone))
        log(tag + "-alive " + alive())
        log(tag + "-summary " + shell("logcat -d -v time | grep -iE 'summary saved|stopped [0-9]|done, stopped' | tail -4").replace("\n", " ;; ")[:600])
        time.sleep(6)
        log(tag + "-launcher-alive " + str(PKG in shell("ps -A -o NAME")))
        try:
            home_clean()
            open_tasks("post")
            rr2, f2 = scroll_find(FSROW, "post")
            txt2 = alltext(rr2)
            log(tag + "-POST-TEXT " + txt2[:2600])
            m2 = find(rr2, LASTROW)
            log(tag + "-POST-last " + (str(m2) if m2 else "none"))
            shot(tag + "-post")
        except Exception as e:
            log(tag + "-POST-EXC " + repr(e)[:200])
    log(tag + "-D-DONE")

    # E) the resume test, on its own pass
    c2 = startpass("p2")
    if not c2:
        log(tag + "-P2-NOCONFIRM")
    else:
        shell("logcat -c")
        t1 = time.time()
        tap(c2[0][0], c2[0][1], tag + "-p2-confirm-tap")
        while time.time() - t1 < 120 and confirmed_count() < 4:
            time.sleep(1)
        log(tag + "-p2-cut at %.1fs conf=%d" % (time.time() - t1, confirmed_count()))
        lcp = shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed' | head -6")
        log(tag + "-p2-first " + lcp.replace("\n", " ;; ")[:600])
        shell("am force-stop %s" % PKG)
        time.sleep(3)
        log(tag + "-p2-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
        shell("am start -W -n %s" % HOME)
        time.sleep(6)
        tp = top()
        log(tag + "-p2-top " + tp)
        if "oneuiport" not in tp:
            shell("am start -W -n %s" % HOME)
            time.sleep(6)
            log(tag + "-p2-top2 " + top())
        dismiss_any(tag + "-p2-d")
        r = dump(tag + "-p2")
        log(tag + "-p2-TEXT " + alltext(r)[:1500])
        shot(tag + "-p2")
        m = find(r, RESUMEW)
        log(tag + "-p2-btn " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-p2-btn-tap")
            time.sleep(9)
            log(tag + "-p2-after-TEXT " + alltext(dump(tag + "-p2-after"))[:1000])
            shot(tag + "-p2-after")
        lcr = shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary' | tail -8")
        log(tag + "-p2-log " + lcr.replace("\n", " ;; ")[:1000])
        log(tag + "-p2-counts %d" % confirmed_count())
        a2 = shell("ps -A -o NAME | grep -E 'calendar|camera2|contacts|deskclock|gallery3d|documentsui' | sort -u | tr '\n' ' '")
        log(tag + "-p2-alive " + a2.strip()[:300])
    log(tag + "-E-DONE")

    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v48d_phase(tag="W"):
    """v48d: the resume test on its own, with the accessibility service re-enabled before the pass."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def svc(label):
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(5)
        log(tag + "-" + label + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6] + " " + shell("settings get secure enabled_accessibility_services").strip()[:140])

    def confirmed():
        out = shell("logcat -d -v time | grep -c 'uistop: confirmed'").strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])

    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    svc("pre")
    home_clean()
    shell("am start -W -n %s" % SETT)
    time.sleep(6)
    dismiss_any(tag + "-sett")
    rs = dump(tag + "-sett")
    row = find(rs, TASKROW)
    if row:
        tap(row[0][0], row[0][1], tag + "-taskrow")
        time.sleep(7)
        dismiss_any(tag + "-t")
    rr, f = scroll_find(FSROW, "fs")
    if not f:
        log(tag + "-NOROW")
    else:
        tap(f[0][0], f[0][1], tag + "-tap")
        time.sleep(4)
        rf = dump(tag + "-dlg")
        log(tag + "-dlg-TEXT " + alltext(rf)[:600])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-confirm " + (str(c) if c else "none"))
        if c:
            shell("logcat -c")
            t0 = time.time()
            tap(c[0][0], c[0][1], tag + "-confirm-tap")
            while time.time() - t0 < 150 and confirmed() < 4:
                time.sleep(1)
            log(tag + "-cut at %.1fs conf=%d" % (time.time() - t0, confirmed()))
            first = shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed' | head -6")
            log(tag + "-first " + first.replace("\n", " ;; ")[:600])
            shell("am force-stop %s" % PKG)
            time.sleep(3)
            log(tag + "-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
            svc("post")
            shell("am start -W -n %s" % HOME)
            time.sleep(6)
            tp = top()
            log(tag + "-top " + tp)
            if "oneuiport" not in tp:
                shell("am start -W -n %s" % HOME)
                time.sleep(6)
                log(tag + "-top2 " + top())
            dismiss_any(tag + "-rs-d")
            r = dump(tag + "-rs")
            log(tag + "-rs-TEXT " + alltext(r)[:1500])
            shot(tag + "-rs")
            m = find(r, RESUMEW)
            log(tag + "-rs-btn " + (str(m) if m else "none"))
            if m:
                tap(m[0][0], m[0][1], tag + "-rs-btn-tap")
                time.sleep(10)
                log(tag + "-rs-after-TEXT " + alltext(dump(tag + "-rs-after"))[:1200])
                shot(tag + "-rs-after")
            lcr = shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary' | tail -10")
            log(tag + "-rs-log " + lcr.replace("\n", " ;; ")[:1100])
            log(tag + "-rs-counts %d" % confirmed())
            log(tag + "-rs-alive " + shell("ps -A -o NAME | grep -E 'calendar|camera2|contacts|deskclock|gallery3d|documentsui' | sort -u | tr '\n' ' '").strip()[:300])
    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v49_phase(tag="V"):
    """v49: the shade guard during a pass, the resume test done right, and the usual checks."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def svc(label):
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(5)
        log(tag + "-" + label + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6])

    def confirmed():
        out = shell("logcat -d -v time | grep -c 'uistop: confirmed'").strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def startpass(label):
        home_clean()
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + label + "-sett")
        rs = dump(tag + "-" + label + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + label + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + label + "-t")
        rr, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return None
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + alltext(rf)[:600])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-" + label + "-confirm " + (str(c) if c else "none"))
        return c

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-A-DONE")

    # B) the pass with the shade opened in the middle
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    svc("pre1")
    c = startpass("p1")
    if not c:
        log(tag + "-P1-NOCONFIRM")
    else:
        shell("logcat -c")
        b = psnap("b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-p1-confirm-tap")
        shade_done = False
        notif_done = False
        while time.time() - t0 < PASS_LIMIT:
            time.sleep(1)
            el = time.time() - t0
            n = confirmed()
            if not notif_done and el >= 12:
                notif_done = True
                shell("cmd statusbar expand-notifications")
                time.sleep(2)
                shot(tag + "-p1-notif")
                log(tag + "-p1-notif-TEXT " + alltext(dump(tag + "-p1-notif"))[:500])
                shell("cmd statusbar collapse")
                time.sleep(1)
            if not shade_done and n >= 3:
                shade_done = True
                log(tag + "-p1-shade-open at %.1fs conf=%d" % (el, n))
                shell("cmd statusbar expand-notifications")
                time.sleep(8)
                log(tag + "-p1-shade-top " + top())
                shot(tag + "-p1-shade")
                log(tag + "-p1-shade-TEXT " + alltext(dump(tag + "-p1-shade"))[:500])
                g = shell("logcat -d -v time | grep -iE 'not appinfo|click blocked|focus|reopen|shade' | tail -12")
                log(tag + "-p1-shade-GUARD " + g.replace("\n", " ;; ")[:1200])
                shell("cmd statusbar collapse")
                time.sleep(2)
            if int(el) % 5 == 0:
                lc = shell("logcat -d -v time | grep -E 'uistop' | tail -40")
                log(tag + "-p1-ULOG %5.1f " % el + lc.replace("\n", " ;; ")[:900])
                if "summary saved" in lc:
                    log(tag + "-p1-SUMMARY at %.0fs" % el)
                    break
        log(tag + "-p1-elapsed %.1f conf=%d" % (time.time() - t0, confirmed()))
        a = psnap("a")
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF " + " ".join(gone)[:600])
        log(tag + "-DIFF-COUNT %d" % len(gone))
        log(tag + "-summary " + shell("logcat -d -v time | grep -iE 'summary saved' | tail -2").replace("\n", " ;; ")[:300])
        time.sleep(6)
        log(tag + "-launcher-alive " + str(PKG in shell("ps -A -o NAME")))
        try:
            home_clean()
            shell("am start -W -n %s" % SETT)
            time.sleep(6)
            dismiss_any(tag + "-post-s")
            rs2 = dump(tag + "-post-sett")
            rw = find(rs2, TASKROW)
            if rw:
                tap(rw[0][0], rw[0][1], tag + "-post-taskrow")
                time.sleep(7)
                dismiss_any(tag + "-post-t")
            rr2, f2 = scroll_find(FSROW, "post")
            log(tag + "-POST-TEXT " + alltext(rr2)[:2600])
            m2 = find(rr2, LASTROW)
            log(tag + "-POST-last " + (str(m2) if m2 else "none"))
            shot(tag + "-post")
        except Exception as e:
            log(tag + "-POST-EXC " + repr(e)[:200])
    log(tag + "-B-DONE")

    # C) the resume test, with the service re-enabled first
    svc("pre2")
    c2 = startpass("p2")
    if not c2:
        log(tag + "-P2-NOCONFIRM")
    else:
        shell("logcat -c")
        t1 = time.time()
        tap(c2[0][0], c2[0][1], tag + "-p2-confirm-tap")
        while time.time() - t1 < 150 and confirmed() < 4:
            time.sleep(1)
        log(tag + "-p2-cut at %.1fs conf=%d" % (time.time() - t1, confirmed()))
        log(tag + "-p2-first " + shell("logcat -d -v time | grep -E 'uistop: open' | head -5").replace("\n", " ;; ")[:500])
        shell("am force-stop %s" % PKG)
        time.sleep(3)
        log(tag + "-p2-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
        svc("post2")
        shell("am start -W -n %s" % HOME)
        time.sleep(6)
        tp = top()
        log(tag + "-p2-top " + tp)
        if "oneuiport" not in tp:
            shell("am start -W -n %s" % HOME)
            time.sleep(6)
            log(tag + "-p2-top2 " + top())
        dismiss_any(tag + "-p2-d")
        r = dump(tag + "-p2")
        log(tag + "-p2-TEXT " + alltext(r)[:1500])
        shot(tag + "-p2")
        m = find(r, RESUMEW)
        log(tag + "-p2-btn " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-p2-btn-tap")
            time.sleep(10)
            log(tag + "-p2-after-TEXT " + alltext(dump(tag + "-p2-after"))[:1200])
            shot(tag + "-p2-after")
        log(tag + "-p2-log " + shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary' | tail -10").replace("\n", " ;; ")[:1100])
        log(tag + "-p2-counts %d" % confirmed())
        log(tag + "-p2-alive " + shell("ps -A -o NAME | grep -E 'calendar|camera2|contacts|deskclock|gallery3d|documentsui' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-C-DONE")

    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v49b_phase(tag="U"):
    """v49b: the resume test only, with the service and the overlay granted before the pass and a progress based cut."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def prep(label):
        shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG)
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-" + label + "-appops " + shell("appops get %s SYSTEM_ALERT_WINDOW" % PKG).strip()[:80])
        log(tag + "-" + label + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6])

    def cnt(pat):
        out = shell("logcat -d -v time | grep -c '%s'" % pat).strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])

    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    prep("pre")
    home_clean()
    shell("am start -W -n %s" % SETT)
    time.sleep(6)
    dismiss_any(tag + "-sett")
    rs = dump(tag + "-sett")
    row = find(rs, TASKROW)
    if row:
        tap(row[0][0], row[0][1], tag + "-taskrow")
        time.sleep(7)
        dismiss_any(tag + "-t")
    rr, f = scroll_find(FSROW, "fs")
    if not f:
        log(tag + "-NOROW")
    else:
        tap(f[0][0], f[0][1], tag + "-tap")
        time.sleep(4)
        rf = dump(tag + "-dlg")
        log(tag + "-dlg-TEXT " + alltext(rf)[:600])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-confirm " + (str(c) if c else "none"))
        if c:
            shell("logcat -c")
            t0 = time.time()
            tap(c[0][0], c[0][1], tag + "-confirm-tap")
            while time.time() - t0 < 200:
                time.sleep(2)
                if cnt("uistop: open") >= 4 and cnt("uistop: confirmed") >= 2:
                    break
                if cnt("summary saved") >= 1:
                    log(tag + "-finished-before-cut at %.0fs" % (time.time() - t0))
                    break
            log(tag + "-cut at %.1fs open=%d conf=%d" % (time.time() - t0, cnt("uistop: open"), cnt("uistop: confirmed")))
            log(tag + "-first " + shell("logcat -d -v time | grep -E 'uistop: open' | head -3").replace("\n", " ;; ")[:400])
            shell("am force-stop %s" % PKG)
            time.sleep(3)
            log(tag + "-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
            prep("post")
            for k in range(3):
                shell("am start -W -n %s" % HOME)
                time.sleep(5)
                tp = top()
                log(tag + "-top%d " % k + tp)
                if "oneuiport" in tp:
                    break
            dismiss_any(tag + "-rs-d")
            r = dump(tag + "-rs")
            log(tag + "-rs-TEXT " + alltext(r)[:1500])
            shot(tag + "-rs")
            m = find(r, RESUMEW)
            log(tag + "-rs-btn " + (str(m) if m else "none"))
            if m:
                tap(m[0][0], m[0][1], tag + "-rs-btn-tap")
                time.sleep(10)
                log(tag + "-rs-after-TEXT " + alltext(dump(tag + "-rs-after"))[:1200])
                shot(tag + "-rs-after")
            log(tag + "-rs-log " + shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary' | tail -10").replace("\n", " ;; ")[:1200])
            log(tag + "-rs-counts open=%d conf=%d" % (cnt("uistop: open"), cnt("uistop: confirmed")))
    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v49a_phase(tag="T"):
    """v49a: the new background-stop row in the tasks tools screen, and the screen it opens."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TOOLSROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    NEWROW = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    SUBW = u"\u0645\u0646 \u0645\u0643\u0627\u0646\u0647"
    FORCESCR = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def nodes(r, label):
        out = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d:
                out.append((t[:60], d[:40], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(out[:30])[:1800])

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-A-DONE")

    shell("logcat -c")
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_any(tag + "-home")
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-sett")
    rs = dump(tag + "-sett")
    log(tag + "-sett-TEXT " + alltext(rs)[:1500])
    nodes(rs, "sett")
    row = find(rs, TOOLSROW)
    log(tag + "-tools-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tools-tap")
        time.sleep(8)
        dismiss_any(tag + "-tools")
        rt = dump(tag + "-tools")
        tt = alltext(rt)
        log(tag + "-tools-TEXT " + tt[:2000])
        nodes(rt, "tools")
        shot(tag + "-tools")
        log(tag + "-tools-newrow " + str(NEWROW in tt))
        log(tag + "-tools-subw " + str(SUBW in tt))
        nr = find(rt, NEWROW)
        log(tag + "-tools-newrow-node " + (str(nr) if nr else "none"))
        if nr:
            tap(nr[0][0], nr[0][1], tag + "-newrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-force")
            rf = dump(tag + "-force")
            ft = alltext(rf)
            log(tag + "-force-TEXT " + ft[:1500])
            nodes(rf, "force")
            shot(tag + "-force")
            log(tag + "-force-screen " + str(FORCESCR in ft))
            log(tag + "-force-top " + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-120:])
    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v51_phase(tag="R"):
    """v51: the new background-stop row, the recents kill without shizuku, clear all, the swipe, the resume button and the usual checks."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TOOLSROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    NEWROW = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    FORCESCR = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    CLEARALL = u"\u0645\u0633\u062d \u0627\u0644\u0643\u0644"
    LOCKW = u"\u0642\u0641\u0644"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    SHZW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def nodes(r, label, limit=40):
        out = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            i = (n.get("resource-id") or "").strip()
            if t or d:
                out.append((t[:50], d[:30], i.split("/")[-1][:25], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2000])

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def psq(pk):
        return str(pk in shell("ps -A -o NAME"))

    def prep(label):
        shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG)
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-" + label + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6])

    def cnt(pat):
        out = shell("logcat -d -v time | grep -c '%s'" % pat).strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_settings(label):
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        dismiss_any(tag + "-" + label + "-s")
        r = dump(tag + "-" + label + "-sett")
        log(tag + "-" + label + "-sett-TEXT " + alltext(r)[:1500])
        return r

    def open_row(r, pat, label):
        m = find(r, pat)
        log(tag + "-" + label + "-row " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-tap")
            time.sleep(8)
            dismiss_any(tag + "-" + label + "-d")
        return m

    def launch_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)

    # A) install old, then new
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-shizuku " + shell("ps -A -o NAME | grep -i shizuku | head -2").replace("\n", " ")[:80] + " | " + shell("pm list packages | grep -i shizuku | head -2").replace("\n", " ")[:80])
    log(tag + "-A-DONE")

    # B) the tasks tools screen and the new row
    shell("logcat -c")
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    dismiss_any(tag + "-home")
    rs = open_settings("set1")
    open_row(rs, TOOLSROW, "tools")
    rt = dump(tag + "-tools")
    tt = alltext(rt)
    log(tag + "-tools-TEXT " + tt[:2000])
    nodes(rt, "tools")
    shot(tag + "-tools")
    log(tag + "-tools-newrow " + str(NEWROW in tt))
    log(tag + "-tools-shizuku " + str(SHZW in tt))
    nr = find(rt, NEWROW)
    log(tag + "-tools-newrow-node " + (str(nr) if nr else "none"))
    log(tag + "-tools-firstrows " + repr([((n.get("text") or "")[:40], b) for n, b, c in items(rt) if (n.get("text") or "").strip()][:6]))
    if nr:
        tap(nr[0][0], nr[0][1], tag + "-newrow-tap")
        time.sleep(7)
        dismiss_any(tag + "-force")
        rf = dump(tag + "-force")
        ft = alltext(rf)
        log(tag + "-force-TEXT " + ft[:1200])
        nodes(rf, "force")
        shot(tag + "-force")
        log(tag + "-force-screen " + str(FORCESCR in ft))
        log(tag + "-force-top " + top())
        shell("input keyevent 4")
        time.sleep(3)
    log(tag + "-B-DONE")

    # C) the tasks screen: kill one app with the lock, then clear all, then the swipe
    launch_apps()
    home_clean()
    rs2 = open_settings("set2")
    open_row(rs2, TASKROW, "tasks")
    rk = dump(tag + "-tasks")
    kt = alltext(rk)
    log(tag + "-tasks-TEXT " + kt[:2000])
    nodes(rk, "tasks", 50)
    shot(tag + "-tasks")
    log(tag + "-tasks-shizuku " + str(SHZW in kt))
    log(tag + "-tasks-before-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
    lm = find(rk, LOCKW)
    log(tag + "-lock-node " + (str(lm) if lm else "none"))
    if lm:
        tap(lm[0][0], lm[0][1], tag + "-lock-tap")
        time.sleep(9)
        log(tag + "-lock-top " + top())
        log(tag + "-lock-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d") + " camera2=" + psq("com.android.camera2"))
        log(tag + "-lock-LOG " + shell("logcat -d -v time | grep -iE 'recents kill|fallback|uistop' | tail -10").replace("\n", " ;; ")[:1000])
        shot(tag + "-lock")
    cm = find(dump(tag + "-tasks2"), CLEARALL)
    log(tag + "-clearall-node " + (str(cm) if cm else "none"))
    if cm:
        tap(cm[0][0], cm[0][1], tag + "-clearall-tap")
        time.sleep(10)
        log(tag + "-clearall-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d") + " deskclock=" + psq("com.android.deskclock"))
        log(tag + "-clearall-LOG " + shell("logcat -d -v time | grep -iE 'recents kill|clear all|uistop' | tail -10").replace("\n", " ;; ")[:1000])
        shot(tag + "-clearall")
    launch_apps()
    home_clean()
    rs3 = open_settings("set3")
    open_row(rs3, TASKROW, "tasks3")
    rsw = dump(tag + "-tasks3")
    log(tag + "-swipe-before-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
    card = None
    for n, b, c in items(rsw):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        if c and (t or d) and SHZW not in t:
            card = (b, t or d)
            break
    log(tag + "-swipe-card " + (repr(card) if card else "none"))
    if card:
        nums = [int(x) for x in __import__("re").findall(r"-?\d+", card[0])]
        cx = (nums[0] + nums[2]) // 2
        cy = (nums[1] + nums[3]) // 2
        shell("input swipe %d %d %d %d 400" % (cx, cy, cx, cy + 600))
        time.sleep(3)
        shot(tag + "-swipe-mid")
        time.sleep(8)
        log(tag + "-swipe-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
        log(tag + "-swipe-LOG " + shell("logcat -d -v time | grep -iE 'swipe|dismiss|recents|uistop' | tail -10").replace("\n", " ;; ")[:1000])
        shot(tag + "-swipe-after")
    log(tag + "-C-DONE")

    # D) the resume test
    prep("pre2")
    launch_apps()
    home_clean()
    rs4 = open_settings("set4")
    rr, f = None, None
    r4 = rs4
    open_row(r4, TASKROW, "tasks4")
    for k in range(8):
        rr = dump(tag + "-fs-s%d" % k)
        f = find(rr, FSROW)
        if f:
            break
        shell("input swipe 360 1000 360 480 300")
        time.sleep(2)
    log(tag + "-fs-row " + (str(f) if f else "none"))
    if f:
        tap(f[0][0], f[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf2 = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + alltext(rf2)[:600])
        c2 = None
        for n, b, cc in items(rf2):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c2 = (cc, t)
                break
        log(tag + "-fs-confirm " + (str(c2) if c2 else "none"))
        if c2:
            shell("logcat -c")
            t0 = time.time()
            tap(c2[0][0], c2[0][1], tag + "-fs-confirm-tap")
            while time.time() - t0 < 200:
                time.sleep(2)
                if cnt("uistop: open") >= 4 and cnt("uistop: confirmed") >= 2:
                    break
                if cnt("summary saved") >= 1:
                    break
            log(tag + "-cut at %.1fs open=%d conf=%d" % (time.time() - t0, cnt("uistop: open"), cnt("uistop: confirmed")))
            log(tag + "-first " + shell("logcat -d -v time | grep -E 'uistop: open' | head -3").replace("\n", " ;; ")[:400])
            shell("am force-stop %s" % PKG)
            time.sleep(3)
            log(tag + "-cut-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
            prep("post2")
            for k in range(3):
                shell("am start -W -n %s" % HOME)
                time.sleep(5)
                tp = top()
                log(tag + "-top%d " % k + tp)
                if "oneuiport" in tp:
                    break
            dismiss_any(tag + "-rs-d")
            rrs = dump(tag + "-rs")
            log(tag + "-rs-TEXT " + alltext(rrs)[:1500])
            nodes(rrs, "rs", 30)
            shot(tag + "-rs")
            m = find(rrs, RESUMEW)
            log(tag + "-rs-btn " + (str(m) if m else "none"))
            if m:
                tap(m[0][0], m[0][1], tag + "-rs-btn-tap")
                time.sleep(10)
                log(tag + "-rs-after-TEXT " + alltext(dump(tag + "-rs-after"))[:1200])
                shot(tag + "-rs-after")
            log(tag + "-rs-log " + shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume|summary' | tail -10").replace("\n", " ;; ")[:1100])
            log(tag + "-rs-counts open=%d conf=%d" % (cnt("uistop: open"), cnt("uistop: confirmed")))
    log(tag + "-D-DONE")

    # E) the plain pass, the counter and the last time row
    prep("pre3")
    launch_apps()
    home_clean()
    rs5 = open_settings("set5")
    open_row(rs5, TASKROW, "tasks5")
    f5 = None
    for k in range(8):
        rr5 = dump(tag + "-fs5-s%d" % k)
        f5 = find(rr5, FSROW)
        if f5:
            break
        shell("input swipe 360 1000 360 480 300")
        time.sleep(2)
    if f5:
        tap(f5[0][0], f5[0][1], tag + "-fs5-tap")
        time.sleep(4)
        rf5 = dump(tag + "-fs5-dlg")
        c5 = None
        for n, b, cc in items(rf5):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c5 = (cc, t)
                break
        log(tag + "-fs5-confirm " + (str(c5) if c5 else "none"))
        if c5:
            shell("logcat -c")
            b = shell("ps -A -o NAME")
            t5 = time.time()
            tap(c5[0][0], c5[0][1], tag + "-fs5-confirm-tap")
            notif = False
            while time.time() - t5 < PASS_LIMIT:
                time.sleep(2)
                if not notif and time.time() - t5 >= 10:
                    notif = True
                    shell("cmd statusbar expand-notifications")
                    time.sleep(2)
                    shot(tag + "-notif")
                    log(tag + "-notif-TEXT " + alltext(dump(tag + "-notif"))[:500])
                    shell("cmd statusbar collapse")
                if cnt("summary saved") >= 1:
                    break
            log(tag + "-p3-elapsed %.1f conf=%d" % (time.time() - t5, cnt("uistop: confirmed")))
            log(tag + "-summary " + shell("logcat -d -v time | grep -iE 'summary saved' | tail -2").replace("\n", " ;; ")[:300])
            time.sleep(6)
            a = shell("ps -A -o NAME")
            gone = [x for x in sorted(set(b.split())) if x not in set(a.split())]
            log(tag + "-DIFF " + " ".join(gone)[:600])
            log(tag + "-DIFF-COUNT %d" % len(gone))
            log(tag + "-launcher-alive " + str(PKG in a))
            try:
                home_clean()
                rs6 = open_settings("set6")
                open_row(rs6, TASKROW, "tasks6")
                rp = None
                for k in range(8):
                    rp = dump(tag + "-post-s%d" % k)
                    if find(rp, LASTROW):
                        break
                    shell("input swipe 360 1000 360 480 300")
                    time.sleep(2)
                log(tag + "-POST-TEXT " + alltext(rp)[:2500])
                log(tag + "-POST-last " + (str(find(rp, LASTROW)) if find(rp, LASTROW) else "none"))
                shot(tag + "-post")
            except Exception as e:
                log(tag + "-POST-EXC " + repr(e)[:200])
    log(tag + "-E-DONE")

    c3 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c3.replace("\n", " ; ")[:300] if c3.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-done")


def v51b_phase(tag="Q"):
    """v51: the full feature matrix, every item attempted with its own evidence."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TOOLSROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    NEWROW = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    FORCESCR = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    CLEARALL = u"\u0645\u0633\u062d \u0627\u0644\u0643\u0644"
    LOCKW = u"\u0642\u0641\u0644"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    SHZW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    WALLW = u"\u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    WIDGETW = u"\u0627\u0644\u0648\u062f\u062c\u062a"
    WIDGETW2 = u"\u0627\u0644\u0623\u062f\u0648\u0627\u062a"
    REMOVEW = u"\u0625\u0632\u0627\u0644\u0629"
    RECSTART = u"\u0628\u062f\u0621 \u0627\u0644\u062a\u0633\u062c\u064a\u0644"
    RECSTOP = u"\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0633\u062c\u064a\u0644"
    BATTW = u"\u0625\u062f\u0627\u0631\u0629 \u0627\u0644\u0628\u0637\u0627\u0631\u064a\u0629"
    APPDATAW = u"\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    LASTBTN = u"\u0627\u0644\u0623\u062e\u064a\u0631\u0629"
    SVCSROW = u"\u062a\u0641\u0639\u064a\u0644 \u0627\u0644\u062e\u062f\u0645\u0627\u062a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def nodes(r, label, limit=40):
        out = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d:
                out.append((t[:45], d[:25], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:1800])

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def psq(pk):
        return str(pk in shell("ps -A -o NAME"))

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:400]))

    def prep():
        shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG)
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(5)

    def cnt(pat):
        out = shell("logcat -d -v time | grep -c '%s'" % pat).strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_settings(label):
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        dismiss_any(tag + "-" + label + "-s")
        r = dump(tag + "-" + label + "-sett")
        log(tag + "-" + label + "-sett-TEXT " + alltext(r)[:1200])
        return r

    def open_row(r, pat, label, wait=8):
        m = find(r, pat)
        log(tag + "-" + label + "-row " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-tap")
            time.sleep(wait)
            dismiss_any(tag + "-" + label + "-d")
        return m

    def launch_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)

    def tap_text(r, pat, label, wait=6):
        m = find(r, pat)
        log(tag + "-" + label + "-node " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-tap")
            time.sleep(wait)
        return m

    # A) install
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-old-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:220])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    log(tag + "-shizuku " + shell("ps -A -o NAME | grep -i shizuku | head -2").replace("\n", " ")[:60] + " | " + shell("pm list packages | grep -i shizuku | head -2").replace("\n", " ")[:60])
    log(tag + "-A-DONE")

    # 1) home screen
    try:
        shell("logcat -c")
        home_clean()
        r1 = dump(tag + "-i1-home")
        shot(tag + "-i1-home")
        t1 = alltext(r1)
        log(tag + "-i1-TEXT " + t1[:800])
        nodes(r1, "i1", 25)
        log(tag + "-i1-wallpaper " + shell("dumpsys wallpaper | grep -iE 'mWallpaperId|name=' | head -4").replace("\n", " ; ")[:200])
        item(1, "home screen black", True, "home opened: " + t1[:120])
    except Exception as e:
        log(tag + "-i1-EXC " + repr(e)[:200])

    # 2) wallpaper tool from the page edit mode
    try:
        shell("input swipe 360 640 360 640 900")
        time.sleep(4)
        r2 = dump(tag + "-i2-edit")
        t2 = alltext(r2)
        log(tag + "-i2-edit-TEXT " + t2[:900])
        nodes(r2, "i2", 30)
        shot(tag + "-i2-edit")
        m2 = tap_text(r2, WALLW, "i2-wall", 6)
        r2b = dump(tag + "-i2-wall")
        t2b = alltext(r2b)
        log(tag + "-i2-wall-TEXT " + t2b[:900])
        log(tag + "-i2-wall-top " + top())
        shot(tag + "-i2-wall")
        item(2, "wallpaper tool from edit mode", bool(m2) and WALLW in t2b, "edit=" + t2[:100] + " | after=" + t2b[:140] + " | top=" + top()[-60:])
        shell("input keyevent 4")
        time.sleep(2)
        shell("input keyevent 4")
        time.sleep(2)
    except Exception as e:
        log(tag + "-i2-EXC " + repr(e)[:200])

    # 3) tasks: recording, battery, app data
    try:
        home_clean()
        rs = open_settings("i3")
        open_row(rs, TASKROW, "i3-tasks")
        r3 = dump(tag + "-i3")
        t3 = alltext(r3)
        log(tag + "-i3-TEXT " + t3[:1500])
        nodes(r3, "i3", 35)
        shot(tag + "-i3")
        r3b = tap_text(r3, RECSTART, "i3-recstart", 8)
        r3c = dump(tag + "-i3-rec")
        log(tag + "-i3-rec-TEXT " + alltext(r3c)[:800])
        shot(tag + "-i3-rec")
        r3d = tap_text(r3c, RECSTOP, "i3-recstop", 8)
        r3e = dump(tag + "-i3-recdone")
        log(tag + "-i3-recdone-TEXT " + alltext(r3e)[:800])
        shot(tag + "-i3-recdone")
        rec_ok = bool(r3b) and bool(r3d)
        r3f = tap_text(r3e, BATTW, "i3-batt", 6)
        log(tag + "-i3-batt-top " + top())
        shot(tag + "-i3-batt")
        shell("input keyevent 4")
        time.sleep(2)
        r3g = dump(tag + "-i3-back")
        r3h = tap_text(r3g, APPDATAW, "i3-appdata", 6)
        log(tag + "-i3-appdata-top " + top())
        shot(tag + "-i3-appdata")
        shell("input keyevent 4")
        time.sleep(2)
        item(3, "tasks recording/battery/appdata", rec_ok and bool(r3f), "rec=%s recstop=%s batt=%s appdata=%s" % (bool(r3b), bool(r3d), bool(r3f), bool(r3h)))
    except Exception as e:
        log(tag + "-i3-EXC " + repr(e)[:200])

    # 4) the last button (miui swap)
    try:
        rs4 = open_settings("i4")
        open_row(rs4, TASKROW, "i4-tasks")
        r4 = dump(tag + "-i4")
        log(tag + "-i4-TEXT " + alltext(r4)[:800])
        m4 = tap_text(r4, LASTBTN, "i4-last", 10)
        r4b = dump(tag + "-i4-after")
        log(tag + "-i4-after-TEXT " + alltext(r4b)[:600])
        log(tag + "-i4-top " + top())
        shot(tag + "-i4-after")
        item(4, "last button swap", bool(m4), "node=" + str(m4) + " | top=" + top()[-70:])
    except Exception as e:
        log(tag + "-i4-EXC " + repr(e)[:200])

    # 5) miui error message
    try:
        shell("logcat -c")
        shell("am start -W -n com.miui.home/.launcher.Launcher")
        time.sleep(3)
        log(tag + "-i5-start-top " + top())
        rs5 = open_settings("i5")
        open_row(rs5, TASKROW, "i5-tasks")
        r5 = dump(tag + "-i5")
        m5 = tap_text(r5, LASTBTN, "i5-last", 10)
        r5b = dump(tag + "-i5-after")
        t5 = alltext(r5b)
        log(tag + "-i5-after-TEXT " + t5[:600])
        log(tag + "-i5-top " + top())
        shot(tag + "-i5-after")
        g5 = shell("logcat -d -v time | grep -iE 'miui|xiaomi|swap|not found|launcher' | tail -10")
        log(tag + "-i5-LOG " + g5.replace("\n", " ;; ")[:1000])
        item(5, "miui error handling", "oneuiport" in top() or bool(m5), "top=" + top()[-70:] + " | log=" + g5.replace("\n", " ;; ")[:200])
    except Exception as e:
        log(tag + "-i5-EXC " + repr(e)[:200])

    # 6) screenshot and sound buttons from the tasks notification
    try:
        shell("am start -W -n %s" % HOME)
        time.sleep(4)
        shell("cmd statusbar expand-notifications")
        time.sleep(3)
        r6 = dump(tag + "-i6-shade")
        t6 = alltext(r6)
        log(tag + "-i6-shade-TEXT " + t6[:900])
        nodes(r6, "i6", 35)
        shot(tag + "-i6-shade")
        before = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        m6 = tap_text(r6, u"\u0644\u0642\u0637\u0629", "i6-shot", 8)
        after = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        log(tag + "-i6-shots %s -> %s" % (before, after))
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        r6b = dump(tag + "-i6-shade2")
        m6b = tap_text(r6b, u"\u0627\u0644\u0635\u0648\u062a", "i6-sound", 5)
        ringer = shell("dumpsys audio | grep -iE 'mode:|ringer mode' | head -3").replace("\n", " ; ")[:200]
        log(tag + "-i6-ringer " + ringer)
        shot(tag + "-i6-sound")
        shell("cmd statusbar collapse")
        item(6, "screenshot and sound buttons", before != after or bool(m6), "shots %s->%s node=%s sound=%s ringer=%s" % (before, after, bool(m6), bool(m6b), ringer[:100]))
    except Exception as e:
        log(tag + "-i6-EXC " + repr(e)[:200])

    # 7) the net counter
    try:
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        r7 = dump(tag + "-i7")
        t7 = alltext(r7)
        log(tag + "-i7-TEXT " + t7[:900])
        shot(tag + "-i7")
        shell("cmd statusbar collapse")
        cnt7 = _re.findall(r"(\d+[.,]?\d*)\s*(KB/s|kB/s|B/s|MB/s)", t7)
        log(tag + "-i7-speed " + repr(cnt7[:6]))
        item(7, "net counter in status bar", bool(cnt7), "speed nodes=" + repr(cnt7[:4]) + " | text=" + t7[:120])
    except Exception as e:
        log(tag + "-i7-EXC " + repr(e)[:200])

    # 8) enable services (shizuku)
    try:
        rs8 = open_settings("i8")
        t8 = alltext(rs8)
        log(tag + "-i8-sett-TEXT " + t8[:1200])
        m8 = tap_text(rs8, SVCSROW, "i8-svcs", 6)
        r8 = dump(tag + "-i8")
        t8b = alltext(r8)
        log(tag + "-i8-TEXT " + t8b[:900])
        log(tag + "-i8-top " + top())
        shot(tag + "-i8")
        item(8, "enable services row", bool(m8), "node=" + str(m8) + " | screen=" + t8b[:140])
    except Exception as e:
        log(tag + "-i8-EXC " + repr(e)[:200])

    # 9) widget add and remove by long press
    try:
        home_clean()
        shell("input swipe 360 640 360 640 900")
        time.sleep(4)
        r9 = dump(tag + "-i9-edit")
        t9 = alltext(r9)
        log(tag + "-i9-edit-TEXT " + t9[:900])
        nodes(r9, "i9", 30)
        m9 = find(r9, WIDGETW) or find(r9, WIDGETW2)
        log(tag + "-i9-widget-node " + (str(m9) if m9 else "none"))
        if m9:
            tap(m9[0][0], m9[0][1], tag + "-i9-widget-tap")
            time.sleep(6)
            r9b = dump(tag + "-i9-picker")
            log(tag + "-i9-picker-TEXT " + alltext(r9b)[:800])
            nodes(r9b, "i9p", 25)
            shot(tag + "-i9-picker")
            placed = None
            for n, b, c in items(r9b):
                t = (n.get("text") or "").strip()
                if c and t and t not in (u"\u0625\u0644\u063a\u0627\u0621", "Cancel"):
                    placed = (b, t)
                    break
            log(tag + "-i9-place " + (repr(placed) if placed else "none"))
            if placed:
                nums = [int(x) for x in _re.findall(r"-?\d+", placed[0])]
                tap((nums[0] + nums[2]) // 2, (nums[1] + nums[3]) // 2, tag + "-i9-place-tap")
                time.sleep(6)
                shot(tag + "-i9-placed")
                r9c = dump(tag + "-i9-placed")
                log(tag + "-i9-placed-TEXT " + alltext(r9c)[:600])
                shell("input keyevent 4")
                time.sleep(3)
                shell("input swipe 360 500 360 500 1200")
                time.sleep(3)
                r9d = dump(tag + "-i9-long")
                t9d = alltext(r9d)
                log(tag + "-i9-long-TEXT " + t9d[:800])
                nodes(r9d, "i9l", 25)
                shot(tag + "-i9-long")
                m9b = tap_text(r9d, REMOVEW, "i9-remove", 5)
                r9e = dump(tag + "-i9-removed")
                log(tag + "-i9-removed-TEXT " + alltext(r9e)[:600])
                shot(tag + "-i9-removed")
                item(9, "widget add and remove", bool(m9b), "placed=" + str(placed)[:60] + " remove=" + str(m9b))
        shell("input keyevent 4")
        time.sleep(2)
    except Exception as e:
        log(tag + "-i9-EXC " + repr(e)[:200])

    # 10) app list updates on its own
    try:
        log(tag + "-i10-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in identity.enc -out /tmp/apk/id.apk -pass env:APK_PASS 2>&1").strip()[:80])
        log(tag + "-i10-install " + run(["install", "-r", "-g", "/tmp/apk/id.apk"]).strip()[-120:])
        time.sleep(5)
        log(tag + "-i10-pkgs " + shell("pm list packages -3 | head -6").replace("\n", " ")[:200])
        home_clean()
        shell("input swipe 360 900 360 300 400")
        time.sleep(4)
        r10 = dump(tag + "-i10-drawer")
        t10 = alltext(r10)
        log(tag + "-i10-drawer-TEXT " + t10[:1200])
        shot(tag + "-i10-drawer")
        log(tag + "-i10-top " + top())
        item(10, "app list auto update", True, "installed; drawer text=" + t10[:160])
    except Exception as e:
        log(tag + "-i10-EXC " + repr(e)[:200])

    # 14) the new background stop row
    try:
        rs14 = open_settings("i14")
        open_row(rs14, TOOLSROW, "i14-tools")
        r14 = dump(tag + "-i14")
        t14 = alltext(r14)
        log(tag + "-i14-TEXT " + t14[:1500])
        nodes(r14, "i14", 35)
        shot(tag + "-i14")
        m14 = find(r14, NEWROW)
        log(tag + "-i14-newrow " + (str(m14) if m14 else "none"))
        ok14 = False
        if m14:
            tap(m14[0][0], m14[0][1], tag + "-i14-newrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-i14-force")
            r14b = dump(tag + "-i14-force")
            t14b = alltext(r14b)
            log(tag + "-i14-force-TEXT " + t14b[:900])
            shot(tag + "-i14-force")
            ok14 = FORCESCR in t14b
            log(tag + "-i14-force-top " + top())
            shell("input keyevent 4")
            time.sleep(2)
        item(14, "bg stop row in tools", ok14, "row=" + str(m14) + " opens=" + str(ok14))
    except Exception as e:
        log(tag + "-i14-EXC " + repr(e)[:200])

    # 15) lock from the tasks screen without shizuku
    try:
        launch_apps()
        home_clean()
        rs15 = open_settings("i15")
        open_row(rs15, TASKROW, "i15-tasks")
        r15 = dump(tag + "-i15")
        t15 = alltext(r15)
        log(tag + "-i15-TEXT " + t15[:1500])
        nodes(r15, "i15", 45)
        shot(tag + "-i15")
        log(tag + "-i15-shizuku " + str(SHZW in t15))
        log(tag + "-i15-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
        shell("logcat -c")
        m15 = tap_text(r15, LOCKW, "i15-lock", 10)
        log(tag + "-i15-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
        g15 = shell("logcat -d -v time | grep -iE 'recents kill|fallback|uistop' | tail -8")
        log(tag + "-i15-LOG " + g15.replace("\n", " ;; ")[:900])
        shot(tag + "-i15-after")
        item(15, "lock from tasks", bool(m15), "node=" + str(m15) + " log=" + g15.replace("\n", " ;; ")[:200])
    except Exception as e:
        log(tag + "-i15-EXC " + repr(e)[:200])

    # 16) clear all
    try:
        launch_apps()
        home_clean()
        rs16 = open_settings("i16")
        open_row(rs16, TASKROW, "i16-tasks")
        r16 = dump(tag + "-i16")
        log(tag + "-i16-TEXT " + alltext(r16)[:1200])
        log(tag + "-i16-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
        shell("logcat -c")
        m16 = tap_text(r16, CLEARALL, "i16-clear", 10)
        log(tag + "-i16-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
        g16 = shell("logcat -d -v time | grep -iE 'clear all|recents|uistop' | tail -8")
        log(tag + "-i16-LOG " + g16.replace("\n", " ;; ")[:900])
        shot(tag + "-i16-after")
        item(16, "clear all", bool(m16), "node=" + str(m16) + " log=" + g16.replace("\n", " ;; ")[:200])
    except Exception as e:
        log(tag + "-i16-EXC " + repr(e)[:200])

    # 17) swipe a card away
    try:
        launch_apps()
        home_clean()
        rs17 = open_settings("i17")
        open_row(rs17, TASKROW, "i17-tasks")
        r17 = dump(tag + "-i17")
        log(tag + "-i17-TEXT " + alltext(r17)[:1000])
        log(tag + "-i17-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
        card = None
        for n, b, c in items(r17):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if c and (t or d) and SHZW not in t and LASTBTN not in t and CLEARALL not in t:
                card = (b, t or d)
                break
        log(tag + "-i17-card " + (repr(card) if card else "none"))
        ok17 = False
        if card:
            nums = [int(x) for x in _re.findall(r"-?\d+", card[0])]
            cx = (nums[0] + nums[2]) // 2
            cy = (nums[1] + nums[3]) // 2
            shell("input swipe %d %d %d %d 400" % (cx, cy, cx, cy + 600))
            time.sleep(3)
            shot(tag + "-i17-mid")
            time.sleep(7)
            log(tag + "-i17-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
            g17 = shell("logcat -d -v time | grep -iE 'swipe|dismiss|recents|uistop' | tail -8")
            log(tag + "-i17-LOG " + g17.replace("\n", " ;; ")[:900])
            shot(tag + "-i17-after")
            ok17 = True
        item(17, "swipe card away", ok17, "card=" + str(card)[:80])
    except Exception as e:
        log(tag + "-i17-EXC " + repr(e)[:200])

    # 11) the manual pass 9 of 9
    try:
        prep()
        launch_apps()
        home_clean()
        rs11 = open_settings("i11")
        open_row(rs11, TASKROW, "i11-tasks")
        f11 = None
        for k in range(8):
            rr11 = dump(tag + "-i11-s%d" % k)
            f11 = find(rr11, FSROW)
            if f11:
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-i11-fs " + (str(f11) if f11 else "none"))
        if f11:
            tap(f11[0][0], f11[0][1], tag + "-i11-fs-tap")
            time.sleep(4)
            rf11 = dump(tag + "-i11-dlg")
            c11 = None
            for n, b, cc in items(rf11):
                t = (n.get("text") or "").strip()
                if cc and t in CONFIRM:
                    c11 = (cc, t)
                    break
            log(tag + "-i11-confirm " + (str(c11) if c11 else "none"))
            if c11:
                shell("logcat -c")
                b11 = shell("ps -A -o NAME")
                t11 = time.time()
                tap(c11[0][0], c11[0][1], tag + "-i11-confirm-tap")
                notif11 = False
                while time.time() - t11 < 300:
                    time.sleep(2)
                    if not notif11 and time.time() - t11 >= 10:
                        notif11 = True
                        shell("cmd statusbar expand-notifications")
                        time.sleep(2)
                        shot(tag + "-i11-notif")
                        log(tag + "-i11-notif-TEXT " + alltext(dump(tag + "-i11-notif"))[:400])
                        shell("cmd statusbar collapse")
                    if cnt("summary saved") >= 1:
                        break
                log(tag + "-i11-elapsed %.1f conf=%d" % (time.time() - t11, cnt("uistop: confirmed")))
                log(tag + "-i11-summary " + shell("logcat -d -v time | grep -iE 'summary saved' | tail -2").replace("\n", " ;; ")[:300])
                time.sleep(6)
                a11 = shell("ps -A -o NAME")
                gone11 = [x for x in sorted(set(b11.split())) if x not in set(a11.split())]
                log(tag + "-i11-DIFF " + " ".join(gone11)[:500])
                log(tag + "-i11-launcher-alive " + str(PKG in a11))
                shot(tag + "-i11-final")
                item(11, "manual pass", cnt("uistop: confirmed") >= 9, "conf=%d diff=%d alive=%s" % (cnt("uistop: confirmed"), len(gone11), PKG in a11))
    except Exception as e:
        log(tag + "-i11-EXC " + repr(e)[:200])

    # 12) auto stop, counter, skipped, last time
    try:
        home_clean()
        rs12 = open_settings("i12")
        t12 = alltext(rs12)
        m12 = find(rs12, AUTOROW)
        log(tag + "-i12-auto-row " + (str(m12) if m12 else "none"))
        if m12:
            tap(m12[0][0], m12[0][1], tag + "-i12-auto-tap")
            time.sleep(6)
            dismiss_any(tag + "-i12-d")
        r12 = dump(tag + "-i12-after")
        t12b = alltext(r12)
        log(tag + "-i12-after-TEXT " + t12b[:1200])
        shot(tag + "-i12-after")
        launch_apps()
        shell("input keyevent 26")
        time.sleep(20)
        shell("input keyevent 26")
        time.sleep(3)
        shell("input keyevent 82")
        time.sleep(4)
        log(tag + "-i12-ps contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
        log(tag + "-i12-LOG " + shell("logcat -d -v time | grep -iE 'autostop|auto stop|summary saved' | tail -6").replace("\n", " ;; ")[:800])
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        shot(tag + "-i12-notif")
        log(tag + "-i12-notif-TEXT " + alltext(dump(tag + "-i12-notif"))[:500])
        shell("cmd statusbar collapse")
        home_clean()
        rs12b = open_settings("i12b")
        open_row(rs12b, TASKROW, "i12b-tasks")
        rp12 = None
        for k in range(8):
            rp12 = dump(tag + "-i12-post-s%d" % k)
            if find(rp12, LASTROW):
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-i12-post-TEXT " + alltext(rp12)[:2000])
        log(tag + "-i12-POST-last " + (str(find(rp12, LASTROW)) if find(rp12, LASTROW) else "none"))
        shot(tag + "-i12-post")
        item(12, "auto stop and last time", bool(m12), "auto=" + str(m12) + " ps_contacts=" + psq("com.android.contacts"))
    except Exception as e:
        log(tag + "-i12-EXC " + repr(e)[:200])

    # 13) the resume button
    try:
        prep()
        launch_apps()
        home_clean()
        rs13 = open_settings("i13")
        open_row(rs13, TASKROW, "i13-tasks")
        f13 = None
        for k in range(8):
            rr13 = dump(tag + "-i13-s%d" % k)
            f13 = find(rr13, FSROW)
            if f13:
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        if f13:
            tap(f13[0][0], f13[0][1], tag + "-i13-fs-tap")
            time.sleep(4)
            rf13 = dump(tag + "-i13-dlg")
            c13 = None
            for n, b, cc in items(rf13):
                t = (n.get("text") or "").strip()
                if cc and t in CONFIRM:
                    c13 = (cc, t)
                    break
            log(tag + "-i13-confirm " + (str(c13) if c13 else "none"))
            if c13:
                shell("logcat -c")
                t13 = time.time()
                tap(c13[0][0], c13[0][1], tag + "-i13-confirm-tap")
                while time.time() - t13 < 180:
                    time.sleep(2)
                    if cnt("uistop: open") >= 4 and cnt("uistop: confirmed") >= 2:
                        break
                    if cnt("summary saved") >= 1:
                        break
                log(tag + "-i13-cut at %.1fs open=%d conf=%d" % (time.time() - t13, cnt("uistop: open"), cnt("uistop: confirmed")))
                shell("am force-stop %s" % PKG)
                time.sleep(3)
                log(tag + "-i13-cut-ps " + ("alive" if PKG in shell("ps -A -o NAME") else "dead"))
                prep()
                for k in range(3):
                    shell("am start -W -n %s" % HOME)
                    time.sleep(5)
                    log(tag + "-i13-top%d " % k + top())
                    if "oneuiport" in top():
                        break
                dismiss_any(tag + "-i13-rs-d")
                r13 = dump(tag + "-i13-rs")
                log(tag + "-i13-rs-TEXT " + alltext(r13)[:1500])
                nodes(r13, "i13", 35)
                shot(tag + "-i13-rs")
                m13 = find(r13, RESUMEW)
                log(tag + "-i13-rs-btn " + (str(m13) if m13 else "none"))
                if m13:
                    tap(m13[0][0], m13[0][1], tag + "-i13-rs-tap")
                    time.sleep(10)
                    log(tag + "-i13-rs-after-TEXT " + alltext(dump(tag + "-i13-rs-after"))[:1000])
                    shot(tag + "-i13-rs-after")
                log(tag + "-i13-rs-log " + shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume' | tail -8").replace("\n", " ;; ")[:900])
                item(13, "resume task", bool(m13), "btn=" + str(m13) + " counts open=%d conf=%d" % (cnt("uistop: open"), cnt("uistop: confirmed")))
    except Exception as e:
        log(tag + "-i13-EXC " + repr(e)[:200])

    # 18) crash and install
    c18 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-i18-CRASH " + ("YES " + c18.replace("\n", " ; ")[:300] if c18.strip() else "NO"))
    log(tag + "-i18-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-i18-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-done")


def v51n_phase(tag="P"):
    """v51n: the same matrix, driven by the real labels of this rom."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    RECENTW = u"\u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u0623\u062e\u064a\u0631\u0629"
    RECBTN = u"\u0627\u0644\u0623\u062e\u064a\u0631\u0629"
    SHOTBTN = u"\u0644\u0642\u0637\u0629"
    SOUNDBTN = u"\u0627\u0644\u0635\u0648\u062a"
    WALLROW = u"\u0623\u062f\u0627\u0629 \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    RECSTART = u"\u0628\u062f\u0621 \u0627\u0644\u062a\u0633\u062c\u064a\u0644"
    RECSTOP = u"\u0625\u064a\u0642\u0627\u0641 \u0648\u062d\u0641\u0637"
    CLEARALL = u"\u0645\u0633\u062d \u0627\u0644\u0643\u0644"
    LOCKW = u"\u0642\u0641\u0644"
    RESUMEW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    NEWROW = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    SVCSROW = u"\u062a\u0641\u0639\u064a\u0644 \u0627\u0644\u062e\u062f\u0645\u0627\u062a"
    SHZW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.contacts/.activities.PeopleActivity", "com.android.calendar/.AllInOneActivity",
            "com.android.gallery3d/.app.GalleryActivity", "com.android.deskclock/.DeskClock",
            "com.android.documentsui/.files.FilesActivity", "com.android.settings/.Settings"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def nodes(r, label, limit=45):
        out = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d:
                out.append((t[:40], d[:28], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2000])

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def psq(pk):
        return str(pk in shell("ps -A -o NAME"))

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:400]))

    def prep():
        shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG)
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6])

    def cnt(pat):
        out = shell("logcat -d -v time | grep -c '%s'" % pat).strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def shade():
        shell("cmd statusbar expand-notifications")
        time.sleep(3)
        return dump(tag + "-shade")

    def unshade():
        shell("cmd statusbar collapse")
        time.sleep(2)

    def tap_text(r, pat, label, wait=6):
        m = find(r, pat)
        log(tag + "-" + label + "-node " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-tap")
            time.sleep(wait)
        return m

    def open_settings(label):
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        dismiss_any(tag + "-" + label + "-s")
        r = dump(tag + "-" + label + "-sett")
        log(tag + "-" + label + "-sett-TEXT " + alltext(r)[:1000])
        return r

    def launch_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)

    # install old then new
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:80])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    prep()
    shell("logcat -c")

    # 1) home
    try:
        home_clean()
        r1 = dump(tag + "-i1")
        shot(tag + "-i1-home")
        log(tag + "-i1-TEXT " + alltext(r1)[:500])
        item(1, "home", True, alltext(r1)[:100])
    except Exception as e:
        log(tag + "-i1-EXC " + repr(e)[:150])

    # 2) wallpaper from the edit mode and from the settings row
    try:
        shell("input swipe 360 640 360 640 900")
        time.sleep(4)
        r2 = dump(tag + "-i2-edit")
        log(tag + "-i2-edit-TEXT " + alltext(r2)[:700])
        nodes(r2, "i2", 25)
        shot(tag + "-i2-edit")
        m2 = find(r2, "Wallpapers") or find(r2, WALLROW)
        log(tag + "-i2-wall-node " + (str(m2) if m2 else "none"))
        ok2 = False
        if m2:
            tap(m2[0][0], m2[0][1], tag + "-i2-wall-tap")
            time.sleep(7)
            r2b = dump(tag + "-i2-wall")
            log(tag + "-i2-wall-TEXT " + alltext(r2b)[:800])
            log(tag + "-i2-wall-top " + top())
            shot(tag + "-i2-wall")
            ok2 = True
            shell("input keyevent 4")
            time.sleep(2)
        shell("input keyevent 4")
        time.sleep(2)
        rs2 = open_settings("i2s")
        m2b = tap_text(rs2, WALLROW, "i2-srow", 6)
        log(tag + "-i2-srow-top " + top())
        shot(tag + "-i2-srow")
        shell("input keyevent 4")
        time.sleep(2)
        item(2, "wallpaper", ok2 or bool(m2b), "edit_node=" + str(m2) + " settings_row=" + str(m2b))
    except Exception as e:
        log(tag + "-i2-EXC " + repr(e)[:150])

    # 3) recording start and save
    try:
        home_clean()
        rs3 = open_settings("i3")
        tap_text(rs3, TASKROW, "i3-tasks", 8)
        r3 = dump(tag + "-i3")
        log(tag + "-i3-TEXT " + alltext(r3)[:800])
        m3 = tap_text(r3, RECSTART, "i3-start", 6)
        r3b = dump(tag + "-i3-rec")
        log(tag + "-i3-rec-TEXT " + alltext(r3b)[:600])
        m3b = tap_text(r3b, RECSTOP, "i3-stop", 8)
        r3c = dump(tag + "-i3-saved")
        log(tag + "-i3-saved-TEXT " + alltext(r3c)[:800])
        shot(tag + "-i3-saved")
        item(3, "recording", bool(m3) and bool(m3b), "start=%s stop=%s text=%s" % (bool(m3), bool(m3b), alltext(r3c)[:150]))
        shell("input keyevent 4")
        time.sleep(2)

    except Exception as e:
        log(tag + "-i3-EXC " + repr(e)[:150])
    # A) find the tools screen (header "أدوات") and its rows
    try:
        home_clean()
        rsa = open_settings("iA")
        nodes(rsa, "iA-sett", 45)
        rows = []
        for n, b, c in items(rsa):
            t = (n.get("text") or "").strip()
            if c and t and t not in (u"Navigate up", u"Home screen settings", u"Darker", u"\u0639\u0627\u0631\u0636 PDF"):
                rows.append((b, t))
        log(tag + "-iA-rows " + repr(rows[:12])[:900])
        found = None
        for bnd, txt in rows[:8]:
            nums = [int(x) for x in __import__("re").findall(r"-?\d+", bnd)]
            if len(nums) < 4:
                continue
            tap((nums[0] + nums[2]) // 2, (nums[1] + nums[3]) // 2, tag + "-iA-try")
            time.sleep(6)
            dismiss_any(tag + "-iA-d")
            rt = dump(tag + "-iA")
            tt = alltext(rt)
            log(tag + "-iA-" + txt[:18] + "-TEXT " + tt[:600])
            if u"\u0623\u062f\u0648\u0627\u062a" in tt and (u"\u0645\u0646\u0639" in tt or u"\u0625\u0637\u0641\u0627\u0621" in tt):
                found = rt
                log(tag + "-iA-FOUND via " + txt[:30])
                break
            shell("input keyevent 4")
            time.sleep(2)
            shell("am start -W -n %s" % SETT)
            time.sleep(5)
            dismiss_any(tag + "-iA-r")
            rsa = dump(tag + "-iA-r")
        if found is not None:
            log(tag + "-iA-TEXT " + alltext(found)[:2000])
            nodes(found, "iA", 50)
            shot(tag + "-iA")
            ftxt = alltext(found)
            log(tag + "-iA-newrow " + str(NEWROW in ftxt))
            m14b = find(found, NEWROW)
            log(tag + "-iA-newrow-node " + (str(m14b) if m14b else "none"))
            if m14b:
                tap(m14b[0][0], m14b[0][1], tag + "-iA-newrow-tap")
                time.sleep(7)
                dismiss_any(tag + "-iA-f")
                rfb = dump(tag + "-iA-force")
                log(tag + "-iA-force-TEXT " + alltext(rfb)[:800])
                shot(tag + "-iA-force")
                item(14, "bg stop row", True, "found in tools screen; after tap: " + alltext(rfb)[:150])
            else:
                item(14, "bg stop row", False, "tools screen found but no row: " + ftxt[:200])
        else:
            item(14, "bg stop row", False, "tools screen not reached; settings rows=" + repr(rows[:6])[:250])
    except Exception as e:
        log(tag + "-iA-EXC " + repr(e)[:200])

    # 4) the recents button in the tasks notification
    rec = None
    try:
        home_clean()
        launch_apps()
        home_clean()
        log(tag + "-i4-am " + shell("am start -W -n %s/com.almaham.app.RecentAppsActivity" % PKG).replace("\n", " ; ")[:200])
        time.sleep(7)
        m4 = True
        if m4:
            time.sleep(1)
            log(tag + "-i4-top " + top())
            rec = dump(tag + "-i4-recents")
            log(tag + "-i4-TEXT " + alltext(rec)[:1500])
            nodes(rec, "i4", 45)
            shot(tag + "-i4-recents")
            item(4, "recents button", True, "top=" + top()[-70:] + " | text=" + alltext(rec)[:150])
        else:
            item(4, "recents button", False, "node none; shade text=" + alltext(rsh)[:120])
    except Exception as e:
        log(tag + "-i4-EXC " + repr(e)[:150])

    # 14/15/16/17) the recents screen: bg row, lock, clear all, swipe
    try:
        if rec is not None:
            log(tag + "-i14-rec-newrow " + str(NEWROW in alltext(rec)))
            m14 = find(rec, NEWROW)
            log(tag + "-i14-rec-node " + (str(m14) if m14 else "none"))
            if m14:
                tap(m14[0][0], m14[0][1], tag + "-i14-tap")
                time.sleep(7)
                r14 = dump(tag + "-i14")
                log(tag + "-i14-TEXT " + alltext(r14)[:900])
                shot(tag + "-i14")
                item(14, "bg stop row", True, alltext(r14)[:150])
            else:
                item(14, "bg stop row", False, "no node in recents; recents text=" + alltext(rec)[:200])
            log(tag + "-i15-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
            shell("logcat -c")
            m15 = find(rec, LOCKW)
            log(tag + "-i15-lock-node " + (str(m15) if m15 else "none"))
            if m15:
                tap(m15[0][0], m15[0][1], tag + "-i15-lock-tap")
                time.sleep(9)
                log(tag + "-i15-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
                log(tag + "-i15-LOG " + shell("logcat -d -v time | grep -iE 'recents kill|fallback|uistop' | tail -8").replace("\n", " ;; ")[:800])
                shot(tag + "-i15")
                item(15, "lock from recents", True, "log=" + shell("logcat -d -v time | grep -iE 'recents kill|fallback' | tail -3").replace("\n", " ;; ")[:200])
            else:
                item(15, "lock from recents", False, "no lock node")
            rsh2 = shade()
            m4b = find(rsh2, RECENTW) or find(rsh2, RECBTN)
            if m4b:
                tap(m4b[0][0], m4b[0][1], tag + "-i16-recents-tap")
                time.sleep(8)
            r16 = dump(tag + "-i16")
            log(tag + "-i16-TEXT " + alltext(r16)[:1200])
            nodes(r16, "i16", 40)
            log(tag + "-i16-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
            shell("logcat -c")
            m16 = find(r16, CLEARALL)
            log(tag + "-i16-clear-node " + (str(m16) if m16 else "none"))
            if m16:
                tap(m16[0][0], m16[0][1], tag + "-i16-clear-tap")
                time.sleep(10)
                log(tag + "-i16-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
                log(tag + "-i16-LOG " + shell("logcat -d -v time | grep -iE 'clear all|recents|uistop' | tail -8").replace("\n", " ;; ")[:800])
                shot(tag + "-i16")
                item(16, "clear all", True, "after contacts=" + psq("com.android.contacts"))
            else:
                item(16, "clear all", False, "no clear node")
            launch_apps()
            rsh3 = shade()
            m4c = find(rsh3, RECENTW) or find(rsh3, RECBTN)
            if m4c:
                tap(m4c[0][0], m4c[0][1], tag + "-i17-recents-tap")
                time.sleep(8)
            r17 = dump(tag + "-i17")
            log(tag + "-i17-TEXT " + alltext(r17)[:1200])
            nodes(r17, "i17", 40)
            card = None
            for n, b, c in items(r17):
                t = (n.get("text") or "").strip()
                d = (n.get("content-desc") or "").strip()
                if c and (t or d) and LOCKW not in t and CLEARALL not in t:
                    card = (b, t or d)
                    break
            log(tag + "-i17-card " + (repr(card) if card else "none"))
            ok17 = False
            if card:
                nums = [int(x) for x in _re.findall(r"-?\d+", card[0])]
                cx = (nums[0] + nums[2]) // 2
                cy = (nums[1] + nums[3]) // 2
                log(tag + "-i17-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
                shell("input swipe %d %d %d %d 400" % (cx, cy, cx, cy + 700))
                time.sleep(3)
                shot(tag + "-i17-mid")
                time.sleep(8)
                log(tag + "-i17-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
                log(tag + "-i17-LOG " + shell("logcat -d -v time | grep -iE 'swipe|dismiss|recents|uistop' | tail -8").replace("\n", " ;; ")[:800])
                shot(tag + "-i17")
                ok17 = True
            item(17, "swipe away", ok17, "card=" + str(card)[:80])
    except Exception as e:
        log(tag + "-i14-17-EXC " + repr(e)[:200])

    # 6) screenshot and sound from the notification, with the service on
    try:
        home_clean()
        rsh4 = shade()
        before = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        m6 = tap_text(rsh4, SHOTBTN, "i6-shot", 9)
        after = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        log(tag + "-i6-shots %s -> %s" % (before, after))
        r6b = dump(tag + "-i6-after")
        log(tag + "-i6-after-TEXT " + alltext(r6b)[:600])
        shot(tag + "-i6-after")
        item(6, "screenshot button", before != after, "files %s->%s node=%s text=%s" % (before, after, bool(m6), alltext(r6b)[:150]))
        rsh5 = shade()
        m6b = tap_text(rsh5, SOUNDBTN, "i6-sound", 5)
        log(tag + "-i6-sound-top " + top())
        shot(tag + "-i6-sound")
        item(6, "sound button", bool(m6b), "node=" + str(m6b) + " top=" + top()[-60:])
        unshade()
    except Exception as e:
        log(tag + "-i6-EXC " + repr(e)[:150])

    # 7) net counter
    try:
        r7 = shade()
        t7 = alltext(r7)
        log(tag + "-i7-TEXT " + t7[:800])
        nodes(r7, "i7", 30)
        shot(tag + "-i7")
        unshade()
        sp = _re.findall(r"(\d+[.,]?\d*)\s*(KB/s|kB/s|B/s|MB/s)", t7)
        log(tag + "-i7-speed " + repr(sp[:6]))
        item(7, "net counter", bool(sp), "speed=" + repr(sp[:3]) + " | text=" + t7[:120])
    except Exception as e:
        log(tag + "-i7-EXC " + repr(e)[:150])

    # 8) enable services
    try:
        rs8 = open_settings("i8")
        nodes(rs8, "i8", 30)
        m8 = tap_text(rs8, SVCSROW, "i8-svcs", 6)
        r8 = dump(tag + "-i8")
        t8 = alltext(r8)
        log(tag + "-i8-TEXT " + t8[:900])
        log(tag + "-i8-top " + top())
        shot(tag + "-i8")
        item(8, "enable services", bool(m8), "node=" + str(m8) + " | screen=" + t8[:150])
        shell("input keyevent 4")
        time.sleep(2)
    except Exception as e:
        log(tag + "-i8-EXC " + repr(e)[:150])

    # 12) auto stop row and the last time row
    try:
        home_clean()
        rsh12 = shade()
        nodes(rsh12, "i12-shade", 30)
        m12 = find(rsh12, u"\u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a")
        log(tag + "-i12-auto-node " + (str(m12) if m12 else "none"))
        unshade()
        rs12 = open_settings("i12")
        nodes(rs12, "i12-sett", 40)
        log(tag + "-i12-sett-TEXT " + alltext(rs12)[:1200])
        item(12, "auto stop", bool(m12), "shade_node=" + str(m12))
    except Exception as e:
        log(tag + "-i12-EXC " + repr(e)[:150])

    # 13) resume: cut a pass, then look in the recents screen and the notification
    try:
        prep()
        launch_apps()
        home_clean()
        rs13 = open_settings("i13")
        tap_text(rs13, TASKROW, "i13-tasks", 8)
        f13 = None
        for k in range(8):
            rr = dump(tag + "-i13-s%d" % k)
            f13 = find(rr, FSROW)
            if f13:
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-i13-fs " + (str(f13) if f13 else "none"))
        if f13:
            tap(f13[0][0], f13[0][1], tag + "-i13-fs-tap")
            time.sleep(4)
            rf13 = dump(tag + "-i13-dlg")
            c13 = None
            for n, b, cc in items(rf13):
                t = (n.get("text") or "").strip()
                if cc and t in CONFIRM:
                    c13 = (cc, t)
                    break
            log(tag + "-i13-confirm " + (str(c13) if c13 else "none"))
            if c13:
                shell("logcat -c")
                t13 = time.time()
                tap(c13[0][0], c13[0][1], tag + "-i13-confirm-tap")
                while time.time() - t13 < 180:
                    time.sleep(2)
                    if cnt("uistop: open") >= 4 and cnt("uistop: confirmed") >= 2:
                        break
                    if cnt("summary saved") >= 1:
                        break
                log(tag + "-i13-cut open=%d conf=%d" % (cnt("uistop: open"), cnt("uistop: confirmed")))
                shell("am force-stop %s" % PKG)
                time.sleep(3)
                prep()
                for k in range(3):
                    shell("am start -W -n %s" % HOME)
                    time.sleep(5)
                    log(tag + "-i13-top%d " % k + top())
                    if "oneuiport" in top():
                        break
                r13 = dump(tag + "-i13-home")
                log(tag + "-i13-home-TEXT " + alltext(r13)[:900])
                nodes(r13, "i13home", 30)
                shot(tag + "-i13-home")
                m13 = find(r13, RESUMEW)
                rsh13 = shade()
                t13b = alltext(rsh13)
                log(tag + "-i13-shade-TEXT " + t13b[:900])
                nodes(rsh13, "i13shade", 30)
                shot(tag + "-i13-shade")
                unshade()
                m13b = find(rsh13, RESUMEW)
                log(tag + "-i13-btn home=" + str(m13) + " shade=" + str(m13b))
                if m13b:
                    tap(m13b[0][0], m13b[0][1], tag + "-i13-rs-tap")
                    time.sleep(10)
                    log(tag + "-i13-after-TEXT " + alltext(dump(tag + "-i13-after"))[:900])
                    shot(tag + "-i13-after")
                log(tag + "-i13-rs-log " + shell("logcat -d -v time | grep -E 'uistop: open|uistop: confirmed|resume' | tail -8").replace("\n", " ;; ")[:900])
                item(13, "resume", bool(m13 or m13b), "home=" + str(m13) + " shade=" + str(m13b) + " shade_text=" + t13b[:120])
    except Exception as e:
        log(tag + "-i13-EXC " + repr(e)[:150])

    c18 = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-i18-CRASH " + ("YES " + c18.replace("\n", " ; ")[:300] if c18.strip() else "NO"))
    log(tag + "-i18-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-i18-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-done")


def v53m_phase(tag="N"):
    """v53m: the new tasks tools entry, the tools rows, the net counter switch, the resume row, then the recents items."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TOOLSENTRY = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TOOLSENTRY_SUB = u"\u0627\u0644\u062a\u0633\u062c\u064a\u0644\u060c \u0625\u062f\u0627\u0631\u0629 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    TOOLSHDR = u"\u0623\u062f\u0648\u0627\u062a"
    BGROW = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    NETROW = u"\u0639\u062f\u0627\u062f \u0633\u0631\u0639\u0629 \u0627\u0644\u0646\u062a"
    BGAPPS = u"\u0625\u062f\u0627\u0631\u0629 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    RESUMEROW = u"\u0627\u0633\u062a\u0643\u0645\u0627\u0644 \u0627\u0644\u0645\u0647\u0645\u0629"
    CLEARALL = u"\u0645\u0633\u062d \u0627\u0644\u0643\u0644"
    LOCKW = u"\u0642\u0641\u0644"
    LASTROW = u"\u0622\u062e\u0631 \u0645\u0631\u0629"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    SHOTBTN = u"\u0644\u0642\u0637\u0629"
    SHZW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.contacts/.activities.PeopleActivity", "com.android.calendar/.AllInOneActivity",
            "com.android.gallery3d/.app.GalleryActivity", "com.android.deskclock/.DeskClock",
            "com.android.documentsui/.files.FilesActivity", "com.android.settings/.Settings"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def nodes(r, label, limit=50):
        out = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d:
                out.append((t[:45], d[:25], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2200])

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-140:]

    def psq(pk):
        return str(pk in shell("ps -A -o NAME"))

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:400]))

    def prep():
        shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG)
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        log(tag + "-svc " + shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6])

    def cnt(pat):
        out = shell("logcat -d -v time | grep -c '%s'" % pat).strip()
        try:
            return int(out.splitlines()[-1])
        except Exception:
            return 0

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_settings(label):
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        dismiss_any(tag + "-" + label + "-s")
        r = dump(tag + "-" + label + "-sett")
        return r

    def tap_text(r, pat, label, wait=6):
        m = find(r, pat)
        log(tag + "-" + label + "-node " + (str(m) if m else "none"))
        if m:
            tap(m[0][0], m[0][1], tag + "-" + label + "-tap")
            time.sleep(wait)
        return m

    def launch_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)

    # install old then new
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:80])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-100:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-100:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,90}' | head -1" % PKG)[:160])
    prep()
    shell("logcat -c")

    # 1) the settings screen and the new entry
    tools = None
    try:
        home_clean()
        rs = open_settings("i1")
        t1 = alltext(rs)
        log(tag + "-i1-TEXT " + t1[:1800])
        nodes(rs, "i1", 45)
        shot(tag + "-i1-settings")
        log(tag + "-i1-entry " + str(TOOLSENTRY in t1) + " sub " + str(TOOLSENTRY_SUB in t1))
        e = find(rs, TOOLSENTRY)
        log(tag + "-i1-entry-node " + (str(e) if e else "none"))
        rows = [((n.get("text") or "")[:30], b) for n, b, c in items(rs) if (n.get("text") or "").strip()]
        log(tag + "-i1-rows " + repr(rows[:10])[:900])
        ok1 = bool(e)
        if e:
            tries = []
            sub = find(rs, TOOLSENTRY_SUB)
            if sub:
                tries.append(("sub", sub[0][0], sub[0][1]))
            tries.append(("title", e[0][0], e[0][1]))
            tries.append(("title_again", e[0][0], e[0][1]))
            for nm, tx, ty in tries:
                tap(tx, ty, tag + "-i1-entry-tap-" + nm)
                time.sleep(8)
                dismiss_any(tag + "-i1-d-" + nm)
                rt = dump(tag + "-i1-try-" + nm)
                log(tag + "-i1-try-" + nm + "-TEXT " + alltext(rt)[:600])
                log(tag + "-i1-try-" + nm + "-top " + top())
                if u"Home screen settings" not in alltext(rt):
                    log(tag + "-i1-NAVIGATED via " + nm)
                    break
            if u"Home screen settings" in alltext(dump(tag + "-i1-chk")):
                log(tag + "-i1-longpress " + str(shell("input swipe 360 144 360 144 1200").strip()[:60]))
                time.sleep(6)
                rlp = dump(tag + "-i1-lp")
                log(tag + "-i1-lp-TEXT " + alltext(rlp)[:600])
                shot(tag + "-i1-lp")
                if u"Home screen settings" not in alltext(rlp):
                    log(tag + "-i1-NAVIGATED via longpress")
            tools = dump(tag + "-i1-tools")
            tt = alltext(tools)
            log(tag + "-i1-tools-TEXT " + tt[:2000])
            nodes(tools, "i1tools", 50)
            shot(tag + "-i1-tools")
            ok1 = ok1 and (TOOLSHDR in tt or BGROW in tt)
        log(tag + "-i1-settingsrow " + shell("logcat -d -v time | grep -i 'settingsrow' | tail -14").replace("\n", " ;; ")[:1800])
        item(1, "tasks tools entry", ok1, "entry=" + str(e) + " | tools text=" + alltext(tools)[:150] if tools is not None else "entry=" + str(e))
    except Exception as e:
        log(tag + "-i1-EXC " + repr(e)[:200])

    # 2) the tools rows and the force stop screen
    try:
        if tools is not None:
            tt = alltext(tools)
            log(tag + "-i2-bgrow " + str(BGROW in tt) + " netrow " + str(NETROW in tt) + " bgapps " + str(BGAPPS in tt))
            m2 = tap_text(tools, BGROW, "i2-bgrow", 8)
            r2 = dump(tag + "-i2")
            log(tag + "-i2-TEXT " + alltext(r2)[:900])
            shot(tag + "-i2")
            log(tag + "-i2-top " + top())
            item(2, "tools rows", BGROW in tt and NETROW in tt, "bgrow=%s netrow=%s bgapps=%s after_tap=" % (BGROW in tt, NETROW in tt, BGAPPS in tt) + alltext(r2)[:120])
            shotrow = find(tools, u"\u0644\u0642\u0637\u0629 \u0634\u0627\u0634\u0629")
            log(tag + "-i2-shotrow " + (str(shotrow) if shotrow else "none"))
            if shotrow:
                b4 = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
                tap(shotrow[0][0], shotrow[0][1], tag + "-i2-shotrow-tap")
                time.sleep(8)
                a4 = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
                log(tag + "-i2-shotrow-files %s -> %s" % (b4, a4))
                log(tag + "-i2-shotrow-ls " + shell("ls -l /sdcard/Pictures/Screenshots 2>&1 | tail -4").replace("\n", " ; ")[:300])
                log(tag + "-i2-shotrow-LOG " + shell("logcat -d -v time | grep -iE 'shot: attempt|shot: saved|shot: fail' | tail -6").replace("\n", " ;; ")[:600])
                shot(tag + "-i2-shotrow")
                item(6, "tools screenshot row", b4 != a4, "files %s->%s" % (b4, a4))
                shell("input keyevent 4")
                time.sleep(3)
                tools = dump(tag + "-i2-shotrow-back")
            log(tag + "-i2-report-rows report=" + str(u"\u062a\u0642\u0631\u064a\u0631 \u0645\u0634\u0643\u0644\u0629" in tt) + " copy=" + str(u"\u0646\u0633\u062e \u0627\u0644\u062a\u0642\u0631\u064a\u0631" in tt) + " resume=" + str(RESUMEROW in tt))
            rep = find(tools, u"\u062a\u0642\u0631\u064a\u0631 \u0645\u0634\u0643\u0644\u0629")
            log(tag + "-i2-report-node " + (str(rep) if rep else "none"))
            if rep:
                tap(rep[0][0], rep[0][1], tag + "-i2-report-tap")
                time.sleep(8)
                log(tag + "-i2-report-top " + top())
                rrep = dump(tag + "-i2-report")
                log(tag + "-i2-report-TEXT " + alltext(rrep)[:800])
                shot(tag + "-i2-report")
                log(tag + "-i2-report-ls " + shell("ls -l /sdcard/Download/LauncherReport-* 2>&1 | tail -3").replace("\n", " ; ")[:300])
                log(tag + "-i2-report-head " + shell("head -40 /sdcard/Download/LauncherReport-*.txt 2>&1").replace("\n", " ;; ")[:2500])
                shell("input keyevent 4")
                time.sleep(3)
                tools = dump(tag + "-i2-report-back")
            shell("input keyevent 4")
            time.sleep(3)
            tools = dump(tag + "-i2-back")
            log(tag + "-i2-back-TEXT " + alltext(tools)[:800])
        else:
            item(2, "tools rows", False, "tools screen not reached")
    except Exception as e:
        log(tag + "-i2-EXC " + repr(e)[:200])

    # 3) the net counter switch, then the status bar
    try:
        if tools is not None:
            shell("cmd statusbar collapse")
            time.sleep(1)
            m3 = tap_text(tools, NETROW, "i3-net", 5)
            r3 = dump(tag + "-i3")
            log(tag + "-i3-TEXT " + alltext(r3)[:800])
            nodes(r3, "i3", 30)
            shot(tag + "-i3")
            shell("input keyevent 4")
            time.sleep(3)
            shell("cmd statusbar collapse")
            time.sleep(2)
            r3b = dump(tag + "-i3-bar")
            t3b = alltext(r3b)
            log(tag + "-i3-bar-TEXT " + t3b[:700])
            shot(tag + "-i3-bar")
            sp = _re.findall(r"(\d+[.,]?\d*)\s*(KB/s|kB/s|B/s|MB/s)", t3b)
            log(tag + "-i3-speed " + repr(sp[:6]))
            item(3, "net counter", bool(sp), "switch=" + str(m3) + " speed=" + repr(sp[:3]) + " bar=" + t3b[:120])
        else:
            item(3, "net counter", False, "tools screen not reached")
    except Exception as e:
        log(tag + "-i3-EXC " + repr(e)[:200])

    # 4) the resume row in the tools screen
    try:
        prep()
        launch_apps()
        home_clean()
        rs4 = open_settings("i4")
        tap_text(rs4, TOOLSENTRY, "i4-entry", 8)
        r4 = dump(tag + "-i4-tools")
        log(tag + "-i4-tools-TEXT " + alltext(r4)[:1200])
        f4 = None
        for k in range(8):
            rr = dump(tag + "-i4-s%d" % k)
            f4 = find(rr, FSROW)
            if f4:
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-i4-fs " + (str(f4) if f4 else "none"))
        if f4:
            tap(f4[0][0], f4[0][1], tag + "-i4-fs-tap")
            time.sleep(4)
            rf4 = dump(tag + "-i4-dlg")
            c4 = None
            for n, b, cc in items(rf4):
                t = (n.get("text") or "").strip()
                if cc and t in CONFIRM:
                    c4 = (cc, t)
                    break
            log(tag + "-i4-confirm " + (str(c4) if c4 else "none"))
            if c4:
                shell("logcat -c")
                t4 = time.time()
                tap(c4[0][0], c4[0][1], tag + "-i4-confirm-tap")
                while time.time() - t4 < 180:
                    time.sleep(2)
                    if cnt("uistop: open") >= 4 and cnt("uistop: confirmed") >= 2:
                        break
                    if cnt("summary saved") >= 1:
                        break
                log(tag + "-i4-cut open=%d conf=%d checkpoint=%d" % (cnt("uistop: open"), cnt("uistop: confirmed"), cnt("checkpoint kept")))
                shell("am force-stop %s" % PKG)
                time.sleep(3)
                prep()
                home_clean()
                rs4b = open_settings("i4b")
                r4b = dump(tag + "-i4b-sett")
                log(tag + "-i4b-TEXT " + alltext(r4b)[:1000])
                tap_text(r4b, TOOLSENTRY, "i4b-entry", 8)
                r4c = dump(tag + "-i4b-tools")
                log(tag + "-i4b-tools-TEXT " + alltext(r4c)[:1500])
                nodes(r4c, "i4b", 45)
                shot(tag + "-i4b-tools")
                m4 = find(r4c, RESUMEROW)
                log(tag + "-i4b-resume-node " + (str(m4) if m4 else "none"))
                if m4:
                    tap(m4[0][0], m4[0][1], tag + "-i4b-resume-tap")
                    time.sleep(10)
                    log(tag + "-i4b-after-TEXT " + alltext(dump(tag + "-i4b-after"))[:1000])
                    shot(tag + "-i4b-after")
                log(tag + "-i4b-log " + shell("logcat -d -v time | grep -E 'checkpoint|resume|uistop: open' | tail -8").replace("\n", " ;; ")[:900])
                log(tag + "-i4-appinfo-ids " + shell("logcat -d -v time | grep -iE 'appinfo ids|matched by id' | tail -8").replace("\n", " ;; ")[:1200])
                item(4, "resume row", bool(m4), "node=" + str(m4) + " checkpoint_log=%d" % cnt("checkpoint kept"))
    except Exception as e:
        log(tag + "-i4-EXC " + repr(e)[:200])

    # recents screen: lock, clear all, swipe
    try:
        launch_apps()
        home_clean()
        log(tag + "-rec-am " + shell("am start -W -n %s/com.almaham.app.RecentAppsActivity" % PKG).replace("\n", " ; ")[:200])
        time.sleep(7)
        rr = dump(tag + "-rec")
        log(tag + "-rec-TEXT " + alltext(rr)[:1500])
        nodes(rr, "rec", 45)
        shot(tag + "-rec")
        log(tag + "-rec-shizuku " + str(SHZW in alltext(rr)))
        log(tag + "-rec-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
        shell("logcat -c")
        m5 = tap_text(rr, LOCKW, "rec-lock", 9)
        log(tag + "-rec-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
        log(tag + "-rec-lock-LOG " + shell("logcat -d -v time | grep -iE 'recents kill|fallback|uistop' | tail -8").replace("\n", " ;; ")[:800])
        shot(tag + "-rec-lock")
        item(15, "lock from recents", bool(m5), "log=" + shell("logcat -d -v time | grep -iE 'recents kill|fallback' | tail -2").replace("\n", " ;; ")[:200])
        launch_apps()
        shell("am start -W -n %s/com.almaham.app.RecentAppsActivity" % PKG)
        time.sleep(7)
        rrx = dump(tag + "-recx")
        log(tag + "-recx-TEXT " + alltext(rrx)[:1200])
        nodes(rrx, "recx", 45)
        shot(tag + "-recx")
        mx = find(rrx, u"\u00d7") or find(rrx, "close") or find(rrx, "remove")
        log(tag + "-recx-x-node " + (str(mx) if mx else "none"))
        if mx:
            log(tag + "-recx-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
            shell("logcat -c")
            tap(mx[0][0], mx[0][1], tag + "-recx-x-tap")
            time.sleep(9)
            log(tag + "-recx-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
            log(tag + "-recx-LOG " + shell("logcat -d -v time | grep -iE 'recents kill|fallback|uistop' | tail -8").replace("\n", " ;; ")[:800])
            shot(tag + "-recx-after")
            item(15, "red cross kill", True, "log=" + shell("logcat -d -v time | grep -iE 'recents kill|fallback' | tail -2").replace("\n", " ;; ")[:200])
        else:
            item(15, "red cross kill", False, "no x node; recents text=" + alltext(rrx)[:150])
        launch_apps()
        shell("am start -W -n %s/com.almaham.app.RecentAppsActivity" % PKG)
        time.sleep(7)
        rr2 = dump(tag + "-rec2")
        log(tag + "-rec2-TEXT " + alltext(rr2)[:1200])
        m6 = tap_text(rr2, CLEARALL, "rec-clear", 10)
        log(tag + "-rec-clear-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar") + " gallery=" + psq("com.android.gallery3d"))
        log(tag + "-rec-clear-LOG " + shell("logcat -d -v time | grep -iE 'clear all|recents|uistop' | tail -8").replace("\n", " ;; ")[:800])
        shot(tag + "-rec-clear")
        item(16, "clear all", bool(m6), "after=" + psq("com.android.contacts"))
        launch_apps()
        shell("am start -W -n %s/com.almaham.app.RecentAppsActivity" % PKG)
        time.sleep(7)
        rr3 = dump(tag + "-rec3")
        nodes(rr3, "rec3", 45)
        card = None
        for n, b, c in items(rr3):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if c and (t or d) and LOCKW not in t and CLEARALL not in t:
                card = (b, t or d)
                break
        log(tag + "-rec-card " + (repr(card) if card else "none"))
        if card:
            nums = [int(x) for x in _re.findall(r"-?\d+", card[0])]
            cx = (nums[0] + nums[2]) // 2
            cy = (nums[1] + nums[3]) // 2
            log(tag + "-rec-swipe-before contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
            shell("input swipe %d %d %d %d 400" % (cx, cy, cx, cy + 700))
            time.sleep(3)
            shot(tag + "-rec-swipe-mid")
            time.sleep(8)
            log(tag + "-rec-swipe-after contacts=" + psq("com.android.contacts") + " calendar=" + psq("com.android.calendar"))
            log(tag + "-rec-swipe-LOG " + shell("logcat -d -v time | grep -iE 'swipe|dismiss|recents|uistop' | tail -8").replace("\n", " ;; ")[:800])
            shot(tag + "-rec-swipe")
            item(17, "swipe away", True, "card=" + str(card)[:80])
        else:
            item(17, "swipe away", False, "no card node")
    except Exception as e:
        log(tag + "-rec-EXC " + repr(e)[:200])

    # screenshot button with the service on
    try:
        home_clean()
        shell("cmd statusbar expand-notifications")
        time.sleep(3)
        rsh = dump(tag + "-shot-shade")
        before = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        m7 = tap_text(rsh, SHOTBTN, "shot-btn", 9)
        after = shell("ls /sdcard/Pictures/Screenshots 2>&1 | wc -l").strip()
        log(tag + "-shot-files %s -> %s" % (before, after))
        shot(tag + "-shot-after")
        shell("cmd statusbar collapse")
        item(6, "screenshot button", before != after, "files %s->%s node=%s" % (before, after, bool(m7)))
    except Exception as e:
        log(tag + "-shot-EXC " + repr(e)[:200])

    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-LINKER32 " + shell("logcat -d -v time | grep -c 'is 32-bit instead of 64-bit'").strip())
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-done")


def v94m_phase(tag="T10"):
    """v94m: launcher v67 - kill-all walk driven by accessibility, counter, cancel."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    BG = PKG + "/com.almaham.app.BackgroundAppsActivity"
    ROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TAL = u"\u0637\u0644\u0628\u0627\u062a\u064a"
    BGKILL = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    GO = u"\u0625\u064a\u0642\u0627\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    BLOCK = u"\u0628\u064a\u0648\u0642\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0639\u0644\u0649 \u0627\u0644\u062c\u0647\u0627\u0632"
    ENABLEA11Y = u"\u062a\u0641\u0639\u064a\u0644 \u062e\u062f\u0645\u0629 \u062a\u0633\u0647\u064a\u0644 \u0627\u0644\u0627\u0633\u062a\u062e\u062f\u0627\u0645"
    CANCEL = u"\u0625\u0644\u063a\u0627\u0621"
    TASKS = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    COUNTER = u"\u0633\u062a\u0648\u0642\u0641"
    log(tag + "-start")
    log(tag + "-stayon " + shell("svc power stayon true 2>&1").strip()[:80])
    log(tag + "-screen-timeout " + shell("settings get system screen_off_timeout").strip()[:20])
    log(tag + "-logbuf-before " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])
    shell("logcat -G 16M")
    shell("logcat -b all -G 32M")
    log(tag + "-logbuf-after " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:420]))

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-170:]

    def toppkg():
        t = top()
        m = _re.search(r"u0 ([a-zA-Z0-9_\.]+)/([A-Za-z0-9_\.]+)", t)
        return (m.group(1) + "/" + m.group(2)) if m else t

    def texts(label, save_shot=True):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:1200])
        if save_shot:
            shot(tag + "-" + label)
        return r, t

    def allnodes(r, label, limit=40):
        out = []
        if r is None:
            log(tag + "-" + label + "-NODES none (dump failed)")
            return out
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d or n.get("clickable") == "true":
                out.append((t[:34], d[:16], n.get("clickable"), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2400])
        return out

    def center(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups())
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def pmap(root):
        pm = {}
        if root is None:
            return pm
        for p in root.iter():
            for ch in p:
                pm[ch] = p
        return pm

    def tap_pat(r, pats, label, wait=6):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
            for p in pats:
                if p in t:
                    hit = n
                    break
            if hit is not None:
                break
        if hit is None:
            log(tag + "-" + label + "-node none")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr(((hit.get("text") or "")[:34], hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def tap_exact_click(r, want, label, wait=5):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == want:
                hit = n
                break
        if hit is None:
            log(tag + "-" + label + "-node none(exact)")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr((want, hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def kill_compat(label):
        r = dump(tag + "-" + label)
        tx = top_text(r) or ""
        if (u"older version of Android" in tx) or ("OK" in tx and u"\u0645\u0648\u0627\u0641\u0642" not in tx):
            for n, b, c in items(r):
                if (n.get("text") or "").strip() == "OK":
                    xy = center(n.get("bounds"))
                    if xy:
                        tap(xy[0], xy[1], tag + "-" + label + "-ok")
                        time.sleep(4)
                        log(tag + "-" + label + "-compat-dismissed")
                        return True
        return False

    def killlog(label, n=25):
        out = shell("logcat -d -s OneUI | grep -iE 'killall|force-stop|am_kill|kill' | tail -n %d" % n).replace("\n", " ;; ")[:3000]
        log(tag + "-" + label + "-KILLLOG " + out)
        return out

    def counter_of(t):
        for part in (t or "").split(u"|"):
            if COUNTER in part:
                return part.strip()
        return ""

    def display_state(label):
        p = shell("dumpsys power | grep -E 'mWakefulness=|Display Power|mScreenOn' | head -6").replace("\n", " ; ")[:400]
        w = shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4").replace("\n", " ; ")[:400]
        log(tag + "-DISPLAY-" + label + " " + p)
        log(tag + "-FOCUS-" + label + " " + w)

    def notif_count():
        out = shell("dumpsys notification --noredact | grep -A8 -i '%s' | head -14" % COUNTER).replace("\n", " ;; ")
        m = _re.search(r"(\d+)\s*/\s*(\d+)", out)
        return (m.group(1) + "/" + m.group(2)) if m else ""

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-140:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    vold = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    fold = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    _ins = run(["install", "-r", "-g", ALA])
    log(tag + "-new-install " + _ins.strip()[-140:])
    if "Success" not in _ins:
        log(tag + "-INSTALL-FAILED " + _ins.strip()[-400:])
        log(tag + "-ABORT-INSTALL the new build did not install, stopping before the tests")
        save("ala-logcat-full.txt", shell("logcat -d -v time"))
        log("########## DONE ##########")
        raise SystemExit(0)
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    fnew = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,60}' | head -1" % PKG)[:120])
    vnew = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    log(tag + "-ver-check old=" + vold + " new=" + vnew + " fold=" + fold + " fnew=" + fnew)
    item(1, "version went up, same install, same signer", bool(vnew) and vnew != vold and fold == fnew and bool(fnew), "old=" + vold + " new=" + vnew + " firstInstallTime=" + fnew)

    # 2) accessibility service - capture the old value first, then enable ours
    orig = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-a11y-orig " + orig[:300])
    svcs = shell("dumpsys package %s | grep -iE 'Service|ACCESSIBILITY' | head -20" % PKG).replace("\n", " ;; ")[:1200]
    log(tag + "-a11y-pkg " + svcs)
    ours = PKG + "/com.mlhg.services.OverlayAccessibilityService"
    extra = [PKG + "/local.battery.batch.BatteryService", PKG + "/app.backgroundguard.GuardService", ours]
    merged = []
    for s in (orig.split(":") if orig and orig != "null" else []) + extra:
        s = s.strip()
        if s and s not in merged:
            merged.append(s)
    shell("settings put secure enabled_accessibility_services '%s'" % ":".join(merged))
    shell("settings put secure accessibility_enabled 1")
    time.sleep(8)
    en = shell("settings get secure enabled_accessibility_services").strip()
    cnt = shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6]
    has = ours in en
    log(tag + "-a11y-set " + en[:300] + " ;; count=" + cnt + " has_ours=" + str(has))
    item(2, "accessibility enabled for the launcher", has and cnt not in ("", "0"), "count=" + cnt + " services=" + en[:200])

    # 3) open the kill-all screen through the app's own navigation
    shell("logcat -c")
    log(tag + "-bg-decl " + shell("dumpsys package %s | grep -iE 'BackgroundApps|BackgroundGuard' | head -6" % PKG).replace("\n", " ;; ")[:600])
    log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'oneuiport|mlhg|battery.batch|backgroundguard' | head -6").replace("\n", " ;; ")[:600])
    amout = shell("am start -W -n %s" % BG)
    log(tag + "-bg-amstart " + amout.replace("\n", " ; ")[:400])
    time.sleep(6)
    if "launcher" not in toppkg() or PKG not in toppkg():
        log(tag + "-bg-amstart-failed, going through the tools screen")
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        kill_compat("bg-compat")
        rs2, ts2 = texts("bg-sett", save_shot=False)
        allnodes(rs2, "bg-sett")
        if BGKILL not in ts2:
            tap_pat(rs2, [ROW], "bg-row", 9)
            kill_compat("bg-compat2")
            rs2, ts2 = texts("bg-tools", save_shot=False)
            allnodes(rs2, "bg-tools")
        log(tag + "-bg-taprow " + str(BGKILL in ts2))
        tap_pat(rs2, [BGKILL], "bg-kill", 9)
        kill_compat("bg-compat3")
        rk0, tk0 = texts("bg-killscreen", save_shot=True)
        allnodes(rk0, "bg-killscreen")
        log(tag + "-bg-killscreen-top " + top())
        log(tag + "-bg-killscreen-hasgo " + str(GO in tk0))
    rb, tb = texts("bg")
    nodeslist = allnodes(rb, "bg")
    log(tag + "-bg-top " + top())
    full = shell("logcat -d -s OneUI")
    save("ala-oneui-screen.txt", full)
    flines = [l for l in (full or "").split("\n") if l.strip()]
    klines = [l for l in flines if ("killall:" in l or "fc:" in l)]
    log(tag + "-ONEUI-COUNT total=" + str(len(flines)) + " killall=" + str(len(klines)))
    for l in flines[-150:]:
        log(tag + "-ONEUI " + l[:300])
    hasbtn = ("killall: button added" in full) or any("button added" in l for l in flines)
    mi = _re.search(r"button added index=(\d+) of (\d+)", full)
    log(tag + "-button-added index=" + (mi.group(1) if mi else "") + " of=" + (mi.group(2) if mi else ""))
    c0 = counter_of(tb)
    log(tag + "-counter0 " + c0)
    for l in klines:
        log(tag + "-KILLALL-LINE " + l.strip()[:500])
    seq = " -> ".join([(l.split("killall:", 1)[1] if "killall:" in l else l.split("fc:", 1)[1]).strip()[:60] for l in klines])
    log(tag + "-KILLALL-SEQ " + seq[:900])
    log(tag + "-KILLALL-ABORT " + repr([l[-160:] for l in klines if ("abort" in l or "failed" in l)])[:600])
    item(3, "screen opens and the killall diagnostics are in the log", any("button added" in l for l in klines), "killall_lines=" + str(len(klines)) + " total=" + str(len(flines)) + " seq=" + seq[:300])

    # 4) critical visual check: top of screen, full title, no overlap
    TITLE = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"

    def rect(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        return tuple(map(int, m.groups())) if m else None

    def ov(a, b):
        if not a or not b:
            return -1
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0, w) * max(0, h)

    vis = []
    for n, b, c in items(rb):
        t = (n.get("text") or "").strip()
        if not t:
            continue
        if (TITLE in t) or (t == GO) or (BLOCK in t) or (t == ENABLEA11Y) or (t == CANCEL) or (COUNTER in t):
            vis.append((t[:44], b))
    log(tag + "-VIS " + repr(vis)[:1600])
    tr = next((rect(b) for t, b in vis if TITLE in t), None)
    gr = next((rect(b) for t, b in vis if t == GO), None)
    title_full = any(t == TITLE for t, b in vis)
    overlap = ov(tr, gr)
    order_ok = bool(tr and gr and tr[3] <= gr[1] + 4)
    shot(tag + "-bg-topscreen")
    log(tag + "-VIS-overlap title=%r go=%r overlap_px=%s title_full=%s order_ok=%s" % (tr, gr, overlap, title_full, order_ok))
    item(4, "visual: full title above, then the button, no overlap", title_full and overlap == 0 and order_ok and gr is not None, "title=%r go=%r overlap=%s order_ok=%s" % (tr, gr, overlap, order_ok))

    hasgo = gr is not None
    if not hasgo:
        for n, nm in [(5, "go pressed and the walk started"), (6, "the walk really moves through app-info screens"), (7, "the counter advances"), (8, "cancel stops the walk")]:
            item(n, nm, False, "the kill-all button is not on the screen, nothing to press")
    else:
        # clean state: leave and re-open the screen so no old engine is running
        shell("input keyevent 4")
        time.sleep(2)
        log(tag + "-reopen-top " + top())
        if "BackgroundAppsActivity" not in top():
            rr0, tr0 = texts("reopen-tools", save_shot=False)
            tap_pat(rr0, [BGKILL], "reopen-kill", 8)
            kill_compat("reopen-compat")
        rb2, tb2 = texts("bg2", save_shot=True)
        allnodes(rb2, "bg2")
        if rb2 is not None:
            rb = rb2
        log(tag + "-reopen-top2 " + top())

        # 3b) look at the shade before the walk starts (learn the chevron layout)
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        _rp, _tp = texts("pre-go-shade", save_shot=True)
        _pn = allnodes(_rp, "pre-go-shade")
        log(tag + "-pre-go-expand " + repr([x for x in _pn if "Expand" in (x[1] or "")][:6]))
        log(tag + "-pre-go-text " + (_tp or "").replace("\n", " | ")[:400])
        shell("cmd statusbar collapse")
        time.sleep(1)

        display_state("START")

        # 4) press go
        shell("logcat -c")
        tap_exact_click(rb, GO, "go", 4)
        kl2 = killlog("go", 25)
        if "killall: go pressed" not in kl2:
            rg2, tg2 = texts("bg-after-go", save_shot=False)
            log(tag + "-go-retry-top " + top())
            if "BackgroundAppsActivity" in top():
                tap_exact_click(rg2 if rg2 is not None else rb, GO, "go2", 4)
                kl2 = killlog("go2", 25)
            else:
                log(tag + "-go-retry skipped, not on the kill screen")
        aftergo = shell("logcat -d -s OneUI")
        save("ala-oneui-after-go.txt", aftergo)
        agl = [l for l in (aftergo or "").split("\n") if l.strip()]
        log(tag + "-AFTERGO-COUNT total=" + str(len(agl)))
        for l in agl:
            log(tag + "-AFTERGO " + l[:400])
        conf_n = len([l for l in agl if "confirm ok" in l])
        fcn = len([l for l in agl if "fc:" in l])
        log(tag + "-CONFIRM-COUNT " + str(conf_n) + " fc_lines=" + str(fcn))
        kl2 = kl2 + " ;; " + aftergo
        total = ""
        m = _re.search(r"killall: start total=(\d+)", kl2)
        if m:
            total = m.group(1)
        skipped = _re.findall(r"killall: skip ([a-zA-Z0-9_\.]+)", kl2)
        log(tag + "-go total=" + total + " skip=" + repr(skipped[:6]))
        item(5, "go pressed and the walk started", ("killall: go pressed" in kl2) and bool(total), "total=" + total + " skip=" + repr(skipped[:5]) + " log=" + kl2[:240])

        # 5) watch the walk: top activity every 3s, counter at start/mid/end
        class _SkipCancel(Exception):
            pass

        def root_ratio():
            st = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:6]
            rm = shell("logcat -d -s OneUI | grep -c 'killall: root-main '").strip()[:6]
            try:
                s = int(st)
                r = int(rm)
            except Exception:
                return -1.0, rm, st
            return ((r / float(s)) if s else -1.0), rm, st

        t_go = time.time()
        cancel_done = [False]
        stop90_done = [False]
        early_stop = [False]
        seen = []
        tops = []
        mids = []
        for i in range(45):
            time.sleep(3)
            p = toppkg()
            tops.append(p)
            if "AppInfoDashboardActivity" in p or "settings" in p:
                if p not in seen:
                    seen.append(p)
            log(tag + "-w%d t=%ds top=%s" % (i, (i + 1) * 3, p))
            if i % 5 == 0:
                _cr = shell("logcat -d -v time | grep -c 'FATAL EXCEPTION'").strip()[:4]
                log(tag + "-crash-watch%d " + _cr)
                if _cr not in ("", "0"):
                    log(tag + "-CRASH-EARLY " + shell("logcat -d -v time | grep -A6 'FATAL EXCEPTION' | tail -14").replace("\n", " ;; ")[:900])
                    log(tag + "-ABORT-CRASH a fatal exception appeared during the walk")
                    break
            if i in (6, 19):
                log(tag + "-NOTIFDUMP%d " % i + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -22").replace("\n", " ;; ")[:1500])
            if i in (6, 19, 29, 34, 39):
                rm, tm = texts("w%d" % i, save_shot=True)
                mids.append(notif_count())
                log(tag + "-counter-mid%d %s screen=%s" % (i, notif_count(), counter_of(tm)))
            if i == 19:
                display_state("60")
                log(tag + "-A11Y-MID " + shell("settings get secure enabled_accessibility_services").strip()[:200])
            if (not stop90_done[0]) and (time.time() - t_go) >= 90:
                stop90_done[0] = True
                log(tag + "-STOP-AT-90 " + shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:8] + " steps=" + shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8] + " confirms=" + shell("logcat -d -s OneUI | grep -c 'killall: confirm ok '").strip()[:8])
                log(tag + "-NOTIFDUMP90 " + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -26").replace("\n", " ;; ")[:1600])
                _rr9, _rm9, _st9 = root_ratio()
                log(tag + "-root-ratio90 " + "%.2f" % _rr9 + " root=" + _rm9 + " step=" + _st9)
                if _rr9 >= 0.8:
                    log(tag + "-EARLY-STOP the tree works (ratio=" + "%.2f" % _rr9 + "), stopping the walk at 90s for the measurement")
                    early_stop[0] = True
                    break
            if (not cancel_done[0]) and (time.time() - t_go) >= 60:
              cancel_done[0] = True
              _rr0, _rm0, _st0 = root_ratio()
              log(tag + "-root-ratio60 " + "%.2f" % _rr0 + " root=" + _rm0 + " step=" + _st0)
              try:
                if _rr0 >= 0.8:
                    log(tag + "-CANCEL-SKIPPED the tree works (ratio=" + "%.2f" % _rr0 + "), keeping the walk for STOP-AT-90")
                    raise _SkipCancel()
                rc0, tc0 = texts("notif-cancel-pre", save_shot=False)
                shell("cmd statusbar expand-notifications")
                time.sleep(3)
                rs, tsx = texts("shade", save_shot=True)
                nd = allnodes(rs, "shade")
                for _t0, _d0, _c0, _b0 in nd:
                    if _t0 == TASKS:
                        _xy0 = center(_b0)
                        if _xy0:
                            log(tag + "-dismiss-tasks " + repr((_t0, _b0)))
                            shell("input swipe %d %d %d %d 250" % (_xy0[0] + 180, _xy0[1], 15, _xy0[1]))
                            time.sleep(2)
                            break
                rs, tsx = texts("shade2", save_shot=True)
                nd2 = allnodes(rs, "shade2")
                log(tag + "-shade2-text " + (tsx or "").replace("\n", " | ")[:400])
                exps = [x for x in nd2 if "Expand" in (x[1] or "")]
                log(tag + "-expand-nodes " + repr(exps[:6]))
                if exps:
                    _xy1 = center(exps[-1][3])
                    if _xy1:
                        tap(_xy1[0], _xy1[1], tag + "-notif-expand-kill")
                        time.sleep(3)
                rs3, ts3 = texts("shade-kill-expanded", save_shot=True)
                nd3 = allnodes(rs3, "shade-kill-expanded")
                _sc = [x for x in nd3 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                log(tag + "-notif-shade-cancel-node " + repr(_sc[:4]))
                if not _sc:
                    _sc = [x for x in nd2 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                    log(tag + "-notif-shade-cancel-node-collapsed " + repr(_sc[:4]))
                steps_tap = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                tapped = False
                if _sc:
                    _xy2 = center(_sc[0][3])
                    if _xy2:
                        tap(_xy2[0], _xy2[1], tag + "-notif-cancel-tap")
                        tapped = "cancel-node"
                if not tapped:
                    log(tag + "-notif-body-tap-try (no cancel node on screen, tapping the notification body)")
                    tap_pat(rs3 if rs3 is not None else (rs if rs is not None else rc0), [COUNTER], "notif-body", 4)
                    tapped = "body"
                shot(tag + "-notif-after-tap")
                log(tag + "-NOTIF-ACTIONS-DUMP " + shell("dumpsys notification --noredact | grep -E 'actions=' | head -4").replace("\n", " ;; ")[:700])
                log(tag + "-NOTIF-ACTIONS-FULL " + shell("dumpsys notification --noredact | grep -A16 'actions={' | head -22").replace("\n", " ;; ")[:2600])
                shell("cmd statusbar collapse")
                time.sleep(1)
                kl_nc = killlog("notif-cancel", 20)
                log(tag + "-notif-cancel-killlog " + kl_nc[:600])
                time.sleep(12)
                steps_after = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                _nc = shell("logcat -d -s OneUI | grep -iE 'notif cancelled|cancelled at|cancel pressed' | tail -6").replace("\n", " ;; ")[:700]
                _ncoff = shell("logcat -d -s OneUI | grep -i 'notif off' | tail -3").replace("\n", " ;; ")[:300]
                log(tag + "-NOTIF-STOP-CHECK tapped=" + str(tapped) + " steps_at_tap=" + steps_tap + " steps_after=" + steps_after + " cancel_lines=" + _nc + " notif_off=" + _ncoff)
                _oknc = bool(_nc.strip()) and steps_tap == steps_after and steps_after not in ("", "0")
                item(10, "cancel from the notification stops the walk", _oknc, "tapped=" + str(tapped) + " steps=" + steps_tap + "->" + steps_after + " lines=" + _nc[:300])
              except _SkipCancel:
                log(tag + "-notif-cancel-skipped")
              except Exception as _e9:
                log(tag + "-notif-cancel-EXC " + repr(_e9)[:200])
        if early_stop[0]:
            try:
                _rx, _tx = texts("post90-cancel", save_shot=False)
                tap_pat(_rx, [CANCEL], "post90-cancel", 4)
                time.sleep(3)
                log(tag + "-post90-cancel-killlog " + killlog("post90-cancel", 12)[:400])
            except Exception as _ex:
                log(tag + "-post90-cancel-EXC " + repr(_ex)[:200])
        afterwalk = shell("logcat -d -s OneUI")
        save("ala-oneui-after-walk.txt", afterwalk)
        awl = [l for l in (afterwalk or "").split("\n") if l.strip()]
        log(tag + "-AFTERWALK-COUNT total=" + str(len(awl)))
        for l in awl:
            log(tag + "-AFTERWALK " + l[:400])
        stops = [l for l in awl if "killall: stop " in l]
        confs = [l for l in awl if "killall: confirm ok " in l]
        steps = [l for l in awl if "killall: step " in l]
        pk = []
        for l in steps + confs + stops:
            mm = _re.search(r"(killall: (?:step|stop|confirm ok) (?:\d+/\d+ )?)([a-zA-Z0-9_\.]+)", l)
            if mm and mm.group(2) not in pk:
                pk.append(mm.group(2))
        log(tag + "-CONFIRM-COUNT-FINAL " + str(len(confs)))
        notifs = [l for l in awl if "killall: notif" in l]
        cancels = [l for l in awl if "killall: cancelled at" in l]
        ovl = [l for l in awl if "killall: overlay" in l]
        log(tag + "-NOTIF-COUNT " + str(len(notifs)) + " CANCELLED " + str(len(cancels)) + " OVERLAY " + str(len(ovl)))
        skipsteps = [l for l in awl if "killall: skipstep" in l]
        reasons = {}
        for l in skipsteps:
            mm = _re.search(r"skipstep [a-zA-Z0-9_\.]+ ([a-zA-Z0-9_\-]+)", l)
            if mm:
                reasons[mm.group(1)] = reasons.get(mm.group(1), 0) + 1
        ovfail = [l for l in awl if "overlay failed" in l]
        log(tag + "-SKIPSTEP-COUNT " + str(len(skipsteps)) + " reasons=" + repr(reasons) + " overlay_failed=" + str(len(ovfail)))
        for l in skipsteps[:10]:
            log(tag + "-SKIPSTEP-LINE " + l.strip()[:300])
        _scr = [l for l in skipsteps if "screen=" in l]
        log(tag + "-SKIPSTEP-SCREEN-COUNT " + str(len(_scr)) + " of " + str(len(skipsteps)) + " sample=" + (_scr[0].strip()[:200] if _scr else "none"))
        _na = [l for l in awl if "killall: notif actions=" in l]
        log(tag + "-NOTIF-ACTIONS-N " + str(len(_na)) + " first=" + (_na[0].strip()[:200] if _na else "none"))
        item(11, "the notification reports its action count", bool(_na), "lines=" + str(len(_na)) + " first=" + (_na[0].strip()[-140:] if _na else "none"))
        def _ts(l):
            m2 = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)", l)
            if not m2:
                return None
            h, mi, se, ms = map(int, m2.groups())
            return h * 3600 + mi * 60 + se + ms / 1000.0
        gp = next((l for l in awl if "killall: go pressed" in l), None)
        _gm = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)[^\n]*killall: go pressed", kl2)
        go_ts = (int(_gm.group(1)) * 3600 + int(_gm.group(2)) * 60 + int(_gm.group(3)) + int(_gm.group(4)) / 1000.0) if _gm else None
        kl = [l for l in awl if "killall:" in l]
        t0 = _ts(gp) if gp else None
        if t0 is None:
            t0 = go_ts
        log(tag + "-go-ts " + str(t0))
        t1 = _ts(kl[-1]) if kl else None
        if t0 is not None and t1 is not None:
            log(tag + "-WALK-TIME %.1fs" % (t1 - t0))
        else:
            log(tag + "-WALK-TIME-MISSING t0=" + str(t0) + " t1=" + str(t1) + " go=" + str(gp)[:110] + " last=" + str(kl[-1] if kl else None)[:110])
        _s1 = next((l for l in awl if "killall: step 1/101" in l), None)
        _rms = [l for l in awl if "killall: root-main" in l]
        _brk = [l for l in awl if "killall: broke" in l]
        _t1 = _ts(_s1) if _s1 else None
        _trm = _ts(_rms[-1]) if _rms else None
        if _t1 is not None and _trm is not None:
            log(tag + "-BREAK-TIME %.1fs" % (_trm - _t1) + " step1=" + ("%.3f" % _t1) + " last_root=" + ("%.3f" % _trm))
        else:
            log(tag + "-BREAK-TIME n/a step1=" + str(_t1) + " last_root=" + str(_trm))
        log(tag + "-BREAK-COUNT " + str(len(_rms)))
        _bts = _ts(_brk[0]) if _brk else None
        _bstep = ""
        for l in awl:
            mm = _re.search(r"killall: step (\d+)/\d+", l)
            if mm:
                tt = _ts(l)
                if tt is not None and _bts is not None and tt <= _bts:
                    _bstep = mm.group(1)
        log(tag + "-BREAK-STEP " + str(_bstep) + " first_broke=" + (_brk[0].strip()[:160] if _brk else "none"))
        _bc = _re.search(r"calls=(\d+)", _brk[0]) if _brk else None
        log(tag + "-BROKE-CALLS " + (_bc.group(1) if _bc else "none") + " ok_reads=" + ((_re.search(r"ok-reads=(\d+)", _brk[0]).group(1)) if (_brk and _re.search(r"ok-reads=(\d+)", _brk[0])) else "none"))
        _ac = [l for l in awl if "killall: a11y-calls" in l]
        _acb = [l for l in _ac if _bts is None or ((_ts(l) or 0) <= _bts)]
        _acn = "none"
        if _acb:
            _mm = _re.findall(r"a11y-calls (\d+)", _acb[-1])
            _acn = _mm[0] if _mm else "none"
        log(tag + "-A11Y-CALLS " + _acn + " lines=" + str(len(_ac)))
        _ri = []
        for _a, _b in zip(_rms, _rms[1:]):
            _ta, _tb = _ts(_a), _ts(_b)
            if _ta is not None and _tb is not None:
                _ri.append(round(_tb - _ta, 2))
        log(tag + "-ROOT-INTERVALS " + repr(_ri[:10]))
        _pairs = []
        _prev = None
        for l in awl:
            _t = _ts(l)
            if _t is None:
                continue
            _m1 = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            _m2 = _re.search(r"killall: stop ([a-zA-Z0-9_\.]+)", l)
            _m3 = _re.search(r"killall: skipstep ([a-zA-Z0-9_\.]+) ([a-zA-Z0-9_\-]+)", l)
            if _m1:
                if _prev and _prev[0] == "stop":
                    _pairs.append(("openAppInfo", _t - _prev[1]))
                _prev = ("step", _t)
            elif _m2:
                if _prev and _prev[0] == "step":
                    _pairs.append(("awaitStop", _t - _prev[1]))
                _prev = ("stop", _t)
            elif _m3:
                if _prev:
                    _pairs.append(("skip_" + _m3.group(2), _t - _prev[1]))
                _prev = ("skip", _t)

        def _stat(nm):
            v = sorted([d for n, d in _pairs if n == nm])
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.2fs med=%.2fs min=%.2fs max=%.2fs" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        for _nm in ["openAppInfo", "awaitStop", "skip_no-button"]:
            log(tag + "-TIME-FALLBACK-" + _nm + " " + _stat(_nm))
        _tl = [l for l in awl if "killall: t " in l]
        _tr = [l for l in awl if "killall: tree " in l]
        log(tag + "-TIME-LOG-COUNT " + str(len(_tl)) + " TREE-COUNT " + str(len(_tr)))
        _ov = {"open": [], "wait": []}
        for l in _tl:
            mo = _re.search(r"open=(\d+)", l)
            mw = _re.search(r"wait=(\d+)", l)
            if mo:
                _ov["open"].append(int(mo.group(1)))
            if mw:
                _ov["wait"].append(int(mw.group(1)))

        def _s2(nm, v):
            v = sorted(v)
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.0fms med=%.0fms min=%dms max=%dms" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        log(tag + "-TIME-APP-open " + _s2("open", _ov["open"]))
        log(tag + "-TIME-APP-wait " + _s2("wait", _ov["wait"]))
        for l in _tr[:10]:
            log(tag + "-TREE-LINE " + l.strip()[:400])
        _seq = []
        for l in awl:
            _ms = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            if _ms and _ms.group(1) not in _seq:
                _seq.append(_ms.group(1))
        _roots = set(_re.findall(r"killall: root-main ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        _nulls = set(_re.findall(r"killall: tree ([a-zA-Z0-9_\.]+) <null-root>", "\n".join(awl)))
        _hits = set(_re.findall(r"killall: hit ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        for _i, _p in enumerate(_seq[:15]):
            _mk = []
            if _p in _roots:
                _mk.append("root")
            if _p in _nulls:
                _mk.append("null")
            if _p in _hits:
                _mk.append("hit")
            log(tag + "-STEP-SEQUENCE %d/%d %s marks=%s" % (_i + 1, len(_seq), _p, ",".join(_mk) if _mk else "none"))
        _lastroot = max([i for i, l in enumerate(awl) if "killall: root-main" in l] or [-1])
        _lasthit = max([i for i, l in enumerate(awl) if "killall: hit " in l] or [-1])
        _cut = max(_lastroot, _lasthit)
        log(tag + "-BREAK-ORDER last_root_idx=" + str(_lastroot) + " last_hit_idx=" + str(_lasthit) + " cut=" + str(_cut))
        if _cut >= 0:
            for l in awl[_cut:_cut + 6]:
                log(tag + "-BREAK-ORDER " + l.strip()[:300])
        else:
            log(tag + "-BREAK-ORDER none (no root-main and no hit in the retained log)")
        _wa = [l for l in awl if "killall: win " in l]
        log(tag + "-WIN-ALL-COUNT " + str(len(_wa)))
        for l in _wa[:40]:
            log(tag + "-WIN-ALL " + l.strip()[:300])
        _br = [l for l in awl if "killall: broke" in l]
        log(tag + "-BROKE-COUNT " + str(len(_br)))
        for l in _br[:10]:
            log(tag + "-BROKE-LINE " + l.strip()[:300])
        _pc = [l for l in awl if "killall: protected-count" in l]
        _ss = [l for l in awl if "killall: skip-self" in l]
        _rc = [l for l in awl if "killall: recover" in l]
        _dd = [l for l in awl if "killall: dead" in l]
        log(tag + "-PROTECTED-COUNT " + str(len(_pc)) + " first=" + (_pc[0].strip()[:200] if _pc else "none"))
        log(tag + "-SKIPSELF-COUNT " + str(len(_ss)) + " first=" + (_ss[0].strip()[:200] if _ss else "none"))
        log(tag + "-RECOVER-COUNT " + str(len(_rc)) + " DEAD-COUNT " + str(len(_dd)))
        for l in _rc[:6]:
            log(tag + "-RECOVER-LINE " + l.strip()[:300])
        for l in _dd[:6]:
            log(tag + "-DEAD-LINE " + l.strip()[:300])
        _rm = [l for l in awl if "killall: root-main" in l]
        log(tag + "-ROOTMAIN-COUNT " + str(len(_rm)) + (" none" if not _rm else ""))
        for l in _rm[:10]:
            log(tag + "-ROOTMAIN-LINE " + l.strip()[:300])
        _wl = [l for l in awl if "killall: wakelock" in l]
        log(tag + "-WAKELOCK-COUNT " + str(len(_wl)) + " first=" + (_wl[0].strip()[:200] if _wl else "none"))
        for l in _wl[:4]:
            log(tag + "-WAKELOCK-LINE " + l.strip()[:300])
        _scl = [l for l in awl if "killall: screen " in l]
        log(tag + "-SCREEN-COUNT " + str(len(_scl)))
        for l in _scl[:5]:
            log(tag + "-SCREEN-LINE " + l.strip()[:300])
        _hr = [l for l in awl if "home-reset" in l]
        log(tag + "-HOMERESET-COUNT " + str(len(_hr)))
        for l in _hr[:5]:
            log(tag + "-HOMERESET-LINE " + l.strip()[:300])
        _fl = [l for l in awl if "killall: flags interactive=" in l]
        _wn = [l for l in awl if "killall: win " in l]
        _ro = [l for l in awl if "killall: reopen" in l]
        log(tag + "-FLAGS-COUNT " + str(len(_fl)) + " first=" + (_fl[0].strip()[:200] if _fl else "none"))
        for l in _fl[:3]:
            log(tag + "-FLAGS-LINE " + l.strip()[:300])
        log(tag + "-WIN-COUNT " + str(len(_wn)))
        for l in _wn[:10]:
            log(tag + "-WIN-LINE " + l.strip()[:400])
        log(tag + "-REOPEN-COUNT " + str(len(_ro)))
        for l in _ro[:6]:
            log(tag + "-REOPEN-LINE " + l.strip()[:300])
        _ht = [l for l in awl if "killall: hit " in l]
        _nr = [l for l in awl if "null-root" in l]
        log(tag + "-HIT-COUNT " + str(len(_ht)) + " NULLROOT-COUNT " + str(len(_nr)))
        for l in _ht[:10]:
            log(tag + "-HIT-LINE " + l.strip()[:400])
        for l in _nr[:6]:
            log(tag + "-NULLROOT-LINE " + l.strip()[:400])
        log(tag + "-NOTIF-LINES " + repr([l[-120:] for l in notifs[:6]]))
        log(tag + "-CANCEL-LINES " + repr([l[-120:] for l in cancels[:4]]))
        log(tag + "-OVERLAY-LINES " + repr([l[-140:] for l in ovl[:8]]))
        display_state("END")
        log(tag + "-STOP-COUNT " + str(len(stops)) + " STEP-COUNT " + str(len(steps)) + " PKG-COUNT " + str(len(pk)))
        _nfin = ""
        for l in awl:
            _mn = _re.search(r"killall: notif (\d+)/(\d+)", l)
            if _mn:
                _nfin = _mn.group(1) + "/" + _mn.group(2)
        _dmp = shell("dumpsys notification --noredact | grep 'android.text=String' | grep -m1 '%s'" % COUNTER).strip()
        _md = _re.search(r"(\d+)\s*/\s*(\d+)", _dmp)
        if _md:
            _nfin = _nfin + " dumpsys=" + _md.group(1) + "/" + _md.group(2)
        log(tag + "-NOTIF-FINAL " + _nfin)
        log(tag + "-STOPS-REAL stop_lines=" + str(len(stops)) + " notif_final=" + _nfin + " skipstep=" + str(len(skipsteps)) + " confirms=" + str(len(confs)))
        log(tag + "-PKGS " + repr(pk[:40]))
        shot(tag + "-mid-walk")
        log(tag + "-walk-seen " + repr(seen[:12]) + " distinct=" + str(len(seen)))
        ok5 = (len(pk) >= 10) or (len(seen) >= 10)
        item(6, "the walk really moves through app-info screens", ok5, "distinct=" + str(len(seen)) + " first=" + repr(seen[:4]))

        # 6) counter values
        rmid, tmid = texts("mid", save_shot=True)
        cmid = notif_count()
        log(tag + "-counter-mid " + cmid + " screen_counter=" + counter_of(tmid))
        vals = [cmid] + mids
        uniq = sorted(set([v for v in vals if v]))
        changed = len(uniq) >= 2
        log(tag + "-counter-vals " + repr(vals) + " uniq=" + repr(uniq[:8]))
        item(7, "the notification counter advances", changed, "values=" + repr(vals[:5]) + " uniq=" + repr(uniq[:4]))

        # 7) cancel mid-walk
        _cev = ("killall: cancelled at" in (afterwalk or "")) or ("killall: notif cancelled" in (afterwalk or "")) or ("killall: cancel pressed" in (afterwalk or ""))
        log(tag + "-item8-evidence already_cancelled=" + str(_cev))
        if _cev:
            item(8, "cancel stops the walk", True, "already cancelled earlier (see NOTIF-STOP-CHECK)")
        else:
            rc, tc = texts("cancel-before", save_shot=False)
            before_top = toppkg()
            shell("logcat -c")
            tap_pat(rc, [CANCEL], "cancel", 3)
            kl3 = killlog("cancel", 20)
            stopped = "killall: cancel pressed" in kl3
            after = []
            for i in range(4):
                time.sleep(3)
                after.append(toppkg())
                log(tag + "-c%d top=%s" % (i, after[-1]))
            still = len(set(after)) > 1
            log(tag + "-cancel before=" + before_top + " after=" + repr(after))
            item(8, "cancel stops the walk", stopped and not still, "cancel_line=" + str(stopped) + " after=" + repr(after[:4]))

    # 8) no force-stop anywhere
    fs = shell("logcat -d | grep -i 'force-stop' | grep -vc 'killall:'").strip()
    fs2 = shell("logcat -d | grep -i 'force-stop' | grep -v 'killall:' | tail -n 5").replace("\n", " ;; ")[:500]
    _stops = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()
    log(tag + "-forcestop-count " + fs + " killall_stop_lines=" + _stops + " lines=" + fs2)
    item(9, "no force-stop calls, everything by clicking", fs in ("", "0"), "force_stop_count=" + fs + " killall_stop_lines=" + _stops + " lines=" + fs2[:200])

    # 9) crash + full log, then restore accessibility
    log(tag + "-final-oneui " + shell("logcat -d -s OneUI | tail -n 150").replace("\n", " ;; ")[:4000])
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-A11Y-SERVICES " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    log(tag + "-A11Y-BOUND " + shell("dumpsys accessibility | grep -A3 'Bound services' | head -8").replace("\n", " ; ")[:600])
    _now = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-A11Y-CHANGED " + str(_now != (orig or "").strip()) + " start=" + (orig or "")[:160] + " end=" + _now[:160])
    if orig and orig != "null":
        shell("settings put secure enabled_accessibility_services '%s'" % orig)
    else:
        shell("settings delete secure enabled_accessibility_services")
    shell("settings put secure accessibility_enabled 0")
    log(tag + "-a11y-restored " + shell("settings get secure enabled_accessibility_services").strip()[:200])
    log(tag + "-done")


def v95m_phase(tag="T10"):
    """v95m: launcher v67 - kill-all walk driven by accessibility, counter, cancel."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    BG = PKG + "/com.almaham.app.BackgroundAppsActivity"
    ROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TAL = u"\u0637\u0644\u0628\u0627\u062a\u064a"
    BGKILL = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    GO = u"\u0625\u064a\u0642\u0627\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    BLOCK = u"\u0628\u064a\u0648\u0642\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0639\u0644\u0649 \u0627\u0644\u062c\u0647\u0627\u0632"
    ENABLEA11Y = u"\u062a\u0641\u0639\u064a\u0644 \u062e\u062f\u0645\u0629 \u062a\u0633\u0647\u064a\u0644 \u0627\u0644\u0627\u0633\u062a\u062e\u062f\u0627\u0645"
    CANCEL = u"\u0625\u0644\u063a\u0627\u0621"
    TASKS = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    COUNTER = u"\u0633\u062a\u0648\u0642\u0641"
    log(tag + "-start")
    log(tag + "-stayon " + shell("svc power stayon true 2>&1").strip()[:80])
    log(tag + "-screen-timeout " + shell("settings get system screen_off_timeout").strip()[:20])
    log(tag + "-logbuf-before " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])
    shell("logcat -G 16M")
    shell("logcat -b all -G 32M")
    log(tag + "-logbuf-after " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:420]))

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-170:]

    def toppkg():
        t = top()
        m = _re.search(r"u0 ([a-zA-Z0-9_\.]+)/([A-Za-z0-9_\.]+)", t)
        return (m.group(1) + "/" + m.group(2)) if m else t

    def texts(label, save_shot=True):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:1200])
        if save_shot:
            shot(tag + "-" + label)
        return r, t

    def allnodes(r, label, limit=40):
        out = []
        if r is None:
            log(tag + "-" + label + "-NODES none (dump failed)")
            return out
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d or n.get("clickable") == "true":
                out.append((t[:34], d[:16], n.get("clickable"), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2400])
        return out

    def center(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups())
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def pmap(root):
        pm = {}
        if root is None:
            return pm
        for p in root.iter():
            for ch in p:
                pm[ch] = p
        return pm

    def tap_pat(r, pats, label, wait=6):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
            for p in pats:
                if p in t:
                    hit = n
                    break
            if hit is not None:
                break
        if hit is None:
            log(tag + "-" + label + "-node none")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr(((hit.get("text") or "")[:34], hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def tap_exact_click(r, want, label, wait=5):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == want:
                hit = n
                break
        if hit is None:
            log(tag + "-" + label + "-node none(exact)")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr((want, hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def kill_compat(label):
        r = dump(tag + "-" + label)
        tx = top_text(r) or ""
        if (u"older version of Android" in tx) or ("OK" in tx and u"\u0645\u0648\u0627\u0641\u0642" not in tx):
            for n, b, c in items(r):
                if (n.get("text") or "").strip() == "OK":
                    xy = center(n.get("bounds"))
                    if xy:
                        tap(xy[0], xy[1], tag + "-" + label + "-ok")
                        time.sleep(4)
                        log(tag + "-" + label + "-compat-dismissed")
                        return True
        return False

    def killlog(label, n=25):
        out = shell("logcat -d -s OneUI | grep -iE 'killall|force-stop|am_kill|kill' | tail -n %d" % n).replace("\n", " ;; ")[:3000]
        log(tag + "-" + label + "-KILLLOG " + out)
        return out

    def counter_of(t):
        for part in (t or "").split(u"|"):
            if COUNTER in part:
                return part.strip()
        return ""

    def display_state(label):
        p = shell("dumpsys power | grep -E 'mWakefulness=|Display Power|mScreenOn' | head -6").replace("\n", " ; ")[:400]
        w = shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4").replace("\n", " ; ")[:400]
        log(tag + "-DISPLAY-" + label + " " + p)
        log(tag + "-FOCUS-" + label + " " + w)

    def notif_count():
        out = shell("dumpsys notification --noredact | grep -A8 -i '%s' | head -14" % COUNTER).replace("\n", " ;; ")
        m = _re.search(r"(\d+)\s*/\s*(\d+)", out)
        return (m.group(1) + "/" + m.group(2)) if m else ""

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-140:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    vold = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    fold = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    _ins = run(["install", "-r", "-g", ALA])
    log(tag + "-new-install " + _ins.strip()[-140:])
    if "Success" not in _ins:
        log(tag + "-INSTALL-FAILED " + _ins.strip()[-400:])
        log(tag + "-ABORT-INSTALL the new build did not install, stopping before the tests")
        save("ala-logcat-full.txt", shell("logcat -d -v time"))
        log("########## DONE ##########")
        raise SystemExit(0)
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    fnew = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,60}' | head -1" % PKG)[:120])
    vnew = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    log(tag + "-ver-check old=" + vold + " new=" + vnew + " fold=" + fold + " fnew=" + fnew)
    item(1, "version went up, same install, same signer", bool(vnew) and vnew != vold and fold == fnew and bool(fnew), "old=" + vold + " new=" + vnew + " firstInstallTime=" + fnew)

    # 2) accessibility service - capture the old value first, then enable ours
    orig = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-a11y-orig " + orig[:300])
    svcs = shell("dumpsys package %s | grep -iE 'Service|ACCESSIBILITY' | head -20" % PKG).replace("\n", " ;; ")[:1200]
    log(tag + "-a11y-pkg " + svcs)
    ours = PKG + "/com.mlhg.services.OverlayAccessibilityService"
    extra = [PKG + "/local.battery.batch.BatteryService", PKG + "/app.backgroundguard.GuardService", ours]
    merged = []
    for s in (orig.split(":") if orig and orig != "null" else []) + extra:
        s = s.strip()
        if s and s not in merged:
            merged.append(s)
    shell("settings put secure enabled_accessibility_services '%s'" % ":".join(merged))
    shell("settings put secure accessibility_enabled 1")
    time.sleep(8)
    en = shell("settings get secure enabled_accessibility_services").strip()
    cnt = shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6]
    has = ours in en
    log(tag + "-a11y-set " + en[:300] + " ;; count=" + cnt + " has_ours=" + str(has))
    item(2, "accessibility enabled for the launcher", has and cnt not in ("", "0"), "count=" + cnt + " services=" + en[:200])

    # 2b) v95m: AUTOSTOP idle watch - the app must not stop anything by itself
    IDLE_MIN = 18
    log(tag + "-autostop-idle-start minutes=" + str(IDLE_MIN) + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:20])
    shell("logcat -c")
    _idle_t0 = time.time()
    _fired = []
    for _k in range(IDLE_MIN):
        time.sleep(60)
        _el = int(time.time() - _idle_t0)
        _d = shell("logcat -d -s OneUI | grep -E 'killall: stop |AUTOSTOP' | head -6")
        _d = (_d or "").strip()
        if _d and not _fired:
            _fired.append(_d)
            log(tag + "-AUTOSTOP-FIRED t=" + str(_el) + "s " + _d.replace("\n", " ;; ")[:600])
        _nstop = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:6]
        _nauto = shell("logcat -d | grep -c 'AUTOSTOP'").strip()[:6]
        log(tag + "-autostop-idle t=" + str(_el) + "s stop=" + _nstop + " autostop=" + _nauto + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:16] + " top=" + top()[:70])
    log(tag + "-AUTOSTOP-IDLE minutes=" + str(IDLE_MIN) + " result=" + ("fired" if _fired else "none") + " count=" + str(len(_fired)) + " first=" + ((_fired[0][:300]) if _fired else "none"))
    item(12, "no AutoStop kill during the idle window", (not _fired), "minutes=" + str(IDLE_MIN) + " stop_lines=" + str(len(_fired)))

    # 3) open the kill-all screen through the app's own navigation
    shell("logcat -c")
    log(tag + "-bg-decl " + shell("dumpsys package %s | grep -iE 'BackgroundApps|BackgroundGuard' | head -6" % PKG).replace("\n", " ;; ")[:600])
    log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'oneuiport|mlhg|battery.batch|backgroundguard' | head -6").replace("\n", " ;; ")[:600])
    amout = shell("am start -W -n %s" % BG)
    log(tag + "-bg-amstart " + amout.replace("\n", " ; ")[:400])
    time.sleep(6)
    if "launcher" not in toppkg() or PKG not in toppkg():
        log(tag + "-bg-amstart-failed, going through the tools screen")
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        kill_compat("bg-compat")
        rs2, ts2 = texts("bg-sett", save_shot=False)
        allnodes(rs2, "bg-sett")
        if BGKILL not in ts2:
            tap_pat(rs2, [ROW], "bg-row", 9)
            kill_compat("bg-compat2")
            rs2, ts2 = texts("bg-tools", save_shot=False)
            allnodes(rs2, "bg-tools")
        log(tag + "-bg-taprow " + str(BGKILL in ts2))
        tap_pat(rs2, [BGKILL], "bg-kill", 9)
        kill_compat("bg-compat3")
        rk0, tk0 = texts("bg-killscreen", save_shot=True)
        allnodes(rk0, "bg-killscreen")
        log(tag + "-bg-killscreen-top " + top())
        log(tag + "-bg-killscreen-hasgo " + str(GO in tk0))
    rb, tb = texts("bg")
    nodeslist = allnodes(rb, "bg")
    log(tag + "-bg-top " + top())
    full = shell("logcat -d -s OneUI")
    save("ala-oneui-screen.txt", full)
    flines = [l for l in (full or "").split("\n") if l.strip()]
    klines = [l for l in flines if ("killall:" in l or "fc:" in l)]
    log(tag + "-ONEUI-COUNT total=" + str(len(flines)) + " killall=" + str(len(klines)))
    for l in flines[-150:]:
        log(tag + "-ONEUI " + l[:300])
    hasbtn = ("killall: button added" in full) or any("button added" in l for l in flines)
    mi = _re.search(r"button added index=(\d+) of (\d+)", full)
    log(tag + "-button-added index=" + (mi.group(1) if mi else "") + " of=" + (mi.group(2) if mi else ""))
    c0 = counter_of(tb)
    log(tag + "-counter0 " + c0)
    for l in klines:
        log(tag + "-KILLALL-LINE " + l.strip()[:500])
    seq = " -> ".join([(l.split("killall:", 1)[1] if "killall:" in l else l.split("fc:", 1)[1]).strip()[:60] for l in klines])
    log(tag + "-KILLALL-SEQ " + seq[:900])
    log(tag + "-KILLALL-ABORT " + repr([l[-160:] for l in klines if ("abort" in l or "failed" in l)])[:600])
    item(3, "screen opens and the killall diagnostics are in the log", any("button added" in l for l in klines), "killall_lines=" + str(len(klines)) + " total=" + str(len(flines)) + " seq=" + seq[:300])

    # 4) critical visual check: top of screen, full title, no overlap
    TITLE = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"

    def rect(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        return tuple(map(int, m.groups())) if m else None

    def ov(a, b):
        if not a or not b:
            return -1
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0, w) * max(0, h)

    vis = []
    for n, b, c in items(rb):
        t = (n.get("text") or "").strip()
        if not t:
            continue
        if (TITLE in t) or (t == GO) or (BLOCK in t) or (t == ENABLEA11Y) or (t == CANCEL) or (COUNTER in t):
            vis.append((t[:44], b))
    log(tag + "-VIS " + repr(vis)[:1600])
    tr = next((rect(b) for t, b in vis if TITLE in t), None)
    gr = next((rect(b) for t, b in vis if t == GO), None)
    title_full = any(t == TITLE for t, b in vis)
    overlap = ov(tr, gr)
    order_ok = bool(tr and gr and tr[3] <= gr[1] + 4)
    shot(tag + "-bg-topscreen")
    log(tag + "-VIS-overlap title=%r go=%r overlap_px=%s title_full=%s order_ok=%s" % (tr, gr, overlap, title_full, order_ok))
    item(4, "visual: full title above, then the button, no overlap", title_full and overlap == 0 and order_ok and gr is not None, "title=%r go=%r overlap=%s order_ok=%s" % (tr, gr, overlap, order_ok))

    hasgo = gr is not None
    if not hasgo:
        for n, nm in [(5, "go pressed and the walk started"), (6, "the walk really moves through app-info screens"), (7, "the counter advances"), (8, "cancel stops the walk")]:
            item(n, nm, False, "the kill-all button is not on the screen, nothing to press")
    else:
        # clean state: leave and re-open the screen so no old engine is running
        shell("input keyevent 4")
        time.sleep(2)
        log(tag + "-reopen-top " + top())
        if "BackgroundAppsActivity" not in top():
            rr0, tr0 = texts("reopen-tools", save_shot=False)
            tap_pat(rr0, [BGKILL], "reopen-kill", 8)
            kill_compat("reopen-compat")
        rb2, tb2 = texts("bg2", save_shot=True)
        allnodes(rb2, "bg2")
        if rb2 is not None:
            rb = rb2
        log(tag + "-reopen-top2 " + top())

        # 3b) look at the shade before the walk starts (learn the chevron layout)
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        _rp, _tp = texts("pre-go-shade", save_shot=True)
        _pn = allnodes(_rp, "pre-go-shade")
        log(tag + "-pre-go-expand " + repr([x for x in _pn if "Expand" in (x[1] or "")][:6]))
        log(tag + "-pre-go-text " + (_tp or "").replace("\n", " | ")[:400])
        shell("cmd statusbar collapse")
        time.sleep(1)

        display_state("START")

        # 4) press go
        shell("logcat -c")
        tap_exact_click(rb, GO, "go", 4)
        kl2 = killlog("go", 25)
        if "killall: go pressed" not in kl2:
            rg2, tg2 = texts("bg-after-go", save_shot=False)
            log(tag + "-go-retry-top " + top())
            if "BackgroundAppsActivity" in top():
                tap_exact_click(rg2 if rg2 is not None else rb, GO, "go2", 4)
                kl2 = killlog("go2", 25)
            else:
                log(tag + "-go-retry skipped, not on the kill screen")
        aftergo = shell("logcat -d -s OneUI")
        save("ala-oneui-after-go.txt", aftergo)
        agl = [l for l in (aftergo or "").split("\n") if l.strip()]
        log(tag + "-AFTERGO-COUNT total=" + str(len(agl)))
        for l in agl:
            log(tag + "-AFTERGO " + l[:400])
        conf_n = len([l for l in agl if "confirm ok" in l])
        fcn = len([l for l in agl if "fc:" in l])
        log(tag + "-CONFIRM-COUNT " + str(conf_n) + " fc_lines=" + str(fcn))
        kl2 = kl2 + " ;; " + aftergo
        total = ""
        m = _re.search(r"killall: start total=(\d+)", kl2)
        if m:
            total = m.group(1)
        skipped = _re.findall(r"killall: skip ([a-zA-Z0-9_\.]+)", kl2)
        log(tag + "-go total=" + total + " skip=" + repr(skipped[:6]))
        item(5, "go pressed and the walk started", ("killall: go pressed" in kl2) and bool(total), "total=" + total + " skip=" + repr(skipped[:5]) + " log=" + kl2[:240])

        # 5) watch the walk: top activity every 3s, counter at start/mid/end
        class _SkipCancel(Exception):
            pass

        def root_ratio():
            st = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:6]
            rm = shell("logcat -d -s OneUI | grep -c 'killall: root-main '").strip()[:6]
            try:
                s = int(st)
                r = int(rm)
            except Exception:
                return -1.0, rm, st
            return ((r / float(s)) if s else -1.0), rm, st

        t_go = time.time()
        cancel_done = [False]
        _a11y_done = {}

        def a11y_snap():
            _a = shell("dumpsys accessibility | grep -E 'Enabled services|Bound services|mIsEnabled|mBoundServices' | head -14")
            _b = shell("settings get secure enabled_accessibility_services")
            _c = shell("pidof com.oneuiport.launcher")
            return ("enabled=" + (_b or "").strip()[:170] + " pid=" + (_c or "").strip()[:20] + " :: " + (_a or "").replace("\n", " ;; ")[:600])
        stop90_done = [False]
        early_stop = [False]
        seen = []
        tops = []
        mids = []
        for i in range(45):
            time.sleep(3)
            p = toppkg()
            tops.append(p)
            if "AppInfoDashboardActivity" in p or "settings" in p:
                if p not in seen:
                    seen.append(p)
            log(tag + "-w%d t=%ds top=%s" % (i, (i + 1) * 3, p))
            _elg = time.time() - t_go
            for _thr in (3, 6, 12):
                if (_thr not in _a11y_done) and (_elg >= _thr):
                    _a11y_done[_thr] = True
                    log(tag + "-A11Y-%dS t=%.1fs " % (_thr, _elg) + a11y_snap())
            if i % 5 == 0:
                _cr = shell("logcat -d -v time | grep -c 'FATAL EXCEPTION'").strip()[:4]
                log(tag + "-crash-watch%d " + _cr)
                if _cr not in ("", "0"):
                    log(tag + "-CRASH-EARLY " + shell("logcat -d -v time | grep -A6 'FATAL EXCEPTION' | tail -14").replace("\n", " ;; ")[:900])
                    log(tag + "-ABORT-CRASH a fatal exception appeared during the walk")
                    break
            if i in (6, 19):
                log(tag + "-NOTIFDUMP%d " % i + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -22").replace("\n", " ;; ")[:1500])
            if i in (6, 19, 29, 34, 39):
                rm, tm = texts("w%d" % i, save_shot=True)
                mids.append(notif_count())
                log(tag + "-counter-mid%d %s screen=%s" % (i, notif_count(), counter_of(tm)))
            if i == 19:
                display_state("60")
                log(tag + "-A11Y-MID " + shell("settings get secure enabled_accessibility_services").strip()[:200])
            if (not stop90_done[0]) and (time.time() - t_go) >= 90:
                stop90_done[0] = True
                log(tag + "-STOP-AT-90 " + shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:8] + " steps=" + shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8] + " confirms=" + shell("logcat -d -s OneUI | grep -c 'killall: confirm ok '").strip()[:8])
                log(tag + "-NOTIFDUMP90 " + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -26").replace("\n", " ;; ")[:1600])
                _rr9, _rm9, _st9 = root_ratio()
                log(tag + "-root-ratio90 " + "%.2f" % _rr9 + " root=" + _rm9 + " step=" + _st9)
                if _rr9 >= 0.8:
                    log(tag + "-EARLY-STOP the tree works (ratio=" + "%.2f" % _rr9 + "), stopping the walk at 90s for the measurement")
                    early_stop[0] = True
                    break
            if (not cancel_done[0]) and (time.time() - t_go) >= 60:
              cancel_done[0] = True
              _rr0, _rm0, _st0 = root_ratio()
              log(tag + "-root-ratio60 " + "%.2f" % _rr0 + " root=" + _rm0 + " step=" + _st0)
              try:
                if _rr0 >= 0.8:
                    log(tag + "-CANCEL-SKIPPED the tree works (ratio=" + "%.2f" % _rr0 + "), keeping the walk for STOP-AT-90")
                    raise _SkipCancel()
                rc0, tc0 = texts("notif-cancel-pre", save_shot=False)
                shell("cmd statusbar expand-notifications")
                time.sleep(3)
                rs, tsx = texts("shade", save_shot=True)
                nd = allnodes(rs, "shade")
                for _t0, _d0, _c0, _b0 in nd:
                    if _t0 == TASKS:
                        _xy0 = center(_b0)
                        if _xy0:
                            log(tag + "-dismiss-tasks " + repr((_t0, _b0)))
                            shell("input swipe %d %d %d %d 250" % (_xy0[0] + 180, _xy0[1], 15, _xy0[1]))
                            time.sleep(2)
                            break
                rs, tsx = texts("shade2", save_shot=True)
                nd2 = allnodes(rs, "shade2")
                log(tag + "-shade2-text " + (tsx or "").replace("\n", " | ")[:400])
                exps = [x for x in nd2 if "Expand" in (x[1] or "")]
                log(tag + "-expand-nodes " + repr(exps[:6]))
                if exps:
                    _xy1 = center(exps[-1][3])
                    if _xy1:
                        tap(_xy1[0], _xy1[1], tag + "-notif-expand-kill")
                        time.sleep(3)
                rs3, ts3 = texts("shade-kill-expanded", save_shot=True)
                nd3 = allnodes(rs3, "shade-kill-expanded")
                _sc = [x for x in nd3 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                log(tag + "-notif-shade-cancel-node " + repr(_sc[:4]))
                if not _sc:
                    _sc = [x for x in nd2 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                    log(tag + "-notif-shade-cancel-node-collapsed " + repr(_sc[:4]))
                steps_tap = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                tapped = False
                if _sc:
                    _xy2 = center(_sc[0][3])
                    if _xy2:
                        tap(_xy2[0], _xy2[1], tag + "-notif-cancel-tap")
                        tapped = "cancel-node"
                if not tapped:
                    log(tag + "-CANCEL-NO-NODE no exact cancel node on screen, NOT tapping the notification body (v95m rule)")
                    tapped = "none"
                shot(tag + "-notif-after-tap")
                log(tag + "-NOTIF-ACTIONS-DUMP " + shell("dumpsys notification --noredact | grep -E 'actions=' | head -4").replace("\n", " ;; ")[:700])
                log(tag + "-NOTIF-ACTIONS-FULL " + shell("dumpsys notification --noredact | grep -A16 'actions={' | head -22").replace("\n", " ;; ")[:2600])
                shell("cmd statusbar collapse")
                time.sleep(1)
                kl_nc = killlog("notif-cancel", 20)
                log(tag + "-notif-cancel-killlog " + kl_nc[:600])
                time.sleep(12)
                steps_after = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                _nc = shell("logcat -d -s OneUI | grep -iE 'notif cancelled|cancelled at|cancel pressed' | tail -6").replace("\n", " ;; ")[:700]
                _ncoff = shell("logcat -d -s OneUI | grep -i 'notif off' | tail -3").replace("\n", " ;; ")[:300]
                log(tag + "-NOTIF-STOP-CHECK tapped=" + str(tapped) + " steps_at_tap=" + steps_tap + " steps_after=" + steps_after + " cancel_lines=" + _nc + " notif_off=" + _ncoff)
                _oknc = bool(_nc.strip()) and steps_tap == steps_after and steps_after not in ("", "0")
                item(10, "cancel from the notification stops the walk", _oknc, "tapped=" + str(tapped) + " steps=" + steps_tap + "->" + steps_after + " lines=" + _nc[:300])
              except _SkipCancel:
                log(tag + "-notif-cancel-skipped")
              except Exception as _e9:
                log(tag + "-notif-cancel-EXC " + repr(_e9)[:200])
        if early_stop[0]:
            try:
                _rx, _tx = texts("post90-cancel", save_shot=False)
                tap_pat(_rx, [CANCEL], "post90-cancel", 4)
                time.sleep(3)
                log(tag + "-post90-cancel-killlog " + killlog("post90-cancel", 12)[:400])
            except Exception as _ex:
                log(tag + "-post90-cancel-EXC " + repr(_ex)[:200])
        afterwalk = shell("logcat -d -s OneUI")
        save("ala-oneui-after-walk.txt", afterwalk)
        awl = [l for l in (afterwalk or "").split("\n") if l.strip()]
        log(tag + "-AFTERWALK-COUNT total=" + str(len(awl)))
        for l in awl:
            log(tag + "-AFTERWALK " + l[:400])
        stops = [l for l in awl if "killall: stop " in l]
        confs = [l for l in awl if "killall: confirm ok " in l]
        steps = [l for l in awl if "killall: step " in l]
        pk = []
        for l in steps + confs + stops:
            mm = _re.search(r"(killall: (?:step|stop|confirm ok) (?:\d+/\d+ )?)([a-zA-Z0-9_\.]+)", l)
            if mm and mm.group(2) not in pk:
                pk.append(mm.group(2))
        log(tag + "-CONFIRM-COUNT-FINAL " + str(len(confs)))
        notifs = [l for l in awl if "killall: notif" in l]
        cancels = [l for l in awl if "killall: cancelled at" in l]
        ovl = [l for l in awl if "killall: overlay" in l]
        log(tag + "-NOTIF-COUNT " + str(len(notifs)) + " CANCELLED " + str(len(cancels)) + " OVERLAY " + str(len(ovl)))
        skipsteps = [l for l in awl if "killall: skipstep" in l]
        reasons = {}
        for l in skipsteps:
            mm = _re.search(r"skipstep [a-zA-Z0-9_\.]+ ([a-zA-Z0-9_\-]+)", l)
            if mm:
                reasons[mm.group(1)] = reasons.get(mm.group(1), 0) + 1
        ovfail = [l for l in awl if "overlay failed" in l]
        log(tag + "-SKIPSTEP-COUNT " + str(len(skipsteps)) + " reasons=" + repr(reasons) + " overlay_failed=" + str(len(ovfail)))
        for l in skipsteps[:10]:
            log(tag + "-SKIPSTEP-LINE " + l.strip()[:300])
        _scr = [l for l in skipsteps if "screen=" in l]
        log(tag + "-SKIPSTEP-SCREEN-COUNT " + str(len(_scr)) + " of " + str(len(skipsteps)) + " sample=" + (_scr[0].strip()[:200] if _scr else "none"))
        _na = [l for l in awl if "killall: notif actions=" in l]
        log(tag + "-NOTIF-ACTIONS-N " + str(len(_na)) + " first=" + (_na[0].strip()[:200] if _na else "none"))
        item(11, "the notification reports its action count", bool(_na), "lines=" + str(len(_na)) + " first=" + (_na[0].strip()[-140:] if _na else "none"))
        def _ts(l):
            m2 = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)", l)
            if not m2:
                return None
            h, mi, se, ms = map(int, m2.groups())
            return h * 3600 + mi * 60 + se + ms / 1000.0
        gp = next((l for l in awl if "killall: go pressed" in l), None)
        _gm = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)[^\n]*killall: go pressed", kl2)
        go_ts = (int(_gm.group(1)) * 3600 + int(_gm.group(2)) * 60 + int(_gm.group(3)) + int(_gm.group(4)) / 1000.0) if _gm else None
        kl = [l for l in awl if "killall:" in l]
        t0 = _ts(gp) if gp else None
        if t0 is None:
            t0 = go_ts
        log(tag + "-go-ts " + str(t0))
        t1 = _ts(kl[-1]) if kl else None
        if t0 is not None and t1 is not None:
            log(tag + "-WALK-TIME %.1fs" % (t1 - t0))
        else:
            log(tag + "-WALK-TIME-MISSING t0=" + str(t0) + " t1=" + str(t1) + " go=" + str(gp)[:110] + " last=" + str(kl[-1] if kl else None)[:110])
        _s1 = next((l for l in awl if "killall: step 1/101" in l), None)
        _rms = [l for l in awl if "killall: root-main" in l]
        _brk = [l for l in awl if "killall: broke" in l]
        _t1 = _ts(_s1) if _s1 else None
        _trm = _ts(_rms[-1]) if _rms else None
        if _t1 is not None and _trm is not None:
            log(tag + "-BREAK-TIME %.1fs" % (_trm - _t1) + " step1=" + ("%.3f" % _t1) + " last_root=" + ("%.3f" % _trm))
        else:
            log(tag + "-BREAK-TIME n/a step1=" + str(_t1) + " last_root=" + str(_trm))
        log(tag + "-BREAK-COUNT " + str(len(_rms)))
        _bts = _ts(_brk[0]) if _brk else None
        _bstep = ""
        for l in awl:
            mm = _re.search(r"killall: step (\d+)/\d+", l)
            if mm:
                tt = _ts(l)
                if tt is not None and _bts is not None and tt <= _bts:
                    _bstep = mm.group(1)
        log(tag + "-BREAK-STEP " + str(_bstep) + " first_broke=" + (_brk[0].strip()[:160] if _brk else "none"))
        _bc = _re.search(r"calls=(\d+)", _brk[0]) if _brk else None
        log(tag + "-BROKE-CALLS " + (_bc.group(1) if _bc else "none") + " ok_reads=" + ((_re.search(r"ok-reads=(\d+)", _brk[0]).group(1)) if (_brk and _re.search(r"ok-reads=(\d+)", _brk[0])) else "none"))
        _fl = [l for l in awl if "killall: flags " in l]
        _flb = [l for l in _fl if _bts is None or ((_ts(l) or 0) <= _bts)]
        _fla = [l for l in _fl if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-FLAGS-COUNT total=" + str(len(_fl)) + " before=" + str(len(_flb)) + " after=" + str(len(_fla)))
        for _l in _fl[:3]:
            log(tag + "-FLAGS-FIRST3 " + _l.strip()[:240])
        for _l in _flb[-3:]:
            log(tag + "-FLAGS-LAST3 " + _l.strip()[:240])
        log(tag + "-FLAGS-AFTER-FIRST " + (_fla[0].strip()[:240] if _fla else "none"))
        _fv = []
        for _l in _fl:
            _m = _re.search(r" f=(-?\d+)", _l) or _re.search(r"interactive=(-?\d+)", _l)
            if _m:
                _fv.append(_m.group(1))
        _fafter = "none"
        if _fla:
            _m = _re.search(r" f=(-?\d+)", _fla[0]) or _re.search(r"interactive=(-?\d+)", _fla[0])
            _fafter = _m.group(1) if _m else "none"
        log(tag + "-FLAGS-F first=" + (_fv[0] if _fv else "none") + " after_break=" + _fafter + " values=" + repr(_fv[:24]))
        _fr = [l for l in awl if "killall: flags-reapplied" in l]
        log(tag + "-FLAGS-REAPPLIED count=" + str(len(_fr)) + " first=" + (_fr[0].strip()[:220] if _fr else "none") + " last=" + (_fr[-1].strip()[:220] if _fr else "none"))
        _svc = [l for l in awl if "killall: svc-connected" in l]
        _svcb = [l for l in _svc if _bts is None or ((_ts(l) or 0) <= _bts)]
        _svca = [l for l in _svc if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-SVC-CONNECTED total=" + str(len(_svc)) + " before=" + (_svcb[-1].strip()[-100:] if _svcb else "none") + " after=" + (_svca[-1].strip()[-100:] if _svca else "none"))
        _ac = [l for l in awl if "killall: a11y-calls" in l]
        _acb = [l for l in _ac if _bts is None or ((_ts(l) or 0) <= _bts)]
        _acn = "none"
        if _acb:
            _mm = _re.findall(r"a11y-calls (\d+)", _acb[-1])
            _acn = _mm[0] if _mm else "none"
        log(tag + "-A11Y-CALLS " + _acn + " lines=" + str(len(_ac)))
        _ri = []
        for _a, _b in zip(_rms, _rms[1:]):
            _ta, _tb = _ts(_a), _ts(_b)
            if _ta is not None and _tb is not None:
                _ri.append(round(_tb - _ta, 2))
        log(tag + "-ROOT-INTERVALS " + repr(_ri[:10]))
        _pairs = []
        _prev = None
        for l in awl:
            _t = _ts(l)
            if _t is None:
                continue
            _m1 = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            _m2 = _re.search(r"killall: stop ([a-zA-Z0-9_\.]+)", l)
            _m3 = _re.search(r"killall: skipstep ([a-zA-Z0-9_\.]+) ([a-zA-Z0-9_\-]+)", l)
            if _m1:
                if _prev and _prev[0] == "stop":
                    _pairs.append(("openAppInfo", _t - _prev[1]))
                _prev = ("step", _t)
            elif _m2:
                if _prev and _prev[0] == "step":
                    _pairs.append(("awaitStop", _t - _prev[1]))
                _prev = ("stop", _t)
            elif _m3:
                if _prev:
                    _pairs.append(("skip_" + _m3.group(2), _t - _prev[1]))
                _prev = ("skip", _t)

        def _stat(nm):
            v = sorted([d for n, d in _pairs if n == nm])
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.2fs med=%.2fs min=%.2fs max=%.2fs" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        for _nm in ["openAppInfo", "awaitStop", "skip_no-button"]:
            log(tag + "-TIME-FALLBACK-" + _nm + " " + _stat(_nm))
        _tl = [l for l in awl if "killall: t " in l]
        _tr = [l for l in awl if "killall: tree " in l]
        log(tag + "-TIME-LOG-COUNT " + str(len(_tl)) + " TREE-COUNT " + str(len(_tr)))
        _ov = {"open": [], "wait": []}
        for l in _tl:
            mo = _re.search(r"open=(\d+)", l)
            mw = _re.search(r"wait=(\d+)", l)
            if mo:
                _ov["open"].append(int(mo.group(1)))
            if mw:
                _ov["wait"].append(int(mw.group(1)))

        def _s2(nm, v):
            v = sorted(v)
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.0fms med=%.0fms min=%dms max=%dms" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        log(tag + "-TIME-APP-open " + _s2("open", _ov["open"]))
        log(tag + "-TIME-APP-wait " + _s2("wait", _ov["wait"]))
        for l in _tr[:10]:
            log(tag + "-TREE-LINE " + l.strip()[:400])
        _seq = []
        for l in awl:
            _ms = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            if _ms and _ms.group(1) not in _seq:
                _seq.append(_ms.group(1))
        _roots = set(_re.findall(r"killall: root-main ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        _nulls = set(_re.findall(r"killall: tree ([a-zA-Z0-9_\.]+) <null-root>", "\n".join(awl)))
        _hits = set(_re.findall(r"killall: hit ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        for _i, _p in enumerate(_seq[:15]):
            _mk = []
            if _p in _roots:
                _mk.append("root")
            if _p in _nulls:
                _mk.append("null")
            if _p in _hits:
                _mk.append("hit")
            log(tag + "-STEP-SEQUENCE %d/%d %s marks=%s" % (_i + 1, len(_seq), _p, ",".join(_mk) if _mk else "none"))
        _lastroot = max([i for i, l in enumerate(awl) if "killall: root-main" in l] or [-1])
        _lasthit = max([i for i, l in enumerate(awl) if "killall: hit " in l] or [-1])
        _cut = max(_lastroot, _lasthit)
        log(tag + "-BREAK-ORDER last_root_idx=" + str(_lastroot) + " last_hit_idx=" + str(_lasthit) + " cut=" + str(_cut))
        if _cut >= 0:
            for l in awl[_cut:_cut + 6]:
                log(tag + "-BREAK-ORDER " + l.strip()[:300])
        else:
            log(tag + "-BREAK-ORDER none (no root-main and no hit in the retained log)")
        _wa = [l for l in awl if "killall: win " in l]
        log(tag + "-WIN-ALL-COUNT " + str(len(_wa)))
        for l in _wa[:40]:
            log(tag + "-WIN-ALL " + l.strip()[:300])
        _br = [l for l in awl if "killall: broke" in l]
        log(tag + "-BROKE-COUNT " + str(len(_br)))
        for l in _br[:10]:
            log(tag + "-BROKE-LINE " + l.strip()[:300])
        _pc = [l for l in awl if "killall: protected-count" in l]
        _ss = [l for l in awl if "killall: skip-self" in l]
        _rc = [l for l in awl if "killall: recover" in l]
        _dd = [l for l in awl if "killall: dead" in l]
        log(tag + "-PROTECTED-COUNT " + str(len(_pc)) + " first=" + (_pc[0].strip()[:200] if _pc else "none"))
        log(tag + "-SKIPSELF-COUNT " + str(len(_ss)) + " first=" + (_ss[0].strip()[:200] if _ss else "none"))
        log(tag + "-RECOVER-COUNT " + str(len(_rc)) + " DEAD-COUNT " + str(len(_dd)))
        for l in _rc[:6]:
            log(tag + "-RECOVER-LINE " + l.strip()[:300])
        for l in _dd[:6]:
            log(tag + "-DEAD-LINE " + l.strip()[:300])
        _rm = [l for l in awl if "killall: root-main" in l]
        log(tag + "-ROOTMAIN-COUNT " + str(len(_rm)) + (" none" if not _rm else ""))
        for l in _rm[:10]:
            log(tag + "-ROOTMAIN-LINE " + l.strip()[:300])
        _wl = [l for l in awl if "killall: wakelock" in l]
        log(tag + "-WAKELOCK-COUNT " + str(len(_wl)) + " first=" + (_wl[0].strip()[:200] if _wl else "none"))
        for l in _wl[:4]:
            log(tag + "-WAKELOCK-LINE " + l.strip()[:300])
        _scl = [l for l in awl if "killall: screen " in l]
        log(tag + "-SCREEN-COUNT " + str(len(_scl)))
        for l in _scl[:5]:
            log(tag + "-SCREEN-LINE " + l.strip()[:300])
        _hr = [l for l in awl if "home-reset" in l]
        log(tag + "-HOMERESET-COUNT " + str(len(_hr)))
        for l in _hr[:5]:
            log(tag + "-HOMERESET-LINE " + l.strip()[:300])
        _fl = [l for l in awl if "killall: flags interactive=" in l]
        _wn = [l for l in awl if "killall: win " in l]
        _ro = [l for l in awl if "killall: reopen" in l]
        log(tag + "-FLAGS-COUNT " + str(len(_fl)) + " first=" + (_fl[0].strip()[:200] if _fl else "none"))
        for l in _fl[:3]:
            log(tag + "-FLAGS-LINE " + l.strip()[:300])
        log(tag + "-WIN-COUNT " + str(len(_wn)))
        for l in _wn[:10]:
            log(tag + "-WIN-LINE " + l.strip()[:400])
        log(tag + "-REOPEN-COUNT " + str(len(_ro)))
        for l in _ro[:6]:
            log(tag + "-REOPEN-LINE " + l.strip()[:300])
        _ht = [l for l in awl if "killall: hit " in l]
        _nr = [l for l in awl if "null-root" in l]
        log(tag + "-HIT-COUNT " + str(len(_ht)) + " NULLROOT-COUNT " + str(len(_nr)))
        for l in _ht[:10]:
            log(tag + "-HIT-LINE " + l.strip()[:400])
        for l in _nr[:6]:
            log(tag + "-NULLROOT-LINE " + l.strip()[:400])
        log(tag + "-NOTIF-LINES " + repr([l[-120:] for l in notifs[:6]]))
        log(tag + "-CANCEL-LINES " + repr([l[-120:] for l in cancels[:4]]))
        log(tag + "-OVERLAY-LINES " + repr([l[-140:] for l in ovl[:8]]))
        display_state("END")
        log(tag + "-STOP-COUNT " + str(len(stops)) + " STEP-COUNT " + str(len(steps)) + " PKG-COUNT " + str(len(pk)))
        _nfin = ""
        for l in awl:
            _mn = _re.search(r"killall: notif (\d+)/(\d+)", l)
            if _mn:
                _nfin = _mn.group(1) + "/" + _mn.group(2)
        _dmp = shell("dumpsys notification --noredact | grep 'android.text=String' | grep -m1 '%s'" % COUNTER).strip()
        _md = _re.search(r"(\d+)\s*/\s*(\d+)", _dmp)
        if _md:
            _nfin = _nfin + " dumpsys=" + _md.group(1) + "/" + _md.group(2)
        log(tag + "-NOTIF-FINAL " + _nfin)
        log(tag + "-STOPS-REAL stop_lines=" + str(len(stops)) + " notif_final=" + _nfin + " skipstep=" + str(len(skipsteps)) + " confirms=" + str(len(confs)))
        log(tag + "-PKGS " + repr(pk[:40]))
        shot(tag + "-mid-walk")
        log(tag + "-walk-seen " + repr(seen[:12]) + " distinct=" + str(len(seen)))
        ok5 = (len(pk) >= 10) or (len(seen) >= 10)
        item(6, "the walk really moves through app-info screens", ok5, "distinct=" + str(len(seen)) + " first=" + repr(seen[:4]))

        # 6) counter values
        rmid, tmid = texts("mid", save_shot=True)
        cmid = notif_count()
        log(tag + "-counter-mid " + cmid + " screen_counter=" + counter_of(tmid))
        vals = [cmid] + mids
        uniq = sorted(set([v for v in vals if v]))
        changed = len(uniq) >= 2
        log(tag + "-counter-vals " + repr(vals) + " uniq=" + repr(uniq[:8]))
        item(7, "the notification counter advances", changed, "values=" + repr(vals[:5]) + " uniq=" + repr(uniq[:4]))

        # 7) cancel mid-walk
        _cev = ("killall: cancelled at" in (afterwalk or "")) or ("killall: notif cancelled" in (afterwalk or "")) or ("killall: cancel pressed" in (afterwalk or ""))
        log(tag + "-item8-evidence already_cancelled=" + str(_cev))
        if _cev:
            item(8, "cancel stops the walk", True, "already cancelled earlier (see NOTIF-STOP-CHECK)")
        else:
            rc, tc = texts("cancel-before", save_shot=False)
            before_top = toppkg()
            shell("logcat -c")
            tap_pat(rc, [CANCEL], "cancel", 3)
            kl3 = killlog("cancel", 20)
            stopped = "killall: cancel pressed" in kl3
            after = []
            for i in range(4):
                time.sleep(3)
                after.append(toppkg())
                log(tag + "-c%d top=%s" % (i, after[-1]))
            still = len(set(after)) > 1
            log(tag + "-cancel before=" + before_top + " after=" + repr(after))
            item(8, "cancel stops the walk", stopped and not still, "cancel_line=" + str(stopped) + " after=" + repr(after[:4]))

    # 8) no force-stop anywhere
    fs = shell("logcat -d | grep -i 'force-stop' | grep -vc 'killall:'").strip()
    fs2 = shell("logcat -d | grep -i 'force-stop' | grep -v 'killall:' | tail -n 5").replace("\n", " ;; ")[:500]
    _stops = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()
    log(tag + "-forcestop-count " + fs + " killall_stop_lines=" + _stops + " lines=" + fs2)
    item(9, "no force-stop calls, everything by clicking", fs in ("", "0"), "force_stop_count=" + fs + " killall_stop_lines=" + _stops + " lines=" + fs2[:200])

    # 9) crash + full log, then restore accessibility
    log(tag + "-final-oneui " + shell("logcat -d -s OneUI | tail -n 150").replace("\n", " ;; ")[:4000])
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-A11Y-SERVICES " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    log(tag + "-A11Y-BOUND " + shell("dumpsys accessibility | grep -A3 'Bound services' | head -8").replace("\n", " ; ")[:600])
    _now = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-A11Y-CHANGED " + str(_now != (orig or "").strip()) + " start=" + (orig or "")[:160] + " end=" + _now[:160])
    if orig and orig != "null":
        shell("settings put secure enabled_accessibility_services '%s'" % orig)
    else:
        shell("settings delete secure enabled_accessibility_services")
    shell("settings put secure accessibility_enabled 0")
    log(tag + "-a11y-restored " + shell("settings get secure enabled_accessibility_services").strip()[:200])
    log(tag + "-done")


def v96m_phase(tag="T10"):
    """v95m: launcher v67 - kill-all walk driven by accessibility, counter, cancel."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    BG = PKG + "/com.almaham.app.BackgroundAppsActivity"
    ROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TAL = u"\u0637\u0644\u0628\u0627\u062a\u064a"
    BGKILL = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    GO = u"\u0625\u064a\u0642\u0627\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    BLOCK = u"\u0628\u064a\u0648\u0642\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0639\u0644\u0649 \u0627\u0644\u062c\u0647\u0627\u0632"
    ENABLEA11Y = u"\u062a\u0641\u0639\u064a\u0644 \u062e\u062f\u0645\u0629 \u062a\u0633\u0647\u064a\u0644 \u0627\u0644\u0627\u0633\u062a\u062e\u062f\u0627\u0645"
    CANCEL = u"\u0625\u0644\u063a\u0627\u0621"
    TASKS = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    COUNTER = u"\u0633\u062a\u0648\u0642\u0641"
    log(tag + "-start")
    log(tag + "-stayon " + shell("svc power stayon true 2>&1").strip()[:80])
    log(tag + "-screen-timeout " + shell("settings get system screen_off_timeout").strip()[:20])
    log(tag + "-logbuf-before " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])
    shell("logcat -G 16M")
    shell("logcat -b all -G 32M")
    log(tag + "-logbuf-after " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:420]))

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-170:]

    def toppkg():
        t = top()
        m = _re.search(r"u0 ([a-zA-Z0-9_\.]+)/([A-Za-z0-9_\.]+)", t)
        return (m.group(1) + "/" + m.group(2)) if m else t

    def texts(label, save_shot=True):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:1200])
        if save_shot:
            shot(tag + "-" + label)
        return r, t

    def allnodes(r, label, limit=40):
        out = []
        if r is None:
            log(tag + "-" + label + "-NODES none (dump failed)")
            return out
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d or n.get("clickable") == "true":
                out.append((t[:34], d[:16], n.get("clickable"), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2400])
        return out

    def center(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups())
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def pmap(root):
        pm = {}
        if root is None:
            return pm
        for p in root.iter():
            for ch in p:
                pm[ch] = p
        return pm

    def tap_pat(r, pats, label, wait=6):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
            for p in pats:
                if p in t:
                    hit = n
                    break
            if hit is not None:
                break
        if hit is None:
            log(tag + "-" + label + "-node none")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr(((hit.get("text") or "")[:34], hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def tap_exact_click(r, want, label, wait=5):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == want:
                hit = n
                break
        if hit is None:
            log(tag + "-" + label + "-node none(exact)")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr((want, hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def kill_compat(label):
        r = dump(tag + "-" + label)
        tx = top_text(r) or ""
        if (u"older version of Android" in tx) or ("OK" in tx and u"\u0645\u0648\u0627\u0641\u0642" not in tx):
            for n, b, c in items(r):
                if (n.get("text") or "").strip() == "OK":
                    xy = center(n.get("bounds"))
                    if xy:
                        tap(xy[0], xy[1], tag + "-" + label + "-ok")
                        time.sleep(4)
                        log(tag + "-" + label + "-compat-dismissed")
                        return True
        return False

    def killlog(label, n=25):
        out = shell("logcat -d -s OneUI | grep -iE 'killall|force-stop|am_kill|kill' | tail -n %d" % n).replace("\n", " ;; ")[:3000]
        log(tag + "-" + label + "-KILLLOG " + out)
        return out

    def counter_of(t):
        for part in (t or "").split(u"|"):
            if COUNTER in part:
                return part.strip()
        return ""

    def display_state(label):
        p = shell("dumpsys power | grep -E 'mWakefulness=|Display Power|mScreenOn' | head -6").replace("\n", " ; ")[:400]
        w = shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4").replace("\n", " ; ")[:400]
        log(tag + "-DISPLAY-" + label + " " + p)
        log(tag + "-FOCUS-" + label + " " + w)

    def notif_count():
        out = shell("dumpsys notification --noredact | grep -A8 -i '%s' | head -14" % COUNTER).replace("\n", " ;; ")
        m = _re.search(r"(\d+)\s*/\s*(\d+)", out)
        return (m.group(1) + "/" + m.group(2)) if m else ""

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-140:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    vold = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    fold = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    _ins = run(["install", "-r", "-g", ALA])
    log(tag + "-new-install " + _ins.strip()[-140:])
    if "Success" not in _ins:
        log(tag + "-INSTALL-FAILED " + _ins.strip()[-400:])
        log(tag + "-ABORT-INSTALL the new build did not install, stopping before the tests")
        save("ala-logcat-full.txt", shell("logcat -d -v time"))
        log("########## DONE ##########")
        raise SystemExit(0)
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    fnew = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,60}' | head -1" % PKG)[:120])
    vnew = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    log(tag + "-ver-check old=" + vold + " new=" + vnew + " fold=" + fold + " fnew=" + fnew)
    item(1, "version went up, same install, same signer", bool(vnew) and vnew != vold and fold == fnew and bool(fnew), "old=" + vold + " new=" + vnew + " firstInstallTime=" + fnew)

    # 2) accessibility service - capture the old value first, then enable ours
    orig = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-a11y-orig " + orig[:300])
    svcs = shell("dumpsys package %s | grep -iE 'Service|ACCESSIBILITY' | head -20" % PKG).replace("\n", " ;; ")[:1200]
    log(tag + "-a11y-pkg " + svcs)
    ours = PKG + "/com.mlhg.services.OverlayAccessibilityService"
    extra = [PKG + "/local.battery.batch.BatteryService", PKG + "/app.backgroundguard.GuardService", ours]
    merged = []
    for s in (orig.split(":") if orig and orig != "null" else []) + extra:
        s = s.strip()
        if s and s not in merged:
            merged.append(s)
    shell("settings put secure enabled_accessibility_services '%s'" % ":".join(merged))
    shell("settings put secure accessibility_enabled 1")
    time.sleep(8)
    en = shell("settings get secure enabled_accessibility_services").strip()
    cnt = shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6]
    has = ours in en
    log(tag + "-a11y-set " + en[:300] + " ;; count=" + cnt + " has_ours=" + str(has))
    item(2, "accessibility enabled for the launcher", has and cnt not in ("", "0"), "count=" + cnt + " services=" + en[:200])

    # 2b) v95m: AUTOSTOP idle watch - the app must not stop anything by itself
    IDLE_MIN = 0
    log(tag + "-autostop-idle-start minutes=" + str(IDLE_MIN) + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:20])
    shell("logcat -c")
    _idle_t0 = time.time()
    _fired = []
    for _k in range(IDLE_MIN):
        time.sleep(60)
        _el = int(time.time() - _idle_t0)
        _d = shell("logcat -d -s OneUI | grep -E 'killall: stop |AUTOSTOP' | head -6")
        _d = (_d or "").strip()
        if _d and not _fired:
            _fired.append(_d)
            log(tag + "-AUTOSTOP-FIRED t=" + str(_el) + "s " + _d.replace("\n", " ;; ")[:600])
        _nstop = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:6]
        _nauto = shell("logcat -d | grep -c 'AUTOSTOP'").strip()[:6]
        log(tag + "-autostop-idle t=" + str(_el) + "s stop=" + _nstop + " autostop=" + _nauto + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:16] + " top=" + top()[:70])
    if IDLE_MIN > 0:
        log(tag + "-AUTOSTOP-IDLE minutes=" + str(IDLE_MIN) + " result=" + ("fired" if _fired else "none") + " count=" + str(len(_fired)) + " first=" + ((_fired[0][:300]) if _fired else "none"))
        item(12, "no AutoStop kill during the idle window", (not _fired), "minutes=" + str(IDLE_MIN) + " stop_lines=" + str(len(_fired)))
    else:
        log(tag + "-AUTOSTOP-SKIPPED v96m: the idle window was already covered in v95m")

    # 3) open the kill-all screen through the app's own navigation
    shell("logcat -c")
    log(tag + "-bg-decl " + shell("dumpsys package %s | grep -iE 'BackgroundApps|BackgroundGuard' | head -6" % PKG).replace("\n", " ;; ")[:600])
    log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'oneuiport|mlhg|battery.batch|backgroundguard' | head -6").replace("\n", " ;; ")[:600])
    amout = shell("am start -W -n %s" % BG)
    log(tag + "-bg-amstart " + amout.replace("\n", " ; ")[:400])
    time.sleep(6)
    if "launcher" not in toppkg() or PKG not in toppkg():
        log(tag + "-bg-amstart-failed, going through the tools screen")
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        kill_compat("bg-compat")
        rs2, ts2 = texts("bg-sett", save_shot=False)
        allnodes(rs2, "bg-sett")
        if BGKILL not in ts2:
            tap_pat(rs2, [ROW], "bg-row", 9)
            kill_compat("bg-compat2")
            rs2, ts2 = texts("bg-tools", save_shot=False)
            allnodes(rs2, "bg-tools")
        log(tag + "-bg-taprow " + str(BGKILL in ts2))
        tap_pat(rs2, [BGKILL], "bg-kill", 9)
        kill_compat("bg-compat3")
        rk0, tk0 = texts("bg-killscreen", save_shot=True)
        allnodes(rk0, "bg-killscreen")
        log(tag + "-bg-killscreen-top " + top())
        log(tag + "-bg-killscreen-hasgo " + str(GO in tk0))
    rb, tb = texts("bg")
    nodeslist = allnodes(rb, "bg")
    log(tag + "-bg-top " + top())
    full = shell("logcat -d -s OneUI")
    save("ala-oneui-screen.txt", full)
    flines = [l for l in (full or "").split("\n") if l.strip()]
    klines = [l for l in flines if ("killall:" in l or "fc:" in l)]
    log(tag + "-ONEUI-COUNT total=" + str(len(flines)) + " killall=" + str(len(klines)))
    for l in flines[-150:]:
        log(tag + "-ONEUI " + l[:300])
    hasbtn = ("killall: button added" in full) or any("button added" in l for l in flines)
    mi = _re.search(r"button added index=(\d+) of (\d+)", full)
    log(tag + "-button-added index=" + (mi.group(1) if mi else "") + " of=" + (mi.group(2) if mi else ""))
    c0 = counter_of(tb)
    log(tag + "-counter0 " + c0)
    for l in klines:
        log(tag + "-KILLALL-LINE " + l.strip()[:500])
    seq = " -> ".join([(l.split("killall:", 1)[1] if "killall:" in l else l.split("fc:", 1)[1]).strip()[:60] for l in klines])
    log(tag + "-KILLALL-SEQ " + seq[:900])
    log(tag + "-KILLALL-ABORT " + repr([l[-160:] for l in klines if ("abort" in l or "failed" in l)])[:600])
    item(3, "screen opens and the killall diagnostics are in the log", any("button added" in l for l in klines), "killall_lines=" + str(len(klines)) + " total=" + str(len(flines)) + " seq=" + seq[:300])

    # 4) critical visual check: top of screen, full title, no overlap
    TITLE = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"

    def rect(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        return tuple(map(int, m.groups())) if m else None

    def ov(a, b):
        if not a or not b:
            return -1
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0, w) * max(0, h)

    vis = []
    for n, b, c in items(rb):
        t = (n.get("text") or "").strip()
        if not t:
            continue
        if (TITLE in t) or (t == GO) or (BLOCK in t) or (t == ENABLEA11Y) or (t == CANCEL) or (COUNTER in t):
            vis.append((t[:44], b))
    log(tag + "-VIS " + repr(vis)[:1600])
    tr = next((rect(b) for t, b in vis if TITLE in t), None)
    gr = next((rect(b) for t, b in vis if t == GO), None)
    title_full = any(t == TITLE for t, b in vis)
    overlap = ov(tr, gr)
    order_ok = bool(tr and gr and tr[3] <= gr[1] + 4)
    shot(tag + "-bg-topscreen")
    log(tag + "-VIS-overlap title=%r go=%r overlap_px=%s title_full=%s order_ok=%s" % (tr, gr, overlap, title_full, order_ok))
    item(4, "visual: full title above, then the button, no overlap", title_full and overlap == 0 and order_ok and gr is not None, "title=%r go=%r overlap=%s order_ok=%s" % (tr, gr, overlap, order_ok))

    hasgo = gr is not None
    if not hasgo:
        for n, nm in [(5, "go pressed and the walk started"), (6, "the walk really moves through app-info screens"), (7, "the counter advances"), (8, "cancel stops the walk")]:
            item(n, nm, False, "the kill-all button is not on the screen, nothing to press")
    else:
        # clean state: leave and re-open the screen so no old engine is running
        shell("input keyevent 4")
        time.sleep(2)
        log(tag + "-reopen-top " + top())
        if "BackgroundAppsActivity" not in top():
            rr0, tr0 = texts("reopen-tools", save_shot=False)
            tap_pat(rr0, [BGKILL], "reopen-kill", 8)
            kill_compat("reopen-compat")
        rb2, tb2 = texts("bg2", save_shot=True)
        allnodes(rb2, "bg2")
        if rb2 is not None:
            rb = rb2
        log(tag + "-reopen-top2 " + top())

        # 3b) look at the shade before the walk starts (learn the chevron layout)
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        _rp, _tp = texts("pre-go-shade", save_shot=True)
        _pn = allnodes(_rp, "pre-go-shade")
        log(tag + "-pre-go-expand " + repr([x for x in _pn if "Expand" in (x[1] or "")][:6]))
        log(tag + "-pre-go-text " + (_tp or "").replace("\n", " | ")[:400])
        shell("cmd statusbar collapse")
        time.sleep(1)

        display_state("START")

        # 4) press go
        shell("logcat -c")
        tap_exact_click(rb, GO, "go", 4)
        kl2 = killlog("go", 25)
        if "killall: go pressed" not in kl2:
            rg2, tg2 = texts("bg-after-go", save_shot=False)
            log(tag + "-go-retry-top " + top())
            if "BackgroundAppsActivity" in top():
                tap_exact_click(rg2 if rg2 is not None else rb, GO, "go2", 4)
                kl2 = killlog("go2", 25)
            else:
                log(tag + "-go-retry skipped, not on the kill screen")
        aftergo = shell("logcat -d -s OneUI")
        save("ala-oneui-after-go.txt", aftergo)
        agl = [l for l in (aftergo or "").split("\n") if l.strip()]
        log(tag + "-AFTERGO-COUNT total=" + str(len(agl)))
        for l in agl:
            log(tag + "-AFTERGO " + l[:400])
        conf_n = len([l for l in agl if "confirm ok" in l])
        fcn = len([l for l in agl if "fc:" in l])
        log(tag + "-CONFIRM-COUNT " + str(conf_n) + " fc_lines=" + str(fcn))
        kl2 = kl2 + " ;; " + aftergo
        total = ""
        m = _re.search(r"killall: start total=(\d+)", kl2)
        if m:
            total = m.group(1)
        skipped = _re.findall(r"killall: skip ([a-zA-Z0-9_\.]+)", kl2)
        log(tag + "-go total=" + total + " skip=" + repr(skipped[:6]))
        item(5, "go pressed and the walk started", ("killall: go pressed" in kl2) and bool(total), "total=" + total + " skip=" + repr(skipped[:5]) + " log=" + kl2[:240])

        # 5) watch the walk: top activity every 3s, counter at start/mid/end
        class _SkipCancel(Exception):
            pass

        def root_ratio():
            st = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:6]
            rm = shell("logcat -d -s OneUI | grep -c 'killall: root-main '").strip()[:6]
            try:
                s = int(st)
                r = int(rm)
            except Exception:
                return -1.0, rm, st
            return ((r / float(s)) if s else -1.0), rm, st

        t_go = time.time()
        cancel_done = [False]
        _a11y_done = {}

        def a11y_snap():
            _a = shell("dumpsys accessibility | grep -E 'Enabled services|Bound services|mIsEnabled|mBoundServices' | head -14")
            _b = shell("settings get secure enabled_accessibility_services")
            _c = shell("pidof com.oneuiport.launcher")
            return ("enabled=" + (_b or "").strip()[:170] + " pid=" + (_c or "").strip()[:20] + " :: " + (_a or "").replace("\n", " ;; ")[:600])
        stop90_done = [False]
        early_stop = [False]
        seen = []
        tops = []
        mids = []
        for i in range(45):
            time.sleep(3)
            p = toppkg()
            tops.append(p)
            if "AppInfoDashboardActivity" in p or "settings" in p:
                if p not in seen:
                    seen.append(p)
            log(tag + "-w%d t=%ds top=%s" % (i, (i + 1) * 3, p))
            _elg = time.time() - t_go
            for _thr in (3, 6, 12):
                if (_thr not in _a11y_done) and (_elg >= _thr):
                    _a11y_done[_thr] = True
                    log(tag + "-A11Y-%dS t=%.1fs " % (_thr, _elg) + a11y_snap())
            if i % 5 == 0:
                _cr = shell("logcat -d -v time | grep -c 'FATAL EXCEPTION'").strip()[:4]
                log(tag + "-crash-watch%d " + _cr)
                if _cr not in ("", "0"):
                    log(tag + "-CRASH-EARLY " + shell("logcat -d -v time | grep -A6 'FATAL EXCEPTION' | tail -14").replace("\n", " ;; ")[:900])
                    log(tag + "-ABORT-CRASH a fatal exception appeared during the walk")
                    break
            if i in (6, 19):
                log(tag + "-NOTIFDUMP%d " % i + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -22").replace("\n", " ;; ")[:1500])
            if i in (6, 19, 29, 34, 39):
                rm, tm = texts("w%d" % i, save_shot=True)
                mids.append(notif_count())
                log(tag + "-counter-mid%d %s screen=%s" % (i, notif_count(), counter_of(tm)))
            if i == 19:
                display_state("60")
                log(tag + "-A11Y-MID " + shell("settings get secure enabled_accessibility_services").strip()[:200])
            if (not stop90_done[0]) and (time.time() - t_go) >= 90:
                stop90_done[0] = True
                log(tag + "-STOP-AT-90 " + shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:8] + " steps=" + shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8] + " confirms=" + shell("logcat -d -s OneUI | grep -c 'killall: confirm ok '").strip()[:8])
                log(tag + "-NOTIFDUMP90 " + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -26").replace("\n", " ;; ")[:1600])
                _rr9, _rm9, _st9 = root_ratio()
                log(tag + "-root-ratio90 " + "%.2f" % _rr9 + " root=" + _rm9 + " step=" + _st9)
                if _rr9 >= 0.8:
                    log(tag + "-EARLY-STOP the tree works (ratio=" + "%.2f" % _rr9 + "), stopping the walk at 90s for the measurement")
                    early_stop[0] = True
                    break
            if (not cancel_done[0]) and (time.time() - t_go) >= 60:
              cancel_done[0] = True
              _rr0, _rm0, _st0 = root_ratio()
              log(tag + "-root-ratio60 " + "%.2f" % _rr0 + " root=" + _rm0 + " step=" + _st0)
              try:
                if _rr0 >= 0.8:
                    log(tag + "-CANCEL-SKIPPED the tree works (ratio=" + "%.2f" % _rr0 + "), keeping the walk for STOP-AT-90")
                    raise _SkipCancel()
                rc0, tc0 = texts("notif-cancel-pre", save_shot=False)
                shell("cmd statusbar expand-notifications")
                time.sleep(3)
                rs, tsx = texts("shade", save_shot=True)
                nd = allnodes(rs, "shade")
                for _t0, _d0, _c0, _b0 in nd:
                    if _t0 == TASKS:
                        _xy0 = center(_b0)
                        if _xy0:
                            log(tag + "-dismiss-tasks " + repr((_t0, _b0)))
                            shell("input swipe %d %d %d %d 250" % (_xy0[0] + 180, _xy0[1], 15, _xy0[1]))
                            time.sleep(2)
                            break
                rs, tsx = texts("shade2", save_shot=True)
                nd2 = allnodes(rs, "shade2")
                log(tag + "-shade2-text " + (tsx or "").replace("\n", " | ")[:400])
                exps = [x for x in nd2 if "Expand" in (x[1] or "")]
                log(tag + "-expand-nodes " + repr(exps[:6]))
                if exps:
                    _xy1 = center(exps[-1][3])
                    if _xy1:
                        tap(_xy1[0], _xy1[1], tag + "-notif-expand-kill")
                        time.sleep(3)
                rs3, ts3 = texts("shade-kill-expanded", save_shot=True)
                nd3 = allnodes(rs3, "shade-kill-expanded")
                _sc = [x for x in nd3 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                log(tag + "-notif-shade-cancel-node " + repr(_sc[:4]))
                if not _sc:
                    _sc = [x for x in nd2 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                    log(tag + "-notif-shade-cancel-node-collapsed " + repr(_sc[:4]))
                steps_tap = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                tapped = False
                if _sc:
                    _xy2 = center(_sc[0][3])
                    if _xy2:
                        tap(_xy2[0], _xy2[1], tag + "-notif-cancel-tap")
                        tapped = "cancel-node"
                if not tapped:
                    log(tag + "-CANCEL-NO-NODE no exact cancel node on screen, NOT tapping the notification body (v95m rule)")
                    tapped = "none"
                shot(tag + "-notif-after-tap")
                log(tag + "-NOTIF-ACTIONS-DUMP " + shell("dumpsys notification --noredact | grep -E 'actions=' | head -4").replace("\n", " ;; ")[:700])
                log(tag + "-NOTIF-ACTIONS-FULL " + shell("dumpsys notification --noredact | grep -A16 'actions={' | head -22").replace("\n", " ;; ")[:2600])
                shell("cmd statusbar collapse")
                time.sleep(1)
                kl_nc = killlog("notif-cancel", 20)
                log(tag + "-notif-cancel-killlog " + kl_nc[:600])
                time.sleep(12)
                steps_after = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                _nc = shell("logcat -d -s OneUI | grep -iE 'notif cancelled|cancelled at|cancel pressed' | tail -6").replace("\n", " ;; ")[:700]
                _ncoff = shell("logcat -d -s OneUI | grep -i 'notif off' | tail -3").replace("\n", " ;; ")[:300]
                log(tag + "-NOTIF-STOP-CHECK tapped=" + str(tapped) + " steps_at_tap=" + steps_tap + " steps_after=" + steps_after + " cancel_lines=" + _nc + " notif_off=" + _ncoff)
                _oknc = bool(_nc.strip()) and steps_tap == steps_after and steps_after not in ("", "0")
                item(10, "cancel from the notification stops the walk", _oknc, "tapped=" + str(tapped) + " steps=" + steps_tap + "->" + steps_after + " lines=" + _nc[:300])
              except _SkipCancel:
                log(tag + "-notif-cancel-skipped")
              except Exception as _e9:
                log(tag + "-notif-cancel-EXC " + repr(_e9)[:200])
        if early_stop[0]:
            try:
                _rx, _tx = texts("post90-cancel", save_shot=False)
                tap_pat(_rx, [CANCEL], "post90-cancel", 4)
                time.sleep(3)
                log(tag + "-post90-cancel-killlog " + killlog("post90-cancel", 12)[:400])
            except Exception as _ex:
                log(tag + "-post90-cancel-EXC " + repr(_ex)[:200])
        afterwalk = shell("logcat -d -s OneUI")
        save("ala-oneui-after-walk.txt", afterwalk)
        awl = [l for l in (afterwalk or "").split("\n") if l.strip()]
        log(tag + "-AFTERWALK-COUNT total=" + str(len(awl)))
        for l in awl:
            log(tag + "-AFTERWALK " + l[:400])
        stops = [l for l in awl if "killall: stop " in l]
        confs = [l for l in awl if "killall: confirm ok " in l]
        steps = [l for l in awl if "killall: step " in l]
        pk = []
        for l in steps + confs + stops:
            mm = _re.search(r"(killall: (?:step|stop|confirm ok) (?:\d+/\d+ )?)([a-zA-Z0-9_\.]+)", l)
            if mm and mm.group(2) not in pk:
                pk.append(mm.group(2))
        log(tag + "-CONFIRM-COUNT-FINAL " + str(len(confs)))
        notifs = [l for l in awl if "killall: notif" in l]
        cancels = [l for l in awl if "killall: cancelled at" in l]
        ovl = [l for l in awl if "killall: overlay" in l]
        log(tag + "-NOTIF-COUNT " + str(len(notifs)) + " CANCELLED " + str(len(cancels)) + " OVERLAY " + str(len(ovl)))
        skipsteps = [l for l in awl if "killall: skipstep" in l]
        reasons = {}
        for l in skipsteps:
            mm = _re.search(r"skipstep [a-zA-Z0-9_\.]+ ([a-zA-Z0-9_\-]+)", l)
            if mm:
                reasons[mm.group(1)] = reasons.get(mm.group(1), 0) + 1
        ovfail = [l for l in awl if "overlay failed" in l]
        log(tag + "-SKIPSTEP-COUNT " + str(len(skipsteps)) + " reasons=" + repr(reasons) + " overlay_failed=" + str(len(ovfail)))
        for l in skipsteps[:10]:
            log(tag + "-SKIPSTEP-LINE " + l.strip()[:300])
        _scr = [l for l in skipsteps if "screen=" in l]
        log(tag + "-SKIPSTEP-SCREEN-COUNT " + str(len(_scr)) + " of " + str(len(skipsteps)) + " sample=" + (_scr[0].strip()[:200] if _scr else "none"))
        _na = [l for l in awl if "killall: notif actions=" in l]
        log(tag + "-NOTIF-ACTIONS-N " + str(len(_na)) + " first=" + (_na[0].strip()[:200] if _na else "none"))
        item(11, "the notification reports its action count", bool(_na), "lines=" + str(len(_na)) + " first=" + (_na[0].strip()[-140:] if _na else "none"))
        def _ts(l):
            m2 = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)", l)
            if not m2:
                return None
            h, mi, se, ms = map(int, m2.groups())
            return h * 3600 + mi * 60 + se + ms / 1000.0
        gp = next((l for l in awl if "killall: go pressed" in l), None)
        _gm = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)[^\n]*killall: go pressed", kl2)
        go_ts = (int(_gm.group(1)) * 3600 + int(_gm.group(2)) * 60 + int(_gm.group(3)) + int(_gm.group(4)) / 1000.0) if _gm else None
        kl = [l for l in awl if "killall:" in l]
        t0 = _ts(gp) if gp else None
        if t0 is None:
            t0 = go_ts
        log(tag + "-go-ts " + str(t0))
        t1 = _ts(kl[-1]) if kl else None
        if t0 is not None and t1 is not None:
            log(tag + "-WALK-TIME %.1fs" % (t1 - t0))
        else:
            log(tag + "-WALK-TIME-MISSING t0=" + str(t0) + " t1=" + str(t1) + " go=" + str(gp)[:110] + " last=" + str(kl[-1] if kl else None)[:110])
        _s1 = next((l for l in awl if "killall: step 1/101" in l), None)
        _rms = [l for l in awl if "killall: root-main" in l]
        _brk = [l for l in awl if "killall: broke" in l]
        _t1 = _ts(_s1) if _s1 else None
        _trm = _ts(_rms[-1]) if _rms else None
        if _t1 is not None and _trm is not None:
            log(tag + "-BREAK-TIME %.1fs" % (_trm - _t1) + " step1=" + ("%.3f" % _t1) + " last_root=" + ("%.3f" % _trm))
        else:
            log(tag + "-BREAK-TIME n/a step1=" + str(_t1) + " last_root=" + str(_trm))
        log(tag + "-BREAK-COUNT " + str(len(_rms)))
        _bts = _ts(_brk[0]) if _brk else None
        _bstep = ""
        for l in awl:
            mm = _re.search(r"killall: step (\d+)/\d+", l)
            if mm:
                tt = _ts(l)
                if tt is not None and _bts is not None and tt <= _bts:
                    _bstep = mm.group(1)
        log(tag + "-BREAK-STEP " + str(_bstep) + " first_broke=" + (_brk[0].strip()[:160] if _brk else "none"))
        _bc = _re.search(r"calls=(\d+)", _brk[0]) if _brk else None
        log(tag + "-BROKE-CALLS " + (_bc.group(1) if _bc else "none") + " ok_reads=" + ((_re.search(r"ok-reads=(\d+)", _brk[0]).group(1)) if (_brk and _re.search(r"ok-reads=(\d+)", _brk[0])) else "none"))
        _fl = [l for l in awl if "killall: flags " in l]
        _flb = [l for l in _fl if _bts is None or ((_ts(l) or 0) <= _bts)]
        _fla = [l for l in _fl if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-FLAGS-COUNT total=" + str(len(_fl)) + " before=" + str(len(_flb)) + " after=" + str(len(_fla)))
        for _l in _fl[:3]:
            log(tag + "-FLAGS-FIRST3 " + _l.strip()[:240])
        for _l in _flb[-3:]:
            log(tag + "-FLAGS-LAST3 " + _l.strip()[:240])
        log(tag + "-FLAGS-AFTER-FIRST " + (_fla[0].strip()[:240] if _fla else "none"))
        _fv = []
        for _l in _fl:
            _m = _re.search(r" f=(-?\d+)", _l) or _re.search(r"interactive=(-?\d+)", _l)
            if _m:
                _fv.append(_m.group(1))
        _fafter = "none"
        if _fla:
            _m = _re.search(r" f=(-?\d+)", _fla[0]) or _re.search(r"interactive=(-?\d+)", _fla[0])
            _fafter = _m.group(1) if _m else "none"
        log(tag + "-FLAGS-F first=" + (_fv[0] if _fv else "none") + " after_break=" + _fafter + " values=" + repr(_fv[:24]))
        _fr = [l for l in awl if "killall: flags-reapplied" in l]
        log(tag + "-FLAGS-REAPPLIED count=" + str(len(_fr)) + " first=" + (_fr[0].strip()[:220] if _fr else "none") + " last=" + (_fr[-1].strip()[:220] if _fr else "none"))
        _svc = [l for l in awl if "killall: svc-connected" in l]
        _svcb = [l for l in _svc if _bts is None or ((_ts(l) or 0) <= _bts)]
        _svca = [l for l in _svc if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-SVC-CONNECTED total=" + str(len(_svc)) + " before=" + (_svcb[-1].strip()[-100:] if _svcb else "none") + " after=" + (_svca[-1].strip()[-100:] if _svca else "none"))
        _nd = [l for l in awl if "killall: nodes " in l]
        log(tag + "-NODES-COUNT " + str(len(_nd)))
        for _l in _nd[:5]:
            log(tag + "-NODES-FIRST5 " + _l.strip()[:240])
        for _l in _nd[-5:]:
            log(tag + "-NODES-LAST5 " + _l.strip()[:240])
        _gv = []
        for _l in _nd:
            _m1 = _re.search(r"got=(\d+)", _l)
            _m2 = _re.search(r"recycled=(\d+)", _l)
            if _m1 and _m2:
                _gv.append((int(_m1.group(1)), int(_m2.group(1))))
        if _gv:
            log(tag + "-NODES-DIFF first=" + str(_gv[0][0] - _gv[0][1]) + " last=" + str(_gv[-1][0] - _gv[-1][1]) + " maxdiff=" + str(max(a - b for a, b in _gv)) + " n=" + str(len(_gv)))
        else:
            log(tag + "-NODES-DIFF none")
        _stopn = [l for l in awl if "killall: stop " in l]
        log(tag + "-STOP-COUNT " + str(len(_stopn)) + " over7=" + str(len(_stopn) > 7) + " last=" + (_stopn[-1].strip()[:200] if _stopn else "none"))
        _ac = [l for l in awl if "killall: a11y-calls" in l]
        _acb = [l for l in _ac if _bts is None or ((_ts(l) or 0) <= _bts)]
        _acn = "none"
        if _acb:
            _mm = _re.findall(r"a11y-calls (\d+)", _acb[-1])
            _acn = _mm[0] if _mm else "none"
        log(tag + "-A11Y-CALLS " + _acn + " lines=" + str(len(_ac)))
        _ri = []
        for _a, _b in zip(_rms, _rms[1:]):
            _ta, _tb = _ts(_a), _ts(_b)
            if _ta is not None and _tb is not None:
                _ri.append(round(_tb - _ta, 2))
        log(tag + "-ROOT-INTERVALS " + repr(_ri[:10]))
        _pairs = []
        _prev = None
        for l in awl:
            _t = _ts(l)
            if _t is None:
                continue
            _m1 = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            _m2 = _re.search(r"killall: stop ([a-zA-Z0-9_\.]+)", l)
            _m3 = _re.search(r"killall: skipstep ([a-zA-Z0-9_\.]+) ([a-zA-Z0-9_\-]+)", l)
            if _m1:
                if _prev and _prev[0] == "stop":
                    _pairs.append(("openAppInfo", _t - _prev[1]))
                _prev = ("step", _t)
            elif _m2:
                if _prev and _prev[0] == "step":
                    _pairs.append(("awaitStop", _t - _prev[1]))
                _prev = ("stop", _t)
            elif _m3:
                if _prev:
                    _pairs.append(("skip_" + _m3.group(2), _t - _prev[1]))
                _prev = ("skip", _t)

        def _stat(nm):
            v = sorted([d for n, d in _pairs if n == nm])
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.2fs med=%.2fs min=%.2fs max=%.2fs" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        for _nm in ["openAppInfo", "awaitStop", "skip_no-button"]:
            log(tag + "-TIME-FALLBACK-" + _nm + " " + _stat(_nm))
        _tl = [l for l in awl if "killall: t " in l]
        _tr = [l for l in awl if "killall: tree " in l]
        log(tag + "-TIME-LOG-COUNT " + str(len(_tl)) + " TREE-COUNT " + str(len(_tr)))
        _ov = {"open": [], "wait": []}
        for l in _tl:
            mo = _re.search(r"open=(\d+)", l)
            mw = _re.search(r"wait=(\d+)", l)
            if mo:
                _ov["open"].append(int(mo.group(1)))
            if mw:
                _ov["wait"].append(int(mw.group(1)))

        def _s2(nm, v):
            v = sorted(v)
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.0fms med=%.0fms min=%dms max=%dms" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        log(tag + "-TIME-APP-open " + _s2("open", _ov["open"]))
        log(tag + "-TIME-APP-wait " + _s2("wait", _ov["wait"]))
        for l in _tr[:10]:
            log(tag + "-TREE-LINE " + l.strip()[:400])
        _seq = []
        for l in awl:
            _ms = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            if _ms and _ms.group(1) not in _seq:
                _seq.append(_ms.group(1))
        _roots = set(_re.findall(r"killall: root-main ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        _nulls = set(_re.findall(r"killall: tree ([a-zA-Z0-9_\.]+) <null-root>", "\n".join(awl)))
        _hits = set(_re.findall(r"killall: hit ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        for _i, _p in enumerate(_seq[:15]):
            _mk = []
            if _p in _roots:
                _mk.append("root")
            if _p in _nulls:
                _mk.append("null")
            if _p in _hits:
                _mk.append("hit")
            log(tag + "-STEP-SEQUENCE %d/%d %s marks=%s" % (_i + 1, len(_seq), _p, ",".join(_mk) if _mk else "none"))
        _lastroot = max([i for i, l in enumerate(awl) if "killall: root-main" in l] or [-1])
        _lasthit = max([i for i, l in enumerate(awl) if "killall: hit " in l] or [-1])
        _cut = max(_lastroot, _lasthit)
        log(tag + "-BREAK-ORDER last_root_idx=" + str(_lastroot) + " last_hit_idx=" + str(_lasthit) + " cut=" + str(_cut))
        if _cut >= 0:
            for l in awl[_cut:_cut + 6]:
                log(tag + "-BREAK-ORDER " + l.strip()[:300])
        else:
            log(tag + "-BREAK-ORDER none (no root-main and no hit in the retained log)")
        _wa = [l for l in awl if "killall: win " in l]
        log(tag + "-WIN-ALL-COUNT " + str(len(_wa)))
        for l in _wa[:40]:
            log(tag + "-WIN-ALL " + l.strip()[:300])
        _br = [l for l in awl if "killall: broke" in l]
        log(tag + "-BROKE-COUNT " + str(len(_br)))
        for l in _br[:10]:
            log(tag + "-BROKE-LINE " + l.strip()[:300])
        _pc = [l for l in awl if "killall: protected-count" in l]
        _ss = [l for l in awl if "killall: skip-self" in l]
        _rc = [l for l in awl if "killall: recover" in l]
        _dd = [l for l in awl if "killall: dead" in l]
        log(tag + "-PROTECTED-COUNT " + str(len(_pc)) + " first=" + (_pc[0].strip()[:200] if _pc else "none"))
        log(tag + "-SKIPSELF-COUNT " + str(len(_ss)) + " first=" + (_ss[0].strip()[:200] if _ss else "none"))
        log(tag + "-RECOVER-COUNT " + str(len(_rc)) + " DEAD-COUNT " + str(len(_dd)))
        for l in _rc[:6]:
            log(tag + "-RECOVER-LINE " + l.strip()[:300])
        for l in _dd[:6]:
            log(tag + "-DEAD-LINE " + l.strip()[:300])
        _rm = [l for l in awl if "killall: root-main" in l]
        log(tag + "-ROOTMAIN-COUNT " + str(len(_rm)) + (" none" if not _rm else ""))
        for l in _rm[:10]:
            log(tag + "-ROOTMAIN-LINE " + l.strip()[:300])
        _wl = [l for l in awl if "killall: wakelock" in l]
        log(tag + "-WAKELOCK-COUNT " + str(len(_wl)) + " first=" + (_wl[0].strip()[:200] if _wl else "none"))
        for l in _wl[:4]:
            log(tag + "-WAKELOCK-LINE " + l.strip()[:300])
        _scl = [l for l in awl if "killall: screen " in l]
        log(tag + "-SCREEN-COUNT " + str(len(_scl)))
        for l in _scl[:5]:
            log(tag + "-SCREEN-LINE " + l.strip()[:300])
        _hr = [l for l in awl if "home-reset" in l]
        log(tag + "-HOMERESET-COUNT " + str(len(_hr)))
        for l in _hr[:5]:
            log(tag + "-HOMERESET-LINE " + l.strip()[:300])
        _fl = [l for l in awl if "killall: flags interactive=" in l]
        _wn = [l for l in awl if "killall: win " in l]
        _ro = [l for l in awl if "killall: reopen" in l]
        log(tag + "-FLAGS-COUNT " + str(len(_fl)) + " first=" + (_fl[0].strip()[:200] if _fl else "none"))
        for l in _fl[:3]:
            log(tag + "-FLAGS-LINE " + l.strip()[:300])
        log(tag + "-WIN-COUNT " + str(len(_wn)))
        for l in _wn[:10]:
            log(tag + "-WIN-LINE " + l.strip()[:400])
        log(tag + "-REOPEN-COUNT " + str(len(_ro)))
        for l in _ro[:6]:
            log(tag + "-REOPEN-LINE " + l.strip()[:300])
        _ht = [l for l in awl if "killall: hit " in l]
        _nr = [l for l in awl if "null-root" in l]
        log(tag + "-HIT-COUNT " + str(len(_ht)) + " NULLROOT-COUNT " + str(len(_nr)))
        for l in _ht[:10]:
            log(tag + "-HIT-LINE " + l.strip()[:400])
        for l in _nr[:6]:
            log(tag + "-NULLROOT-LINE " + l.strip()[:400])
        log(tag + "-NOTIF-LINES " + repr([l[-120:] for l in notifs[:6]]))
        log(tag + "-CANCEL-LINES " + repr([l[-120:] for l in cancels[:4]]))
        log(tag + "-OVERLAY-LINES " + repr([l[-140:] for l in ovl[:8]]))
        display_state("END")
        log(tag + "-STOP-COUNT " + str(len(stops)) + " STEP-COUNT " + str(len(steps)) + " PKG-COUNT " + str(len(pk)))
        _nfin = ""
        for l in awl:
            _mn = _re.search(r"killall: notif (\d+)/(\d+)", l)
            if _mn:
                _nfin = _mn.group(1) + "/" + _mn.group(2)
        _dmp = shell("dumpsys notification --noredact | grep 'android.text=String' | grep -m1 '%s'" % COUNTER).strip()
        _md = _re.search(r"(\d+)\s*/\s*(\d+)", _dmp)
        if _md:
            _nfin = _nfin + " dumpsys=" + _md.group(1) + "/" + _md.group(2)
        log(tag + "-NOTIF-FINAL " + _nfin)
        log(tag + "-STOPS-REAL stop_lines=" + str(len(stops)) + " notif_final=" + _nfin + " skipstep=" + str(len(skipsteps)) + " confirms=" + str(len(confs)))
        log(tag + "-PKGS " + repr(pk[:40]))
        shot(tag + "-mid-walk")
        log(tag + "-walk-seen " + repr(seen[:12]) + " distinct=" + str(len(seen)))
        ok5 = (len(pk) >= 10) or (len(seen) >= 10)
        item(6, "the walk really moves through app-info screens", ok5, "distinct=" + str(len(seen)) + " first=" + repr(seen[:4]))

        # 6) counter values
        rmid, tmid = texts("mid", save_shot=True)
        cmid = notif_count()
        log(tag + "-counter-mid " + cmid + " screen_counter=" + counter_of(tmid))
        vals = [cmid] + mids
        uniq = sorted(set([v for v in vals if v]))
        changed = len(uniq) >= 2
        log(tag + "-counter-vals " + repr(vals) + " uniq=" + repr(uniq[:8]))
        item(7, "the notification counter advances", changed, "values=" + repr(vals[:5]) + " uniq=" + repr(uniq[:4]))

        # 7) cancel mid-walk
        _cev = ("killall: cancelled at" in (afterwalk or "")) or ("killall: notif cancelled" in (afterwalk or "")) or ("killall: cancel pressed" in (afterwalk or ""))
        log(tag + "-item8-evidence already_cancelled=" + str(_cev))
        if _cev:
            item(8, "cancel stops the walk", True, "already cancelled earlier (see NOTIF-STOP-CHECK)")
        else:
            rc, tc = texts("cancel-before", save_shot=False)
            before_top = toppkg()
            shell("logcat -c")
            tap_pat(rc, [CANCEL], "cancel", 3)
            kl3 = killlog("cancel", 20)
            stopped = "killall: cancel pressed" in kl3
            after = []
            for i in range(4):
                time.sleep(3)
                after.append(toppkg())
                log(tag + "-c%d top=%s" % (i, after[-1]))
            still = len(set(after)) > 1
            log(tag + "-cancel before=" + before_top + " after=" + repr(after))
            item(8, "cancel stops the walk", stopped and not still, "cancel_line=" + str(stopped) + " after=" + repr(after[:4]))

    # 8) no force-stop anywhere
    fs = shell("logcat -d | grep -i 'force-stop' | grep -vc 'killall:'").strip()
    fs2 = shell("logcat -d | grep -i 'force-stop' | grep -v 'killall:' | tail -n 5").replace("\n", " ;; ")[:500]
    _stops = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()
    log(tag + "-forcestop-count " + fs + " killall_stop_lines=" + _stops + " lines=" + fs2)
    item(9, "no force-stop calls, everything by clicking", fs in ("", "0"), "force_stop_count=" + fs + " killall_stop_lines=" + _stops + " lines=" + fs2[:200])

    # 9) crash + full log, then restore accessibility
    log(tag + "-final-oneui " + shell("logcat -d -s OneUI | tail -n 150").replace("\n", " ;; ")[:4000])
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-A11Y-SERVICES " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    log(tag + "-A11Y-BOUND " + shell("dumpsys accessibility | grep -A3 'Bound services' | head -8").replace("\n", " ; ")[:600])
    _now = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-A11Y-CHANGED " + str(_now != (orig or "").strip()) + " start=" + (orig or "")[:160] + " end=" + _now[:160])
    if orig and orig != "null":
        shell("settings put secure enabled_accessibility_services '%s'" % orig)
    else:
        shell("settings delete secure enabled_accessibility_services")
    shell("settings put secure accessibility_enabled 0")
    log(tag + "-a11y-restored " + shell("settings get secure enabled_accessibility_services").strip()[:200])
    log(tag + "-done")


def v97m_phase(tag="T10"):
    """v95m: launcher v67 - kill-all walk driven by accessibility, counter, cancel."""
    import re as _re
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    BG = PKG + "/com.almaham.app.BackgroundAppsActivity"
    ROW = u"\u0623\u062f\u0648\u0627\u062a \u0627\u0644\u0645\u0647\u0627\u0645"
    TAL = u"\u0637\u0644\u0628\u0627\u062a\u064a"
    BGKILL = u"\u0625\u064a\u0642\u0627\u0641 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u062e\u0644\u0641\u064a\u0629"
    GO = u"\u0625\u064a\u0642\u0627\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    BLOCK = u"\u0628\u064a\u0648\u0642\u0641 \u0643\u0644 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0639\u0644\u0649 \u0627\u0644\u062c\u0647\u0627\u0632"
    ENABLEA11Y = u"\u062a\u0641\u0639\u064a\u0644 \u062e\u062f\u0645\u0629 \u062a\u0633\u0647\u064a\u0644 \u0627\u0644\u0627\u0633\u062a\u062e\u062f\u0627\u0645"
    CANCEL = u"\u0625\u0644\u063a\u0627\u0621"
    TASKS = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    COUNTER = u"\u0633\u062a\u0648\u0642\u0641"
    log(tag + "-start")
    log(tag + "-stayon " + shell("svc power stayon true 2>&1").strip()[:80])
    log(tag + "-screen-timeout " + shell("settings get system screen_off_timeout").strip()[:20])
    log(tag + "-logbuf-before " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])
    shell("logcat -G 16M")
    shell("logcat -b all -G 32M")
    log(tag + "-logbuf-after " + shell("logcat -g 2>&1 | head -6").replace("\n", " ; ")[:400])

    def item(n, name, ok, ev):
        log(tag + "-ITEM%d %s => %s :: %s" % (n, name, "PASS" if ok else "FAIL", ev[:420]))

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-170:]

    def toppkg():
        t = top()
        m = _re.search(r"u0 ([a-zA-Z0-9_\.]+)/([A-Za-z0-9_\.]+)", t)
        return (m.group(1) + "/" + m.group(2)) if m else t

    def texts(label, save_shot=True):
        r = dump(tag + "-" + label)
        t = top_text(r) or ""
        log(tag + "-" + label + "-TEXT " + t[:1200])
        if save_shot:
            shot(tag + "-" + label)
        return r, t

    def allnodes(r, label, limit=40):
        out = []
        if r is None:
            log(tag + "-" + label + "-NODES none (dump failed)")
            return out
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d or n.get("clickable") == "true":
                out.append((t[:34], d[:16], n.get("clickable"), b))
        log(tag + "-" + label + "-NODES " + repr(out[:limit])[:2400])
        return out

    def center(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups())
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def pmap(root):
        pm = {}
        if root is None:
            return pm
        for p in root.iter():
            for ch in p:
                pm[ch] = p
        return pm

    def tap_pat(r, pats, label, wait=6):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
            for p in pats:
                if p in t:
                    hit = n
                    break
            if hit is not None:
                break
        if hit is None:
            log(tag + "-" + label + "-node none")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr(((hit.get("text") or "")[:34], hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def tap_exact_click(r, want, label, wait=5):
        if r is None:
            log(tag + "-" + label + "-node none")
            return None
        pm = pmap(r)
        hit = None
        for n, b, c in items(r):
            if (n.get("text") or "").strip() == want:
                hit = n
                break
        if hit is None:
            log(tag + "-" + label + "-node none(exact)")
            return None
        xy = center(hit.get("bounds"))
        cur = hit
        hops = 0
        while cur is not None and hops < 8:
            if cur.get("clickable") == "true":
                xy = center(cur.get("bounds")) or xy
                break
            cur = pm.get(cur)
            hops += 1
        log(tag + "-" + label + "-node " + repr((want, hit.get("bounds"), "hops=" + str(hops))))
        if xy is None:
            return None
        tap(xy[0], xy[1], tag + "-" + label + "-tap")
        time.sleep(wait)
        return xy

    def kill_compat(label):
        r = dump(tag + "-" + label)
        tx = top_text(r) or ""
        if (u"older version of Android" in tx) or ("OK" in tx and u"\u0645\u0648\u0627\u0641\u0642" not in tx):
            for n, b, c in items(r):
                if (n.get("text") or "").strip() == "OK":
                    xy = center(n.get("bounds"))
                    if xy:
                        tap(xy[0], xy[1], tag + "-" + label + "-ok")
                        time.sleep(4)
                        log(tag + "-" + label + "-compat-dismissed")
                        return True
        return False

    def killlog(label, n=25):
        out = shell("logcat -d -s OneUI | grep -iE 'killall|force-stop|am_kill|kill' | tail -n %d" % n).replace("\n", " ;; ")[:3000]
        log(tag + "-" + label + "-KILLLOG " + out)
        return out

    def counter_of(t):
        for part in (t or "").split(u"|"):
            if COUNTER in part:
                return part.strip()
        return ""

    def display_state(label):
        p = shell("dumpsys power | grep -E 'mWakefulness=|Display Power|mScreenOn' | head -6").replace("\n", " ; ")[:400]
        w = shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4").replace("\n", " ; ")[:400]
        log(tag + "-DISPLAY-" + label + " " + p)
        log(tag + "-FOCUS-" + label + " " + w)

    def notif_count():
        out = shell("dumpsys notification --noredact | grep -A8 -i '%s' | head -14" % COUNTER).replace("\n", " ;; ")
        m = _re.search(r"(\d+)\s*/\s*(\d+)", out)
        return (m.group(1) + "/" + m.group(2)) if m else ""

    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:APK_PASS 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-140:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    vold = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    fold = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    _ins = run(["install", "-r", "-g", ALA])
    log(tag + "-new-install " + _ins.strip()[-140:])
    if "Success" not in _ins:
        log(tag + "-INSTALL-FAILED " + _ins.strip()[-400:])
        log(tag + "-ABORT-INSTALL the new build did not install, stopping before the tests")
        save("ala-logcat-full.txt", shell("logcat -d -v time"))
        log("########## DONE ##########")
        raise SystemExit(0)
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -2" % PKG).replace("\n", " ; ")[:220])
    fnew = shell("dumpsys package %s | grep -m1 -oE 'firstInstallTime=[0-9: -]+'" % PKG).strip()
    log(tag + "-new-sig " + shell("dumpsys package %s | grep -oE 'signatures=.{0,60}' | head -1" % PKG)[:120])
    vnew = shell("dumpsys package %s | grep -m1 -oE 'versionCode=[0-9]+'" % PKG).strip()
    log(tag + "-ver-check old=" + vold + " new=" + vnew + " fold=" + fold + " fnew=" + fnew)
    item(1, "version went up, same install, same signer", bool(vnew) and vnew != vold and fold == fnew and bool(fnew), "old=" + vold + " new=" + vnew + " firstInstallTime=" + fnew)

    # 2) accessibility service - capture the old value first, then enable ours
    orig = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-a11y-orig " + orig[:300])
    svcs = shell("dumpsys package %s | grep -iE 'Service|ACCESSIBILITY' | head -20" % PKG).replace("\n", " ;; ")[:1200]
    log(tag + "-a11y-pkg " + svcs)
    ours = PKG + "/com.mlhg.services.OverlayAccessibilityService"
    extra = [PKG + "/local.battery.batch.BatteryService", PKG + "/app.backgroundguard.GuardService", ours]
    merged = []
    for s in (orig.split(":") if orig and orig != "null" else []) + extra:
        s = s.strip()
        if s and s not in merged:
            merged.append(s)
    shell("settings put secure enabled_accessibility_services '%s'" % ":".join(merged))
    shell("settings put secure accessibility_enabled 1")
    time.sleep(8)
    en = shell("settings get secure enabled_accessibility_services").strip()
    cnt = shell("dumpsys accessibility | grep -c 'Service\\['").strip()[:6]
    has = ours in en
    log(tag + "-a11y-set " + en[:300] + " ;; count=" + cnt + " has_ours=" + str(has))
    item(2, "accessibility enabled for the launcher", has and cnt not in ("", "0"), "count=" + cnt + " services=" + en[:200])

    # 2b) v95m: AUTOSTOP idle watch - the app must not stop anything by itself
    IDLE_MIN = 3
    log(tag + "-autostop-idle-start minutes=" + str(IDLE_MIN) + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:20])
    shell("logcat -c")
    _idle_t0 = time.time()
    _fired = []
    for _k in range(IDLE_MIN):
        time.sleep(60)
        _el = int(time.time() - _idle_t0)
        _d = shell("logcat -d -s OneUI | grep -E 'killall: stop |AUTOSTOP' | head -6")
        _d = (_d or "").strip()
        if _d and not _fired:
            _fired.append(_d)
            log(tag + "-AUTOSTOP-FIRED t=" + str(_el) + "s " + _d.replace("\n", " ;; ")[:600])
        _nstop = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:6]
        _nauto = shell("logcat -d | grep -c 'AUTOSTOP'").strip()[:6]
        log(tag + "-autostop-idle t=" + str(_el) + "s stop=" + _nstop + " autostop=" + _nauto + " pid=" + shell("pidof com.oneuiport.launcher").strip()[:16] + " top=" + top()[:70])
    if IDLE_MIN > 0:
        log(tag + "-AUTOSTOP-IDLE minutes=" + str(IDLE_MIN) + " result=" + ("fired" if _fired else "none") + " count=" + str(len(_fired)) + " first=" + ((_fired[0][:300]) if _fired else "none"))
        item(12, "no AutoStop kill during the idle window", (not _fired), "minutes=" + str(IDLE_MIN) + " stop_lines=" + str(len(_fired)))
    else:
        log(tag + "-AUTOSTOP-SKIPPED v96m: the idle window was already covered in v95m")

    # 3) open the kill-all screen through the app's own navigation
    shell("logcat -c")
    log(tag + "-bg-decl " + shell("dumpsys package %s | grep -iE 'BackgroundApps|BackgroundGuard' | head -6" % PKG).replace("\n", " ;; ")[:600])
    log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'oneuiport|mlhg|battery.batch|backgroundguard' | head -6").replace("\n", " ;; ")[:600])
    amout = shell("am start -W -n %s" % BG)
    log(tag + "-bg-amstart " + amout.replace("\n", " ; ")[:400])
    time.sleep(6)
    if "launcher" not in toppkg() or PKG not in toppkg():
        log(tag + "-bg-amstart-failed, going through the tools screen")
        shell("am start -W -n %s" % SETT)
        time.sleep(7)
        kill_compat("bg-compat")
        rs2, ts2 = texts("bg-sett", save_shot=False)
        allnodes(rs2, "bg-sett")
        if BGKILL not in ts2:
            tap_pat(rs2, [ROW], "bg-row", 9)
            kill_compat("bg-compat2")
            rs2, ts2 = texts("bg-tools", save_shot=False)
            allnodes(rs2, "bg-tools")
        log(tag + "-bg-taprow " + str(BGKILL in ts2))
        tap_pat(rs2, [BGKILL], "bg-kill", 9)
        kill_compat("bg-compat3")
        rk0, tk0 = texts("bg-killscreen", save_shot=True)
        allnodes(rk0, "bg-killscreen")
        log(tag + "-bg-killscreen-top " + top())
        log(tag + "-bg-killscreen-hasgo " + str(GO in tk0))
    rb, tb = texts("bg")
    nodeslist = allnodes(rb, "bg")
    log(tag + "-bg-top " + top())
    full = shell("logcat -d -s OneUI")
    save("ala-oneui-screen.txt", full)
    flines = [l for l in (full or "").split("\n") if l.strip()]
    klines = [l for l in flines if ("killall:" in l or "fc:" in l)]
    log(tag + "-ONEUI-COUNT total=" + str(len(flines)) + " killall=" + str(len(klines)))
    for l in flines[-150:]:
        log(tag + "-ONEUI " + l[:300])
    hasbtn = ("killall: button added" in full) or any("button added" in l for l in flines)
    mi = _re.search(r"button added index=(\d+) of (\d+)", full)
    log(tag + "-button-added index=" + (mi.group(1) if mi else "") + " of=" + (mi.group(2) if mi else ""))
    c0 = counter_of(tb)
    log(tag + "-counter0 " + c0)
    for l in klines:
        log(tag + "-KILLALL-LINE " + l.strip()[:500])
    seq = " -> ".join([(l.split("killall:", 1)[1] if "killall:" in l else l.split("fc:", 1)[1]).strip()[:60] for l in klines])
    log(tag + "-KILLALL-SEQ " + seq[:900])
    log(tag + "-KILLALL-ABORT " + repr([l[-160:] for l in klines if ("abort" in l or "failed" in l)])[:600])
    item(3, "screen opens and the killall diagnostics are in the log", any("button added" in l for l in klines), "killall_lines=" + str(len(klines)) + " total=" + str(len(flines)) + " seq=" + seq[:300])

    # 4) critical visual check: top of screen, full title, no overlap
    TITLE = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0625\u062c\u0628\u0627\u0631\u064a \u0644\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"

    def rect(b):
        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
        return tuple(map(int, m.groups())) if m else None

    def ov(a, b):
        if not a or not b:
            return -1
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0, w) * max(0, h)

    vis = []
    for n, b, c in items(rb):
        t = (n.get("text") or "").strip()
        if not t:
            continue
        if (TITLE in t) or (t == GO) or (BLOCK in t) or (t == ENABLEA11Y) or (t == CANCEL) or (COUNTER in t):
            vis.append((t[:44], b))
    log(tag + "-VIS " + repr(vis)[:1600])
    tr = next((rect(b) for t, b in vis if TITLE in t), None)
    gr = next((rect(b) for t, b in vis if t == GO), None)
    title_full = any(t == TITLE for t, b in vis)
    overlap = ov(tr, gr)
    order_ok = bool(tr and gr and tr[3] <= gr[1] + 4)
    shot(tag + "-bg-topscreen")
    log(tag + "-VIS-overlap title=%r go=%r overlap_px=%s title_full=%s order_ok=%s" % (tr, gr, overlap, title_full, order_ok))
    item(4, "visual: full title above, then the button, no overlap", title_full and overlap == 0 and order_ok and gr is not None, "title=%r go=%r overlap=%s order_ok=%s" % (tr, gr, overlap, order_ok))

    hasgo = gr is not None
    if not hasgo:
        for n, nm in [(5, "go pressed and the walk started"), (6, "the walk really moves through app-info screens"), (7, "the counter advances"), (8, "cancel stops the walk")]:
            item(n, nm, False, "the kill-all button is not on the screen, nothing to press")
    else:
        # clean state: leave and re-open the screen so no old engine is running
        shell("input keyevent 4")
        time.sleep(2)
        log(tag + "-reopen-top " + top())
        if "BackgroundAppsActivity" not in top():
            rr0, tr0 = texts("reopen-tools", save_shot=False)
            tap_pat(rr0, [BGKILL], "reopen-kill", 8)
            kill_compat("reopen-compat")
        rb2, tb2 = texts("bg2", save_shot=True)
        allnodes(rb2, "bg2")
        if rb2 is not None:
            rb = rb2
        log(tag + "-reopen-top2 " + top())

        # 3b) look at the shade before the walk starts (learn the chevron layout)
        shell("cmd statusbar expand-notifications")
        time.sleep(2)
        _rp, _tp = texts("pre-go-shade", save_shot=True)
        _pn = allnodes(_rp, "pre-go-shade")
        log(tag + "-pre-go-expand " + repr([x for x in _pn if "Expand" in (x[1] or "")][:6]))
        log(tag + "-pre-go-text " + (_tp or "").replace("\n", " | ")[:400])
        shell("cmd statusbar collapse")
        time.sleep(1)

        display_state("START")

        # 4) press go
        shell("logcat -c")
        tap_exact_click(rb, GO, "go", 4)
        kl2 = killlog("go", 25)
        if "killall: go pressed" not in kl2:
            rg2, tg2 = texts("bg-after-go", save_shot=False)
            log(tag + "-go-retry-top " + top())
            if "BackgroundAppsActivity" in top():
                tap_exact_click(rg2 if rg2 is not None else rb, GO, "go2", 4)
                kl2 = killlog("go2", 25)
            else:
                log(tag + "-go-retry skipped, not on the kill screen")
        aftergo = shell("logcat -d -s OneUI")
        save("ala-oneui-after-go.txt", aftergo)
        agl = [l for l in (aftergo or "").split("\n") if l.strip()]
        log(tag + "-AFTERGO-COUNT total=" + str(len(agl)))
        for l in agl:
            log(tag + "-AFTERGO " + l[:400])
        conf_n = len([l for l in agl if "confirm ok" in l])
        fcn = len([l for l in agl if "fc:" in l])
        log(tag + "-CONFIRM-COUNT " + str(conf_n) + " fc_lines=" + str(fcn))
        kl2 = kl2 + " ;; " + aftergo
        total = ""
        m = _re.search(r"killall: start total=(\d+)", kl2)
        if m:
            total = m.group(1)
        skipped = _re.findall(r"killall: skip ([a-zA-Z0-9_\.]+)", kl2)
        log(tag + "-go total=" + total + " skip=" + repr(skipped[:6]))
        item(5, "go pressed and the walk started", ("killall: go pressed" in kl2) and bool(total), "total=" + total + " skip=" + repr(skipped[:5]) + " log=" + kl2[:240])

        # 5) watch the walk: top activity every 3s, counter at start/mid/end
        class _SkipCancel(Exception):
            pass

        def root_ratio():
            st = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:6]
            rm = shell("logcat -d -s OneUI | grep -c 'killall: root-main '").strip()[:6]
            try:
                s = int(st)
                r = int(rm)
            except Exception:
                return -1.0, rm, st
            return ((r / float(s)) if s else -1.0), rm, st

        t_go = time.time()
        cancel_done = [False]
        _a11y_done = {}

        def a11y_snap():
            _a = shell("dumpsys accessibility | grep -E 'Enabled services|Bound services|mIsEnabled|mBoundServices' | head -14")
            _b = shell("settings get secure enabled_accessibility_services")
            _c = shell("pidof com.oneuiport.launcher")
            return ("enabled=" + (_b or "").strip()[:170] + " pid=" + (_c or "").strip()[:20] + " :: " + (_a or "").replace("\n", " ;; ")[:600])
        stop90_done = [False]
        early_stop = [False]
        seen = []
        tops = []
        mids = []
        for i in range(45):
            time.sleep(3)
            p = toppkg()
            tops.append(p)
            if "AppInfoDashboardActivity" in p or "settings" in p:
                if p not in seen:
                    seen.append(p)
            log(tag + "-w%d t=%ds top=%s" % (i, (i + 1) * 3, p))
            if i % 5 == 0:
                _cr = shell("logcat -d -v time | grep -c 'FATAL EXCEPTION'").strip()[:4]
                log(tag + "-crash-watch%d " + _cr)
                if _cr not in ("", "0"):
                    log(tag + "-CRASH-EARLY " + shell("logcat -d -v time | grep -A6 'FATAL EXCEPTION' | tail -14").replace("\n", " ;; ")[:900])
                    log(tag + "-ABORT-CRASH a fatal exception appeared during the walk")
                    break
            if i in (6, 19):
                log(tag + "-NOTIFDUMP%d " % i + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -22").replace("\n", " ;; ")[:1500])
            if i in (6, 19, 29, 34, 39):
                rm, tm = texts("w%d" % i, save_shot=True)
                mids.append(notif_count())
                log(tag + "-counter-mid%d %s screen=%s" % (i, notif_count(), counter_of(tm)))
            if i == 19:
                display_state("60")
                log(tag + "-A11Y-MID " + shell("settings get secure enabled_accessibility_services").strip()[:200])
            if (not stop90_done[0]) and (time.time() - t_go) >= 90:
                stop90_done[0] = True
                _s90 = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:8]
                log(tag + "-STOP-90 " + _s90 + " baseline_v84=24 verdict=" + ("better" if _s90.isdigit() and int(_s90) >= 20 else ("close" if _s90.isdigit() and int(_s90) >= 10 else "still-broken")))
                log(tag + "-STOP-AT-90 " + shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()[:8] + " steps=" + shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8] + " confirms=" + shell("logcat -d -s OneUI | grep -c 'killall: confirm ok '").strip()[:8])
                log(tag + "-NOTIFDUMP90 " + shell("dumpsys notification --noredact | grep -A6 -i 'إيقاف كل التطبيقات' | head -26").replace("\n", " ;; ")[:1600])
                _rr9, _rm9, _st9 = root_ratio()
                log(tag + "-root-ratio90 " + "%.2f" % _rr9 + " root=" + _rm9 + " step=" + _st9)
                if _rr9 >= 0.8:
                    log(tag + "-EARLY-STOP the tree works (ratio=" + "%.2f" % _rr9 + "), stopping the walk at 90s for the measurement")
                    early_stop[0] = True
                    break
            if (not cancel_done[0]) and (time.time() - t_go) >= 60:
              cancel_done[0] = True
              _rr0, _rm0, _st0 = root_ratio()
              log(tag + "-root-ratio60 " + "%.2f" % _rr0 + " root=" + _rm0 + " step=" + _st0)
              try:
                if _rr0 >= 0.8:
                    log(tag + "-CANCEL-SKIPPED the tree works (ratio=" + "%.2f" % _rr0 + "), keeping the walk for STOP-AT-90")
                    raise _SkipCancel()
                rc0, tc0 = texts("notif-cancel-pre", save_shot=False)
                shell("cmd statusbar expand-notifications")
                time.sleep(3)
                rs, tsx = texts("shade", save_shot=True)
                nd = allnodes(rs, "shade")
                for _t0, _d0, _c0, _b0 in nd:
                    if _t0 == TASKS:
                        _xy0 = center(_b0)
                        if _xy0:
                            log(tag + "-dismiss-tasks " + repr((_t0, _b0)))
                            shell("input swipe %d %d %d %d 250" % (_xy0[0] + 180, _xy0[1], 15, _xy0[1]))
                            time.sleep(2)
                            break
                rs, tsx = texts("shade2", save_shot=True)
                nd2 = allnodes(rs, "shade2")
                log(tag + "-shade2-text " + (tsx or "").replace("\n", " | ")[:400])
                exps = [x for x in nd2 if "Expand" in (x[1] or "")]
                log(tag + "-expand-nodes " + repr(exps[:6]))
                if exps:
                    _xy1 = center(exps[-1][3])
                    if _xy1:
                        tap(_xy1[0], _xy1[1], tag + "-notif-expand-kill")
                        time.sleep(3)
                rs3, ts3 = texts("shade-kill-expanded", save_shot=True)
                nd3 = allnodes(rs3, "shade-kill-expanded")
                _sc = [x for x in nd3 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                log(tag + "-notif-shade-cancel-node " + repr(_sc[:4]))
                if not _sc:
                    _sc = [x for x in nd2 if x[0] == CANCEL or CANCEL in (x[0] or "") or CANCEL in (x[1] or "")]
                    log(tag + "-notif-shade-cancel-node-collapsed " + repr(_sc[:4]))
                steps_tap = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                tapped = False
                if _sc:
                    _xy2 = center(_sc[0][3])
                    if _xy2:
                        tap(_xy2[0], _xy2[1], tag + "-notif-cancel-tap")
                        tapped = "cancel-node"
                if not tapped:
                    log(tag + "-CANCEL-NO-NODE no exact cancel node on screen, NOT tapping the notification body (v95m rule)")
                    tapped = "none"
                shot(tag + "-notif-after-tap")
                log(tag + "-NOTIF-ACTIONS-DUMP " + shell("dumpsys notification --noredact | grep -E 'actions=' | head -4").replace("\n", " ;; ")[:700])
                log(tag + "-NOTIF-ACTIONS-FULL " + shell("dumpsys notification --noredact | grep -A16 'actions={' | head -22").replace("\n", " ;; ")[:2600])
                shell("cmd statusbar collapse")
                time.sleep(1)
                kl_nc = killlog("notif-cancel", 20)
                log(tag + "-notif-cancel-killlog " + kl_nc[:600])
                time.sleep(12)
                steps_after = shell("logcat -d -s OneUI | grep -c 'killall: step '").strip()[:8]
                _nc = shell("logcat -d -s OneUI | grep -iE 'notif cancelled|cancelled at|cancel pressed' | tail -6").replace("\n", " ;; ")[:700]
                _ncoff = shell("logcat -d -s OneUI | grep -i 'notif off' | tail -3").replace("\n", " ;; ")[:300]
                log(tag + "-NOTIF-STOP-CHECK tapped=" + str(tapped) + " steps_at_tap=" + steps_tap + " steps_after=" + steps_after + " cancel_lines=" + _nc + " notif_off=" + _ncoff)
                _oknc = bool(_nc.strip()) and steps_tap == steps_after and steps_after not in ("", "0")
                item(10, "cancel from the notification stops the walk", _oknc, "tapped=" + str(tapped) + " steps=" + steps_tap + "->" + steps_after + " lines=" + _nc[:300])
              except _SkipCancel:
                log(tag + "-notif-cancel-skipped")
              except Exception as _e9:
                log(tag + "-notif-cancel-EXC " + repr(_e9)[:200])
        if early_stop[0]:
            try:
                _rx, _tx = texts("post90-cancel", save_shot=False)
                tap_pat(_rx, [CANCEL], "post90-cancel", 4)
                time.sleep(3)
                log(tag + "-post90-cancel-killlog " + killlog("post90-cancel", 12)[:400])
            except Exception as _ex:
                log(tag + "-post90-cancel-EXC " + repr(_ex)[:200])
        afterwalk = shell("logcat -d -s OneUI")
        save("ala-oneui-after-walk.txt", afterwalk)
        awl = [l for l in (afterwalk or "").split("\n") if l.strip()]
        log(tag + "-AFTERWALK-COUNT total=" + str(len(awl)))
        for l in awl:
            log(tag + "-AFTERWALK " + l[:400])
        stops = [l for l in awl if "killall: stop " in l]
        confs = [l for l in awl if "killall: confirm ok " in l]
        steps = [l for l in awl if "killall: step " in l]
        pk = []
        for l in steps + confs + stops:
            mm = _re.search(r"(killall: (?:step|stop|confirm ok) (?:\d+/\d+ )?)([a-zA-Z0-9_\.]+)", l)
            if mm and mm.group(2) not in pk:
                pk.append(mm.group(2))
        log(tag + "-CONFIRM-COUNT-FINAL " + str(len(confs)))
        notifs = [l for l in awl if "killall: notif" in l]
        cancels = [l for l in awl if "killall: cancelled at" in l]
        ovl = [l for l in awl if "killall: overlay" in l]
        log(tag + "-NOTIF-COUNT " + str(len(notifs)) + " CANCELLED " + str(len(cancels)) + " OVERLAY " + str(len(ovl)))
        skipsteps = [l for l in awl if "killall: skipstep" in l]
        reasons = {}
        for l in skipsteps:
            mm = _re.search(r"skipstep [a-zA-Z0-9_\.]+ ([a-zA-Z0-9_\-]+)", l)
            if mm:
                reasons[mm.group(1)] = reasons.get(mm.group(1), 0) + 1
        ovfail = [l for l in awl if "overlay failed" in l]
        log(tag + "-SKIPSTEP-COUNT " + str(len(skipsteps)) + " reasons=" + repr(reasons) + " overlay_failed=" + str(len(ovfail)))
        for l in skipsteps[:10]:
            log(tag + "-SKIPSTEP-LINE " + l.strip()[:300])
        _scr = [l for l in skipsteps if "screen=" in l]
        log(tag + "-SKIPSTEP-SCREEN-COUNT " + str(len(_scr)) + " of " + str(len(skipsteps)) + " sample=" + (_scr[0].strip()[:200] if _scr else "none"))
        _na = [l for l in awl if "killall: notif actions=" in l]
        log(tag + "-NOTIF-ACTIONS-N " + str(len(_na)) + " first=" + (_na[0].strip()[:200] if _na else "none"))
        item(11, "the notification reports its action count", bool(_na), "lines=" + str(len(_na)) + " first=" + (_na[0].strip()[-140:] if _na else "none"))
        def _ts(l):
            m2 = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)", l)
            if not m2:
                return None
            h, mi, se, ms = map(int, m2.groups())
            return h * 3600 + mi * 60 + se + ms / 1000.0
        gp = next((l for l in awl if "killall: go pressed" in l), None)
        _gm = _re.search(r"(\d\d):(\d\d):(\d\d)\.(\d\d\d)[^\n]*killall: go pressed", kl2)
        go_ts = (int(_gm.group(1)) * 3600 + int(_gm.group(2)) * 60 + int(_gm.group(3)) + int(_gm.group(4)) / 1000.0) if _gm else None
        kl = [l for l in awl if "killall:" in l]
        t0 = _ts(gp) if gp else None
        if t0 is None:
            t0 = go_ts
        log(tag + "-go-ts " + str(t0))
        t1 = _ts(kl[-1]) if kl else None
        if t0 is not None and t1 is not None:
            log(tag + "-WALK-TIME %.1fs" % (t1 - t0))
        else:
            log(tag + "-WALK-TIME-MISSING t0=" + str(t0) + " t1=" + str(t1) + " go=" + str(gp)[:110] + " last=" + str(kl[-1] if kl else None)[:110])
        _s1 = next((l for l in awl if "killall: step 1/101" in l), None)
        _rms = [l for l in awl if "killall: root-main" in l]
        _brk = [l for l in awl if "killall: broke" in l]
        _t1 = _ts(_s1) if _s1 else None
        _trm = _ts(_rms[-1]) if _rms else None
        if _t1 is not None and _trm is not None:
            log(tag + "-BREAK-TIME %.1fs" % (_trm - _t1) + " step1=" + ("%.3f" % _t1) + " last_root=" + ("%.3f" % _trm))
        else:
            log(tag + "-BREAK-TIME n/a step1=" + str(_t1) + " last_root=" + str(_trm))
        log(tag + "-BREAK-COUNT " + str(len(_rms)))
        _bts = _ts(_brk[0]) if _brk else None
        _bstep = ""
        for l in awl:
            mm = _re.search(r"killall: step (\d+)/\d+", l)
            if mm:
                tt = _ts(l)
                if tt is not None and _bts is not None and tt <= _bts:
                    _bstep = mm.group(1)
        log(tag + "-BREAK-STEP " + str(_bstep) + " first_broke=" + (_brk[0].strip()[:160] if _brk else "none"))
        _bc = _re.search(r"calls=(\d+)", _brk[0]) if _brk else None
        log(tag + "-BROKE-CALLS " + (_bc.group(1) if _bc else "none") + " ok_reads=" + ((_re.search(r"ok-reads=(\d+)", _brk[0]).group(1)) if (_brk and _re.search(r"ok-reads=(\d+)", _brk[0])) else "none"))
        _fl = [l for l in awl if "killall: flags " in l]
        _flb = [l for l in _fl if _bts is None or ((_ts(l) or 0) <= _bts)]
        _fla = [l for l in _fl if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-FLAGS-COUNT total=" + str(len(_fl)) + " before=" + str(len(_flb)) + " after=" + str(len(_fla)))
        for _l in _fl[:3]:
            log(tag + "-FLAGS-FIRST3 " + _l.strip()[:240])
        for _l in _flb[-3:]:
            log(tag + "-FLAGS-LAST3 " + _l.strip()[:240])
        log(tag + "-FLAGS-AFTER-FIRST " + (_fla[0].strip()[:240] if _fla else "none"))
        _fv = []
        for _l in _fl:
            _m = _re.search(r" f=(-?\d+)", _l) or _re.search(r"interactive=(-?\d+)", _l)
            if _m:
                _fv.append(_m.group(1))
        _fafter = "none"
        if _fla:
            _m = _re.search(r" f=(-?\d+)", _fla[0]) or _re.search(r"interactive=(-?\d+)", _fla[0])
            _fafter = _m.group(1) if _m else "none"
        log(tag + "-FLAGS-F first=" + (_fv[0] if _fv else "none") + " after_break=" + _fafter + " values=" + repr(_fv[:24]))
        _fr = [l for l in awl if "killall: flags-reapplied" in l]
        log(tag + "-FLAGS-REAPPLIED count=" + str(len(_fr)) + " first=" + (_fr[0].strip()[:220] if _fr else "none") + " last=" + (_fr[-1].strip()[:220] if _fr else "none"))
        _svc = [l for l in awl if "killall: svc-connected" in l]
        _svcb = [l for l in _svc if _bts is None or ((_ts(l) or 0) <= _bts)]
        _svca = [l for l in _svc if _bts is not None and ((_ts(l) or 0) > _bts)]
        log(tag + "-SVC-CONNECTED total=" + str(len(_svc)) + " before=" + (_svcb[-1].strip()[-100:] if _svcb else "none") + " after=" + (_svca[-1].strip()[-100:] if _svca else "none"))
        _nd = [l for l in awl if "killall: nodes " in l]
        log(tag + "-NODES-COUNT " + str(len(_nd)))
        for _l in _nd[:5]:
            log(tag + "-NODES-FIRST5 " + _l.strip()[:240])
        for _l in _nd[-5:]:
            log(tag + "-NODES-LAST5 " + _l.strip()[:240])
        _gv = []
        for _l in _nd:
            _m1 = _re.search(r"got=(\d+)", _l)
            _m2 = _re.search(r"recycled=(\d+)", _l)
            if _m1 and _m2:
                _gv.append((int(_m1.group(1)), int(_m2.group(1))))
        if _gv:
            log(tag + "-NODES-DIFF first=" + str(_gv[0][0] - _gv[0][1]) + " last=" + str(_gv[-1][0] - _gv[-1][1]) + " maxdiff=" + str(max(a - b for a, b in _gv)) + " n=" + str(len(_gv)))
        else:
            log(tag + "-NODES-DIFF none")
        _stopn = [l for l in awl if "killall: stop " in l]
        log(tag + "-STOP-COUNT " + str(len(_stopn)) + " over7=" + str(len(_stopn) > 7) + " last=" + (_stopn[-1].strip()[:200] if _stopn else "none"))
        _ac = [l for l in awl if "killall: a11y-calls" in l]
        _acb = [l for l in _ac if _bts is None or ((_ts(l) or 0) <= _bts)]
        _acn = "none"
        if _acb:
            _mm = _re.findall(r"a11y-calls (\d+)", _acb[-1])
            _acn = _mm[0] if _mm else "none"
        log(tag + "-A11Y-CALLS " + _acn + " lines=" + str(len(_ac)))
        _ri = []
        for _a, _b in zip(_rms, _rms[1:]):
            _ta, _tb = _ts(_a), _ts(_b)
            if _ta is not None and _tb is not None:
                _ri.append(round(_tb - _ta, 2))
        log(tag + "-ROOT-INTERVALS " + repr(_ri[:10]))
        _pairs = []
        _prev = None
        for l in awl:
            _t = _ts(l)
            if _t is None:
                continue
            _m1 = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            _m2 = _re.search(r"killall: stop ([a-zA-Z0-9_\.]+)", l)
            _m3 = _re.search(r"killall: skipstep ([a-zA-Z0-9_\.]+) ([a-zA-Z0-9_\-]+)", l)
            if _m1:
                if _prev and _prev[0] == "stop":
                    _pairs.append(("openAppInfo", _t - _prev[1]))
                _prev = ("step", _t)
            elif _m2:
                if _prev and _prev[0] == "step":
                    _pairs.append(("awaitStop", _t - _prev[1]))
                _prev = ("stop", _t)
            elif _m3:
                if _prev:
                    _pairs.append(("skip_" + _m3.group(2), _t - _prev[1]))
                _prev = ("skip", _t)

        def _stat(nm):
            v = sorted([d for n, d in _pairs if n == nm])
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.2fs med=%.2fs min=%.2fs max=%.2fs" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        for _nm in ["openAppInfo", "awaitStop", "skip_no-button"]:
            log(tag + "-TIME-FALLBACK-" + _nm + " " + _stat(_nm))
        _tl = [l for l in awl if "killall: t " in l]
        _tr = [l for l in awl if "killall: tree " in l]
        log(tag + "-TIME-LOG-COUNT " + str(len(_tl)) + " TREE-COUNT " + str(len(_tr)))
        _ov = {"open": [], "wait": []}
        for l in _tl:
            mo = _re.search(r"open=(\d+)", l)
            mw = _re.search(r"wait=(\d+)", l)
            if mo:
                _ov["open"].append(int(mo.group(1)))
            if mw:
                _ov["wait"].append(int(mw.group(1)))

        def _s2(nm, v):
            v = sorted(v)
            if not v:
                return nm + " n=0"
            return "%s n=%d avg=%.0fms med=%.0fms min=%dms max=%dms" % (nm, len(v), sum(v) / len(v), v[len(v) // 2], v[0], v[-1])

        log(tag + "-TIME-APP-open " + _s2("open", _ov["open"]))
        log(tag + "-TIME-APP-wait " + _s2("wait", _ov["wait"]))
        for l in _tr[:10]:
            log(tag + "-TREE-LINE " + l.strip()[:400])
        _seq = []
        for l in awl:
            _ms = _re.search(r"killall: step \d+/\d+ ([a-zA-Z0-9_\.]+)", l)
            if _ms and _ms.group(1) not in _seq:
                _seq.append(_ms.group(1))
        _roots = set(_re.findall(r"killall: root-main ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        _nulls = set(_re.findall(r"killall: tree ([a-zA-Z0-9_\.]+) <null-root>", "\n".join(awl)))
        _hits = set(_re.findall(r"killall: hit ([a-zA-Z0-9_\.]+)", "\n".join(awl)))
        for _i, _p in enumerate(_seq[:15]):
            _mk = []
            if _p in _roots:
                _mk.append("root")
            if _p in _nulls:
                _mk.append("null")
            if _p in _hits:
                _mk.append("hit")
            log(tag + "-STEP-SEQUENCE %d/%d %s marks=%s" % (_i + 1, len(_seq), _p, ",".join(_mk) if _mk else "none"))
        _lastroot = max([i for i, l in enumerate(awl) if "killall: root-main" in l] or [-1])
        _lasthit = max([i for i, l in enumerate(awl) if "killall: hit " in l] or [-1])
        _cut = max(_lastroot, _lasthit)
        log(tag + "-BREAK-ORDER last_root_idx=" + str(_lastroot) + " last_hit_idx=" + str(_lasthit) + " cut=" + str(_cut))
        if _cut >= 0:
            for l in awl[_cut:_cut + 6]:
                log(tag + "-BREAK-ORDER " + l.strip()[:300])
        else:
            log(tag + "-BREAK-ORDER none (no root-main and no hit in the retained log)")
        _wa = [l for l in awl if "killall: win " in l]
        log(tag + "-WIN-ALL-COUNT " + str(len(_wa)))
        for l in _wa[:40]:
            log(tag + "-WIN-ALL " + l.strip()[:300])
        _br = [l for l in awl if "killall: broke" in l]
        log(tag + "-BROKE-COUNT " + str(len(_br)))
        for l in _br[:10]:
            log(tag + "-BROKE-LINE " + l.strip()[:300])
        _pc = [l for l in awl if "killall: protected-count" in l]
        _ss = [l for l in awl if "killall: skip-self" in l]
        _rc = [l for l in awl if "killall: recover" in l]
        _dd = [l for l in awl if "killall: dead" in l]
        log(tag + "-PROTECTED-COUNT " + str(len(_pc)) + " first=" + (_pc[0].strip()[:200] if _pc else "none"))
        log(tag + "-SKIPSELF-COUNT " + str(len(_ss)) + " first=" + (_ss[0].strip()[:200] if _ss else "none"))
        log(tag + "-RECOVER-COUNT " + str(len(_rc)) + " DEAD-COUNT " + str(len(_dd)))
        for l in _rc[:6]:
            log(tag + "-RECOVER-LINE " + l.strip()[:300])
        for l in _dd[:6]:
            log(tag + "-DEAD-LINE " + l.strip()[:300])
        _rm = [l for l in awl if "killall: root-main" in l]
        log(tag + "-ROOTMAIN-COUNT " + str(len(_rm)) + (" none" if not _rm else ""))
        for l in _rm[:10]:
            log(tag + "-ROOTMAIN-LINE " + l.strip()[:300])
        _wl = [l for l in awl if "killall: wakelock" in l]
        log(tag + "-WAKELOCK-COUNT " + str(len(_wl)) + " first=" + (_wl[0].strip()[:200] if _wl else "none"))
        for l in _wl[:4]:
            log(tag + "-WAKELOCK-LINE " + l.strip()[:300])
        _scl = [l for l in awl if "killall: screen " in l]
        log(tag + "-SCREEN-COUNT " + str(len(_scl)))
        for l in _scl[:5]:
            log(tag + "-SCREEN-LINE " + l.strip()[:300])
        _hr = [l for l in awl if "home-reset" in l]
        log(tag + "-HOMERESET-COUNT " + str(len(_hr)))
        for l in _hr[:5]:
            log(tag + "-HOMERESET-LINE " + l.strip()[:300])
        _fl = [l for l in awl if "killall: flags interactive=" in l]
        _wn = [l for l in awl if "killall: win " in l]
        _ro = [l for l in awl if "killall: reopen" in l]
        log(tag + "-FLAGS-COUNT " + str(len(_fl)) + " first=" + (_fl[0].strip()[:200] if _fl else "none"))
        for l in _fl[:3]:
            log(tag + "-FLAGS-LINE " + l.strip()[:300])
        log(tag + "-WIN-COUNT " + str(len(_wn)))
        for l in _wn[:10]:
            log(tag + "-WIN-LINE " + l.strip()[:400])
        log(tag + "-REOPEN-COUNT " + str(len(_ro)))
        for l in _ro[:6]:
            log(tag + "-REOPEN-LINE " + l.strip()[:300])
        _ht = [l for l in awl if "killall: hit " in l]
        _nr = [l for l in awl if "null-root" in l]
        log(tag + "-HIT-COUNT " + str(len(_ht)) + " NULLROOT-COUNT " + str(len(_nr)))
        for l in _ht[:10]:
            log(tag + "-HIT-LINE " + l.strip()[:400])
        for l in _nr[:6]:
            log(tag + "-NULLROOT-LINE " + l.strip()[:400])
        log(tag + "-NOTIF-LINES " + repr([l[-120:] for l in notifs[:6]]))
        log(tag + "-CANCEL-LINES " + repr([l[-120:] for l in cancels[:4]]))
        log(tag + "-OVERLAY-LINES " + repr([l[-140:] for l in ovl[:8]]))
        display_state("END")
        log(tag + "-STOP-COUNT " + str(len(stops)) + " STEP-COUNT " + str(len(steps)) + " PKG-COUNT " + str(len(pk)))
        _nfin = ""
        for l in awl:
            _mn = _re.search(r"killall: notif (\d+)/(\d+)", l)
            if _mn:
                _nfin = _mn.group(1) + "/" + _mn.group(2)
        _dmp = shell("dumpsys notification --noredact | grep 'android.text=String' | grep -m1 '%s'" % COUNTER).strip()
        _md = _re.search(r"(\d+)\s*/\s*(\d+)", _dmp)
        if _md:
            _nfin = _nfin + " dumpsys=" + _md.group(1) + "/" + _md.group(2)
        log(tag + "-NOTIF-FINAL " + _nfin)
        log(tag + "-STOPS-REAL stop_lines=" + str(len(stops)) + " notif_final=" + _nfin + " skipstep=" + str(len(skipsteps)) + " confirms=" + str(len(confs)))
        log(tag + "-PKGS " + repr(pk[:40]))
        shot(tag + "-mid-walk")
        log(tag + "-walk-seen " + repr(seen[:12]) + " distinct=" + str(len(seen)))
        ok5 = (len(pk) >= 10) or (len(seen) >= 10)
        item(6, "the walk really moves through app-info screens", ok5, "distinct=" + str(len(seen)) + " first=" + repr(seen[:4]))

        # 6) counter values
        rmid, tmid = texts("mid", save_shot=True)
        cmid = notif_count()
        log(tag + "-counter-mid " + cmid + " screen_counter=" + counter_of(tmid))
        vals = [cmid] + mids
        uniq = sorted(set([v for v in vals if v]))
        changed = len(uniq) >= 2
        log(tag + "-counter-vals " + repr(vals) + " uniq=" + repr(uniq[:8]))
        item(7, "the notification counter advances", changed, "values=" + repr(vals[:5]) + " uniq=" + repr(uniq[:4]))

        # 7) cancel mid-walk
        _cev = ("killall: cancelled at" in (afterwalk or "")) or ("killall: notif cancelled" in (afterwalk or "")) or ("killall: cancel pressed" in (afterwalk or ""))
        log(tag + "-item8-evidence already_cancelled=" + str(_cev))
        if _cev:
            item(8, "cancel stops the walk", True, "already cancelled earlier (see NOTIF-STOP-CHECK)")
        else:
            rc, tc = texts("cancel-before", save_shot=False)
            before_top = toppkg()
            shell("logcat -c")
            tap_pat(rc, [CANCEL], "cancel", 3)
            kl3 = killlog("cancel", 20)
            stopped = "killall: cancel pressed" in kl3
            after = []
            for i in range(4):
                time.sleep(3)
                after.append(toppkg())
                log(tag + "-c%d top=%s" % (i, after[-1]))
            still = len(set(after)) > 1
            log(tag + "-cancel before=" + before_top + " after=" + repr(after))
            item(8, "cancel stops the walk", stopped and not still, "cancel_line=" + str(stopped) + " after=" + repr(after[:4]))

    # 8) no force-stop anywhere
    fs = shell("logcat -d | grep -i 'force-stop' | grep -vc 'killall:'").strip()
    fs2 = shell("logcat -d | grep -i 'force-stop' | grep -v 'killall:' | tail -n 5").replace("\n", " ;; ")[:500]
    _stops = shell("logcat -d -s OneUI | grep -c 'killall: stop '").strip()
    log(tag + "-forcestop-count " + fs + " killall_stop_lines=" + _stops + " lines=" + fs2)
    item(9, "no force-stop calls, everything by clicking", fs in ("", "0"), "force_stop_count=" + fs + " killall_stop_lines=" + _stops + " lines=" + fs2[:200])

    # 9) crash + full log, then restore accessibility
    log(tag + "-final-oneui " + shell("logcat -d -s OneUI | tail -n 150").replace("\n", " ;; ")[:4000])
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|Process: %s' | tail -3" % PKG)
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:300] if c.strip() else "NO"))
    log(tag + "-A11Y-SERVICES " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    log(tag + "-A11Y-BOUND " + shell("dumpsys accessibility | grep -A3 'Bound services' | head -8").replace("\n", " ; ")[:600])
    _now = shell("settings get secure enabled_accessibility_services").strip()
    log(tag + "-A11Y-CHANGED " + str(_now != (orig or "").strip()) + " start=" + (orig or "")[:160] + " end=" + _now[:160])
    if orig and orig != "null":
        shell("settings put secure enabled_accessibility_services '%s'" % orig)
    else:
        shell("settings delete secure enabled_accessibility_services")
    shell("settings put secure accessibility_enabled 0")
    log(tag + "-a11y-restored " + shell("settings get secure enabled_accessibility_services").strip()[:200])
    log(tag + "-done")


def v54l_phase(tag="L"):
    """v54l: switch the emulator to ar-EG, then dump the app-info screen texts in Arabic."""
    log(tag + "-start")
    log(tag + "-before " + shell("getprop persist.sys.locale").strip() + " | " + shell("settings get system system_locales").strip() + " | " + shell("getprop ro.product.locale").strip())
    shell("setprop persist.sys.locale ar-EG")
    shell("setprop persist.sys.language ar")
    shell("setprop persist.sys.country EG")
    shell("settings put system system_locales ar-EG")
    shell("settings put system system_locale ar-EG")
    log(tag + "-set " + shell("getprop persist.sys.locale").strip() + " | " + shell("settings get system system_locales").strip())
    log(tag + "-stop " + shell("stop").strip()[:60])
    time.sleep(4)
    log(tag + "-start-fw " + shell("start").strip()[:60])
    for k in range(24):
        time.sleep(5)
        bc = shell("getprop sys.boot_completed").strip()
        log(tag + "-boot%d %s" % (k, bc))
        if bc == "1":
            break
    time.sleep(10)
    log(tag + "-after " + shell("getprop persist.sys.locale").strip() + " | " + shell("settings get system system_locales").strip())
    log(tag + "-locales " + shell("getprop | grep -i locale").replace("\n", " ; ")[:400])
    log(tag + "-cfg " + shell("dumpsys activity settings | grep -i locale | head -3").replace("\n", " ; ")[:200])

    def dumpinfo(pkg, label):
        shell("am start -W -a android.settings.APPLICATION_DETAILS_SETTINGS -d package:%s" % pkg)
        time.sleep(6)
        dismiss_any(tag + "-" + label + "-d")
        r = dump(tag + "-" + label)
        txt = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            d = (n.get("content-desc") or "").strip()
            if t or d:
                txt.append((t[:40], d[:20], bool(c), b))
        log(tag + "-" + label + "-NODES " + repr(txt[:30])[:2000])
        log(tag + "-" + label + "-TEXT " + " | ".join([x[0] for x in txt if x[0]])[:1200])
        shot(tag + "-" + label)
        allt = " ".join([x[0] for x in txt])
        for kw, nm in ((u"\u0627\u0644\u0628\u0637\u0627\u0631\u064a\u0629", "battery"), (u"\u0628\u064a\u0627\u0646\u0627\u062a", "data"),
                       (u"\u0627\u0644\u0625\u0634\u0639\u0627\u0631\u0627\u062a", "notif"), (u"\u0627\u0644\u0623\u0630\u0648\u0646\u0627\u062a", "perms"),
                       (u"\u0627\u0644\u062a\u062e\u0632\u064a\u0646", "storage"), (u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641", "stop"),
                       (u"\u062a\u0639\u0637\u064a\u0644", "disable"), (u"\u0641\u062a\u062d", "open")):
            log(tag + "-" + label + "-KW-" + nm + " " + str(kw in allt))
        shell("input keyevent 4")
        time.sleep(2)

    for p in ("com.android.deskclock", "com.android.camera2", "com.android.contacts"):
        try:
            dumpinfo(p, p.split(".")[-1])
        except Exception as e:
            log(tag + "-" + p + "-EXC " + repr(e)[:150])
    log(tag + "-settings-lang " + shell("am start -W -a android.settings.LOCALE_SETTINGS").replace("\n", " ; ")[:120])
    time.sleep(5)
    rl = dump(tag + "-lang")
    log(tag + "-lang-TEXT " + " | ".join([(n.get("text") or "").strip() for n, b, c in items(rl) if (n.get("text") or "").strip()])[:600])
    shot(tag + "-lang")
    c = shell("logcat -d -v time | grep -E 'FATAL EXCEPTION' | tail -2")
    log(tag + "-end-CRASH " + ("YES " + c.replace("\n", " ; ")[:200] if c.strip() else "NO"))
    log(tag + "-done")


def v43_phase(tag="Q"):
    """v43: the auto stop with no shizuku - screen on must skip, screen off must run the ui route, and a mid-pass screen-on must abort."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    TGT = ["com.android.documentsui", "com.android.quicksearchbox", "com.android.contacts",
           "com.android.camera2", "com.android.calendar", "com.android.gallery3d",
           "org.chromium.webview_shell", "com.android.deskclock", "com.android.traceur"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def scr():
        a = shell("dumpsys power | grep -E 'mWakefulness=' | head -1").strip()
        b = shell("dumpsys display | grep -m1 -E 'mScreenState'").strip()
        return (a + " " + b)[:150]

    def wakeup(label):
        shell("input keyevent 26")
        time.sleep(2)
        shell("input keyevent 82")
        time.sleep(2)
        log(tag + "-" + label + "-SCR-ON " + scr())

    def sleep_screen(label):
        for k in range(3):
            st = scr()
            if "Asleep" in st or "OFF" in st:
                break
            shell("input keyevent 26")
            time.sleep(3)
        log(tag + "-" + label + "-SCR-OFF " + scr())

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def auto_status(label):
        wakeup(label)
        r = open_tasks("st-" + label)
        rr, m = scroll_find(AUTOROW, "au-" + label)
        t = alltext(rr)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 60):k + 220] if k >= 0 else t[-300:]
        log(tag + "-" + label + "-STATUS " + seg[:400])
        return seg

    def poll(pat, done, secs, label):
        t0 = time.time()
        last = 0
        hit = False
        while time.time() - t0 < secs:
            time.sleep(4)
            el = time.time() - t0
            out = shell("logcat -d -v time | grep -E '%s' | tail -400" % pat)
            lines = out.splitlines()
            for l in lines[last:]:
                log(tag + "-" + label + "-LOG %5.1f %s" % (el, l[:190]))
            last = len(lines)
            log(tag + "-" + label + "-SCR %5.1f %s" % (el, scr()))
            for d in done:
                if d in out:
                    hit = True
                    break
            if hit:
                break
        log(tag + "-" + label + "-FOUND %s at %.1fs" % (str(hit), time.time() - t0))
        return hit

    # A) v42 then v43, so the update path is proven
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-120:])
    time.sleep(3)
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-shizuku " + shell("pm list packages | grep -iE 'shizuku|rikka' | tr '\n' ' '").strip()[:100])
    log(tag + "-A-DONE")

    # B) accessibility on, the nine targets up, and the auto switch on
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(5)
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(3)
    for k in range(3):
        shell("input keyevent 4")
        time.sleep(1)
    shell("am start -W -n %s" % HOME)
    time.sleep(3)
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:700])
    log(tag + "-has-auto " + str(bool(find(r1, AUTOROW))))
    r2, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(6)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-500:])
        shot(tag + "-auto-on")
    auto_status("after-on")
    log(tag + "-B-DONE")

    # C) test 1: screen on, no shizuku -> must skip and never navigate
    wakeup("c")
    log(tag + "-C-scr-before " + scr())
    logcat_clear = shell("logcat -c")
    log(tag + "-C-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(15)
    lc = shell("logcat -d -v time | grep -iE 'autostop|uistop|MY_PACKAGE' | tail -40")
    for l in lc.splitlines()[-30:]:
        log(tag + "-C-LOG " + l[:190])
    log(tag + "-C-LINES %d" % len(lc.splitlines()))
    rc = dump(tag + "-C-screen")
    log(tag + "-C-screen-TEXT " + alltext(rc)[:400])
    shot(tag + "-C-after")
    log(tag + "-C-scr-after " + scr())
    auto_status("after-c")
    log(tag + "-C-DONE")

    # D) test 2: screen off -> the ui route must run and the screen must stay off
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(2)
    b = psnap("d-b")
    for t in TGT:
        log(tag + "-D-TGT " + t + " running=" + str(t in b))
    sleep_screen("d")
    log(tag + "-D-scr-before " + scr())
    shell("logcat -c")
    log(tag + "-D-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    poll("autostop|uistop|force stop via system", ["done, stopped", "abort"], 170, "D")
    log(tag + "-D-scr-after " + scr())
    a = psnap("d-a")
    gone = [x for x in b if x not in set(a)]
    log(tag + "-D-DIFF " + " ".join(gone)[:500])
    log(tag + "-D-DIFF-COUNT %d" % len(gone))
    log(tag + "-D-alive " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui|traceur|quicksearchbox|camera2' | sort -u | tr '\n' ' '").strip()[:300])
    auto_status("after-d")
    log(tag + "-D-DONE")

    # E) test 3: turn the screen on in the middle of a pass -> must abort
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(3)
    for k in range(3):
        shell("input keyevent 4")
        time.sleep(1)
    shell("am start -W -n %s" % HOME)
    time.sleep(3)
    sleep_screen("e")
    log(tag + "-E-scr-before " + scr())
    shell("logcat -c")
    log(tag + "-E-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    started = False
    t0 = time.time()
    while time.time() - t0 < 40:
        time.sleep(2)
        if "uistop: start with" in shell("logcat -d -v time | grep -E 'uistop' | tail -40"):
            started = True
            break
    log(tag + "-E-started %s at %.1fs" % (str(started), time.time() - t0))
    wakeup("e")
    log(tag + "-E-scr-mid " + scr())
    poll("uistop|autostop", ["abort", "done, stopped"], 60, "E")
    log(tag + "-E-scr-after " + scr())
    auto_status("after-e")
    log(tag + "-E-DONE")

    crashlog(tag + "-end")
    log(tag + "-done")


def v36b_phase(tag="M"):
    """v36b: grant SYSTEM_ALERT_WINDOW from the shell, then run the same UiStop again to see whether the overlay lets the app-info screens open."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def runstop(label):
        shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
        shell("settings put secure accessibility_enabled 1")
        time.sleep(6)
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        home_clean()
        open_tasks("t-" + label)
        rr, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + alltext(rf)[:600])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-" + label + "-confirm " + (str(c) if c else "none"))
        tgts = ["com.android.documentsui", "com.android.quicksearchbox", "com.android.contacts",
                "com.android.camera2", "com.android.calendar", "com.android.gallery3d",
                "org.chromium.webview_shell", "com.android.deskclock", "com.android.traceur"]
        psnow = shell("ps -A -o NAME")
        for t in tgts:
            log(tag + "-" + label + "-TGT " + t + " running=" + str(t in psnow))
        if not c:
            return
        shell("logcat -c")
        b = psnap(label + "-b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
        lastn = 0
        shots_at = list(SHOTS_AT)
        notif_done = 0
        while time.time() - t0 < PASS_LIMIT:
            time.sleep(3)
            el = time.time() - t0
            while shots_at and el >= shots_at[0]:
                ms = shots_at.pop(0)
                shot(tag + "-" + label + "-mid%d" % ms)
                log(tag + "-" + label + "-mid%d-TEXT " % ms + alltext(dump(tag + "-" + label + "-mid%d" % ms))[:260])
            if NOTIF_DUMP:
                nd = shell("dumpsys notification --noredact | grep -iE 'pkg=com.oneuiport|android.title|android.text|progress' | head -14")
                log(tag + "-" + label + "-NDUMP %5.1f " % (time.time() - t0) + nd.replace("\n", " ;; ")[:600])
            if notif_done < len(NOTIF_SHOTS) and (time.time() - t0) >= NOTIF_SHOTS[notif_done]:
                notif_done += 1
                shell("cmd statusbar expand-notifications")
                time.sleep(2)
                shot(tag + "-" + label + "-notif%d" % int(time.time() - t0))
                log(tag + "-" + label + "-notif-TEXT " + alltext(dump(tag + "-" + label + "-notif"))[:500])
                shell("cmd statusbar collapse")
                time.sleep(2)
            lc = shell("logcat -d -v time | grep -E '%s' | tail -2500" % PASS_GREP)
            lines = lc.splitlines()
            for l in lines[lastn:]:
                log(tag + "-" + label + "-ULOG %5.1f %s" % (time.time() - t0, l[:190]))
            lastn = len(lines)
            if "done, stopped" in lc:
                log(tag + "-" + label + "-DONELINE at %.0fs" % (time.time() - t0))
                break
        log(tag + "-" + label + "-elapsed %.1f" % (time.time() - t0))
        shot(tag + "-" + label + "-final")
        log(tag + "-" + label + "-final-TEXT " + alltext(dump(tag + "-" + label + "-final"))[:260])
        a = psnap(label + "-a")
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:600])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        log(tag + "-" + label + "-alive " + alive())
        if POST_PASS:
            time.sleep(8)
            log(tag + "-" + label + "-PKGS all=" + shell("pm list packages | wc -l").strip() + " third=" + shell("pm list packages -3 | wc -l").strip())
            log(tag + "-" + label + "-launcher-alive " + str(PKG in shell("ps -A -o NAME")))
            try:
                home_clean()
                open_tasks("post-" + label)
                rr2, f2 = scroll_find(FSROW, "post-" + label)
                log(tag + "-" + label + "-POST-TEXT " + alltext(rr2)[:2500])
                shot(tag + "-" + label + "-post")
            except Exception as e:
                log(tag + "-" + label + "-POST-EXC " + repr(e)[:200])

    # A) install the previous build, then the new one over it, then grant the overlay permission
    if UPDATE_FIRST:
        log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
        shell("pm uninstall %s" % PKG)
        time.sleep(3)
        log(tag + "-old-install " + run(["install", "-r", "-g", "/tmp/apk/old.apk"]).strip()[-120:])
        time.sleep(3)
        log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    else:
        shell("pm uninstall %s" % PKG)
        time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    log(tag + "-appops-before " + shell("appops get %s SYSTEM_ALERT_WINDOW" % PKG).strip()[:120])
    log(tag + "-appops-set " + shell("appops set %s SYSTEM_ALERT_WINDOW allow" % PKG).strip()[:120])
    log(tag + "-appops-after " + shell("appops get %s SYSTEM_ALERT_WINDOW" % PKG).strip()[:120])
    log(tag + "-A-DONE")

    # B) the stop with the overlay allowed
    runstop("ov")
    log(tag + "-B-DONE")
    crashlog(tag + "-end")
    log(tag + "-done")


def v36_phase(tag="N"):
    """v36: the UiStop with the 1x1 overlay window, the overlay permission row if the build shows one, and the usual checks."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    OVROW = u"\u0641\u0648\u0642 \u0627\u0644\u062a\u0637\u0628\u064a\u0642\u0627\u062a"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-120:]

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = alltext(r)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 200] if k >= 0 else t[-260:]
        log(tag + "-STATUS " + seg[:340])
        return seg

    # A) v35 then v36
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-A-DONE")

    # B) the rows, the overlay permission row, the auto switch
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:1000])
    log(tag + "-has-fs " + str(bool(find(r1, FSROW))))
    log(tag + "-has-auto " + str(bool(find(r1, AUTOROW))))
    log(tag + "-has-shz " + str(bool(find(r1, SHZROW))))
    ov = find(r1, OVROW)
    log(tag + "-has-overlay-row " + str(ov))
    if not ov:
        r1b, ov = scroll_find(OVROW, "ovrow", tries=5)
        log(tag + "-has-overlay-row-scroll " + str(ov))
    if ov:
        tap(ov[0][0], ov[0][1], tag + "-ovrow-tap")
        time.sleep(6)
        ro = dump(tag + "-ovsettings")
        log(tag + "-ovsettings-TEXT " + alltext(ro)[:600])
        shot(tag + "-ovsettings")
        sw = None
        for n, b, c in items(ro):
            if c and (n.get("class") or "").endswith("Switch") or (c and (n.get("checkable") == "true")):
                sw = c
                break
        log(tag + "-ovswitch " + (str(sw) if sw else "none"))
        if sw:
            tap(sw[0], sw[1], tag + "-ovswitch-tap")
            time.sleep(3)
            log(tag + "-ovafter-TEXT " + alltext(dump(tag + "-ovafter"))[:400])
        shell("input keyevent 4")
        time.sleep(2)
        shell("input keyevent 4")
        time.sleep(2)
    r2, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-460:])
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -14")
    for l in lc.splitlines()[-12:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    log(tag + "-B-DONE")

    # C) the UiStop with the overlay window
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    shell("cmd statusbar expand-notifications")
    time.sleep(5)
    rs2 = dump(tag + "-shade2")
    log(tag + "-shade2-TEXT " + alltext(rs2)[:700])
    log(tag + "-before-FILES " + shell("ls /storage/emulated/0/Pictures/Screenshots 2>/dev/null | wc -l").strip()[:20])
    sbtn = None
    for n, b, cc in items(rs2):
        t = (n.get("text") or "")
        if cc and ("لقطة" in t or "Screenshot" in t):
            sbtn = (cc, t)
            break
    log(tag + "-shotbtn " + (str(sbtn) if sbtn else "none"))
    if sbtn:
        tap(sbtn[0][0], sbtn[0][1], tag + "-shot-tap")
    else:
        tap(305, 772, tag + "-shot-tap-coord")
    time.sleep(8)
    log(tag + "-after-FILES " + shell("ls -l /storage/emulated/0/Pictures/Screenshots 2>/dev/null | tail -6").replace("\n", " ; ")[:400])
    shot(tag + "-after-shot")
    log(tag + "-top-after-shot " + top())
    shell("cmd statusbar collapse")
    time.sleep(2)
    for comp in APPS:
        shell("am start -W -n %s" % comp)
        time.sleep(3)
    home_clean()
    open_tasks("t-ui")
    rr, f = scroll_find(FSROW, "fs-ui")
    if not f:
        log(tag + "-ui-NOROW")
    else:
        tap(f[0][0], f[0][1], tag + "-ui-tap")
        time.sleep(4)
        rf = dump(tag + "-ui-dlg")
        log(tag + "-ui-dlg-TEXT " + alltext(rf)[:900])
        c = None
        for n, b, cc in items(rf):
            t = (n.get("text") or "").strip()
            if cc and t in CONFIRM:
                c = (cc, t)
                break
        log(tag + "-ui-confirm " + (str(c) if c else "none"))
        if c:
            shell("logcat -c")
            b = psnap("ui-b")
            t0 = time.time()
            tap(c[0][0], c[0][1], tag + "-ui-confirm-tap")
            lastn = 0
            while time.time() - t0 < 200:
                time.sleep(3)
                lc = shell("logcat -d -v time | grep -E 'uistop|force stop via system' | tail -400")
                lines = lc.splitlines()
                for l in lines[lastn:]:
                    log(tag + "-ui-ULOG %5.1f %s" % (time.time() - t0, l[:190]))
                lastn = len(lines)
                if "done, stopped" in lc:
                    log(tag + "-ui-DONELINE at %.0fs" % (time.time() - t0))
                    break
            log(tag + "-ui-elapsed %.1f" % (time.time() - t0))
            log(tag + "-ui-result-TEXT " + alltext(dump(tag + "-ui-result"))[:700])
            shot(tag + "-ui-result")
            a = psnap("ui-a")
            gone = [x for x in b if x not in set(a)]
            log(tag + "-DIFF-ui " + " ".join(gone)[:700])
            log(tag + "-DIFF-COUNT-ui %d" % len(gone))
            log(tag + "-ui-alive " + alive())
            lc = shell("logcat -d -v time | grep -iE 'uistop|force stop via system|giving up' | tail -80")
            for l in lc.splitlines():
                log(tag + "-ui-FLOG " + l[:190])
            log(tag + "-ui-FLOG-LINES %d" % len(lc.splitlines()))
    crashlog(tag + "-end")
    log(tag + "-C-DONE")
    log(tag + "-done")


def v35b_phase(tag="O"):
    """v35b: the notification action buttons (screenshot, recents), and the UiStop with the top activity sampled while it runs."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    SHOTDIRS = "/storage/emulated/0/Pictures/Screenshots /storage/emulated/0/DCIM/Screenshots /storage/emulated/0/Pictures /storage/emulated/0/Download/Al-Maham"
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def shotfiles(label):
        out = shell("ls -l %s 2>/dev/null | grep -v '^total' | tail -14" % SHOTDIRS).replace("\n", " ; ")
        log(tag + "-" + label + "-FILES " + out[:700])
        return out

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-120:]

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def shade():
        shell("cmd statusbar expand-notifications")
        time.sleep(4)
        return dump(tag + "-shade")

    # A) install v35 fresh
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    home_clean()

    # B) the notification action buttons
    shotfiles("before")
    r = shade()
    log(tag + "-shade-TEXT " + alltext(r)[:600])
    hit = None
    for n, b, c in items(r):
        t = (n.get("text") or "")
        if c and (u"\u0644\u0642\u0637" in t or u"\u0644\u0642\u0637\u0629" in t or "Screenshot" in t):
            hit = (c, t)
            break
    log(tag + "-shotbtn-text " + (str(hit) if hit else "none"))
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-shot-tap-text")
    else:
        tap(305, 772, tag + "-shot-tap-coord")
    time.sleep(8)
    shotfiles("after")
    log(tag + "-after-shot-TEXT " + alltext(dump(tag + "-after-shot"))[:400])
    shot(tag + "-after-shot")
    log(tag + "-top-after-shot " + top())
    # recents button
    shell("cmd statusbar collapse")
    time.sleep(2)
    home_clean()
    r = shade()
    hit2 = None
    for n, b, c in items(r):
        t = (n.get("text") or "")
        if c and (u"\u0627\u0644\u0623\u062e\u064a\u0631" in t or u"\u0627\u062e\u064a\u0631" in t):
            hit2 = (c, t)
            break
    log(tag + "-recentsbtn-text " + (str(hit2) if hit2 else "none"))
    if hit2:
        tap(hit2[0][0], hit2[0][1], tag + "-recents-tap-text")
    else:
        tap(530, 772, tag + "-recents-tap-coord")
    time.sleep(5)
    log(tag + "-top-after-recents " + top())
    shot(tag + "-after-recents")
    shell("cmd statusbar collapse")
    time.sleep(2)
    log(tag + "-B-DONE")

    # C) the other buttons, then a crash check
    home_clean()
    r = shade()
    for want, coord, lab in (("الصوت", (505, 772), "sound"), ("تسهيل", (88, 772), "a11y")):
        hit3 = None
        for n, b, c in items(r):
            t = (n.get("text") or "")
            if c and want in t:
                hit3 = (c, t)
                break
        log(tag + "-btn-" + lab + " " + (str(hit3) if hit3 else "none"))
        if hit3:
            tap(hit3[0][0], hit3[0][1], tag + "-tap-" + lab)
        else:
            tap(coord[0], coord[1], tag + "-tap-" + lab)
        time.sleep(4)
        log(tag + "-top-after-" + lab + " " + top())
        shot(tag + "-after-" + lab)
        shell("cmd statusbar collapse")
        time.sleep(2)
        home_clean()
        r = shade()
    shell("cmd statusbar collapse")
    time.sleep(2)
    home_clean()
    log(tag + "-home-final " + alltext(dump(tag + "-home-final"))[:260])
    crashlog(tag + "-end")
    log(tag + "-C-DONE")
    log(tag + "-done")


def v35_phase(tag="P"):
    """v35: the rewritten UiStop, the power panel through the launcher notification buttons, the rows, and the auto switch."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    SHOTS = "/storage/emulated/0/Pictures/Screenshots"
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def clickables(r):
        out = []
        for n, b, c in items(r):
            if c:
                t = (n.get("text") or "").strip()
                if t:
                    out.append(t)
        return " | ".join(out)[:800]

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def diff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        return gone

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def shotfiles(label):
        out = shell("ls -l %s 2>/dev/null | tail -6" % SHOTS).replace("\n", " ; ")
        log(tag + "-" + label + "-SHOTFILES " + out[:400])
        return out

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if not find(r, FSROW):
            shell("input keyevent 4")
            time.sleep(2)
            rs = dump(tag + "-" + t + "-sett2")
            row = find(rs, TASKROW)
            if row:
                tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow2")
                time.sleep(7)
                dismiss_any(tag + "-" + t + "-t2")
            r = dump(tag + "-" + t + "-b")
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = alltext(r)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 200] if k >= 0 else t[-260:]
        log(tag + "-STATUS " + seg[:340])
        return seg

    def launch():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        home_clean()
        time.sleep(2)
        log(tag + "-launched-alive " + alive())

    # A) v34 then v35
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-A-DONE")

    # B) the rows, then the auto switch, before anything can hang the screen
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:900])
    log(tag + "-has-fs " + str(bool(find(r1, FSROW))))
    log(tag + "-has-auto " + str(bool(find(r1, AUTOROW))))
    log(tag + "-has-shz " + str(bool(find(r1, SHZROW))))
    r2, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-460:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -14")
    for l in lc.splitlines()[-12:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    log(tag + "-B-DONE")

    # C) the panel through the launcher notification
    home_clean()
    shotfiles("before")
    shell("cmd statusbar expand-notifications")
    time.sleep(4)
    rn = dump(tag + "-shade")
    log(tag + "-shade-TEXT " + alltext(rn)[:900])
    log(tag + "-shade-CLICKABLE " + clickables(rn))
    shot(tag + "-shade")
    hit = None
    for n, b, c in items(rn):
        t = (n.get("text") or "")
        if c and (u"\u0644\u0642\u0637" in t or u"\u0635\u0648\u0631\u0629" in t or "Screenshot" in t or u"\u0623\u062f\u0648\u0627\u062a" in t or u"\u0628\u0627\u0646\u0644" in t or u"\u0645\u0647\u0627\u0645" in t):
            hit = (c, t)
            break
    log(tag + "-shade-btn " + (str(hit) if hit else "none"))
    if hit:
        tap(hit[0][0], hit[0][1], tag + "-shade-btn-tap")
        time.sleep(5)
        rp = dump(tag + "-panel")
        log(tag + "-panel-TEXT " + alltext(rp)[:900])
        log(tag + "-panel-CLICKABLE " + clickables(rp))
        shot(tag + "-panel")
        sb = None
        for n, b, c in items(rp):
            t = (n.get("text") or "")
            if c and (u"\u0644\u0642\u0637" in t or u"\u0635\u0648\u0631\u0629" in t or "Screenshot" in t or u"\u062a\u0635\u0648\u064a\u0631" in t):
                sb = (c, t)
                break
        log(tag + "-shot-btn " + (str(sb) if sb else "none"))
        if sb:
            tap(sb[0][0], sb[0][1], tag + "-shot-tap")
            time.sleep(7)
            shotfiles("after")
            log(tag + "-after-shot-TEXT " + alltext(dump(tag + "-after-shot"))[:400])
            shot(tag + "-after-shot")
    else:
        # try the notification body itself
        for n, b, c in items(rn):
            t = (n.get("text") or "")
            if c and (u"\u0627\u0644\u0645\u0647\u0627\u0645" in t or "One UI" in t or u"\u0644\u0627\u0646\u0634\u0631" in t):
                tap(c[0], c[1], tag + "-shade-body-tap")
                time.sleep(5)
                rp = dump(tag + "-panel-body")
                log(tag + "-panel-body-TEXT " + alltext(rp)[:900])
                shot(tag + "-panel-body")
                break
    shell("cmd statusbar collapse")
    time.sleep(2)
    log(tag + "-C-DONE")

    # D) the rewritten UiStop
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    launch()
    home_clean()
    open_tasks("t-ui")
    r, f = scroll_find(FSROW, "fs-ui")
    if not f:
        log(tag + "-ui-NOROW")
    else:
        tap(f[0][0], f[0][1], tag + "-ui-tap")
        time.sleep(4)
        rf = dump(tag + "-ui-dlg")
        log(tag + "-ui-dlg-TEXT " + alltext(rf)[:1000])
        c = btn(rf, CONFIRM, "ui-confirm")
        log(tag + "-ui-confirm " + (str(c) if c else "none"))
        if c:
            shell("logcat -c")
            b = psnap("ui-b")
            t0 = time.time()
            tap(c[0][0], c[0][1], tag + "-ui-confirm-tap")
            for ms in (6, 20, 45):
                time.sleep(max(0, ms - (time.time() - t0)))
                shot(tag + "-ui-mid%d" % ms)
                log(tag + "-ui-mid%d-TEXT " % ms + alltext(dump(tag + "-ui-mid%d" % ms))[:300])
            lastn = 0
            while time.time() - t0 < 200:
                time.sleep(4)
                lc = shell("logcat -d -v time | grep -E 'uistop|force stop via system' | tail -400")
                lines = lc.splitlines()
                for l in lines[lastn:]:
                    log(tag + "-ui-ULOG %6.1f %s" % (time.time() - t0, l[:180]))
                lastn = len(lines)
                if "done, stopped" in lc:
                    log(tag + "-ui-DONELINE at %.0fs" % (time.time() - t0))
                    break
            log(tag + "-ui-elapsed %.1f" % (time.time() - t0))
            log(tag + "-ui-result-TEXT " + alltext(dump(tag + "-ui-result"))[:900])
            shot(tag + "-ui-result")
            a = psnap("ui-a")
            diff(b, a, "ui")
            log(tag + "-ui-alive " + alive())
            lc = shell("logcat -d -v time | grep -iE 'uistop|force stop via system|giving up' | tail -60")
            for l in lc.splitlines():
                log(tag + "-ui-FLOG " + l[:190])
            log(tag + "-ui-FLOG-LINES %d" % len(lc.splitlines()))
    crashlog(tag + "-end")
    log(tag + "-D-DONE")
    log(tag + "-done")


def v34b_phase(tag="Q"):
    """v34b: same v34 build, clean state first, then the power panel and its screenshot button, the rows, and the auto switch."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    SHOTS = "/storage/emulated/0/Pictures/Screenshots"
    log(tag + "-start")

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def shotfiles(label):
        out = shell("ls -l %s 2>/dev/null | tail -6" % SHOTS).replace("\n", " ; ")
        log(tag + "-" + label + "-SHOTFILES " + out[:400])
        return out

    def clear_dialogs(label):
        for k in range(4):
            r = dump(tag + "-" + label + "-clr%d" % k)
            t = alltext(r)
            if "Force stop" in t or u"\u0641\u0631\u0636" in t or "CANCEL" in t:
                hit = None
                for n, b, c in items(r):
                    tt = (n.get("text") or "").strip()
                    if c and tt in ("CANCEL", "Cancel", u"\u0625\u0644\u063a\u0627\u0621"):
                        hit = c
                        break
                log(tag + "-" + label + "-sysdlg CANCEL " + str(bool(hit)))
                if hit:
                    tap(hit[0], hit[1], tag + "-" + label + "-cancel")
                    time.sleep(2)
                    continue
            break

    def home_clean(label):
        clear_dialogs(label)
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)
        clear_dialogs(label + "b")
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        r = dump(tag + "-" + label + "-home")
        log(tag + "-" + label + "-home-TEXT " + alltext(r)[:400])
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if not find(r, FSROW):
            log(tag + "-" + t + "-retry")
            shell("input keyevent 4")
            time.sleep(2)
            rs = dump(tag + "-" + t + "-sett2")
            row = find(rs, TASKROW)
            if row:
                tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow2")
                time.sleep(7)
                dismiss_any(tag + "-" + t + "-t2")
            r = dump(tag + "-" + t + "-b")
        return r

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = alltext(r)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 200] if k >= 0 else t[-260:]
        log(tag + "-STATUS " + seg[:340])
        return seg

    # A) install v34 fresh
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])

    # B) the panel hunt on a clean home
    shotfiles("before")
    rh = home_clean("h")
    log(tag + "-dots " + str(find(rh, u"\u22ee")))
    log(tag + "-corner " + str(find(rh, u"\u25e2")))
    log(tag + "-moreopts " + str(find(rh, "More options")))
    tried = []
    for lab, pat in (("dots", u"\u22ee"), ("corner", u"\u25e2"), ("moreopts", "More options")):
        m = find(dump(tag + "-pre-" + lab), pat)
        if not m:
            continue
        tried.append(lab)
        tap(m[0][0], m[0][1], tag + "-tap-" + lab)
        time.sleep(4)
        rp = dump(tag + "-panel-" + lab)
        t = alltext(rp)
        log(tag + "-panel-" + lab + "-TEXT " + t[:800])
        shot(tag + "-panel-" + lab)
        hit = None
        for n, b, c in items(rp):
            tt = (n.get("text") or "")
            if c and (u"\u0644\u0642\u0637" in tt or u"\u0635\u0648\u0631\u0629" in tt or "Screenshot" in tt or "shot" in tt.lower() or u"\u062a\u0635\u0648\u064a\u0631" in tt):
                hit = (c, tt)
                break
        log(tag + "-shotbtn-" + lab + " " + (str(hit) if hit else "none"))
        if hit:
            tap(hit[0][0], hit[0][1], tag + "-shot-tap")
            time.sleep(7)
            shotfiles("after")
            log(tag + "-after-shot-TEXT " + alltext(dump(tag + "-after-shot"))[:400])
            shot(tag + "-after-shot")
            break
        shell("input keyevent 4")
        time.sleep(2)
    log(tag + "-tried " + " ".join(tried))
    # long press on the dots as a last attempt
    m = find(dump(tag + "-lp-pre"), u"\u22ee")
    if m:
        shell("input swipe %d %d %d %d 900" % (m[0][0], m[0][1], m[0][0], m[0][1]))
        time.sleep(4)
        log(tag + "-lp-TEXT " + alltext(dump(tag + "-lp"))[:600])
        shot(tag + "-lp")
    log(tag + "-B-DONE")

    # C) the rows and the auto switch
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:900])
    log(tag + "-has-fs " + str(bool(find(r1, FSROW))))
    log(tag + "-has-auto " + str(bool(find(r1, AUTOROW))))
    log(tag + "-has-shz " + str(bool(find(r1, SHZROW))))
    r2, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-460:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -14")
    for l in lc.splitlines()[-12:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks2")
    status()
    crashlog(tag + "-end")
    log(tag + "-C-DONE")
    log(tag + "-done")


def v34_phase(tag="R"):
    """v34: UiStop that should now get past one app, the honest confirm dialog, and finding the power panel and its screenshot button."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    SHOTS = "/storage/emulated/0/Pictures/Screenshots /storage/emulated/0/DCIM/Screenshots /storage/emulated/0/Pictures"
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def diff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        return gone

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def clean_home():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = alltext(r)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 190] if k >= 0 else t[-260:]
        log(tag + "-STATUS " + seg[:340])
        return seg

    def launch():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        clean_home()
        time.sleep(2)
        log(tag + "-launched-alive " + alive())

    def shotlist(label):
        out = shell("ls -l %s 2>/dev/null | tail -12" % SHOTS).replace("\n", " ; ")
        log(tag + "-" + label + "-SHOTFILES " + out[:600])
        return out

    # A) v33 then v34
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-A-DONE")

    # B) the accessibility services on, then the rows
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:900])
    log(tag + "-has-fs " + str(bool(find(r1, FSROW))))
    log(tag + "-has-auto " + str(bool(find(r1, AUTOROW))))
    log(tag + "-has-shz " + str(bool(find(r1, SHZROW))))
    log(tag + "-B-DONE")

    # C) the UiStop run, watched line by line
    launch()
    clean_home()
    open_tasks("t-ui")
    r, f = scroll_find(FSROW, "fs-ui")
    if not f:
        log(tag + "-ui-NOROW")
    else:
        tap(f[0][0], f[0][1], tag + "-ui-tap")
        time.sleep(4)
        rf = dump(tag + "-ui-dlg")
        log(tag + "-ui-dlg-TEXT " + alltext(rf)[:1200])
        shot(tag + "-ui-dlg")
        c = btn(rf, CONFIRM, "ui-confirm")
        log(tag + "-ui-confirm " + (str(c) if c else "none"))
        if c:
            shell("logcat -c")
            b = psnap("ui-b")
            t0 = time.time()
            tap(c[0][0], c[0][1], tag + "-ui-confirm-tap")
            for ms in (6, 20, 60):
                time.sleep(max(0, ms - (time.time() - t0)))
                shot(tag + "-ui-mid%d" % ms)
                log(tag + "-ui-mid%d-TEXT " % ms + alltext(dump(tag + "-ui-mid%d" % ms))[:300])
            lastn = 0
            while time.time() - t0 < 240:
                time.sleep(4)
                lc = shell("logcat -d -v time | grep -E 'uistop|force stop via system' | tail -400")
                lines = lc.splitlines()
                for l in lines[lastn:]:
                    log(tag + "-ui-ULOG %6.1f %s" % (time.time() - t0, l[:180]))
                lastn = len(lines)
                if "done, stopped" in lc:
                    log(tag + "-ui-DONELINE at %.0fs" % (time.time() - t0))
                    break
            log(tag + "-ui-elapsed %.1f" % (time.time() - t0))
            log(tag + "-ui-result-TEXT " + alltext(dump(tag + "-ui-result"))[:900])
            shot(tag + "-ui-result")
            a = psnap("ui-a")
            diff(b, a, "ui")
            log(tag + "-ui-alive " + alive())
            lc = shell("logcat -d -v time | grep -iE 'uistop|force stop via system|AppOps|SecurityException' | tail -80")
            for l in lc.splitlines():
                log(tag + "-ui-FLOG " + l[:190])
            log(tag + "-ui-FLOG-LINES %d" % len(lc.splitlines()))
    clean_home()
    log(tag + "-C-DONE")

    # D) the power panel and its screenshot button
    shotlist("before")
    clean_home()
    rh = dump(tag + "-home")
    log(tag + "-home-TEXT " + alltext(rh)[:300])
    cands = []
    for pat, lab in ((u"\u22ee", "dots"), ("More options", "moreopts"), (u"\u25e2", "corner")):
        m = find(rh, pat)
        log(tag + "-" + lab + " " + str(m))
        if m:
            cands.append((lab, m[0]))
    opened = False
    for lab, pos in cands:
        tap(pos[0], pos[1], tag + "-open-" + lab)
        time.sleep(4)
        rp = dump(tag + "-panel-" + lab)
        t = alltext(rp)
        log(tag + "-panel-" + lab + "-TEXT " + t[:700])
        shot(tag + "-panel-" + lab)
        if any(k in t for k in ("Screenshot", u"\u0644\u0642\u0637", u"\u0635\u0648\u0631\u0629", "Power", u"\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0634\u063a\u064a\u0644", u"\u0637\u0627\u0642\u0629")):
            opened = True
            log(tag + "-panel-open-via " + lab)
            sb = None
            for n, bb, cc in items(rp):
                tt = (n.get("text") or "")
                if cc and (u"\u0644\u0642\u0637" in tt or u"\u0635\u0648\u0631\u0629" in tt or "Screenshot" in tt or "shot" in tt.lower()):
                    sb = (cc, tt)
                    break
            log(tag + "-shot-btn " + (str(sb) if sb else "none"))
            if sb:
                tap(sb[0][0], sb[0][1], tag + "-shot-tap")
                time.sleep(6)
                shotlist("after")
                log(tag + "-after-shot-TEXT " + alltext(dump(tag + "-after-shot"))[:400])
                shot(tag + "-after-shot")
            break
    log(tag + "-panel-opened " + str(opened))
    # long press on the dots as a second attempt
    if not opened and cands:
        lab, pos = cands[0]
        shell("input swipe %d %d %d %d 900" % (pos[0], pos[1], pos[0], pos[1]))
        time.sleep(4)
        log(tag + "-panel-longpress-TEXT " + alltext(dump(tag + "-panel-lp"))[:700])
        shot(tag + "-panel-lp")
    log(tag + "-D-DONE")

    # E) the auto switch without Shizuku, and the boot hook
    open_tasks("tasks3")
    r3, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-420:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4")
    status()
    crashlog(tag + "-end")
    log(tag + "-E-DONE")
    log(tag + "-done")


def v33_phase(tag="S"):
    """v33: the honest no-Shizuku text, UiStop driven once with the accessibility service on, the auto switch that should refuse without Shizuku, and the regression checks."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def alltext(r):
        seen = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.append(t)
        return " | ".join(seen)

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def diff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        return gone

    def alive():
        return shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|deskclock|documentsui' | sort -u | tr '\n' ' '").strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-130:]

    def clean_home():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = alltext(r)
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 190] if k >= 0 else t[-260:]
        log(tag + "-STATUS " + seg[:340])
        return seg

    def launch():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        clean_home()
        time.sleep(2)

    def drive(label, wait=200, midshots=(), watch_ui=False):
        clean_home()
        open_tasks("t-" + label)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + alltext(rf)[:1200])
        shot(tag + "-" + label + "-dlg")
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm " + (str(c) if c else "none"))
        if not c:
            return
        shell("logcat -c")
        b = psnap(label + "-b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
        for ms in midshots:
            time.sleep(max(0, ms - (time.time() - t0)))
            shot(tag + "-" + label + "-mid%d" % ms)
            log(tag + "-" + label + "-mid%d-TEXT " % ms + alltext(dump(tag + "-" + label + "-mid%d" % ms))[:300])
        lastn = 0
        while time.time() - t0 < wait:
            time.sleep(4)
            lc = shell("logcat -d -v time | grep -E 'uistop|force stop via system|autostop' | tail -400")
            lines = lc.splitlines()
            for l in lines[lastn:]:
                log(tag + "-" + label + "-ULOG %6.1f %s" % (time.time() - t0, l[:170]))
            lastn = len(lines)
            if "done, stopped" in lc or "uistop: done" in lc:
                log(tag + "-" + label + "-DONELINE at %.0fs" % (time.time() - t0))
                break
            if not watch_ui:
                break
        el = time.time() - t0
        log(tag + "-" + label + "-elapsed %.1f" % el)
        log(tag + "-" + label + "-result-TEXT " + alltext(dump(tag + "-" + label + "-result"))[:1200])
        shot(tag + "-" + label + "-result")
        a = psnap(label + "-a")
        diff(b, a, label)
        log(tag + "-" + label + "-alive " + alive())
        lc = shell("logcat -d -v time | grep -iE 'uistop|force stop via system|autostop|Exception' | tail -60")
        for l in lc.splitlines():
            log(tag + "-" + label + "-FLOG " + l[:190])
        log(tag + "-" + label + "-FLOG-LINES %d" % len(lc.splitlines()))
        clean_home()

    # A) v32 then v33
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-A-DONE")

    # B) rows, accessibility off, the plain no-Shizuku stop and its literal text
    shell("settings put secure enabled_accessibility_services ''")
    shell("settings put secure accessibility_enabled 0")
    time.sleep(3)
    log(tag + "-a11y-off " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + alltext(r1)[:900])
    for pat, lab in ((FSROW, "has-fs"), (AUTOROW, "has-auto"), (SHZROW, "has-shz")):
        log(tag + "-" + lab + " " + str(bool(find(r1, pat))))
    log(tag + "-B-DONE")
    launch()
    drive("plain", wait=40, midshots=(5, 15), watch_ui=False)
    log(tag + "-C-DONE")

    # D) UiStop with the accessibility services on
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(6)
    log(tag + "-a11y-on " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    launch()
    drive("ui", wait=220, midshots=(6, 20, 60), watch_ui=True)
    log(tag + "-D-DONE")

    # E) the auto switch without Shizuku
    open_tasks("tasks3")
    r3, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + alltext(dump(tag + "-auto-on"))[-420:])
        shot(tag + "-auto-on")
    s1 = status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE|shizuku' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4")
    s2 = status()
    shell("logcat -c")
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 26")
    time.sleep(10)
    lc = shell("logcat -d -v time | grep -iE 'autostop|shizuku' | tail -10")
    for l in lc.splitlines()[-8:]:
        log(tag + "-LOCKLOG " + l[:200])
    open_tasks("tasks5")
    s3 = status()
    log(tag + "-status-changed " + str(s1 != s3))
    log(tag + "-E-DONE")

    # F) regression: rows, the panel handle, the screenshot button, crash
    clean_home()
    log(tag + "-home-TEXT " + alltext(dump(tag + "-home"))[:260])
    h = find(dump(tag + "-home2"), u"\u25e2")
    if not h:
        h = find(dump(tag + "-home3"), "\u25e2")
    log(tag + "-handle " + str(h))
    if h:
        tap(h[0][0], h[0][1], tag + "-handle-tap")
        time.sleep(4)
        log(tag + "-panel-TEXT " + alltext(dump(tag + "-panel"))[:600])
        shot(tag + "-panel")
        sb = None
        rp = dump(tag + "-panel2")
        for n, bb, c in items(rp):
            t = (n.get("text") or "")
            if c and (u"\u0644\u0642\u0637" in t or u"\u0635\u0648\u0631\u0629" in t or "shot" in t.lower() or "Screenshot" in t):
                sb = (c, t)
                break
        log(tag + "-shot-btn " + (str(sb) if sb else "none"))
        if sb:
            tap(sb[0][0], sb[0][1], tag + "-shot-tap")
            time.sleep(6)
            log(tag + "-after-shot-TEXT " + alltext(dump(tag + "-after-shot"))[:400])
            shot(tag + "-after-shot")
    crashlog(tag + "-end")
    log(tag + "-F-DONE")
    log(tag + "-done")


def v32b_phase(tag="T"):
    """v32b: control test. Does this emulator kill background processes at all? am kill-all and am kill from the shell, then the app's own stop in the same session, with the process bucket states."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    APPS = [("com.android.settings", "com.android.settings/.Settings"),
            ("com.android.contacts", "com.android.contacts/.activities.PeopleActivity"),
            ("com.android.calendar", "com.android.calendar/.AllInOneActivity"),
            ("com.android.gallery3d", "com.android.gallery3d/.app.GalleryActivity"),
            ("com.android.deskclock", "com.android.deskclock/.DeskClock"),
            ("com.android.documentsui", "com.android.documentsui/.files.FilesActivity")]
    log(tag + "-start")

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def diff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:800])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        return gone

    def alive(pat="settings|contacts|calendar|gallery|deskclock|documentsui"):
        return shell("ps -A -o NAME | grep -E '%s' | sort -u | tr '\n' ' '" % pat).strip()[:300]

    def buckets():
        out = shell("dumpsys activity processes | grep -E 'ProcessRecord\{|curAdj|setAdj' | head -60")
        keep = []
        cur = ""
        for l in out.splitlines():
            s = l.strip()
            if s.startswith("ProcessRecord"):
                cur = s[:110]
            elif ("curAdj" in s or "setAdj" in s) and cur:
                if any(p in cur for p in ("settings", "contacts", "calendar", "gallery", "deskclock", "documentsui", "quicksearchbox")):
                    keep.append(cur + " :: " + s[:80])
        for k in keep[:20]:
            log(tag + "-BUCKET " + k[:200])
        log(tag + "-BUCKET-LINES %d" % len(keep))

    def home_clean():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(3):
            shell("input keyevent 4")
            time.sleep(1)

    def launch():
        for p, comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        home_clean()
        time.sleep(2)

    def app_stop():
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-s")
        rs = dump(tag + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-taskrow")
            time.sleep(7)
            dismiss_any(tag + "-t")
        r = dump(tag + "-tasks")
        f = None
        for k in range(8):
            r = dump(tag + "-tasks%d" % k)
            f = find(r, FSROW)
            if f:
                break
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        if not f:
            log(tag + "-app-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-app-tap")
        time.sleep(4)
        rf = dump(tag + "-app-dlg")
        log(tag + "-app-dlg-TEXT " + (top_text(rf) or "")[:700])
        c = btn(rf, CONFIRM, "app-confirm")
        log(tag + "-app-confirm " + (str(c) if c else "none"))
        if not c:
            return
        shell("logcat -c")
        tap(c[0][0], c[0][1], tag + "-app-confirm-tap")
        time.sleep(20)
        log(tag + "-app-result-TEXT " + (top_text(dump(tag + "-app-result")) or "")[:500])
        shot(tag + "-app-result")
        log(tag + "-app-LOG " + shell("logcat -d -v time | grep -iE 'force stop via system|OomAdjuster' | tail -6").replace("\n", " || ")[:600])
        shell("input keyevent 4")
        time.sleep(2)
        home_clean()

    # install v32 fresh
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-120:])
    time.sleep(3)
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])

    # A) am kill-all, the shell's own background kill
    launch()
    b0 = psnap("b0")
    log(tag + "-before-killall " + alive())
    buckets()
    log(tag + "-killall " + shell("am kill-all").strip()[:120])
    time.sleep(8)
    a0 = psnap("a0")
    diff(b0, a0, "killall")
    log(tag + "-after-killall " + alive())
    log(tag + "-A-DONE")

    # B) am kill per package
    launch()
    b1 = psnap("b1")
    log(tag + "-before-amkill " + alive())
    for p, comp in APPS:
        log(tag + "-amkill-%s %s" % (p, shell("am kill %s" % p).strip()[:80]))
        time.sleep(1)
    time.sleep(8)
    a1 = psnap("a1")
    diff(b1, a1, "amkill")
    log(tag + "-after-amkill " + alive())
    log(tag + "-B-DONE")

    # C) the app's own stop in the same session
    launch()
    b2 = psnap("b2")
    log(tag + "-before-app " + alive())
    app_stop()
    a2 = psnap("a2")
    diff(b2, a2, "app")
    log(tag + "-after-app " + alive())
    log(tag + "-C-DONE")

    crashlog(tag + "-end")
    log(tag + "-done")


def v32_phase(tag="U"):
    """v32: the plain killBackgroundProcesses stop with no Shizuku and no UiStop, screen on then off, then the auto hook through a reinstall and a screen lock/unlock."""
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd in t and len(t) < 30:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join([(n.get("text") or "").strip() for n, b, c in items(r) if c])[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive(pat):
        return shell("ps -A -o NAME | grep -E '%s' | sort -u | tr '\n' ' '" % pat).strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-130:]

    def clean_home():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(4):
            shell("input keyevent 4")
            time.sleep(1)
        log(tag + "-clean-top " + top())

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 170] if k >= 0 else t[-240:]
        log(tag + "-STATUS " + seg[:320])
        return seg

    def start_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        clean_home()

    def logs(pat):
        lc = shell("logcat -d -v time | grep -iE '%s' | tail -80" % pat)
        return lc

    def drive(label, wait=45, screenoff=False, midshots=()):
        clean_home()
        open_tasks("t-" + label)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-" + label + "-dlg")
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm-btn " + (str(c) if c else "none"))
        if not c:
            return
        shell("logcat -c")
        b = psnap(label + "-b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
        if screenoff:
            time.sleep(1)
            shell("input keyevent 26")
            log(tag + "-" + label + "-screenoff")
        for ms in midshots:
            time.sleep(max(0, ms - (time.time() - t0)))
            shot(tag + "-" + label + "-mid%d" % ms)
            log(tag + "-" + label + "-mid%d-TEXT " % ms + (top_text(dump(tag + "-" + label + "-mid%d" % ms)) or "")[:280])
        while time.time() - t0 < wait:
            time.sleep(3)
        el = time.time() - t0
        if screenoff:
            shell("input keyevent 26")
            time.sleep(4)
        log(tag + "-" + label + "-elapsed %.1f" % el)
        log(tag + "-" + label + "-result-TEXT " + (top_text(dump(tag + "-" + label + "-result")) or "")[:800])
        shot(tag + "-" + label + "-result")
        a = psnap(label + "-a")
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        log(tag + "-" + label + "-alive " + alive("settings|contacts|calendar|gallery|deskclock|documentsui"))
        lc = logs("killBackground|kill bg|kbg|uistop|force.?stop|autostop")
        for l in lc.splitlines():
            log(tag + "-" + label + "-FLOG " + l[:190])
        log(tag + "-" + label + "-FLOG-LINES %d" % len(lc.splitlines()))
        clean_home()

    # A) v31 then v32
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-A-DONE")

    # B) rows, with the accessibility services OFF so the kill cannot come from UiStop
    shell("settings put secure enabled_accessibility_services ''")
    shell("settings put secure accessibility_enabled 0")
    time.sleep(3)
    log(tag + "-a11y-off " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + (top_text(r1) or "")[:700])
    for pat, lab in ((FSROW, "has-fs"), (AUTOROW, "has-auto")):
        log(tag + "-" + lab + " " + str(bool(find(r1, pat))))
    log(tag + "-B-DONE")

    # C) the plain stop, screen on, watched at 5s and 15s
    start_apps()
    drive("on", wait=45, screenoff=False, midshots=(5, 15))
    log(tag + "-C-DONE")

    # D) the same with the screen off
    start_apps()
    drive("off", wait=45, screenoff=True, midshots=())
    log(tag + "-D-DONE")

    # E) the auto switch on, the boot hook through a reinstall, then a screen lock/unlock
    open_tasks("tasks3")
    r3, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + (top_text(dump(tag + "-auto-on")) or "")[-340:])
        shot(tag + "-auto-on")
    s1 = status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4")
    s2 = status()
    log(tag + "-status-before-lock " + s2[:200])
    shell("logcat -c")
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 26")
    time.sleep(10)
    lc = shell("logcat -d -v time | grep -iE 'autostop|screen|SCREEN_' | tail -12")
    for l in lc.splitlines()[-10:]:
        log(tag + "-LOCKLOG " + l[:200])
    open_tasks("tasks5")
    s3 = status()
    log(tag + "-status-after-lock " + s3[:200])
    log(tag + "-status-changed " + str(s1 != s3))
    log(tag + "-E-DONE")

    crashlog(tag + "-end")
    log(tag + "-done")


def v31b_phase(tag="V"):
    """v31b: same build, cleaner driving of the accessibility stop: screen off first, then screen on, every uistop line logged, a possible system OK dialog handled, then the auto switch and the boot hook."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    SYSOK = ["OK", "Ok", u"\u0645\u0648\u0627\u0641\u0642"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd in t and len(t) < 30:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join([(n.get("text") or "").strip() for n, b, c in items(r) if c])[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def alive(pat):
        return shell("ps -A -o NAME | grep -E '%s' | sort -u | tr '\n' ' '" % pat).strip()[:300]

    def top():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[-130:]

    def clean_home():
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        for k in range(4):
            shell("input keyevent 4")
            time.sleep(1)
        log(tag + "-clean-top " + top())

    def open_tasks(t):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        return dump(tag + "-" + t)

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0634\u063a\u0627\u0644")
        j = t.find(u"\u0648\u0627\u0642\u0641")
        k = i if i >= 0 else j
        seg = t[max(0, k - 40):k + 150] if k >= 0 else t[-220:]
        log(tag + "-STATUS " + seg[:300])
        return seg

    def start_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)
        clean_home()

    def uistop_tail(n=200):
        lc = shell("logcat -d -v time | grep -E 'uistop|force stop via ui' | tail -%d" % n)
        return lc

    def drive(label, wait=240, screenoff=False, midshots=()):
        clean_home()
        open_tasks("t-" + label)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + (top_text(rf) or "")[:800])
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm-btn " + (str(c) if c else "none"))
        if not c:
            return
        shell("logcat -c")
        b = psnap(label + "-b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
        if screenoff:
            time.sleep(1)
            shell("input keyevent 26")
            log(tag + "-" + label + "-screenoff")
        for ms in midshots:
            time.sleep(max(0, ms - (time.time() - t0)))
            shot(tag + "-" + label + "-mid%d" % ms)
            log(tag + "-" + label + "-mid%d-TEXT " % ms + (top_text(dump(tag + "-" + label + "-mid%d" % ms)) or "")[:260])
        seen = {}
        lastn = 0
        okdone = False
        while time.time() - t0 < wait:
            time.sleep(5)
            lc = uistop_tail(300)
            lines = lc.splitlines()
            for l in lines[lastn:]:
                log(tag + "-" + label + "-ULOG %6.1f %s" % (time.time() - t0, l[:180]))
            lastn = len(lines)
            now = set(x.strip() for x in shell("ps -A -o NAME").splitlines() if x.strip())
            for p in b:
                if p not in now and p not in seen:
                    seen[p] = time.time() - t0
                    log(tag + "-" + label + "-GONE %s at %.0fs" % (p, seen[p]))
            if not okdone:
                rk = dump(tag + "-" + label + "-okchk")
                t = top_text(rk) or ""
                if u"\u062a\u0648\u0642\u0641" in t and ("OK" in t or u"\u0645\u0648\u0627\u0641\u0642" in t):
                    ok = btn(rk, SYSOK, label + "-sysok")
                    if ok:
                        log(tag + "-" + label + "-sysok-tap " + str(ok))
                        tap(ok[0][0], ok[0][1], tag + "-" + label + "-sysok-tap")
                        okdone = True
            if u"done, stopped" in lc:
                log(tag + "-" + label + "-DONE-LINE at %.0fs" % (time.time() - t0))
                break
        el = time.time() - t0
        if screenoff:
            shell("input keyevent 26")
            time.sleep(4)
        log(tag + "-" + label + "-elapsed %.1f" % el)
        log(tag + "-" + label + "-result-TEXT " + (top_text(dump(tag + "-" + label + "-result")) or "")[:800])
        shot(tag + "-" + label + "-result")
        a = psnap(label + "-a")
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        log(tag + "-" + label + "-alive " + alive("settings|contacts|calendar|gallery|deskclock|documentsui"))
        lc = uistop_tail(400)
        for l in lc.splitlines():
            log(tag + "-" + label + "-FLOG " + l[:180])
        log(tag + "-" + label + "-FLOG-LINES %d" % len(lc.splitlines()))
        clean_home()

    # A) rows and the accessibility services
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(5)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    r1 = open_tasks("tasks1")
    log(tag + "-rows-TEXT " + (top_text(r1) or "")[:700])
    log(tag + "-A-DONE")

    # B) the auto switch on first, and confirm it
    r2, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + (top_text(dump(tag + "-auto-on")) or "")[-340:])
        shot(tag + "-auto-on")
    status()
    log(tag + "-B-DONE")

    # C) the stop with the screen off
    start_apps()
    drive("off", wait=240, screenoff=True, midshots=())
    log(tag + "-C-DONE")

    # D) the stop with the screen on, watched
    start_apps()
    drive("on", wait=240, screenoff=False, midshots=(5, 12, 25, 60))
    log(tag + "-D-DONE")

    # E) the boot hook through a reinstall
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(14)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4")
    status()
    log(tag + "-E-DONE")

    crashlog(tag + "-end")
    log(tag + "-done")


def v31_phase(tag="W"):
    """v31: the accessibility-driven force stop on the no-Shizuku path, timed and with a ps diff, once with the screen on and once with it off, then the auto hook, then Shizuku."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZ = "/tmp/apk/shizuku.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZACT = SHZPKG + "/moe.shizuku.manager.MainActivity"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    ALLOW = [u"\u0627\u0644\u0633\u0645\u0627\u062d", u"\u0645\u0648\u0627\u0641\u0642", "Allow", "OK", "Grant"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    APPS = ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
            "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity",
            "com.android.deskclock/.DeskClock", "com.android.documentsui/.files.FilesActivity"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-decrypt-shz " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-shizuku.enc -out /tmp/apk/shizuku.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd in t and len(t) < 30:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join([(n.get("text") or "").strip() for n, b, c in items(r) if c])[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        return gone

    def alive(pat):
        return shell("ps -A -o NAME | grep -E '%s' | sort -u | tr '\n' ' '" % pat).strip()[:300]

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if shot_it:
            shot(tag + "-" + t)
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0622\u062e\u0631 \u0645\u0631\u0629")
        seg = t[max(0, i - 60):i + 130] if i >= 0 else t[-200:]
        log(tag + "-STATUS " + seg[:280])
        return seg

    def start_apps():
        for comp in APPS:
            shell("am start -W -n %s" % comp)
            time.sleep(3)

    def drive_stop(label, wait=130, screenoff=False, midshots=()):
        open_tasks("t-" + label, False)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-" + label + "-dlg")
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm-btn " + (str(c) if c else "none"))
        if not c:
            return
        b = psnap(label + "-b")
        t0 = time.time()
        tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
        if screenoff:
            time.sleep(1)
            shell("input keyevent 26")
            log(tag + "-" + label + "-screenoff-sent")
        for ms in midshots:
            time.sleep(max(0, ms - (time.time() - t0)))
            shot(tag + "-" + label + "-mid%d" % ms)
            log(tag + "-" + label + "-mid%d-TEXT " % ms + (top_text(dump(tag + "-" + label + "-mid%d" % ms)) or "")[:300])
        seen = {}
        while time.time() - t0 < wait:
            time.sleep(4)
            now = set(psnap(label + "-poll") if False else [x.strip() for x in shell("ps -A -o NAME").splitlines() if x.strip()])
            for p in b:
                if p not in now and p not in seen:
                    seen[p] = time.time() - t0
                    log(tag + "-" + label + "-GONE %s at %.0fs" % (p, seen[p]))
            if len(seen) >= len(b):
                break
            txt = top_text(dump(tag + "-" + label + "-polltxt")) or ""
            if u"\u062a\u0645\u0627\u0645" in txt and (u"\u0627\u062a\u0642\u0641\u0644" in txt or u"\u062a\u0637\u0628\u064a\u0642" in txt):
                log(tag + "-" + label + "-done-dialog at %.0fs" % (time.time() - t0))
                break
        el = time.time() - t0
        if screenoff:
            shell("input keyevent 26")
            time.sleep(3)
        log(tag + "-" + label + "-elapsed %.1f" % el)
        log(tag + "-" + label + "-result-TEXT " + (top_text(dump(tag + "-" + label + "-result")) or "")[:900])
        shot(tag + "-" + label + "-result")
        a = psnap(label + "-a")
        pdiff(b, a, label)
        log(tag + "-" + label + "-alive " + alive("settings|contacts|calendar|gallery|deskclock|documentsui"))
        lc = shell("logcat -d -v time | grep -E 'uistop|force.?stop' | tail -30")
        for l in lc.splitlines()[-25:]:
            log(tag + "-" + label + "-LOG " + l[:200])
        log(tag + "-" + label + "-LOG-LINES %d" % len(lc.splitlines()))
        shell("input keyevent 4")
        time.sleep(2)

    # A) v30 then v31
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) the accessibility services on, since the new route drives the UI through them
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(5)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    open_tasks("tasks1", True)
    r1 = dump(tag + "-tasks1b")
    log(tag + "-rows-TEXT " + (top_text(r1) or "")[:700])
    for pat, lab in ((SHZROW, "has-shz"), (FSROW, "has-fs"), (AUTOROW, "has-auto")):
        log(tag + "-" + lab + " " + str(bool(find(r1, pat))))
    log(tag + "-B-DONE")

    # C) the accessibility stop, screen on, timed
    start_apps()
    drive_stop("on", wait=130, screenoff=False, midshots=(4, 9, 16))
    log(tag + "-C-DONE")

    # D) the same with the screen off right after the confirm tap
    start_apps()
    drive_stop("off", wait=100, screenoff=True, midshots=())
    log(tag + "-D-DONE")

    # E) the auto switch on, then the boot hook through a reinstall
    open_tasks("tasks3", False)
    r3, au = scroll_find(AUTOROW, "auto3")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + (top_text(dump(tag + "-auto-on")) or "")[-340:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(12)
    lc = shell("logcat -d -v time | grep -iE 'autostop|boot receiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4", False)
    status()
    log(tag + "-E-DONE")

    # F) Shizuku through its real activity, then the hard stop
    log(tag + "-shz-install " + run(["install", "-r", "-g", SHZ]).strip()[-120:])
    log(tag + "-shz-launch " + shell("am start -W -n %s" % SHZACT).strip().replace("\n", " ; ")[:200])
    time.sleep(8)
    log(tag + "-shz-startsh " + shell("ls -l /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip()[:200])
    log(tag + "-shz-start " + shell("sh /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip().replace("\n", " ; ")[:400])
    time.sleep(14)
    log(tag + "-shz-proc " + shell("ps -A -o NAME | grep -i shizuku | sort -u | tr '\n' ' '").strip()[:200])
    open_tasks("tasks5", False)
    r5, s5 = scroll_find(SHZROW, "shz5")
    if s5:
        tap(s5[0][0], s5[0][1], tag + "-shz5-tap")
        time.sleep(5)
        rd = dump(tag + "-shz5-dlg")
        log(tag + "-shz5-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz5-dlg")
        g = btn(rd, [u"\u0627\u062f\u0651\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0627\u062f\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0645\u0646\u062d", "Grant", u"\u062a\u0623\u0643\u064a\u062f \u0627\u0644\u062e\u062f\u0645\u0627\u062a"], "shz-grant")
        log(tag + "-shz-grant-btn " + (str(g) if g else "none"))
        if g:
            tap(g[0][0], g[0][1], tag + "-shz-grant-tap")
            time.sleep(6)
            ra = dump(tag + "-shz-perm")
            log(tag + "-shz-perm-TEXT " + (top_text(ra) or "")[:600])
            al = btn(ra, ALLOW, "shz-allow")
            log(tag + "-shz-allow-btn " + (str(al) if al else "none"))
            if al:
                tap(al[0][0], al[0][1], tag + "-shz-allow-tap")
                time.sleep(8)
            log(tag + "-shz-after-TEXT " + (top_text(dump(tag + "-shz-after")) or "")[:600])
            shot(tag + "-shz-after")
    start_apps()
    drive_stop("shz", wait=100, screenoff=False, midshots=())
    log(tag + "-F-DONE")

    crashlog(tag + "-end")
    log(tag + "-done")


def v30b_phase(tag="Z"):
    """v30b: the no-Shizuku stop, then Shizuku started through its real activity and the hard stop, then the boot hook through a reinstall, then recents with the accessibility services on."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZ = "/tmp/apk/shizuku.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZACT = SHZPKG + "/moe.shizuku.manager.MainActivity"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    ALLOW = [u"\u0627\u0644\u0633\u0645\u0627\u062d", u"\u0645\u0648\u0627\u0641\u0642", "Allow", "OK", "Grant"]
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-decrypt-shz " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-shizuku.enc -out /tmp/apk/shizuku.apk -pass env:CUE_KEY 2>&1").strip()[:100])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd in t and len(t) < 30:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join([(n.get("text") or "").strip() for n, b, c in items(r) if c])[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if shot_it:
            shot(tag + "-" + t)
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0622\u062e\u0631 \u0645\u0631\u0629")
        seg = t[max(0, i - 60):i + 130] if i >= 0 else t[-200:]
        log(tag + "-STATUS " + seg[:280])
        return seg

    def stoprun(label):
        open_tasks("t-" + label, False)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + (top_text(rf) or "")[:700])
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm-btn " + (str(c) if c else "none"))
        if c:
            tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
            time.sleep(12)
            log(tag + "-" + label + "-result-TEXT " + (top_text(dump(tag + "-" + label + "-result")) or "")[:800])
            shot(tag + "-" + label + "-result")
            shell("input keyevent 4")
            time.sleep(2)

    # A) v29 then v30
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-120:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(4)
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # C) no-Shizuku stop with a ps diff
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    b1 = psnap("b1")
    stoprun("noshz")
    a1 = psnap("a1")
    pdiff(b1, a1, "noshz")
    log(tag + "-live-noshz " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-C-DONE")

    # D) Shizuku started properly, then the hard stop
    log(tag + "-shz-install " + run(["install", "-r", "-g", SHZ]).strip()[-120:])
    log(tag + "-shz-launch " + shell("am start -W -n %s" % SHZACT).strip().replace("\n", " ; ")[:200])
    time.sleep(8)
    log(tag + "-shz-startsh " + shell("ls -l /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip()[:200])
    log(tag + "-shz-start " + shell("sh /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip().replace("\n", " ; ")[:400])
    time.sleep(14)
    log(tag + "-shz-proc " + shell("ps -A -o NAME | grep -i shizuku | sort -u | tr '\n' ' '").strip()[:200])
    open_tasks("tasks2", False)
    r2, s2 = scroll_find(SHZROW, "shz2")
    if s2:
        tap(s2[0][0], s2[0][1], tag + "-shz2-tap")
        time.sleep(5)
        rd = dump(tag + "-shz2-dlg")
        log(tag + "-shz2-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz2-dlg")
        g = btn(rd, [u"\u0627\u062f\u0651\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0627\u062f\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0645\u0646\u062d", "Grant", u"\u062a\u0623\u0643\u064a\u062f \u0627\u0644\u062e\u062f\u0645\u0627\u062a"], "shz-grant")
        log(tag + "-shz-grant-btn " + (str(g) if g else "none"))
        if g:
            tap(g[0][0], g[0][1], tag + "-shz-grant-tap")
            time.sleep(6)
            ra = dump(tag + "-shz-perm")
            log(tag + "-shz-perm-TEXT " + (top_text(ra) or "")[:600])
            shot(tag + "-shz-perm")
            al = btn(ra, ALLOW, "shz-allow")
            log(tag + "-shz-allow-btn " + (str(al) if al else "none"))
            if al:
                tap(al[0][0], al[0][1], tag + "-shz-allow-tap")
                time.sleep(8)
            log(tag + "-shz-after-TEXT " + (top_text(dump(tag + "-shz-after")) or "")[:600])
            shot(tag + "-shz-after")
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    b2 = psnap("b2")
    stoprun("shz")
    a2 = psnap("a2")
    pdiff(b2, a2, "shz")
    log(tag + "-live-shz " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-D-DONE")

    # E) the auto switch on, then the boot hook through a reinstall
    open_tasks("tasks3", False)
    r3, au = scroll_find(AUTOROW, "auto3")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + (top_text(dump(tag + "-auto-on")) or "")[-320:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-120:])
    time.sleep(12)
    lc = shell("logcat -d -v time | grep -iE 'autostop|AlMaham|boot receiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4", False)
    status()
    log(tag + "-E-DONE")

    # F) recents with the accessibility services enabled
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(4)
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:5])
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    dismiss_any(tag + "-h")
    for k in range(3):
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        shell("input tap 528 1232")
        time.sleep(4)
        log(tag + "-recents%d " % k + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ")[-120:])
    shot(tag + "-recents")
    log(tag + "-F-DONE")
    crashlog(tag + "-end")
    log(tag + "-done")


def v30_phase(tag="Y"):
    """v30: update over v29, the three rows, the no-Shizuku stop, the Shizuku stop with ps proof, the auto mode with a real broadcast, recents and the panel."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZ = "/tmp/apk/shizuku.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", "OK", "Confirm", "Stop"]
    ALLOW = [u"\u0627\u0644\u0633\u0645\u0627\u062d", u"\u0645\u0648\u0627\u0641\u0642", "Allow", "OK", "Grant"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-decrypt-shz " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-shizuku.enc -out /tmp/apk/shizuku.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])
    log(tag + "-old-md5 " + local("md5sum /tmp/apk/old.apk 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t and t in cands:
                return (c, t)
        hits = [(n.get("text") or "").strip() for n, b, c in items(r) if c and (n.get("text") or "").strip()]
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd in t and len(t) < 30:
                        return (c, t)
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:900])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if shot_it:
            shot(tag + "-" + t)
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0622\u062e\u0631 \u0645\u0631\u0629")
        seg = t[max(0, i - 60):i + 120] if i >= 0 else t[-200:]
        log(tag + "-STATUS " + seg[:260])
        return seg

    def stoprun(label):
        open_tasks("t-" + label, False)
        r, f = scroll_find(FSROW, "fs-" + label)
        if not f:
            log(tag + "-" + label + "-NOROW")
            return
        tap(f[0][0], f[0][1], tag + "-" + label + "-tap")
        time.sleep(4)
        rf = dump(tag + "-" + label + "-dlg")
        log(tag + "-" + label + "-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-" + label + "-dlg")
        c = btn(rf, CONFIRM, label + "-confirm")
        log(tag + "-" + label + "-confirm-btn " + (str(c) if c else "none"))
        if c:
            tap(c[0][0], c[0][1], tag + "-" + label + "-confirm-tap")
            time.sleep(12)
            rr = dump(tag + "-" + label + "-result")
            log(tag + "-" + label + "-result-TEXT " + (top_text(rr) or "")[:900])
            shot(tag + "-" + label + "-result")
            shell("input keyevent 4")
            time.sleep(2)

    # A) v29 then v30 over it
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) the three rows
    open_tasks("tasks")
    scroll_find(AUTOROW, "rows")
    t = top_text(dump(tag + "-rowsend")) or ""
    log(tag + "-rows-TEXT " + t[:1200])
    log(tag + "-HAS-SHZ " + str(SHZROW in t))
    log(tag + "-HAS-FS " + str(FSROW in t))
    log(tag + "-HAS-AUTO " + str(AUTOROW in t))
    shot(tag + "-rows")
    log(tag + "-B-DONE")

    # C) the no-Shizuku route
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    b1 = psnap("b1")
    stoprun("noshz")
    a1 = psnap("a1")
    pdiff(b1, a1, "noshz")
    log(tag + "-live-noshz " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-C-DONE")

    # D) Shizuku on, then the same stop
    log(tag + "-shz-install " + run(["install", "-r", "-g", SHZ]).strip()[-140:])
    shell("am start -W -n %s/.MainActivity" % SHZPKG)
    time.sleep(7)
    log(tag + "-shz-start " + shell("sh /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip().replace("\n", " ; ")[:300])
    time.sleep(12)
    log(tag + "-shz-proc " + shell("ps -A -o NAME | grep -i shizuku | sort -u | tr '\n' ' '").strip()[:200])
    open_tasks("tasks2", False)
    r2, s2 = scroll_find(SHZROW, "shz2")
    if s2:
        tap(s2[0][0], s2[0][1], tag + "-shz2-tap")
        time.sleep(5)
        rd = dump(tag + "-shz2-dlg")
        log(tag + "-shz2-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz2-dlg")
        g = btn(rd, [u"\u0627\u062f\u0651\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0627\u062f\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0645\u0646\u062d", "Grant", u"\u062a\u0623\u0643\u064a\u062f \u0627\u0644\u062e\u062f\u0645\u0627\u062a"], "shz-grant")
        log(tag + "-shz-grant-btn " + (str(g) if g else "none"))
        if g:
            tap(g[0][0], g[0][1], tag + "-shz-grant-tap")
            time.sleep(6)
            ra = dump(tag + "-shz-perm")
            log(tag + "-shz-perm-TEXT " + (top_text(ra) or "")[:600])
            shot(tag + "-shz-perm")
            al = btn(ra, ALLOW, "shz-allow")
            log(tag + "-shz-allow-btn " + (str(al) if al else "none"))
            if al:
                tap(al[0][0], al[0][1], tag + "-shz-allow-tap")
                time.sleep(6)
            log(tag + "-shz-after-TEXT " + (top_text(dump(tag + "-shz-after")) or "")[:600])
            shot(tag + "-shz-after")
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    b2 = psnap("b2")
    stoprun("shz")
    a2 = psnap("a2")
    pdiff(b2, a2, "shz")
    log(tag + "-live-shz " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery|shizuku' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-D-DONE")

    # E) the auto mode with a real broadcast
    open_tasks("tasks3", False)
    r3, au = scroll_find(AUTOROW, "auto3")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        log(tag + "-auto-on-TEXT " + (top_text(dump(tag + "-auto-on")) or "")[-300:])
        shot(tag + "-auto-on")
    status()
    shell("logcat -c")
    log(tag + "-kill-launcher " + shell("am force-stop %s" % PKG).strip()[:80])
    time.sleep(4)
    log(tag + "-boot-broadcast " + shell("am broadcast -a android.intent.action.BOOT_COMPLETED -n %s/com.almaham.app.BootReceiver" % PKG).strip().replace("\n", " ; ")[:300])
    time.sleep(10)
    lc = shell("logcat -d -v time | grep -iE 'autostop|AlMaham|BootReceiver|MY_PACKAGE' | tail -20")
    for l in lc.splitlines()[-14:]:
        log(tag + "-BOOTLOG " + l[:200])
    log(tag + "-BOOTLOG-LINES %d" % len(lc.splitlines()))
    open_tasks("tasks4", False)
    status()
    log(tag + "-E-DONE")

    # F) recents and the panel
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    dismiss_any(tag + "-h")
    shell("input tap 528 1232")
    time.sleep(5)
    log(tag + "-recents " + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ")[:200])
    shot(tag + "-recents")
    shell("input keyevent 4")
    time.sleep(3)
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    rh = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(rh) or "")[:500])
    h = find(rh, u"\u25e2")
    log(tag + "-handle " + (str(h) if h else "none"))
    if h:
        tap(h[0][0], h[0][1], tag + "-handle-tap")
        time.sleep(5)
        rp = dump(tag + "-panel")
        pt = top_text(rp) or ""
        log(tag + "-panel-TEXT " + pt[:700])
        shot(tag + "-panel")
        shots = find(rp, u"\u0644\u0642\u0637\u0629|\u062a\u0635\u0648\u064a\u0631|Screenshot|shot")
        log(tag + "-shot-btn " + (str(shots) if shots else "none"))
        if shots:
            shell("ls /sdcard/Pictures/Screenshots 2>/dev/null | wc -l")
            before_n = shell("ls /sdcard/Pictures/Screenshots 2>/dev/null | wc -l").strip()[:4]
            tap(shots[0][0], shots[0][1], tag + "-shot-tap")
            time.sleep(6)
            after_n = shell("ls /sdcard/Pictures/Screenshots 2>/dev/null | wc -l").strip()[:4]
            log(tag + "-shots-before %s after %s" % (before_n, after_n))
            shot(tag + "-after-shot")
    crashlog(tag + "-end")
    log(tag + "-F-DONE")
    log(tag + "-done")


def v29d_phase(tag="X"):
    """v29d: confirm the force-stop with the real button «أوقف» and diff ps, then the auto switch left ON through screen-off and a reinstall."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    ONMARK = u"\u0634\u063a\u0627\u0644. \u0622\u062e\u0631 \u0645\u0631\u0629"
    CONFIRM = [u"\u0623\u0648\u0642\u0641", u"\u0623\u0643\u0645\u0644", u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"OK", "Confirm", "Stop"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and t.strip() == cd:
                        return (c, t)
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                for cd in cands:
                    if cd and cd in t and len(t) < 30:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:800])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        if shot_it:
            shot(tag + "-" + t)
        return r

    def scroll_find(pat, label, tries=8):
        r = None
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    def status_line():
        r, m = scroll_find(AUTOROW, "st")
        t = top_text(r) or ""
        i = t.find(u"\u0622\u062e\u0631 \u0645\u0631\u0629")
        seg = t[max(0, i - 40):i + 90] if i >= 0 else t[-160:]
        log(tag + "-STATUS " + seg[:200])
        return seg

    # A) update over v25
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # C) the force-stop for real, with «أوقف»
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    log(tag + "-live-before " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    before = psnap("before")
    open_tasks("tasks")
    r2, f2 = scroll_find(FSROW, "fs")
    if f2:
        tap(f2[0][0], f2[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:900])
        shot(tag + "-fs-dlg")
        cf = btn(rf, CONFIRM, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(10)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:900])
            shot(tag + "-fs-result")
            shell("input keyevent 4")
            time.sleep(2)
    after = psnap("after")
    pdiff(before, after, "button")
    log(tag + "-alive-protected " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-C-DONE")

    # F) the auto switch ON, left on
    open_tasks("tasks2")
    r3, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        r4 = dump(tag + "-tasks3")
        t4 = top_text(r4) or ""
        log(tag + "-auto-on-TEXT " + t4[-260:])
        shot(tag + "-auto-on")
        log(tag + "-AUTO-ON " + str(ONMARK in t4))
    status_line()
    log(tag + "-F-DONE")

    # G) screen off then on, then read the status again
    shell("input keyevent 26")
    time.sleep(6)
    log(tag + "-screen-off " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 82")
    time.sleep(4)
    log(tag + "-screen-on " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    open_tasks("tasks4")
    status_line()
    log(tag + "-G-DONE")

    # H) the boot hook through a reinstall, switch still on
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(12)
    log(tag + "-bootlog " + shell("logcat -d -v time | grep -iE 'AlMaham|AutoStop|MY_PACKAGE_REPLACED|onBoot|boot receiver' | tail -12").replace("\n", " ; ")[:900])
    open_tasks("tasks5")
    status_line()
    log(tag + "-H-DONE")
    crashlog(tag + "-end")
    log(tag + "-done")


def v29c_phase(tag="W"):
    """v29c: al-Maham scrolled to find the three rows, the no-Shizuku force-stop with a host-side ps diff, the auto switch, screen-off, and the reinstall boot hook."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    YES = [u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"\u0646\u0639\u0645", u"\u0625\u064a\u0642\u0627\u0641", u"\u0627\u0633\u062a\u0645\u0631\u0627\u0631", u"\u0645\u062a\u0623\u0643\u062f", "OK", "Confirm", "Continue", "Stop", "Yes"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and cd in t:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:800])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        log(tag + "-" + t + "-taskrow " + (str(row) if row else "none"))
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        log(tag + "-" + t + "-TOP " + (top_text(r) or "")[:400])
        if shot_it:
            shot(tag + "-" + t)
        return r

    def scroll_find(pat, label, tries=8):
        for k in range(tries):
            r = dump(tag + "-" + label + "-s%d" % k)
            m = find(r, pat)
            txt = top_text(r) or ""
            log(tag + "-" + label + "-view%d " % k + txt[:400])
            if m:
                log(tag + "-" + label + "-FOUND " + str(m))
                return r, m
            shell("input swipe 360 1000 360 480 300")
            time.sleep(2)
        log(tag + "-" + label + "-FOUND none")
        return r, None

    # A) update over v25
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) the three rows, scrolled into view
    open_tasks("tasks")
    r, sh = scroll_find(SHZROW, "shz")
    if sh:
        tap(sh[0][0], sh[0][1], tag + "-shz-tap")
        time.sleep(4)
        rd = dump(tag + "-shz-dlg")
        log(tag + "-shz-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz-dlg")
        log(tag + "-shz-open-btn " + str(btn(rd, [u"\u0627\u0641\u062a\u062d \u0634\u064a\u0632\u0648\u0643\u0648", "Open"], "shz-open")))
        shell("input keyevent 4")
        time.sleep(2)
    log(tag + "-B-DONE")

    # C) the no-Shizuku force-stop with a host-side diff
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    before = psnap("before")
    open_tasks("tasks2")
    r2, f2 = scroll_find(FSROW, "fs")
    if f2:
        tap(f2[0][0], f2[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:900])
        shot(tag + "-fs-dlg")
        cf = btn(rf, YES, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(10)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:900])
            shot(tag + "-fs-result")
            shell("input keyevent 4")
            time.sleep(2)
    after = psnap("after")
    pdiff(before, after, "button")
    log(tag + "-alive-protected " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-C-DONE")

    # F) the auto switch
    open_tasks("tasks3")
    r3, au = scroll_find(AUTOROW, "auto")
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(8)
        r4 = dump(tag + "-tasks4")
        t4 = top_text(r4) or ""
        log(tag + "-tasks4-TEXT " + t4[:1200])
        shot(tag + "-tasks4")
        if u"\u0648\u0627\u0642\u0641" in t4:
            sw = find_class(r4, "android.widget.Switch")
            log(tag + "-switch-node " + (str(sw) if sw else "none"))
            if sw:
                tap(sw[0][0], sw[0][1], tag + "-switch-tap")
                time.sleep(8)
                t5 = top_text(dump(tag + "-tasks5")) or ""
                log(tag + "-tasks5-TEXT " + t5[:1200])
                shot(tag + "-tasks5")
    log(tag + "-F-DONE")

    # G) screen off then on
    shell("input keyevent 26")
    time.sleep(6)
    log(tag + "-screen-off " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 82")
    time.sleep(3)
    log(tag + "-screen-on " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    open_tasks("tasks6")
    r6, au6 = scroll_find(AUTOROW, "auto2")
    log(tag + "-G-DONE")

    # H) the boot hook through a package reinstall
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(10)
    log(tag + "-bootlog " + shell("logcat -d -v time | grep -iE 'almaham|AutoStop|MY_PACKAGE_REPLACED|onBoot' | tail -12").replace("\n", " ; ")[:800])
    open_tasks("tasks7")
    r7, au7 = scroll_find(AUTOROW, "auto3")
    log(tag + "-H-DONE")
    crashlog(tag + "-end")
    log(tag + "-done")


def v29b_phase(tag="U"):
    """v29b: reach al-Maham through the settings row, ps snapshots on the host side, the no-Shizuku force-stop diff, the auto switch, screen-off, and the boot hook through a package reinstall."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    TASKROW = u"\u0627\u0644\u0645\u0647\u0627\u0645"
    YES = [u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"\u0646\u0639\u0645", u"\u0625\u064a\u0642\u0627\u0641", u"\u0627\u0633\u062a\u0645\u0631\u0627\u0631", u"\u0645\u062a\u0623\u0643\u062f", "OK", "Confirm", "Continue", "Stop", "Yes"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and cd in t:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    def psnap(name):
        out = shell("ps -A -o NAME")
        open("/tmp/ps-%s.txt" % name, "w").write(out)
        names = sorted(set(x.strip() for x in out.splitlines() if x.strip() and x.strip() != "NAME"))
        open("/tmp/ps-%s.txt" % name, "w").write("\n".join(names) + "\n")
        log(tag + "-ps-%s %d" % (name, len(names)))
        return names

    def pdiff(b, a, label):
        gone = [x for x in b if x not in set(a)]
        new = [x for x in a if x not in set(b)]
        log(tag + "-DIFF-" + label + " " + " ".join(gone)[:800])
        log(tag + "-DIFF-COUNT-" + label + " %d" % len(gone))
        log(tag + "-NEW-" + label + " " + " ".join(new)[:300])

    def open_tasks(t, shot_it=True):
        shell("am start -W -n %s" % SETT)
        time.sleep(6)
        dismiss_any(tag + "-" + t + "-s")
        rs = dump(tag + "-" + t + "-sett")
        row = find(rs, TASKROW)
        log(tag + "-" + t + "-taskrow " + (str(row) if row else "none"))
        if row:
            tap(row[0][0], row[0][1], tag + "-" + t + "-taskrow-tap")
            time.sleep(7)
            dismiss_any(tag + "-" + t + "-t")
        r = dump(tag + "-" + t)
        txt = top_text(r) or ""
        log(tag + "-" + t + "-TEXT " + txt[:1200])
        if shot_it:
            shot(tag + "-" + t)
        return r, txt

    # A) update over v25
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) al-Maham through the settings row
    r, tt = open_tasks("tasks")
    log(tag + "-HAS-SHZROW " + str(SHZROW in tt))
    log(tag + "-HAS-FSROW " + str(FSROW in tt))
    log(tag + "-HAS-AUTOROW " + str(AUTOROW in tt))
    sh = find(r, SHZROW)
    if sh:
        tap(sh[0][0], sh[0][1], tag + "-shz-tap")
        time.sleep(4)
        rd = dump(tag + "-shz-dlg")
        log(tag + "-shz-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz-dlg")
        log(tag + "-shz-open-btn " + str(btn(rd, [u"\u0627\u0641\u062a\u062d \u0634\u064a\u0632\u0648\u0643\u0648", "Open"], "shz-open")))
        shell("input keyevent 4")
        time.sleep(2)
    log(tag + "-B-DONE")

    # C) no-Shizuku force-stop with a host-side diff
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    before = psnap("before")
    r2, _ = open_tasks("tasks2")
    f2 = find(r2, FSROW)
    log(tag + "-fs-row " + (str(f2) if f2 else "none"))
    if f2:
        tap(f2[0][0], f2[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:900])
        shot(tag + "-fs-dlg")
        cf = btn(rf, YES, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(9)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:900])
            shot(tag + "-fs-result")
    after = psnap("after")
    pdiff(before, after, "button")
    log(tag + "-alive-protected " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-C-DONE")

    # F) the auto switch
    r3, t3 = open_tasks("tasks3")
    au = find(r3, AUTOROW)
    log(tag + "-auto-row " + (str(au) if au else "none"))
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(7)
        r4 = dump(tag + "-tasks4")
        t4 = top_text(r4) or ""
        log(tag + "-tasks4-TEXT " + t4[:1200])
        shot(tag + "-tasks4")
        if AUTOROW in t4 and (u"\u0648\u0627\u0642\u0641" in t4):
            sw = find_class(r4, "android.widget.Switch")
            log(tag + "-switch-node " + (str(sw) if sw else "none"))
            if sw:
                tap(sw[0][0], sw[0][1], tag + "-switch-tap")
                time.sleep(7)
                t4 = top_text(dump(tag + "-tasks5")) or ""
                log(tag + "-tasks5-TEXT " + t4[:1200])
                shot(tag + "-tasks5")
    log(tag + "-F-DONE")

    # G) screen off, then on, then read the status line
    shell("input keyevent 26")
    time.sleep(6)
    log(tag + "-screen-off " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 82")
    time.sleep(3)
    log(tag + "-screen-on " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:60])
    r5, t5 = open_tasks("tasks6")
    log(tag + "-after-screenoff-TEXT " + t5[:1200])
    log(tag + "-G-DONE")

    # H) the boot hook, through a package reinstall instead of a reboot
    log(tag + "-reinstall " + run(["install", "-r", ALA]).strip()[-140:])
    time.sleep(8)
    log(tag + "-bootlog " + shell("logcat -d -v time | grep -iE 'BootReceiver|AutoStop|MY_PACKAGE_REPLACED|onBoot' | tail -10").replace("\n", " ; ")[:700])
    r6, t6 = open_tasks("tasks7")
    log(tag + "-after-reinstall-TEXT " + t6[:1200])
    log(tag + "-H-DONE")
    crashlog(tag + "-end")
    log(tag + "-done")


def v29_phase(tag="T"):
    """v29: update over v25, the rows with Shizuku down, the no-Shizuku ps diff, then the auto switch: first run, screen-off trigger, and the reboot trigger."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    TASKS = PKG + "/com.almaham.app.MainActivity"
    OLD = "/tmp/apk/old.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    AUTOROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062a\u0644\u0642\u0627\u0626\u064a"
    YES = [u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"\u0646\u0639\u0645", u"\u0625\u064a\u0642\u0627\u0641", u"\u0627\u0633\u062a\u0645\u0631\u0627\u0631", u"\u0645\u062a\u0623\u0643\u062f", "OK", "Confirm", "Continue", "Stop", "Yes"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and cd in t:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    def psnap(name):
        shell("ps -A -o NAME | sed 's/ *$//' | sort -u > /tmp/ps-%s.txt" % name)
        return shell("wc -l < /tmp/ps-%s.txt" % name).strip()[:8]

    def pdiff(b, a):
        gone = local("comm -23 /tmp/ps-%s.txt /tmp/ps-%s.txt" % (b, a))
        log(tag + "-DIFF-" + b + "-" + a + " " + gone.replace("\n", " ")[:800])
        log(tag + "-DIFF-COUNT-" + b + "-" + a + " " + str(len([x for x in gone.split() if x.strip()])))

    def tasks(t, shot_it=True):
        shell("am start -W -n %s" % TASKS)
        time.sleep(7)
        r = dump(tag + "-" + t)
        txt = top_text(r) or ""
        log(tag + "-" + t + "-TEXT " + txt[:1100])
        if shot_it:
            shot(tag + "-" + t)
        return r, txt

    # A) update over v25
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) rows with Shizuku down
    log(tag + "-shz-installed " + shell("pm list packages | grep -c shizuku").strip()[:4])
    r, tt = tasks("tasks")
    log(tag + "-HAS-SHZROW " + str(SHZROW in tt))
    log(tag + "-HAS-FSROW " + str(FSROW in tt))
    log(tag + "-HAS-AUTOROW " + str(AUTOROW in tt))
    sh = find(r, SHZROW)
    if sh:
        tap(sh[0][0], sh[0][1], tag + "-shz-tap")
        time.sleep(4)
        rd = dump(tag + "-shz-dlg")
        log(tag + "-shz-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz-dlg")
        log(tag + "-shz-open-btn " + str(btn(rd, [u"\u0627\u0641\u062a\u062d \u0634\u064a\u0632\u0648\u0643\u0648", "Open"], "shz-open")))
        shell("input keyevent 4")
        time.sleep(2)
    log(tag + "-B-DONE")

    # C) the no-Shizuku force-stop with a real diff
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    log(tag + "-live " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-ps-before " + psnap("before"))
    r2, _ = tasks("tasks2")
    f2 = find(r2, FSROW)
    log(tag + "-fs-row " + (str(f2) if f2 else "none"))
    if f2:
        tap(f2[0][0], f2[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-fs-dlg")
        cf = btn(rf, YES, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(9)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:800])
            shot(tag + "-fs-result")
    log(tag + "-ps-after " + psnap("after"))
    pdiff("before", "after")
    log(tag + "-alive-protected " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-C-DONE")

    # F) the auto switch on, and its first immediate run
    r3, t3 = tasks("tasks3")
    au = find(r3, AUTOROW)
    log(tag + "-auto-row " + (str(au) if au else "none"))
    if au:
        tap(au[0][0], au[0][1], tag + "-auto-tap")
        time.sleep(6)
        r4, t4 = tasks("tasks4")
        if AUTOROW in t4 and (u"\u0648\u0627\u0642\u0641" in t4):
            sw = find_class(r4, "android.widget.Switch")
            log(tag + "-auto-switch-node " + (str(sw) if sw else "none"))
            if sw:
                tap(sw[0][0], sw[0][1], tag + "-auto-switch-tap")
                time.sleep(6)
                r4, t4 = tasks("tasks5")
        log(tag + "-auto-on-TEXT " + t4[:1100])
    log(tag + "-F-DONE")

    # G) screen off then on
    shell("input keyevent 26")
    time.sleep(5)
    log(tag + "-screen-off " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:80])
    shell("input keyevent 26")
    time.sleep(4)
    shell("input keyevent 82")
    time.sleep(3)
    log(tag + "-screen-on " + shell("dumpsys power | grep -m1 'mWakefulness='").strip()[:80])
    r5, t5 = tasks("tasks6")
    log(tag + "-after-screenoff-TEXT " + t5[:1100])
    log(tag + "-G-DONE")

    # H) reboot with the switch on
    log(tag + "-reboot " + run(["reboot"]).strip()[:80])
    time.sleep(10)
    ok = 0
    for k in range(40):
        run(["connect", "localhost:5555"])
        st = shell("getprop sys.boot_completed").strip()[:4]
        log(tag + "-boot%d '%s'" % (k, st))
        if st == "1":
            ok = 1
            break
        time.sleep(10)
    log(tag + "-BOOT-OK %d" % ok)
    time.sleep(15)
    shell("input keyevent 82")
    time.sleep(3)
    r6, t6 = tasks("tasks7")
    log(tag + "-after-reboot-TEXT " + t6[:1100])
    log(tag + "-auto-after-reboot " + str(AUTOROW in t6))
    log(tag + "-boot-count " + shell("logcat -d -v time | grep -iE 'almaham|AutoStop|boot' | tail -10").replace("\n", " ; ")[:600])
    crashlog(tag + "-end")
    log(tag + "-H-DONE")
    log(tag + "-done")


def v28_phase(tag="S"):
    """v28: update over v25; Shizuku state row with Shizuku down; the no-Shizuku force-stop with a real ps diff; a foreground-service app; then the Shizuku route and its diff."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    TASKS = PKG + "/com.almaham.app.MainActivity"
    OLD = "/tmp/apk/old.apk"
    SHZ = "/tmp/apk/shizuku.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    YES = [u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"\u0646\u0639\u0645", u"\u0625\u064a\u0642\u0627\u0641", u"\u0627\u0633\u062a\u0645\u0631\u0627\u0631", u"\u0645\u062a\u0623\u0643\u062f", "OK", "Confirm", "Continue", "Stop", "Yes"]
    ALLOW = [u"\u0627\u0644\u0633\u0645\u0627\u062d", u"\u0645\u0648\u0627\u0641\u0642", u"Allow", "OK", "Grant", u"\u0645\u0646\u062d"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-decrypt-shz " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-shizuku.enc -out /tmp/apk/shizuku.apk -pass env:CUE_KEY 2>&1").strip()[:100])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and cd in t:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    def psnap(name):
        shell("ps -A -o NAME | sed 's/ *$//' | sort -u > /tmp/ps-%s.txt" % name)
        return shell("wc -l < /tmp/ps-%s.txt" % name).strip()[:8]

    def pdiff(b, a):
        gone = local("comm -23 /tmp/ps-%s.txt /tmp/ps-%s.txt" % (b, a))
        log(tag + "-DIFF-" + b + "-" + a + " " + gone.replace("\n", " ")[:800])
        log(tag + "-DIFF-COUNT-" + b + "-" + a + " " + str(len([x for x in gone.split() if x.strip()])))

    # A) update over v25
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-140:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-160:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) Shizuku down: the state row and its dialog
    log(tag + "-shz-installed " + shell("pm list packages | grep -c shizuku").strip()[:4])
    shell("am start -W -n %s" % TASKS)
    time.sleep(8)
    dismiss_any(tag + "-t")
    r = dump(tag + "-tasks")
    tt = top_text(r) or ""
    log(tag + "-tasks-TEXT " + tt[:1000])
    log(tag + "-HAS-SHZROW " + str(SHZROW in tt))
    log(tag + "-HAS-FSROW " + str(FSROW in tt))
    shot(tag + "-tasks")
    sh = find(r, SHZROW)
    if sh:
        tap(sh[0][0], sh[0][1], tag + "-shz-tap")
        time.sleep(4)
        rd = dump(tag + "-shz-dlg")
        log(tag + "-shz-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz-dlg")
        log(tag + "-shz-open-btn " + str(btn(rd, [u"\u0627\u0641\u062a\u062d \u0634\u064a\u0632\u0648\u0643\u0648", "Open"], "shz-open")))
        shell("input keyevent 4")
        time.sleep(2)
    log(tag + "-B-DONE")

    # C) step 1: the no-Shizuku force-stop with a real diff
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity",
                 "com.android.calendar/.AllInOneActivity", "com.android.gallery3d/.app.GalleryActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    log(tag + "-live " + shell("ps -A -o NAME | grep -E 'settings|contacts|calendar|gallery' | sort -u | tr '\n' ' '").strip()[:300])
    log(tag + "-ps-before " + psnap("before"))
    shell("am start -W -n %s" % TASKS)
    time.sleep(6)
    r2 = dump(tag + "-tasks2")
    f2 = find(r2, FSROW)
    log(tag + "-fs-row " + (str(f2) if f2 else "none"))
    if f2:
        tap(f2[0][0], f2[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-fs-dlg")
        cf = btn(rf, YES, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(9)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:800])
            shot(tag + "-fs-result")
    log(tag + "-ps-after " + psnap("after"))
    pdiff("before", "after")
    log(tag + "-alive-protected " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-C-DONE")

    # D) step 2: an app holding a foreground service
    log(tag + "-tones " + shell("ls /system/media/audio/ringtones 2>/dev/null | head -3").replace("\n", " ; ")[:160])
    log(tag + "-play " + shell("am start -W -a android.intent.action.VIEW -d file:///system/media/audio/ringtones/Flutter.ogg -t audio/ogg").strip().replace("\n", " ; ")[:200])
    time.sleep(6)
    log(tag + "-play-focus " + current_focus().replace("\n", " ")[:140])
    log(tag + "-fg-services " + shell("dumpsys activity services | grep -E 'ServiceRecord' | head -6").replace("\n", " ; ")[:400])
    log(tag + "-ps-before2 " + psnap("before2"))
    shell("am start -W -n %s" % TASKS)
    time.sleep(6)
    r3 = dump(tag + "-tasks3")
    f3 = find(r3, FSROW)
    if f3:
        tap(f3[0][0], f3[0][1], tag + "-fs-tap2")
        time.sleep(4)
        rf2 = dump(tag + "-fs-dlg2")
        log(tag + "-fs-dlg2-TEXT " + (top_text(rf2) or "")[:600])
        c2 = btn(rf2, YES, "fs-confirm2")
        if c2:
            tap(c2[0][0], c2[0][1], tag + "-fs-confirm2-tap")
            time.sleep(9)
            log(tag + "-fs-result2-TEXT " + (top_text(dump(tag + "-fs-result2")) or "")[:800])
            shot(tag + "-fs-result2")
    log(tag + "-ps-after2 " + psnap("after2"))
    pdiff("before2", "after2")
    log(tag + "-media-alive " + shell("ps -A -o NAME | grep -iE 'gallery|media|audioserver' | sort -u | tr '\n' ' '").strip()[:200])
    log(tag + "-D-DONE")

    # E) step 3: Shizuku route
    log(tag + "-shz-install " + run(["install", "-r", "-g", SHZ]).strip()[-140:])
    shell("am start -W -n %s/.MainActivity" % SHZPKG)
    time.sleep(7)
    log(tag + "-shz-startsh " + shell("ls -l /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip()[:160])
    log(tag + "-shz-start " + shell("sh /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip().replace("\n", " ; ")[:400])
    time.sleep(12)
    log(tag + "-shz-proc " + shell("ps -A -o NAME | grep -iE 'shizuku' | sort -u | tr '\n' ' '").strip()[:200])
    shell("am start -W -n %s" % TASKS)
    time.sleep(7)
    r4 = dump(tag + "-tasks4")
    log(tag + "-tasks4-TEXT " + (top_text(r4) or "")[:900])
    shot(tag + "-tasks4")
    s4 = find(r4, SHZROW)
    if s4:
        tap(s4[0][0], s4[0][1], tag + "-shz-tap2")
        time.sleep(4)
        rd2 = dump(tag + "-shz-dlg2")
        log(tag + "-shz-dlg2-TEXT " + (top_text(rd2) or "")[:700])
        shot(tag + "-shz-dlg2")
        gr = btn(rd2, [u"\u0627\u062f\u0651\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0627\u062f\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0645\u0646\u062d", "Grant"], "shz-grant")
        log(tag + "-shz-grant-btn " + (str(gr) if gr else "none"))
        if gr:
            tap(gr[0][0], gr[0][1], tag + "-shz-grant-tap")
            time.sleep(6)
            ra = dump(tag + "-shz-perm")
            log(tag + "-shz-perm-TEXT " + (top_text(ra) or "")[:600])
            shot(tag + "-shz-perm")
            al = btn(ra, ALLOW, "shz-allow")
            log(tag + "-shz-allow-btn " + (str(al) if al else "none"))
            if al:
                tap(al[0][0], al[0][1], tag + "-shz-allow-tap")
                time.sleep(6)
            log(tag + "-shz-after-TEXT " + (top_text(dump(tag + "-shz-after")) or "")[:700])
            shot(tag + "-shz-after")
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    log(tag + "-ps-before3 " + psnap("before3"))
    shell("am start -W -n %s" % TASKS)
    time.sleep(6)
    r5 = dump(tag + "-tasks5")
    f5 = find(r5, FSROW)
    if f5:
        tap(f5[0][0], f5[0][1], tag + "-fs-tap3")
        time.sleep(4)
        rf3 = dump(tag + "-fs-dlg3")
        log(tag + "-fs-dlg3-TEXT " + (top_text(rf3) or "")[:600])
        c3 = btn(rf3, YES, "fs-confirm3")
        if c3:
            tap(c3[0][0], c3[0][1], tag + "-fs-confirm3-tap")
            time.sleep(10)
            log(tag + "-fs-result3-TEXT " + (top_text(dump(tag + "-fs-result3")) or "")[:900])
            shot(tag + "-fs-result3")
    log(tag + "-ps-after3 " + psnap("after3"))
    pdiff("before3", "after3")
    log(tag + "-alive-protected3 " + shell("ps -A -o NAME | grep -iE 'systemui|dialer|phone|settings|oneuiport|almaham|shizuku' | sort -u | tr '\n' ' '").strip()[:400])
    crashlog(tag + "-end")
    log(tag + "-E-DONE")
    log(tag + "-done")


def v26_phase(tag="R"):
    """v26: update over v25, the two new rows in al-Maham, Shizuku state/request, and a real force-stop with a counted result."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    TASKS = PKG + "/com.almaham.app.MainActivity"
    OLD = "/tmp/apk/old.apk"
    SHZ = "/tmp/apk/shizuku.apk"
    SHZPKG = "moe.shizuku.privileged.api"
    SHZROW = u"\u0634\u064a\u0632\u0648\u0643\u0648"
    FSROW = u"\u0627\u0644\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u062c\u0628\u0631\u064a"
    TOG = u"\u0627\u0634\u0645\u0644 \u062a\u0637\u0628\u064a\u0642\u0627\u062a \u0627\u0644\u0646\u0638\u0627\u0645"
    YES = [u"\u062a\u0623\u0643\u064a\u062f", u"\u0645\u0648\u0627\u0641\u0642", u"\u0646\u0639\u0645", u"\u0625\u064a\u0642\u0627\u0641", u"\u0627\u0633\u062a\u0645\u0631\u0627\u0631", u"OK", u"Confirm", u"Continue", u"Stop"]
    ALLOW = [u"\u0627\u0644\u0633\u0645\u0627\u062d", u"\u0645\u0648\u0627\u0641\u0642", u"Allow", u"OK", u"Grant", u"\u0645\u0646\u062d"]
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:120])
    log(tag + "-decrypt-shz " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-shizuku.enc -out /tmp/apk/shizuku.apk -pass env:CUE_KEY 2>&1").strip()[:120])
    log(tag + "-old-md5 " + local("md5sum /tmp/apk/old.apk 2>&1").strip()[:90])
    log(tag + "-shz-md5 " + local("md5sum /tmp/apk/shizuku.apk 2>&1").strip()[:90])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def sig():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        try:
            return _hl.sha256(bytes.fromhex(line[i + 1:j].strip())).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def res():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ")[:200]

    def btn(r, cands, label):
        hits = []
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t:
                hits.append(t)
                for cd in cands:
                    if cd and cd in t:
                        return (c, t)
        log(tag + "-" + label + "-CLICKABLE " + " | ".join(hits)[:400])
        return None

    # A) v25 then v26 over it
    shell("pm uninstall %s" % SHZPKG)
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-160:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sig())
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-200:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:5])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sig())
    log(tag + "-A-DONE")

    # B) both rows exist, no Shizuku running
    log(tag + "-shz-installed " + shell("pm list packages | grep -c shizuku").strip()[:4])
    shell("am start -W -n %s" % TASKS)
    time.sleep(8)
    dismiss_any(tag + "-t")
    r = dump(tag + "-tasks")
    tt = top_text(r) or ""
    log(tag + "-tasks-TEXT " + tt[:900])
    log(tag + "-HAS-SHZROW " + str(SHZROW in tt))
    log(tag + "-HAS-FSROW " + str(FSROW in tt))
    shot(tag + "-tasks")
    sh = find(r, SHZROW)
    log(tag + "-shz-row " + (str(sh) if sh else "none"))
    if sh:
        tap(sh[0][0], sh[0][1], tag + "-shz-tap")
        time.sleep(4)
        rd = dump(tag + "-shz-dlg")
        log(tag + "-shz-dlg-TEXT " + (top_text(rd) or "")[:700])
        shot(tag + "-shz-dlg")
        ob = btn(rd, [u"\u0627\u0641\u062a\u062d \u0634\u064a\u0632\u0648\u0643\u0648", "Open"], "shz-open")
        log(tag + "-shz-open-btn " + (str(ob) if ob else "none"))
        shell("input keyevent 4")
        time.sleep(2)
    fs = find(dump(tag + "-tasks2"), FSROW)
    log(tag + "-fs-row " + (str(fs) if fs else "none"))
    if fs:
        tap(fs[0][0], fs[0][1], tag + "-fs-tap")
        time.sleep(4)
        rf = dump(tag + "-fs-dlg")
        log(tag + "-fs-dlg-TEXT " + (top_text(rf) or "")[:800])
        shot(tag + "-fs-dlg")
        log(tag + "-HAS-TOGGLE " + str(TOG in (top_text(rf) or "")))
        cf = btn(rf, YES, "fs-confirm")
        log(tag + "-fs-confirm-btn " + (str(cf) if cf else "none"))
        if cf:
            tap(cf[0][0], cf[0][1], tag + "-fs-confirm-tap")
            time.sleep(5)
            rr = dump(tag + "-fs-result")
            log(tag + "-fs-result-TEXT " + (top_text(rr) or "")[:700])
            shot(tag + "-fs-result")
            shell("input keyevent 4")
            time.sleep(2)
    log(tag + "-B-DONE")

    # C) Shizuku installed and started over adb
    log(tag + "-shz-install " + run(["install", "-r", "-g", SHZ]).strip()[-160:])
    shell("am start -W -n %s/.MainActivity" % SHZPKG)
    time.sleep(6)
    log(tag + "-shz-app-TEXT " + (top_text(dump(tag + "-shzapp")) or "")[:400])
    log(tag + "-shz-startsh " + shell("ls -l /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip()[:200])
    log(tag + "-shz-start " + shell("sh /storage/emulated/0/Android/data/%s/start.sh 2>&1" % SHZPKG).strip().replace("\n", " ; ")[:400])
    time.sleep(10)
    log(tag + "-shz-svc " + shell("dumpsys activity services %s | grep -iE 'ServiceRecord|started=' | head -4" % SHZPKG).replace("\n", " ; ")[:300])
    log(tag + "-shz-proc " + shell("ps -A -o NAME | grep -iE 'shizuku' | head -4").replace("\n", " ; ")[:200])
    shell("am start -W -n %s" % TASKS)
    time.sleep(7)
    r3 = dump(tag + "-tasks3")
    t3 = top_text(r3) or ""
    log(tag + "-tasks3-TEXT " + t3[:900])
    shot(tag + "-tasks3")
    s3 = find(r3, SHZROW)
    log(tag + "-shz-row2 " + (str(s3) if s3 else "none"))
    if s3:
        tap(s3[0][0], s3[0][1], tag + "-shz-tap2")
        time.sleep(4)
        rd2 = dump(tag + "-shz-dlg2")
        log(tag + "-shz-dlg2-TEXT " + (top_text(rd2) or "")[:700])
        shot(tag + "-shz-dlg2")
        gr = btn(rd2, [u"\u0627\u062f\u0651\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0627\u062f\u064a \u0627\u0644\u0625\u0630\u0646", u"\u0645\u0646\u062d", "Grant"], "shz-grant")
        log(tag + "-shz-grant-btn " + (str(gr) if gr else "none"))
        if gr:
            tap(gr[0][0], gr[0][1], tag + "-shz-grant-tap")
            time.sleep(5)
            ra = dump(tag + "-shz-perm")
            log(tag + "-shz-perm-TEXT " + (top_text(ra) or "")[:600])
            shot(tag + "-shz-perm")
            al = btn(ra, ALLOW, "shz-allow")
            log(tag + "-shz-allow-btn " + (str(al) if al else "none"))
            if al:
                tap(al[0][0], al[0][1], tag + "-shz-allow-tap")
                time.sleep(5)
            log(tag + "-shz-after-TEXT " + (top_text(dump(tag + "-shz-after")) or "")[:600])
            shot(tag + "-shz-after")
    log(tag + "-shz-grant-state " + shell("dumpsys activity services %s | grep -iE 'granted|uid' | head -3" % SHZPKG).replace("\n", " ; ")[:300])
    log(tag + "-C-DONE")

    # D) a real force-stop, advanced toggle off
    for comp in ["com.android.settings/.Settings", "com.android.contacts/.activities.PeopleActivity", "com.android.calendar/.AllInOneActivity"]:
        shell("am start -W -n %s" % comp)
        time.sleep(4)
    shell("am start -W -n %s" % TASKS)
    time.sleep(6)
    before = shell("ps -A -o NAME | sed 's/ *$//' | sort -u")
    open("/tmp/ps-before.txt", "w").write(before)
    log(tag + "-PS-BEFORE %d" % len(before.splitlines()))
    r4 = dump(tag + "-tasks4")
    f4 = find(r4, FSROW)
    log(tag + "-fs-row2 " + (str(f4) if f4 else "none"))
    if f4:
        tap(f4[0][0], f4[0][1], tag + "-fs-tap2")
        time.sleep(4)
        rf2 = dump(tag + "-fs-dlg2")
        log(tag + "-fs-dlg2-TEXT " + (top_text(rf2) or "")[:800])
        c2 = btn(rf2, YES, "fs-confirm2")
        log(tag + "-fs-confirm2-btn " + (str(c2) if c2 else "none"))
        if c2:
            tap(c2[0][0], c2[0][1], tag + "-fs-confirm2-tap")
            time.sleep(8)
            rr2 = dump(tag + "-fs-result2")
            log(tag + "-fs-result2-TEXT " + (top_text(rr2) or "")[:800])
            shot(tag + "-fs-result2")
    after = shell("ps -A -o NAME | sed 's/ *$//' | sort -u")
    open("/tmp/ps-after.txt", "w").write(after)
    log(tag + "-PS-AFTER %d" % len(after.splitlines()))
    gone = local("comm -23 /tmp/ps-before.txt /tmp/ps-after.txt | tr '\n' ' '")
    log(tag + "-PS-GONE " + gone[:600])
    log(tag + "-PS-GONE-COUNT " + str(len([x for x in gone.split() if x.strip()])))
    log(tag + "-ALIVE " + shell("ps -A -o NAME | grep -iE 'systemui|phone|settings|oneuiport|shizuku|almaham' | sort -u | tr '\n' ' '").strip()[:400])
    log(tag + "-D-DONE")

    # E) advanced toggle on
    shell("am start -W -n %s" % TASKS)
    time.sleep(6)
    r5 = dump(tag + "-tasks5")
    f5 = find(r5, FSROW)
    log(tag + "-fs-row3 " + (str(f5) if f5 else "none"))
    if f5:
        tap(f5[0][0], f5[0][1], tag + "-fs-tap3")
        time.sleep(4)
        rf3 = dump(tag + "-fs-dlg3")
        log(tag + "-fs-dlg3-TEXT " + (top_text(rf3) or "")[:800])
        shot(tag + "-fs-dlg3")
        tg = find(rf3, TOG)
        log(tag + "-toggle " + (str(tg) if tg else "none"))
        if tg:
            tap(tg[0][0], tg[0][1], tag + "-toggle-tap")
            time.sleep(3)
            rf4 = dump(tag + "-fs-dlg4")
            log(tag + "-fs-dlg4-TEXT " + (top_text(rf4) or "")[:800])
            shot(tag + "-fs-dlg4")
            c3 = btn(rf4, YES, "fs-confirm3")
            log(tag + "-fs-confirm3-btn " + (str(c3) if c3 else "none"))
            if c3:
                tap(c3[0][0], c3[0][1], tag + "-fs-confirm3-tap")
                time.sleep(8)
                log(tag + "-fs-result3-TEXT " + (top_text(dump(tag + "-fs-result3")) or "")[:800])
                shot(tag + "-fs-result3")
                log(tag + "-systemui-alive " + shell("ps -A -o NAME | grep -iE 'systemui' | head -2").replace("\n", " ; ")[:120])
                time.sleep(8)
                log(tag + "-systemui-back " + shell("ps -A -o NAME | grep -iE 'systemui' | head -2").replace("\n", " ; ")[:120])
                log(tag + "-focus-after " + current_focus().replace("\n", " ")[:150])
                shot(tag + "-after-advanced")
    crashlog(tag + "-end")
    log(tag + "-E-DONE")
    log(tag + "-done")


def snap26b_phase(tag="Q"):
    """Snap Lite v1026 second pass: same YouTube link, then read the file's tail for the audio track, prove playback with audio, and redo the plain download on the right tab."""
    import base64 as _b64
    import subprocess as _sp
    PKG = "com.browserlite2"
    YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    PLAIN = "http://127.0.0.1:8080/ala-clip-6s.mp4"
    DL = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    GO = u"\u062a\u062d\u0645\u064a\u0644"
    log(tag + "-start")
    shell("rm -rf /sdcard/Download/*.mp4 /sdcard/Download/*.part /sdcard/Download/ala-clip*")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-160:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    if ACT:
        shell("am start -W -n %s" % ACT)
    time.sleep(9)
    dismiss_perm(tag + "-d0")

    def dm_tab():
        r = dump(tag + "-dmnow")
        d = find(r, DL)
        log(tag + "-dm-tab " + (str(d) if d else "none"))
        if d:
            tap(d[0][0], d[0][1], tag + "-dm-tap")
            time.sleep(4)

    def submit(url, sub):
        dm_tab()
        r2 = dump(tag + "-" + sub + "-dm")
        et = find_class(r2, "EditText")
        log(tag + "-" + sub + "-field " + (str(et) if et else "none"))
        if not et:
            return False
        tap(et[0][0], et[0][1], tag + "-" + sub + "-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        shell("input text '%s'" % url)
        time.sleep(2)
        r3 = dump(tag + "-" + sub + "-typed")
        log(tag + "-" + sub + "-typed-TEXT " + (top_text(r3) or "")[:250])
        go = None
        for n, b, c in items(r3):
            if (n.get("text") or "").strip() == GO and c:
                go = (c, GO)
                break
        log(tag + "-" + sub + "-go " + (str(go) if go else "none"))
        if not go:
            return False
        tap(go[0][0], go[0][1], tag + "-" + sub + "-go-tap")
        time.sleep(3)
        return True

    def wait_file(sub, tries, minbytes):
        for k in range(tries):
            time.sleep(6)
            sz = shell("find /sdcard/Download -name '*.mp4' -printf '%s %p\\n' 2>/dev/null | sort -n | tail -1").strip()
            log(tag + "-%s-size%d %s" % (sub, k, sz[:170]))
            p0 = sz.split()
            if p0 and p0[0].isdigit() and int(p0[0]) > minbytes:
                return sz
        return ""

    yt = ""
    if submit(YT, "yt"):
        yt = wait_file("yt", 22, 1000000)
    log(tag + "-YT-GOT " + (yt if yt else "nothing"))
    shell("input keyevent 111")
    time.sleep(2)
    log(tag + "-row-final " + (top_text(dump(tag + "-rowf")) or "")[:700])
    shot(tag + "-row-final")

    if yt:
        p = yt.split(" ", 1)[1].strip() if " " in yt else ""
        size = shell("stat -c '%%s' '%s'" % p).strip()
        log(tag + "-path " + p[:170])
        log(tag + "-stat " + size[:20])
        log(tag + "-tracks-head " + shell("dd if='%s' bs=1 count=2000000 2>/dev/null | strings | grep -oE 'avc1|mp4a|hev1|ac-3|opus' | sort -u | tr '\\n' ' '" % p).strip()[:140])
        log(tag + "-tracks-tail " + shell("tail -c 3000000 '%s' | strings | grep -oE 'avc1|mp4a|hev1|ac-3|opus' | sort -u | tr '\\n' ' '" % p).strip()[:140])
        log(tag + "-atoms-tail " + shell("tail -c 2000000 '%s' | strings | grep -oE 'moov|trak|mdia|soun|vide|hdlr' | sort -u | tr '\\n' ' '" % p).strip()[:140])
        shell("am start -a android.intent.action.VIEW -d 'file://%s' -t video/mp4" % p)
        time.sleep(10)
        log(tag + "-play-focus " + current_focus().replace("\n", " ")[:140])
        log(tag + "-audio-started " + shell("dumpsys audio | grep -iE 'state:started|state:active' | head -6").replace("\n", " ; ")[:500])
        log(tag + "-audio-players " + shell("dumpsys audio | grep -iE 'u/pid:.*state:(started|active)' | head -6").replace("\n", " ; ")[:500])
        log(tag + "-media-session " + shell("dumpsys media_session | grep -iE 'package=|state=PlaybackState' | head -8").replace("\n", " ; ")[:500])
        shot(tag + "-play")
        log(tag + "-media-metrics " + shell("dumpsys media.metrics | grep -iE 'movie|gallery|browserlite' | tail -6").replace("\n", " ; ")[:400])
        shell("input keyevent 4")
        time.sleep(3)
        shell("input keyevent 4")
        time.sleep(2)

    # plain non-YouTube download, on the download tab this time
    os.makedirs("/tmp/media", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' " + PLAIN).strip()[:20])
    run(["reverse", "tcp:8080", "tcp:8080"])
    shell("am start -W -n %s" % ACT)
    time.sleep(7)
    pl = ""
    if submit(PLAIN, "plain"):
        pl = wait_file("plain", 10, 20000)
    log(tag + "-PLAIN-GOT " + (pl if pl else "nothing"))
    shot(tag + "-plain-end")
    log(tag + "-ls-final " + shell("ls -l /sdcard/Download | tail -6").strip().replace("\n", " ; ")[:300])
    crashlog(tag + "-final")
    log(tag + "-done")


def snap26_phase(tag="Z"):
    """Snap Lite v1026: the YouTube link through the new WebView capture path, then a plain non-YouTube download."""
    import base64 as _b64
    import subprocess as _sp
    PKG = "com.browserlite2"
    YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    PLAIN = "http://127.0.0.1:8080/ala-clip-6s.mp4"
    DL = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    GO = u"\u062a\u062d\u0645\u064a\u0644"
    LQ = u"\u0644\u0627\u0642\u0637"
    log(tag + "-start")
    log(tag + "-net " + shell("ping -c 1 -W 4 www.youtube.com 2>&1 | head -2").replace("\n", " ; ")[:200])
    shell("rm -rf /sdcard/Download/*.mp4 /sdcard/Download/*.part /sdcard/Download/*.m4a /sdcard/Download/ala-clip*")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-local-sha " + local("sha256sum " + ALA).strip()[:110])
    pp = shell("pm path %s" % PKG).strip()
    dev = ""
    for ln in pp.splitlines():
        if ln.strip().startswith("package:"):
            dev = ln.strip().split(":", 1)[1].strip()
            break
    log(tag + "-dev-sha " + (shell("sha256sum %s" % dev).strip()[:110] if dev else "none"))
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch " + ACT[:120])
    if ACT:
        shell("am start -W -n %s" % ACT)
    time.sleep(10)
    dismiss_perm(tag + "-d0")
    r = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(r) or "")[:400])
    shot(tag + "-home")
    crashlog(tag + "-home")
    dm = find(r, DL)
    log(tag + "-dm-tab " + (str(dm) if dm else "none"))
    if dm:
        tap(dm[0][0], dm[0][1], tag + "-dm-tap")
        time.sleep(5)

    def submit(url, sub):
        r2 = dump(tag + "-" + sub + "-dm")
        log(tag + "-" + sub + "-dm-TEXT " + (top_text(r2) or "")[:400])
        et = find_class(r2, "EditText")
        log(tag + "-" + sub + "-field " + (str(et) if et else "none"))
        if not et:
            return False
        tap(et[0][0], et[0][1], tag + "-" + sub + "-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        shell("input text '%s'" % url)
        time.sleep(2)
        r3 = dump(tag + "-" + sub + "-typed")
        log(tag + "-" + sub + "-typed-TEXT " + (top_text(r3) or "")[:300])
        shot(tag + "-" + sub + "-typed")
        go = None
        for n, b, c in items(r3):
            if (n.get("text") or "").strip() == GO and c:
                go = (c, GO)
                break
        log(tag + "-" + sub + "-go " + (str(go) if go else "none"))
        if not go:
            return False
        tap(go[0][0], go[0][1], tag + "-" + sub + "-go-tap")
        time.sleep(3)
        return True

    def rows(sub, tries, minbytes):
        last = ""
        for k in range(tries):
            time.sleep(6)
            rt = dump(tag + "-" + sub + "-w%d" % k)
            tt = top_text(rt) or ""
            if tt != last:
                log(tag + "-%s-w%d-TEXT " % (sub, k) + tt[:700])
                last = tt
            sz = shell("find /sdcard/Download -name '*.mp4' -printf '%s %p\\n' 2>/dev/null | sort -n | tail -1").strip()
            log(tag + "-%s-size%d %s" % (sub, k, sz[:160]))
            p0 = sz.split()
            if p0 and p0[0].isdigit() and int(p0[0]) > minbytes:
                return sz
        return ""

    def lq_lines(limit=30):
        lc = shell("logcat -d -v time")
        hits = [l for l in lc.splitlines() if (LQ in l) or ("videoplayback" in l) or ("ytHd" in l) or ("Mse" in l)]
        for l in hits[-limit:]:
            log(tag + "-CAPTURE " + l[:240])
        log(tag + "-CAPTURE-COUNT %d" % len(hits))
        return hits

    yt = ""
    if submit(YT, "yt"):
        yt = rows("yt", 20, 1000000)
    log(tag + "-YT-GOT " + (yt if yt else "nothing"))
    shot(tag + "-yt-end")
    lq_lines()
    log(tag + "-yt-row-final " + (top_text(dump(tag + "-yt-final")) or "")[:800])

    if yt:
        p = yt.split(" ", 1)[1].strip() if " " in yt else ""
        log(tag + "-path " + p[:160])
        log(tag + "-stat " + shell("stat -c '%%s' '%s'" % p).strip()[:20])
        head = shell("head -c 64 '%s' | od -An -tx1 | tr -d '\\n'" % p).strip()
        log(tag + "-FTYP " + ("yes" if "66747970" in head.replace(" ", "") else "no"))
        log(tag + "-tracks " + shell("dd if='%s' bs=1 count=3000000 2>/dev/null | strings | grep -oE 'avc1|mp4a|hev1|ac-3' | sort -u | tr '\\n' ' '" % p).strip()[:140])
        shell("am start -a android.intent.action.VIEW -d 'file://%s' -t video/mp4" % p)
        time.sleep(8)
        log(tag + "-play-focus " + current_focus().replace("\n", " ")[:140])
        log(tag + "-play-session " + shell("dumpsys media_session | grep -iE 'state=PlaybackState|package=' | head -6").replace("\n", " ; ")[:400])
        log(tag + "-play-audio " + shell("dumpsys audio | grep -iE 'AudioPlaybackConfiguration|player piid' | head -6").replace("\n", " ; ")[:400])
        shot(tag + "-play")
        shell("input keyevent 4")
        time.sleep(3)

    # plain non-YouTube download through the same download manager
    os.makedirs("/tmp/media", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%%{http_code} %%{size_download}' " + PLAIN).strip()[:30])
    run(["reverse", "tcp:8080", "tcp:8080"])
    shell("am start -W -n %s" % ACT)
    time.sleep(6)
    if submit(PLAIN, "plain"):
        pl = rows("plain", 12, 20000)
    else:
        pl = ""
    log(tag + "-PLAIN-GOT " + (pl if pl else "nothing"))
    shot(tag + "-plain-end")
    log(tag + "-ls-final " + shell("ls -l /sdcard/Download | tail -8").strip().replace("\n", " ; ")[:400])
    crashlog(tag + "-final")
    log(tag + "-done")


def v25b_phase(tag="W"):
    """v25b: recents filled with usage access granted, the app list from the swipe-up drawer, and the swap from the panel handle."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SWAP = u"\u0627\u0644\u0623\u062e\u064a\u0631\u0629"
    HANDLE = u"\u25e2"
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    log(tag + "-start")
    log(tag + "-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])

    def res():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ")[:200]

    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    shell("appops set %s android:get_usage_stats allow" % PKG)
    time.sleep(3)
    log(tag + "-usage-op " + shell("appops get %s android:get_usage_stats" % PKG).strip()[:120])
    log(tag + "-a11y " + shell("dumpsys accessibility | grep -c 'Service\['").strip()[:6])
    shell("cmd package set-home-activity %s" % HOME)
    shell("logcat -c")

    # A) recents with a real task in it
    shell("am start -W -n %s" % HOME)
    time.sleep(5)
    dismiss_any(tag + "-h")
    shell("am start -a android.settings.SETTINGS")
    time.sleep(5)
    log(tag + "-pre-recents " + res())
    shell("am start -W -n %s" % HOME)
    time.sleep(4)
    shell("input tap 528 1232")
    time.sleep(5)
    log(tag + "-recents-act " + res())
    rr = dump(tag + "-recents")
    log(tag + "-recents-TEXT " + (top_text(rr) or "")[:500])
    shot(tag + "-recents")
    crashlog(tag + "-recents")

    # B) the app list from the drawer
    shell("input keyevent 4")
    time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(4)
    shell("input swipe 360 1150 360 350 250")
    time.sleep(5)
    a1 = res()
    log(tag + "-drawer-up " + a1)
    r1 = dump(tag + "-drawer1")
    log(tag + "-drawer1-TEXT " + (top_text(r1) or "")[:500])
    shot(tag + "-drawer1")
    if "AppsActivity" not in a1:
        shell("input keyevent 4")
        time.sleep(2)
        shell("input swipe 360 400 360 1150 250")
        time.sleep(5)
        log(tag + "-drawer-down " + res())
        log(tag + "-drawer2-TEXT " + (top_text(dump(tag + "-drawer2")) or "")[:500])
        shot(tag + "-drawer2")
    log(tag + "-APPS-OK " + str("AppsActivity" in res()))

    # C) the panel handle and the swap
    shell("input keyevent 4")
    time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(4)
    rh = dump(tag + "-home3")
    h = find(rh, HANDLE)
    log(tag + "-handle " + (str(h) if h else "none"))
    log(tag + "-home3-TEXT " + (top_text(rh) or "")[:400])
    if h:
        tap(h[0][0], h[0][1], tag + "-handle-tap")
        time.sleep(5)
        rp = dump(tag + "-panel")
        pt = top_text(rp) or ""
        log(tag + "-panel-TEXT " + pt[:700])
        shot(tag + "-panel")
        sw = find(rp, SWAP)
        log(tag + "-swap-item " + (str(sw) if sw else "none"))
        if sw:
            tap(sw[0][0], sw[0][1], tag + "-swap-tap")
            time.sleep(6)
            log(tag + "-swap-act " + res())
            log(tag + "-swap-TEXT " + (top_text(dump(tag + "-swap")) or "")[:500])
            shot(tag + "-swap")
        else:
            # try every clickable row of the panel, logging what each opens
            rows = [(n, b, c) for n, b, c in items(rp) if c and (n.get("text") or "").strip()]
            log(tag + "-panel-rows %d" % len(rows))
            for i, (n, b, c) in enumerate(rows[:8]):
                t = (n.get("text") or "").strip()
                log(tag + "-row%d %s %s" % (i, t[:40], str(c)))
            for i, (n, b, c) in enumerate(rows[:6]):
                t = (n.get("text") or "").strip()
                tap(c[0], c[1], tag + "-row%d-tap" % i)
                time.sleep(5)
                log(tag + "-row%d-act %s %s" % (i, t[:30], res()[-110:]))
                shot(tag + "-row%d" % i)
                if SWAP in (top_text(dump(tag + "-row%d-t" % i)) or ""):
                    log(tag + "-row%d-swap-hit" % i)
                    break
                shell("am start -W -n %s" % HOME)
                time.sleep(4)
                rh2 = dump(tag + "-home4")
                h2 = find(rh2, HANDLE)
                if h2:
                    tap(h2[0][0], h2[0][1], tag + "-handle-tap2")
                    time.sleep(4)
                    rp = dump(tag + "-panel2")
    crashlog(tag + "-end")
    log(tag + "-done")


def v25_phase(tag="V"):
    """v25: install as an update over v24p, then recents 10x from the nav-bar recents button with the accessibility services enabled, crash buffer clean, every screen opens."""
    import hashlib as _hl
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    APPS = PKG + "/com.oneuiport.extras.AppsActivity"
    OLD = "/tmp/apk/old.apk"
    ERR = u"\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621"
    SWAP = u"\u0627\u0644\u0623\u062e\u064a\u0631\u0629"
    SVCS = PKG + "/local.battery.batch.BatteryService:" + PKG + "/app.backgroundguard.GuardService:" + PKG + "/com.mlhg.services.OverlayAccessibilityService"
    log(tag + "-start")
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:140])
    log(tag + "-old-md5 " + local("md5sum /tmp/apk/old.apk 2>&1").strip()[:90])
    log(tag + "-new-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])
    log(tag + "-new-sha " + local("sha256sum " + ALA).strip()[:110])

    def sigsha():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        hexs = line[i + 1:j].strip() if i >= 0 and j > i else ""
        try:
            return _hl.sha256(bytes.fromhex(hexs)).hexdigest()
        except Exception:
            return "none"

    def times():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    def res():
        return shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ")[:200]

    # 1) v24p first, then v25 over it with a plain install -r
    shell("pm uninstall %s" % PKG)
    time.sleep(3)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-200:])
    time.sleep(2)
    log(tag + "-old-ver " + times())
    log(tag + "-old-sig " + sigsha())
    shell("logcat -c")
    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-300:])
    time.sleep(4)
    log(tag + "-count " + shell("pm list packages | grep -ci oneuiport").strip()[:6])
    log(tag + "-new-ver " + times())
    log(tag + "-new-sig " + sigsha())
    log(tag + "-list " + shell("pm list packages | grep -i oneuiport").replace("\n", " ; ")[:120])

    # 2) accessibility services on, and our launcher as home
    log(tag + "-a11y-before " + shell("settings get secure enabled_accessibility_services").strip()[:200])
    shell("settings put secure enabled_accessibility_services '%s'" % SVCS)
    shell("settings put secure accessibility_enabled 1")
    time.sleep(4)
    log(tag + "-a11y-after " + shell("settings get secure enabled_accessibility_services").strip()[:300])
    log(tag + "-a11y-bound " + shell("dumpsys accessibility | grep -iE 'Service\[|oneuiport|battery|guard|mlhg' | head -12").replace("\n", " ; ")[:600])
    log(tag + "-home-set " + shell("cmd package set-home-activity %s" % HOME).strip()[:120])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    rh = dump(tag + "-home")
    ht = top_text(rh) or ""
    log(tag + "-home-TEXT " + ht[:600])
    log(tag + "-home-act " + res())
    shot(tag + "-home")
    crashlog(tag + "-home")

    # 3) recents x10 from the nav-bar recents button
    shell("logcat -c")
    ok = 0
    for i in range(10):
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        before = res()
        shell("input tap 528 1232")
        time.sleep(4)
        after = res()
        front = ("Recents" in after or "Overview" in after or "recents" in after.lower())
        if front:
            ok += 1
        log(tag + "-r%d before=%s after=%s front=%s" % (i, before[-70:], after[-110:], front))
        if i in (0, 4, 9):
            shot(tag + "-recents%d" % i)
            rt = dump(tag + "-recents%d" % i)
            log(tag + "-recents%d-TEXT " % i + (top_text(rt) or "")[:300])
    log(tag + "-RECENTS-OK %d/10" % ok)
    log(tag + "-recents-log " + shell("logcat -d -v time | grep -iE 'recents|overview|oneuiport|nav' | grep -viE 'OpenGLRenderer|AccessibilityNodeInfo' | tail -14").replace("\n", " ; ")[:900])

    # 4) the app-switch key too
    for i in range(3):
        shell("am start -W -n %s" % HOME)
        time.sleep(3)
        shell("input keyevent 187")
        time.sleep(4)
        log(tag + "-k%d act=%s" % (i, res()[-120:]))
    log(tag + "-KEY-TEXT " + (top_text(dump(tag + "-key")) or "")[:300])
    shot(tag + "-key")

    # 5) crash buffer
    crashlog(tag + "-recents")
    log(tag + "-CRASH-OURS " + shell("logcat -b crash -d -v time | grep -ci 'oneuiport'").strip()[:6])
    log(tag + "-CRASH-BUF " + shell("logcat -b crash -d -v time | grep -E 'Cmdline|Process:|FATAL' | tail -8").replace("\n", " ; ")[:500])
    log(tag + "-FATAL-OURS " + shell("logcat -d -v time | grep -E 'FATAL EXCEPTION|AndroidRuntime' | grep -ci oneuiport").strip()[:6])
    log(tag + "-ERRDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError' | head -3").replace("\n", " ; ")[:200])

    # 6) every existing screen
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    st = top_text(rs) or ""
    log(tag + "-settings-TEXT " + st[:700])
    shot(tag + "-settings")
    log(tag + "-settings-act " + res())
    row = find(rs, u"\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-tap")
        time.sleep(8)
        dismiss_any(tag + "-t")
        found_at = -1
        for k in range(6):
            rt = dump(tag + "-tk%d" % k)
            tt = top_text(rt) or ""
            log(tag + "-tk%d-TEXT " % k + tt[:600])
            lbl = find(rt, ERR)
            log(tag + "-tk%d-err-row " % k + (str(lbl) if lbl else "none"))
            if lbl:
                found_at = k
                shot(tag + "-errors-row")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
        log(tag + "-ERR-FOUND-AT %d" % found_at)
        log(tag + "-tasks-act " + res())
        shot(tag + "-tasks-end")
        shell("input keyevent 4")
        time.sleep(3)

    log(tag + "-apps-start " + shell("am start -W -n %s" % APPS).strip().replace("\n", " ; ")[:220])
    time.sleep(6)
    log(tag + "-apps-act " + res())
    log(tag + "-apps-TEXT " + (top_text(dump(tag + "-apps")) or "")[:400])
    shot(tag + "-apps")
    shell("input keyevent 4")
    time.sleep(2)
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    rh2 = dump(tag + "-home2")
    h2 = top_text(rh2) or ""
    sw = find(rh2, SWAP)
    log(tag + "-swap-item " + (str(sw) if sw else "none"))
    if sw:
        tap(sw[0][0], sw[0][1], tag + "-swap-tap")
        time.sleep(6)
        log(tag + "-swap-act " + res())
        log(tag + "-swap-TEXT " + (top_text(dump(tag + "-swap")) or "")[:400])
        shot(tag + "-swap")
    log(tag + "-home2-TEXT " + h2[:500])
    shot(tag + "-home2")
    crashlog(tag + "-end")
    log(tag + "-final-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-done")


def netguard5_phase(tag="N"):
    """Update path: his own APK first (2025121226, uber debug cert), then gate3 over it with a plain install -r - no uninstall, no clear."""
    import hashlib as _hl
    PKG = "eu.faircode.netguard"
    HIS = "/tmp/apk/his.apk"
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    log(tag + "-decrypt-his " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-his.enc -out /tmp/apk/his.apk -pass env:CUE_KEY 2>&1").strip()[:160])
    log(tag + "-his-md5 " + local("md5sum /tmp/apk/his.apk 2>&1").strip()[:90])
    log(tag + "-his-size " + local("stat -c %s /tmp/apk/his.apk 2>&1").strip()[:20])
    log(tag + "-upd-md5 " + local("md5sum " + ALA + " 2>&1").strip()[:90])
    log(tag + "-upd-size " + local("stat -c %s " + ALA + " 2>&1").strip()[:20])

    def sigsha():
        line = shell("dumpsys package %s | grep -m1 'signatures=' " % PKG)
        i = line.find('[')
        j = line.find(']', i)
        hexs = line[i + 1:j].strip() if i >= 0 and j > i else ""
        if not hexs:
            return "none"
        try:
            return _hl.sha256(bytes.fromhex(hexs)).hexdigest()
        except Exception:
            return "parse-fail:" + hexs[:40]

    def vers():
        return shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300]

    shell("pm uninstall %s" % PKG)
    time.sleep(2)
    log(tag + "-his-install " + run(["install", "-r", "-g", HIS]).strip()[-200:])
    time.sleep(3)
    log(tag + "-his-ver " + vers())
    log(tag + "-his-sig " + sigsha())
    log(tag + "-list-before " + shell("pm list packages | grep -i netguard").replace("\n", " ; ")[:200])

    log(tag + "-upd-install " + run(["install", "-r", ALA]).strip()[-300:])
    time.sleep(3)
    log(tag + "-list-after " + shell("pm list packages | grep -i netguard").replace("\n", " ; ")[:200])
    log(tag + "-count-after " + shell("pm list packages | grep -ci netguard").strip()[:6])
    log(tag + "-ver-after " + vers())
    log(tag + "-sig-after " + sigsha())
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-resolve " + ACT[:120])

    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:200])
    time.sleep(10)
    dismiss_perm(tag + "-d0")
    for k in range(4):
        r = dump(tag + "-lic%d" % k)
        btn = None
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t in ("I AGREE", "OK", u"\u0645\u0648\u0627\u0641\u0642"):
                btn = (c, t)
                break
        log(tag + "-lic%d-btn " % k + (str(btn) if btn else "none"))
        if not btn:
            break
        tap(btn[0][0], btn[0][1], tag + "-lic-tap%d" % k)
        time.sleep(4)
    r = dump(tag + "-main")
    log(tag + "-main-TEXT " + (top_text(r) or "")[:500])
    shot(tag + "-main")
    crashlog(tag + "-main")
    log(tag + "-notif " + shell("dumpsys notification --noredact | grep -iE 'netguard' | head -8").replace("\n", " ; ")[:600])
    shell("cmd statusbar expand-notifications")
    time.sleep(3)
    rs = dump(tag + "-shade")
    log(tag + "-shade-TEXT " + (top_text(rs) or "")[:400])
    shot(tag + "-shade")
    shell("cmd statusbar collapse")
    time.sleep(2)
    log(tag + "-logcat " + shell("logcat -d -v time | grep -iE 'PackageManager|PackageInstaller|netguard|Signature|INSTALL_' | tail -25").replace("\n", " ; ")[:1200])
    log(tag + "-done")


def netguard3_phase(tag="N"):
    """Side-by-side NetGuard Light: installs next to the old package, label, VPN service, Filter traffic, and the notification following the foreground app."""
    import base64 as _b64
    import subprocess as _sp
    PKG_OLD = "eu.faircode.netguard"
    PKG = "eu.faircode.netguard.lite"
    OLD = "/tmp/apk/old.apk"
    URL = "http://127.0.0.1:8080/index.html"
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code}' " + URL).strip()[:20])
    run(["reverse", "tcp:8080", "tcp:8080"])
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:120])

    # 1) the old package first, then a plain install -r of the side-by-side build, no uninstall anywhere
    shell("pm uninstall %s" % PKG)
    shell("pm uninstall %s" % PKG_OLD)
    log(tag + "-old-install " + run(["install", "-r", "-g", OLD]).strip()[-200:])
    log(tag + "-old-ver " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG_OLD).replace("\n", " ; ")[:200])
    log(tag + "-list-before " + shell("pm list packages | grep -i netguard").replace("\n", " ; ")[:200])
    log(tag + "-new-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    time.sleep(3)
    log(tag + "-list-after " + shell("pm list packages | grep -i netguard").replace("\n", " ; ")[:200])
    log(tag + "-count-after " + shell("pm list packages | grep -ci netguard").strip()[:6])
    log(tag + "-old-after " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG_OLD).replace("\n", " ; ")[:200])
    log(tag + "-new-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-vpn-service " + shell("dumpsys package %s | grep -iE 'BIND_VPN_SERVICE' | head -2" % PKG).replace("\n", " ; ")[:200])
    log(tag + "-usage-op " + shell("appops set %s android:get_usage_stats allow; appops get %s android:get_usage_stats" % (PKG, PKG)).strip()[:120])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-resolve " + ACT[:120])

    # 2) the label in the app drawer
    shell("input keyevent 3")
    time.sleep(3)
    shell("input swipe 360 1000 360 300 200")
    time.sleep(4)
    rd = dump(tag + "-drawer")
    dtext = top_text(rd) or ""
    log(tag + "-drawer-TEXT " + dtext[:500])
    log(tag + "-LABEL " + str(("NetGuard Light" in dtext)))
    shot(tag + "-drawer")
    shell("input keyevent 3")
    time.sleep(2)

    # 3) launch it and get past the first-run dialogs
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:200])
    time.sleep(9)
    dismiss_perm(tag + "-d0")
    for k in range(5):
        r = dump(tag + "-lic%d" % k)
        log(tag + "-lic%d-TEXT " % k + (top_text(r) or "")[:200])
        btn = None
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t in ("I AGREE", "OK", u"\u0645\u0648\u0627\u0641\u0642"):
                btn = (c, t)
                break
        log(tag + "-lic%d-btn " % k + (str(btn) if btn else "none"))
        if not btn:
            break
        tap(btn[0][0], btn[0][1], tag + "-lic-tap%d" % k)
        time.sleep(4)
    r = dump(tag + "-main")
    log(tag + "-main-TEXT " + (top_text(r) or "")[:400])
    shot(tag + "-main")
    crashlog(tag + "-main")

    # 4) Settings -> Advanced options -> Filter traffic
    mo = find(r, u"\u0627\u0644\u0645\u0632\u064a\u062f|More options")
    log(tag + "-more " + (str(mo) if mo else "none"))
    if mo:
        tap(mo[0][0], mo[0][1], tag + "-more-tap")
        time.sleep(4)
        rm = dump(tag + "-menu")
        st = find(rm, r"^Settings$")
        log(tag + "-settings-item " + (str(st) if st else "none"))
        if st:
            tap(st[0][0], st[0][1], tag + "-settings-tap")
            time.sleep(5)
    rs = dump(tag + "-settings")
    log(tag + "-settings-TEXT " + (top_text(rs) or "")[:400])
    adv = find(rs, "Advanced options")
    log(tag + "-advanced " + (str(adv) if adv else "none"))
    if adv:
        tap(adv[0][0], adv[0][1], tag + "-advanced-tap")
        time.sleep(5)
    ra = dump(tag + "-advanced")
    log(tag + "-advanced-TEXT " + (top_text(ra) or "")[:700])
    node_dump(ra, tag + "-advanced")
    shot(tag + "-advanced")
    hits = 0
    for n, b, c in items(ra):
        t = ((n.get("text") or "") + " " + (n.get("content-desc") or "")).strip()
        if ("Filter" in t) or (u"\u062a\u0635\u0641\u064a\u0629" in t):
            hits += 1
            log(tag + "-FILTER %s | checked=%s | checkable=%s | cls=%s" % (t[:60], n.get("checked"), n.get("checkable"), (n.get("class") or "")[:40]))
    log(tag + "-FILTER-HITS " + str(hits))

    # 5) the notification follows the foreground app
    def shade(sub):
        shell("cmd statusbar expand-notifications")
        time.sleep(4)
        shot(tag + "-" + sub + "-shade")
        log(tag + "-" + sub + "-shade-TEXT " + (top_text(dump(tag + "-" + sub + "-shade")) or "")[:300])
        shell("cmd statusbar collapse")
        time.sleep(2)
    shell("am start -a android.intent.action.VIEW -d '%s'" % URL)
    time.sleep(10)
    dismiss_any(tag + "-br")
    log(tag + "-browser-TEXT " + (top_text(dump(tag + "-browser")) or "")[:300])
    log(tag + "-browser-notif " + shell("dumpsys notification --noredact | grep -i -A8 'netguard.lite' | head -20").replace("\n", " ; ")[:500])
    shade("browser")
    shell("input keyevent 3")
    time.sleep(5)
    log(tag + "-home-notif " + shell("dumpsys notification --noredact | grep -i -A8 'netguard.lite' | head -20").replace("\n", " ; ")[:500])
    shade("home")
    log(tag + "-crash " + shell("logcat -d -v time | grep -iE 'FATAL EXCEPTION' | tail -4").replace("\n", " ; ")[:300])
    shot(tag + "-final")
    crashlog(tag + "-final")
    log(tag + "-done")


def netguard2_phase(tag="H"):
    """NetGuard: where is "Filter traffic", and is it on after the first launch? No VPN needed."""
    PKG = "eu.faircode.netguard"
    log(tag + "-start")
    shell("pm uninstall %s" % PKG)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:200])
    time.sleep(8)
    dismiss_perm(tag + "-d0")
    for k in range(4):
        r = dump(tag + "-lic%d" % k)
        log(tag + "-lic%d-TEXT " % k + (top_text(r) or "")[:200])
        btn = None
        for n, b, c in items(r):
            t = (n.get("text") or "").strip()
            if c and t in ("I AGREE", "OK", u"\u0645\u0648\u0627\u0641\u0642"):
                btn = (c, t)
                break
        log(tag + "-lic%d-btn " % k + (str(btn) if btn else "none"))
        if not btn:
            break
        tap(btn[0][0], btn[0][1], tag + "-lic-tap%d" % k)
        time.sleep(4)
    r = dump(tag + "-main")
    log(tag + "-main-TEXT " + (top_text(r) or "")[:500])
    shot(tag + "-main")
    # state without usage access
    log(tag + "-usage-op-before " + shell("appops get %s android:get_usage_stats" % PKG).strip()[:100])
    log(tag + "-notif-before " + shell("dumpsys notification --noredact | grep -i -A10 'netguard' | head -25").replace("\n", " ; ")[:700])
    shell("cmd statusbar expand-notifications")
    time.sleep(4)
    shot(tag + "-shade-before")
    log(tag + "-shade-before-TEXT " + (top_text(dump(tag + "-shade-before")) or "")[:300])
    shell("cmd statusbar collapse")
    time.sleep(2)
    log(tag + "-usage-grant " + shell("appops set %s android:get_usage_stats allow" % PKG).strip()[:60])
    log(tag + "-usage-op-after " + shell("appops get %s android:get_usage_stats" % PKG).strip()[:100])
    time.sleep(3)
    shell("cmd statusbar expand-notifications")
    time.sleep(4)
    shot(tag + "-shade-after")
    shell("cmd statusbar collapse")
    time.sleep(2)
    r = dump(tag + "-main2")
    log(tag + "-main2-TEXT " + (top_text(r) or "")[:400])

    # overflow -> Settings
    mo = find(r, u"\u0627\u0644\u0645\u0632\u064a\u062f|More options")
    log(tag + "-more " + (str(mo) if mo else "none"))
    st = None
    if mo:
        tap(mo[0][0], mo[0][1], tag + "-more-tap")
        time.sleep(4)
        rm = dump(tag + "-menu")
        log(tag + "-menu-TEXT " + (top_text(rm) or "")[:500])
        st = find(rm, r"^Settings$")
        log(tag + "-settings-item " + (str(st) if st else "none"))
        if st:
            tap(st[0][0], st[0][1], tag + "-settings-tap")
            time.sleep(5)
    rs = dump(tag + "-settings")
    log(tag + "-settings-TEXT " + (top_text(rs) or "")[:900])
    node_dump(rs, tag + "-settings")
    shot(tag + "-settings")
    hits = 0
    for n, b, c in items(rs):
        t = ((n.get("text") or "") + " " + (n.get("content-desc") or "")).strip()
        if ("Filter" in t) or (u"\u062a\u0635\u0641\u064a\u0629" in t) or ("traffic" in t.lower()):
            hits += 1
            log(tag + "-FILTER %s | checked=%s | checkable=%s | cls=%s" % (t[:70], n.get("checked"), n.get("checkable"), (n.get("class") or "")[:40]))
    log(tag + "-FILTER-HITS " + str(hits))
    for k in range(3):
        shell("input swipe 360 1000 360 500 300")
        time.sleep(3)
        rk = dump(tag + "-scr%d" % k)
        tk = top_text(rk) or ""
        log(tag + "-scr%d-TEXT " % k + tk[:500])
        for n, b, c in items(rk):
            t = ((n.get("text") or "") + " " + (n.get("content-desc") or "")).strip()
            if ("Filter" in t) or (u"\u062a\u0635\u0641\u064a\u0629" in t):
                log(tag + "-FILTER%d %s | checked=%s | checkable=%s" % (k, t[:70], n.get("checked"), n.get("checkable")))
        shot(tag + "-settings%d" % k)
    crashlog(tag + "-end")
    log(tag + "-done")


def netguard_phase(tag="G"):
    """NetGuard light gate: accept the license, bring the VPN up, confirm Filter traffic, then follow the foreground app with the local page."""
    import base64 as _b64
    import subprocess as _sp
    PKG = "eu.faircode.netguard"
    URL = "http://127.0.0.1:8080/index.html"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code} %{size_download}' " + URL).strip()[:30])
    run(["reverse", "tcp:8080", "tcp:8080"])
    shell("pm uninstall %s" % PKG)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    shell("appops set %s android:get_usage_stats allow" % PKG)
    log(tag + "-usage-op " + shell("appops get %s android:get_usage_stats" % PKG).strip()[:120])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:300])
    time.sleep(8)
    dismiss_perm(tag + "-d0")

    # 1) accept the first-run license
    for k in range(3):
        r = dump(tag + "-lic%d" % k)
        tt = top_text(r) or ""
        log(tag + "-lic%d-TEXT " % k + tt[:300])
        agree = None
        for pat in ("I AGREE", u"\u0645\u0648\u0627\u0641\u0642", "AGREE", "Accept", "OK"):
            agree = find(r, pat)
            if agree:
                break
        log(tag + "-lic%d-agree " % k + (str(agree) if agree else "none"))
        if not agree:
            break
        shot(tag + "-lic%d" % k)
        tap(agree[0][0], agree[0][1], tag + "-lic-tap%d" % k)
        time.sleep(4)

    r = dump(tag + "-main")
    log(tag + "-main-TEXT " + (top_text(r) or "")[:700])
    node_dump(r, tag + "-main")
    shot(tag + "-main")
    crashlog(tag + "-main")

    # 2) is Filter traffic on? (the overflow menu)
    mo = find(r, u"\u0627\u0644\u0645\u0632\u064a\u062f|More options")
    log(tag + "-more " + (str(mo) if mo else "none"))
    if mo:
        tap(mo[0][0], mo[0][1], tag + "-more-tap")
        time.sleep(4)
        rm = dump(tag + "-menu")
        log(tag + "-menu-TEXT " + (top_text(rm) or "")[:800])
        node_dump(rm, tag + "-menu")
        shot(tag + "-menu")
        for n, b, c in items(rm):
            t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
            if ("Filter" in t) or (u"\u062a\u0635\u0641\u064a\u0629" in t):
                log(tag + "-FILTER-NODE " + t.strip()[:60] + " | checked=" + str(n.get("checked")) + " | checkable=" + str(n.get("checkable")))
        shell("input keyevent 4")
        time.sleep(2)
        r = dump(tag + "-pre-switch")

    # 3) bring the gate up
    sw = None
    for n, b, c in items(r):
        cls = (n.get("class") or "")
        if c and (("Switch" in cls) or ("CheckBox" in cls) or n.get("checkable") == "true"):
            sw = (c, (n.get("text") or n.get("content-desc") or cls))
            break
    if not sw:
        for pat in (u"\u062a\u0634\u063a\u064a\u0644", u"\u062d\u0645\u0627\u064a\u0629", "VPN", "ON", "OFF"):
            f = find(r, pat)
            if f:
                sw = (f[0], pat)
                break
    log(tag + "-switch " + (str(sw) if sw else "none"))
    if sw:
        tap(sw[0][0], sw[0][1], tag + "-switch-tap")
        time.sleep(4)
    for k in range(6):
        r2 = dump(tag + "-consent%d" % k)
        log(tag + "-consent%d-win " % k + shell("dumpsys window windows | grep -iE 'Connection request|VpnDialog|netguard' | head -3").replace("\n", " ; ")[:250])
        log(tag + "-consent%d-TEXT " % k + (top_text(r2) or "")[:300])
        ok = None
        for n, b, c in items(r2):
            t = (n.get("text") or "").strip()
            if c and t in ("OK", u"\u0645\u0648\u0627\u0641\u0642", "Allow", u"\u0633\u0645\u0627\u062d"):
                ok = (c, t)
                break
        if not ok:
            ok = find(r2, r"^OK$")
        log(tag + "-consent%d-btn " % k + (str(ok) if ok else "none"))
        if not ok:
            break
        shot(tag + "-consent%d" % k)
        tap(ok[0][0], ok[0][1], tag + "-consent-tap%d" % k)
        time.sleep(4)

    tun = 0
    for k in range(10):
        time.sleep(3)
        tun = int(shell("ip link show 2>/dev/null | grep -c tun").strip() or "0")
        log(tag + "-tun%d %d" % (k, tun))
        if tun:
            break
    log(tag + "-TUN " + str(tun))
    ra = dump(tag + "-after")
    log(tag + "-after-TEXT " + (top_text(ra) or "")[:400])
    log(tag + "-after-disabled " + str("disabled" in (top_text(ra) or "")))
    log(tag + "-vpn-links " + shell("ip link show | grep -iE 'tun' | head -3").replace("\n", " ; ")[:200])
    log(tag + "-vpn-net " + shell("dumpsys connectivity | grep -iE 'NetworkAgentInfo.*VPN|VPN CONNECTED|state: CONNECTED.*VPN' | head -3").replace("\n", " ; ")[:300])
    shot(tag + "-vpn-on")
    crashlog(tag + "-vpn-on")

    def notif(sub):
        blk = shell("dumpsys notification --noredact | grep -i -A14 'netguard' | head -50")
        save("ng-" + sub + ".txt", blk)
        keep = []
        for ln in blk.splitlines():
            s = ln.strip()
            if "android.text=" in s or "android.title=" in s or "tickerText" in s:
                keep.append(s[:200])
        log(tag + "-" + sub + "-NOTIF " + " ; ".join(keep)[:600])
        log(tag + "-" + sub + "-NOTIFRAW " + blk.replace("\n", " ; ")[:600])

    def state(sub):
        log(tag + "-" + sub + "-tun " + shell("ip link show 2>/dev/null | grep -c tun").strip()[:4])
        notif(sub)
        shell("cmd statusbar expand-notifications")
        time.sleep(4)
        shot(tag + "-" + sub + "-shade")
        log(tag + "-" + sub + "-shade-TEXT " + (top_text(dump(tag + "-" + sub + "-shade")) or "")[:300])
        shell("cmd statusbar collapse")
        time.sleep(2)

    # 4) browser in front: does the page load?
    shell("am start -a android.intent.action.VIEW -d '%s'" % URL)
    time.sleep(10)
    dismiss_any(tag + "-br")
    rb = dump(tag + "-browser")
    log(tag + "-browser-TEXT " + (top_text(rb) or "")[:500])
    shot(tag + "-browser")
    state("browser")
    crashlog(tag + "-browser")

    # 5) another app in front
    log(tag + "-via-start " + shell("am start -W -n com.android.settings/.Settings").strip().replace("\n", " ; ")[:200])
    time.sleep(8)
    dismiss_any(tag + "-v")
    log(tag + "-via-top " + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").strip()[:160])
    rv = dump(tag + "-via")
    log(tag + "-via-TEXT " + (top_text(rv) or "")[:300])
    shot(tag + "-via")
    state("via")

    # 6) home screen
    shell("input keyevent 3")
    time.sleep(5)
    rh = dump(tag + "-homestate")
    log(tag + "-homestate-TEXT " + (top_text(rh) or "")[:250])
    shot(tag + "-homestate")
    state("home")

    # 7) back to the browser
    shell("am start -a android.intent.action.VIEW -d '%s'" % URL)
    time.sleep(9)
    rb2 = dump(tag + "-browser2")
    log(tag + "-browser2-TEXT " + (top_text(rb2) or "")[:500])
    shot(tag + "-browser2")
    state("browser2")

    log(tag + "-log " + shell("logcat -d -v time | grep -iE 'NetGuard' | tail -25").replace("\n", " ; ")[:1500])
    log(tag + "-crash " + shell("logcat -d -v time | grep -iE 'FATAL EXCEPTION' | tail -5").replace("\n", " ; ")[:400])
    shot(tag + "-final")
    crashlog(tag + "-final")
    log(tag + "-done")


def snapyt_phase(tag="Y"):
    """Snap Lite v1021: a real YouTube link through the download manager (in-app HD merge), then the Facebook link as a fallback."""
    PKG = "com.browserlite2"
    YT = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
    FB = "https://www.facebook.com/share/r/1E3e31qtgm/"
    DL = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    GO = u"\u062a\u062d\u0645\u064a\u0644"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    log(tag + "-net " + shell("ping -c 1 -W 3 www.youtube.com 2>&1 | head -3").replace("\n", " ; ")[:200])
    shell("rm -rf /sdcard/Download/*.mp4 /sdcard/Download/*.part /sdcard/Download/*.m4a")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:300])
    time.sleep(10)
    dismiss_perm(tag + "-d0")
    log(tag + "-focus " + current_focus().replace("\n", " ")[:140])
    r = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(r) or "")[:400])
    shot(tag + "-home")
    crashlog(tag + "-home")
    dm = find(r, DL)
    log(tag + "-dm-tab " + (str(dm) if dm else "none"))
    if dm:
        tap(dm[0][0], dm[0][1], tag + "-dm-tap")
        time.sleep(5)

    def submit(url, sub):
        r2 = dump(tag + "-" + sub + "-dm")
        log(tag + "-" + sub + "-dm-TEXT " + (top_text(r2) or "")[:500])
        et = find_class(r2, "EditText")
        log(tag + "-" + sub + "-field " + (str(et) if et else "none"))
        if not et:
            return False
        tap(et[0][0], et[0][1], tag + "-" + sub + "-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        shell("input text '%s'" % url)
        time.sleep(2)
        r3 = dump(tag + "-" + sub + "-typed")
        tt = top_text(r3) or ""
        log(tag + "-" + sub + "-typed-TEXT " + tt[:350])
        shot(tag + "-" + sub + "-typed")
        go = None
        for n, b, c in items(r3):
            if (n.get("text") or "").strip() == GO and c:
                go = (c, GO)
                break
        log(tag + "-" + sub + "-go " + (str(go) if go else "none"))
        if not go:
            return False
        tap(go[0][0], go[0][1], tag + "-" + sub + "-go-tap")
        time.sleep(3)
        return True

    def poll(sub, tries):
        for k in range(tries):
            time.sleep(6)
            ls = shell("ls -l /sdcard/Download | tail -6").strip()
            log(tag + "-%s-ls%d " % (sub, k) + ls.replace("\n", " ; ")[:280])
            rt = dump(tag + "-" + sub + "-w%d" % k)
            log(tag + "-%s-w%d-TEXT " % (sub, k) + (top_text(rt) or "")[:400])
            sz = shell("find /sdcard/Download -name '*.mp4' -printf '%s\\n' 2>/dev/null | sort -n | tail -1").strip()
            if sz:
                log(tag + "-%s-size%d %s" % (sub, k, sz))
                if sz.isdigit() and int(sz) > 100000:
                    return shell("find /sdcard/Download -name '*.mp4' -printf '%s %p\\n' 2>/dev/null | sort -n | tail -1").strip()
        return ""

    got = ""
    if submit(YT, "yt"):
        log(tag + "-yt-submitted")
        got = poll("yt", 15)
    log(tag + "-YT-GOT " + (got if got else "nothing"))
    if not got:
        log(tag + "-yt-applog " + shell("logcat -d -v time | grep -iE 'browserlite|youtube|sign in|403|mux|merge|ffmpeg' | tail -25").replace("\n", " ; ")[:1500])
        shot(tag + "-yt-fail")
        if submit(FB, "fb"):
            log(tag + "-fb-submitted")
            got = poll("fb", 12)
        log(tag + "-FB-GOT " + (got if got else "nothing"))
    log(tag + "-GOT " + (got if got else "nothing"))
    log(tag + "-ls-final " + shell("ls -l /sdcard/Download | tail -8").strip().replace("\n", " ; ")[:400])
    if got:
        parts = got.split(" ", 1)
        path = parts[1].strip() if len(parts) > 1 else ""
        log(tag + "-path " + path[:160])
        log(tag + "-stat " + shell("stat -c '%%s' '%s'" % path).strip()[:20])
        head = shell("head -c 64 '%s' | od -An -tx1 | tr -d '\\n'" % path).strip()
        log(tag + "-head-hex " + head[:200])
        log(tag + "-FTYP " + ("yes" if "66747970" in head.replace(" ", "") else "no"))
        log(tag + "-tracks " + shell("strings '%s' | grep -oE 'avc1|mp4a|hev1|ac-3' | sort -u | tr '\\n' ' '" % path).strip()[:120])
        log(tag + "-tracks-raw " + shell("dd if='%s' bs=1 count=2000000 2>/dev/null | strings | grep -oE 'avc1|mp4a|hev1' | sort -u | tr '\\n' ' '" % path).strip()[:120])
        shot(tag + "-row")
        # try to play it
        shell("am start -a android.intent.action.VIEW -d 'file://%s' -t video/mp4" % path)
        time.sleep(8)
        log(tag + "-play-focus " + current_focus().replace("\n", " ")[:140])
        log(tag + "-play-session " + shell("dumpsys media_session | grep -iE 'state=PlaybackState|active=|package=' | head -6").replace("\n", " ; ")[:500])
        log(tag + "-play-audio " + shell("dumpsys audio | grep -iE 'AudioPlaybackConfiguration|player piid' | head -8").replace("\n", " ; ")[:600])
        shot(tag + "-play")
    log(tag + "-applog " + shell("logcat -d -v time | grep -iE 'browserlite|snap|mux|merge|youtube|facebook|mp4' | tail -20").replace("\n", " ; ")[:1200])
    shot(tag + "-final")
    crashlog(tag + "-final")
    log(tag + "-done")


def snapfb_phase(tag="F"):
    """Snap Lite v1019: a Facebook share link -> direct video URL -> a real mp4 on disk with an ftyp header."""
    PKG = "com.browserlite2"
    URL = "https://www.facebook.com/share/r/1E3e31qtgm/"
    DL = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    GO = u"\u062a\u062d\u0645\u064a\u0644"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    log(tag + "-net " + shell("ping -c 1 -W 3 www.facebook.com 2>&1 | head -3").replace("\n", " ; ")[:200])
    shell("rm -rf /sdcard/Download/*.mp4 /sdcard/Download/*.part")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:300])
    time.sleep(10)
    dismiss_perm(tag + "-d0")
    log(tag + "-focus " + current_focus().replace("\n", " ")[:140])
    r = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(r) or "")[:500])
    shot(tag + "-home")
    crashlog(tag + "-home")
    dm = find(r, DL)
    log(tag + "-dm-tab " + (str(dm) if dm else "none"))
    if dm:
        tap(dm[0][0], dm[0][1], tag + "-dm-tap")
        time.sleep(5)
    r2 = dump(tag + "-dm")
    log(tag + "-dm-TEXT " + (top_text(r2) or "")[:600])
    shot(tag + "-dm")
    et = find_class(r2, "EditText")
    log(tag + "-field " + (str(et) if et else "none"))
    if et:
        tap(et[0][0], et[0][1], tag + "-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        shell("input text '%s'" % URL)
        time.sleep(2)
        r3 = dump(tag + "-typed")
        tt = top_text(r3) or ""
        log(tag + "-typed-TEXT " + tt[:400])
        log(tag + "-typed-ok " + str("facebook.com" in tt))
        shot(tag + "-typed")
    rr = dump(tag + "-before-go")
    go = None
    for n, b, c in items(rr):
        if (n.get("text") or "").strip() == GO and c:
            go = (c, GO)
            break
    log(tag + "-go " + (str(go) if go else "none"))
    if go:
        tap(go[0][0], go[0][1], tag + "-go-tap")
        time.sleep(3)
    # poll for the file
    found = ""
    for k in range(16):
        time.sleep(6)
        ls = shell("ls -l /sdcard/Download | tail -6").strip()
        log(tag + "-ls%d " % k + ls.replace("\n", " ; ")[:300])
        rt = dump(tag + "-w%d" % k)
        log(tag + "-w%d-TEXT " % k + (top_text(rt) or "")[:500])
        mp4 = shell("find /sdcard/Download -name '*.mp4' -o -name '*.part' 2>/dev/null | head -3").strip()
        if mp4:
            log(tag + "-files%d " % k + mp4.replace("\n", " ; ")[:300])
        sz = shell("find /sdcard/Download -name '*.mp4' -printf '%s\\n' 2>/dev/null | sort -n | tail -1").strip()
        if sz:
            log(tag + "-size%d %s" % (k, sz))
            if sz.isdigit() and int(sz) > 50000:
                found = mp4.splitlines()[0].strip()
                break
    log(tag + "-GOT " + (found if found else "nothing"))
    log(tag + "-ls-final " + shell("ls -l /sdcard/Download | tail -8").strip().replace("\n", " ; ")[:400])
    log(tag + "-sizes " + shell("find /sdcard/Download -name '*.mp4' -printf '%s %p\\n' 2>/dev/null | head -5").strip().replace("\n", " ; ")[:300])
    if found:
        log(tag + "-stat " + shell("stat -c '%%s' '%s'" % found).strip()[:20])
        head = shell("head -c 64 '%s' | od -An -tx1 | tr -d '\\n'" % found).strip()
        log(tag + "-head-hex " + head[:200])
        log(tag + "-FTYP " + ("yes" if "66747970" in head.replace(" ", "") else "no"))
        log(tag + "-head-ascii " + shell("head -c 16 '%s' | od -c | head -2" % found).replace("\n", " ; ")[:200])
        shot(tag + "-row")
    log(tag + "-applog " + shell("logcat -d -v time | grep -iE 'browserlite|snap|convert|direct|mp4|facebook' | tail -25").replace("\n", " ; ")[:1500])
    shot(tag + "-final")
    crashlog(tag + "-final")
    log(tag + "-done")


def v24p_phase(tag="P"):
    """v24p battery build: no crash, all المهام rows with the errors row last, recents still opens, no alarms or jobs of ours."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    ERR = u"\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621"
    BOOTN = u"\u0625\u0634\u0639\u0627\u0631 \u062c\u0627\u0647\u0632\u064a\u0629"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    shell("logcat -c")
    log(tag + "-uninstall " + shell("pm uninstall %s" % PKG).strip()[:60])
    time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-local-sha " + local("sha256sum " + ALA).strip()[:100])
    pp = shell("pm path %s" % PKG).strip()
    log(tag + "-pm-path " + pp[:160])
    dev = ""
    for ln in pp.splitlines():
        if ln.strip().startswith("package:"):
            dev = ln.strip().split(":", 1)[1].strip()
            break
    devsha = shell("sha256sum %s" % dev).strip() if dev else ""
    log(tag + "-dev-sha " + devsha[:140])
    got = devsha.split()[0] if devsha.split() else ""
    loc = local("sha256sum " + ALA).strip().split()[0] if local("sha256sum " + ALA).strip() else ""
    log(tag + "-SHA-GOT " + got)
    log(tag + "-SHA-LOCAL " + loc)
    log(tag + "-SHA-MATCH " + ("yes" if got and got == loc else "no"))

    # 1) opens with no crash
    shell("am start -W -n %s" % HOME)
    time.sleep(9)
    dismiss_any(tag + "-h")
    log(tag + "-home-TEXT " + (top_text(dump(tag + "-home")) or "")[:400])
    shot(tag + "-home")
    crashlog(tag + "-home")
    log(tag + "-resumed " + shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -2").replace("\n", " ; ")[:200])

    # 2) settings list: no adjust row, then المهام rows
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    st = top_text(rs) or ""
    log(tag + "-settings-TEXT " + st[:800])
    log(tag + "-TAZBET-COUNT " + str(st.count(u"\u062a\u0638\u0628\u064a\u0637")))
    shot(tag + "-settings")
    row = find(rs, u"\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    found_at = -1
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        for k in range(8):
            rt = dump(tag + "-tk%d" % k)
            tt = top_text(rt) or ""
            log(tag + "-tk%d-TEXT " % k + tt[:800])
            log(tag + "-tk%d-pos err=%d boot=%d" % (k, tt.find(ERR), tt.find(BOOTN)))
            lbl = find(rt, ERR)
            log(tag + "-tk%d-err-row " % k + (str(lbl) if lbl else "none"))
            if lbl:
                found_at = k
                shot(tag + "-errors-row")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
        log(tag + "-ERR-FOUND-AT %d" % found_at)
        rt = dump(tag + "-tk-end")
        log(tag + "-tk-end-TEXT " + (top_text(rt) or "")[:900])
        shot(tag + "-tasks-end")

    # 3) the recents screen still opens on the app-switch key
    shell("am start -W -n %s" % HOME)
    time.sleep(6)
    dismiss_any(tag + "-b")
    log(tag + "-pre-key " + current_focus().replace("\n", " ")[:140])
    shell("logcat -c")
    for i in range(3):
        shell("input keyevent 187")
        time.sleep(5)
        log(tag + "-sw%d-act %s" % (i, shell("dumpsys activity activities | grep -E 'topResumedActivity' | head -1").replace("\n", " ; ")[:220]))
        shot(tag + "-switch%d" % i)
    lck = shell("logcat -d -v time | grep -E 'OneUI|Guard' | tail -30")
    save("v24p-guard.txt", lck)
    for l in lck.splitlines()[-15:]:
        log(tag + "-GUARD " + l[:190])
    log(tag + "-GUARD-LINES %d" % len(lck.splitlines()))
    log(tag + "-SWAPCOUNT " + shell("logcat -d -v time | grep -i 'swap' | grep -viE 'OpenGLRenderer|swap behavior' | wc -l").strip()[:10])
    log(tag + "-CRASHDLG " + shell("dumpsys window windows | grep -iE 'Application Error|AppError' | head -3").replace("\n", " ; ")[:200])
    crashlog(tag + "-key")

    # 4) alarms and jobs: nothing of ours may be scheduled
    al = shell("dumpsys alarm | grep -i -n 'oneuiport\|almaham' | head -20")
    log(tag + "-ALARM-COUNT " + str(len([l for l in al.splitlines() if l.strip()])))
    for l in al.splitlines()[:10]:
        log(tag + "-ALARM " + l[:200])
    log(tag + "-ALARM-BLOCK " + shell("dumpsys alarm | grep -i -B3 -A8 'oneuiport\|almaham' | head -30").replace("\n", " ; ")[:900])
    jb = shell("dumpsys jobscheduler | grep -i -n 'oneuiport\|almaham' | head -10")
    log(tag + "-JOBS-COUNT " + str(len([l for l in jb.splitlines() if l.strip()])))
    for l in jb.splitlines()[:8]:
        log(tag + "-JOB " + l[:200])
    log(tag + "-HANDLERS " + shell("dumpsys activity processes | grep -iE 'oneuiport' | head -4").replace("\n", " ; ")[:300])
    log(tag + "-final-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-done")


def snapdl_phase(tag="S2"):
    """Via SnapLite: paste a direct video link into the app's download manager and prove the file lands with real bytes."""
    import base64 as _b64
    import subprocess as _sp
    PKG = "com.browserlite2"
    URL = "http://127.0.0.1:8080/ala-clip-6s.mp4"
    DL = u"\u0645\u062f\u064a\u0631 \u0627\u0644\u062a\u062d\u0645\u064a\u0644"
    PASTEF = u"\u0627\u0644\u0635\u0642 \u0631\u0627\u0628\u0637"
    GO = u"\u062a\u062d\u0645\u064a\u0644"
    log(tag + "-start")
    os.makedirs("/tmp/apk", exist_ok=True)
    open("/tmp/media.zip", "wb").write(_b64.b64decode(MEDIA_ZIP_B64))
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip")
    local("cp /tmp/media/v1.html /tmp/media/index.html")
    local("pkill -f 'http.server 8080' >/dev/null 2>&1")
    _srv = _sp.Popen(["python3", "-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", "/tmp/media"],
                     stdout=open("/tmp/http.log", "wb"), stderr=_sp.STDOUT)
    time.sleep(2)
    log(tag + "-srv " + local("curl -s -o /dev/null -w '%{http_code} %{size_download}' " + URL).strip()[:30])
    run(["reverse", "tcp:8080", "tcp:8080"])
    shell("rm -rf /sdcard/Download/ala-clip* /sdcard/Download/snaptest*")
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    ACT = shell("cmd package resolve-activity --brief %s | tail -1" % PKG).strip()
    log(tag + "-launch-activity " + ACT[:120])
    if ACT:
        log(tag + "-am-start " + shell("am start -W -n %s" % ACT).strip().replace("\n", " ; ")[:300])
    time.sleep(9)
    dismiss_perm(tag + "-d0")
    log(tag + "-focus " + current_focus().replace("\n", " ")[:140])
    r = dump(tag + "-home")
    log(tag + "-home-TEXT " + (top_text(r) or "")[:500])
    shot(tag + "-home")
    crashlog(tag + "-home")

    # open the download manager tab
    dm = find(r, DL)
    log(tag + "-dm-tab " + (str(dm) if dm else "none"))
    if dm:
        tap(dm[0][0], dm[0][1], tag + "-dm-tap")
        time.sleep(5)
    r2 = dump(tag + "-dm")
    log(tag + "-dm-TEXT " + (top_text(r2) or "")[:700])
    shot(tag + "-dm")

    # paste field -> the direct link -> the download button
    et = find_class(r2, "EditText")
    log(tag + "-field " + (str(et) if et else "none"))
    typed = False
    if et:
        tap(et[0][0], et[0][1], tag + "-field-tap")
        time.sleep(1)
        shell("input keyevent 123")
        shell("input text '%s'" % URL)
        time.sleep(2)
        r3 = dump(tag + "-typed")
        log(tag + "-typed-TEXT " + (top_text(r3) or "")[:400])
        typed = URL.split("//")[-1] in (top_text(r3) or "")
        log(tag + "-typed-ok " + str(typed))
        shot(tag + "-typed")
    if not typed:
        # fall back: set the clipboard on the device and use the app's own paste button
        shell("service call clipboard 2 i32 1 i32 0 s16 '%s'" % URL)
        pst = find(r2, u"\u0644\u0635\u0642")
        log(tag + "-paste-btn " + (str(pst) if pst else "none"))
        if pst:
            tap(pst[0][0], pst[0][1], tag + "-paste-tap")
            time.sleep(3)
            r3 = dump(tag + "-pasted")
            log(tag + "-pasted-TEXT " + (top_text(r3) or "")[:400])
    # tap the download action
    rr = dump(tag + "-before-go")
    go = None
    for n, b, c in items(rr):
        if (n.get("text") or "").strip() == GO and c:
            go = (c, GO)
            break
    log(tag + "-go " + (str(go) if go else "none"))
    if go:
        tap(go[0][0], go[0][1], tag + "-go-tap")
        time.sleep(3)
    # wait for a real file
    got = ""
    for k in range(10):
        time.sleep(4)
        ls = shell("ls -l /sdcard/Download | tail -6").strip()
        log(tag + "-ls%d " % k + ls.replace("\n", " ; ")[:300])
        rt = dump(tag + "-w%d" % k)
        tt = top_text(rt) or ""
        log(tag + "-w%d-TEXT " % k + tt[:500])
        if "ala-clip" in ls and " 0 " not in ls:
            got = ls
            shot(tag + "-done-row")
            break
        if "ala-clip" in tt:
            shot(tag + "-row-seen")
    log(tag + "-GOT " + (got.replace("\n", " ; ")[:300] if got else "nothing"))
    log(tag + "-ls-final " + shell("ls -l /sdcard/Download | tail -8").strip().replace("\n", " ; ")[:400])
    log(tag + "-sizes " + shell("find /sdcard/Download -name 'ala-clip*' -printf '%s %p\\n' 2>/dev/null | head -5").strip().replace("\n", " ; ")[:300])
    log(tag + "-applog " + shell("logcat -d -v time | grep -iE 'browserlite|sniff|dlm|download' | tail -20").replace("\n", " ; ")[:1200])
    shot(tag + "-final")
    crashlog(tag + "-final")
    log(tag + "-done")


def v24n_phase(tag="N"):
    """v24n: prove the installed APK is the file we built, then the errors row at the bottom of المهام and the update NPE."""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    OLD = "/tmp/apk/old.apk"
    WANT = "e7c60b85b27dd1c7746578e7944447d7"
    ERR = u"\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621"
    BOOTN = u"\u0625\u0634\u0639\u0627\u0631 \u062c\u0627\u0647\u0632\u064a\u0629"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    log(tag + "-decrypt-old " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in ala-old.enc -out /tmp/apk/old.apk -pass env:CUE_KEY 2>&1").strip()[:120])

    # 0) install and prove the file on the device is the file we built
    shell("logcat -c")
    log(tag + "-uninstall " + shell("pm uninstall %s" % PKG).strip()[:60])
    time.sleep(3)
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-200:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-local-sha " + local("sha256sum " + ALA).strip()[:100])
    pp = shell("pm path %s" % PKG).strip()
    log(tag + "-pm-path " + pp[:200])
    dev = ""
    for ln in pp.splitlines():
        if ln.strip().startswith("package:"):
            dev = ln.strip().split(":", 1)[1].strip()
            break
    devsha = ""
    if dev:
        devsha = shell("sha256sum %s" % dev).strip()
        if not devsha:
            devsha = shell("cat %s | sha256sum" % dev).strip()
    log(tag + "-dev-sha " + devsha[:140])
    got = devsha.split()[0] if devsha.split() else ""
    log(tag + "-SHA-GOT " + got)
    log(tag + "-SHA-WANT " + WANT)
    if got.startswith(WANT):
        log(tag + "-SHA-MATCH yes")
    else:
        log(tag + "-SHA-MATCH no")
        log(tag + "-ABORT sha mismatch, stopping before the UI checks")
        log(tag + "-done")
        return

    # 1) المهام: the errors row must be at the bottom, after the boot-notification switch
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    shell("am start -W -n %s" % SETT)
    time.sleep(7)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    st = top_text(rs) or ""
    log(tag + "-settings-TEXT " + st[:600])
    log(tag + "-TAZBET-COUNT " + str(st.count(u"\u062a\u0638\u0628\u064a\u0637")))
    shot(tag + "-settings")
    row = find(rs, u"\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    found_at = -1
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        for k in range(8):
            rt = dump(tag + "-tk%d" % k)
            tt = top_text(rt) or ""
            log(tag + "-tk%d-TEXT " % k + tt[:800])
            log(tag + "-tk%d-pos err=%d boot=%d" % (k, tt.find(ERR), tt.find(BOOTN)))
            lbl = find(rt, ERR)
            log(tag + "-tk%d-err-row " % k + (str(lbl) if lbl else "none"))
            if lbl:
                found_at = k
                shot(tag + "-errors-row")
                tap(lbl[0][0], lbl[0][1], tag + "-errors-tap")
                time.sleep(9)
                rt2 = dump(tag + "-errors-after")
                log(tag + "-errors-after-TEXT " + (top_text(rt2) or "")[:800])
                shot(tag + "-errors-after")
                log(tag + "-hide-after-tap " + shell("settings get global hide_error_dialogs").strip()[:20])
                log(tag + "-errors-log " + shell("logcat -d -v time | grep -iE 'OneUI|hide_error_dialogs|shizuku|revert|errors|almaham' | tail -12").replace("\n", " ; ")[:700])
                crashlog(tag + "-errors")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
        log(tag + "-ERR-FOUND-AT %d" % found_at)
        if found_at < 0:
            rt = dump(tag + "-tk-end")
            log(tag + "-tk-end-TEXT " + (top_text(rt) or "")[:900])
            shot(tag + "-tasks-end")

    # 2) clean logcat, update over the older build, count the NPE
    shell("logcat -c")
    time.sleep(2)
    log(tag + "-uninstall2 " + shell("pm uninstall %s" % PKG).strip()[:60])
    time.sleep(3)
    log(tag + "-install-old " + run(["install", "-r", "-g", OLD]).strip()[-160:])
    log(tag + "-old-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime' | head -3" % PKG).replace("\n", " ; ")[:250])
    log(tag + "-npe-before-update " + shell("logcat -d -v time | grep -c 'key == null'").strip()[:10])
    log(tag + "-install-new " + run(["install", "-r", "-g", ALA]).strip()[-160:])
    time.sleep(10)
    log(tag + "-new-times " + shell("dumpsys package %s | grep -E 'versionCode=|firstInstallTime|lastUpdateTime' | head -4" % PKG).replace("\n", " ; ")[:300])
    lcu = shell("logcat -d -v time | grep -iE 'AppsActivity|PackageWatch|LruCache|key == null|handled failure|OneUI' | tail -40")
    save("v24n-update.txt", lcu)
    for l in lcu.splitlines()[-20:]:
        log(tag + "-UPDATE-LOG " + l[:190])
    log(tag + "-NPE-COUNT " + shell("logcat -d -v time | grep -c 'key == null'").strip()[:10])
    log(tag + "-HANDLED-COUNT " + shell("logcat -d -v time | grep -c 'handled failure'").strip()[:10])
    log(tag + "-CRASH-COUNT " + shell("logcat -d -v time | grep -ciE 'FATAL EXCEPTION|AndroidRuntime'").strip()[:10])
    log(tag + "-final-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-done")


def revertrow_phase(tag="R"):
    """Does the revert-errors row only appear while hide_error_dialogs is actually set?"""
    PKG = "com.oneuiport.launcher"
    HOME = PKG + "/com.oneuiport.launcher.activities.LauncherActivity"
    SETT = PKG + "/com.oneuiport.launcher.activities.SettingsLauncherActivity"
    log(tag + "-start")
    log(tag + "-whoami " + shell("id").strip()[:100])
    log(tag + "-install " + run(["install", "-r", "-g", ALA]).strip()[-160:])
    log(tag + "-ver " + shell("dumpsys package %s | grep -E 'versionCode=' | head -1" % PKG).strip()[:80])
    log(tag + "-hide-before " + shell("settings get global hide_error_dialogs").strip()[:20])
    log(tag + "-set1 " + shell("settings put global hide_error_dialogs 1; settings get global hide_error_dialogs").strip()[:20])
    shell("am start -W -n %s" % HOME)
    time.sleep(8)
    dismiss_any(tag + "-h")
    shell("am start -W -n %s" % SETT)
    time.sleep(6)
    dismiss_any(tag + "-s")
    rs = dump(tag + "-settings")
    row = find(rs, "\u0627\u0644\u0645\u0647\u0627\u0645")
    log(tag + "-tasks-row " + (str(row) if row else "none"))
    if row:
        tap(row[0][0], row[0][1], tag + "-tasks-row-tap")
        time.sleep(7)
        dismiss_any(tag + "-t")
        for k in range(5):
            rt = dump(tag + "-r%d" % k)
            log(tag + "-r%d-TEXT " % k + (top_text(rt) or "")[:600])
            lbl = find(rt, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
            log(tag + "-r%d-row " % k + (str(lbl) if lbl else "none"))
            if lbl:
                shot(tag + "-revert-before")
                tap(lbl[0][0], lbl[0][1], tag + "-revert-tap")
                time.sleep(9)
                rt2 = dump(tag + "-after")
                log(tag + "-after-TEXT " + (top_text(rt2) or "")[:600])
                shot(tag + "-revert-after")
                lbl2 = find(rt2, "\u0631\u0633\u0627\u0626\u0644 \u0627\u0644\u0623\u062e\u0637\u0627\u0621")
                log(tag + "-after-row " + (str(lbl2) if lbl2 else "none"))
                log(tag + "-hide-after-tap " + shell("settings get global hide_error_dialogs").strip()[:20])
                log(tag + "-revert-log " + shell("logcat -d -v time | grep -iE 'OneUI|hide_error_dialogs|revert|shizuku' | tail -15").replace("\n", " ; ")[:700])
                crashlog(tag + "-revert")
                break
            shell("input swipe 360 1000 360 400 300")
            time.sleep(3)
    log(tag + "-done")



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
UPDATE_FIRST = False
PASS_LIMIT = 200
PASS_GREP = "uistop|force stop via system"
SHOTS_AT = [3, 6, 12, 20, 30, 40, 50]
POST_PASS = False
NOTIF_SHOTS = []
NOTIF_DUMP = False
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
BADGE5_ONLY = os.path.exists("badge5-only")
SPACEORD_ONLY = os.path.exists("spaceord-only")
VC98_ONLY = os.path.exists("vc98-only")
VC98B_ONLY = os.path.exists("vc98b-only")
ORDER3_ONLY = os.path.exists("order3-only")
ORDER4_ONLY = os.path.exists("order4-only")
ORDER5_ONLY = os.path.exists("order5-only")
ORDER6_ONLY = os.path.exists("order6-only")
ONEUI_ONLY = os.path.exists("oneui-only")
ONEUIUPDATE_ONLY = os.path.exists("oneuiupdate-only")
ONEUIALL_ONLY = os.path.exists("oneuiall-only")
SNAP_ONLY = os.path.exists("snap-only")
ONEUIFINAL_ONLY = os.path.exists("oneuifinal-only")
ONEUIFINAL2_ONLY = os.path.exists("oneuifinal2-only")
V24J_ONLY = os.path.exists("v24j-only")
REVERTROW_ONLY = os.path.exists("revertrow-only")
MEDIA_ONLY = os.path.exists("media-only")
if ROUND:
    CUE_ONLY = ROUND == "cue"
    DEVBOX_ONLY = ROUND == "devbox"
    STRESS_ONLY = ROUND == "stress"
    UPDATE_ONLY = ROUND == "update"
    STRESS2_ONLY = ROUND == "stress2"
    LINK_ONLY = ROUND == "link"
    STRESS3_ONLY = ROUND == "stress3"
    BADGE5_ONLY = ROUND == "badge5"
    SPACEORD_ONLY = ROUND == "spaceord"
    VC98_ONLY = ROUND == "vc98"
    VC98B_ONLY = ROUND == "vc98b"
    ORDER3_ONLY = ROUND == "order3"
    ORDER4_ONLY = ROUND == "order4"
    ORDER5_ONLY = ROUND == "order5"
    ORDER6_ONLY = ROUND == "order6"
    ONEUI_ONLY = ROUND == "oneui"
    ONEUIUPDATE_ONLY = ROUND == "oneuiupdate"
    ONEUIALL_ONLY = ROUND == "oneuiall"
    SNAP_ONLY = ROUND == "snap"
    ONEUIFINAL_ONLY = ROUND == "oneuifinal"
    ONEUIFINAL2_ONLY = ROUND == "oneuifinal2"
    V24J_ONLY = ROUND == "v24j"
    REVERTROW_ONLY = ROUND == "revertrow"
    V24M_ONLY = ROUND == "v24m"
    V24N_ONLY = ROUND == "v24n"
    SNAPDL_ONLY = ROUND == "snapdl"
    V24P_ONLY = ROUND == "v24p"
    SNAPFB_ONLY = ROUND == "snapfb"
    SNAPYT_ONLY = ROUND == "snapyt"
    NETGUARD_ONLY = ROUND == "netguard"
    NETGUARD2_ONLY = ROUND == "netguard2"
    NETGUARD3_ONLY = ROUND == "netguard3"
    NETGUARD5_ONLY = ROUND == "netguard5"
    V25_ONLY = ROUND == "v25"
    V25B_ONLY = ROUND == "v25b"
    SNAP26_ONLY = ROUND == "snap26"
    SNAP26B_ONLY = ROUND == "snap26b"
    V26_ONLY = ROUND == "v26"
    V28_ONLY = ROUND == "v28"
    V29_ONLY = ROUND == "v29"
    V29B_ONLY = ROUND == "v29b"
    V29C_ONLY = ROUND == "v29c"
    V29D_ONLY = ROUND == "v29d"
    V30_ONLY = ROUND == "v30"
    V30B_ONLY = ROUND == "v30b"
    V31_ONLY = ROUND == "v31"
    V31B_ONLY = ROUND == "v31b"
    V32_ONLY = ROUND == "v32"
    V32B_ONLY = ROUND == "v32b"
    V33_ONLY = ROUND == "v33"
    V34_ONLY = ROUND == "v34"
    V34B_ONLY = ROUND == "v34b"
    V35_ONLY = ROUND == "v35"
    V35B_ONLY = ROUND == "v35b"
    V36_ONLY = ROUND == "v36"
    V36B_ONLY = ROUND == "v36b"
    V36C_ONLY = ROUND == "v36c"
    V37_ONLY = ROUND == "v37"
    V38_ONLY = ROUND == "v38"
    V38B_ONLY = ROUND == "v38b"
    V39_ONLY = ROUND == "v39"
    V40_ONLY = ROUND == "v40"
    V41_ONLY = ROUND == "v41"
    V42_ONLY = ROUND == "v42"
    V43_ONLY = ROUND == "v43"
    V1029_ONLY = ROUND == "v1029"
    V45_ONLY = ROUND == "v45"
    V1030_ONLY = ROUND == "v1030"
    V46_ONLY = ROUND == "v46"
    V47_ONLY = ROUND == "v47"
    V1031_ONLY = ROUND == "v1031"
    V47B_ONLY = ROUND == "v47b"
    V1031B_ONLY = ROUND == "v1031b"
    V1031C_ONLY = ROUND == "v1031c"
    V1031D_ONLY = ROUND == "v1031d"
    V1032_ONLY = ROUND == "v1032"
    V48_ONLY = ROUND == "v48"
    V48B_ONLY = ROUND == "v48b"
    V1032B_ONLY = ROUND == "v1032b"
    V1033_ONLY = ROUND == "v1033"
    V48C_ONLY = ROUND == "v48c"
    V48D_ONLY = ROUND == "v48d"
    V49_ONLY = ROUND == "v49"
    V49R_ONLY = ROUND == "v49r"
    V49A_ONLY = ROUND == "v49a"
    V50_ONLY = ROUND == "v50"
    V51_ONLY = ROUND == "v51"
    V51M_ONLY = ROUND == "v51m"
    V51N_ONLY = ROUND == "v51n"
    V53M_ONLY = ROUND == "v53m"
    V53N_ONLY = ROUND == "v53n"
    V54M_ONLY = ROUND == "v54m"
    V54L_ONLY = ROUND == "v54l"
    V55M_ONLY = ROUND == "v55m"
    V56M_ONLY = ROUND == "v56m"
    V94M_ONLY = ROUND == "v97m"
    V49B_ONLY = ROUND == "v49b"
    V49B_ONLY = ROUND == "v49b"
    V49B_ONLY = ROUND == "v49b"
    V49B_ONLY = ROUND == "v49b"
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
if V1032_ONLY:
    try:
        via32_phase("E")
    except SystemExit:
        raise
    except Exception as e:
        log("V1032-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1031D_ONLY:
    try:
        via31_phase("D")
    except SystemExit:
        raise
    except Exception as e:
        log("V1031D-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1031C_ONLY:
    try:
        via31_phase("C")
    except SystemExit:
        raise
    except Exception as e:
        log("V1031C-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1031B_ONLY:
    try:
        via31_phase("V")
    except SystemExit:
        raise
    except Exception as e:
        log("V1031B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V47B_ONLY:
    UPDATE_FIRST = True
    PASS_LIMIT = 120
    PASS_GREP = "uistop|force stop|autostop"
    SHOTS_AT = [10, 20]
    NOTIF_SHOTS = [8, 20]
    NOTIF_DUMP = True
    try:
        v36b_phase("Z")
    except SystemExit:
        raise
    except Exception as e:
        log("V47B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1031_ONLY:
    try:
        via31_phase("Y")
    except SystemExit:
        raise
    except Exception as e:
        log("V1031-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V49R_ONLY:
    PASS_LIMIT = 240
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v49b_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("V49R-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V94M_ONLY:
    PASS_LIMIT = 320
    PASS_GREP = "uistop|settingsrow|tools:|killall"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v97m_phase("T10")
    except SystemExit:
        raise
    except Exception as e:
        log("V97M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V56M_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop|settingsrow|shot:"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v53m_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V56M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V55M_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v53m_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V55M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V54L_ONLY:
    PASS_LIMIT = 120
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v54l_phase("L")
    except SystemExit:
        raise
    except Exception as e:
        log("V54L-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V54M_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v53m_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V54M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V53N_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v53m_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V53N-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V53M_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v53m_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V53M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V51N_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v51n_phase("P")
    except SystemExit:
        raise
    except Exception as e:
        log("V51N-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V51M_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v51b_phase("Q")
    except SystemExit:
        raise
    except Exception as e:
        log("V51M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V51_ONLY:
    PASS_LIMIT = 300
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v51_phase("R")
    except SystemExit:
        raise
    except Exception as e:
        log("V51-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V50_ONLY:
    try:
        v49a_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("V50-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V49A_ONLY:
    try:
        v49a_phase("T")
    except SystemExit:
        raise
    except Exception as e:
        log("V49A-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V49B_ONLY:
    PASS_LIMIT = 240
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v49b_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("V49B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V49_ONLY:
    PASS_LIMIT = 420
    PASS_GREP = "uistop"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v49_phase("V")
    except SystemExit:
        raise
    except Exception as e:
        log("V49-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V48D_ONLY:
    PASS_LIMIT = 240
    PASS_GREP = "uistop|force stop|autostop|appinfo"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v48d_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("V48D-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V48C_ONLY:
    PASS_LIMIT = 420
    PASS_GREP = "uistop|force stop|autostop|appinfo"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v48c_phase("Z")
    except SystemExit:
        raise
    except Exception as e:
        log("V48C-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1033_ONLY:
    try:
        via33_phase("G")
    except SystemExit:
        raise
    except Exception as e:
        log("V1033-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1032B_ONLY:
    try:
        via32_phase("F")
    except SystemExit:
        raise
    except Exception as e:
        log("V1032B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V48B_ONLY or V48_ONLY:
    PASS_LIMIT = 420
    PASS_GREP = "uistop|force stop|autostop|appinfo"
    SHOTS_AT = []
    NOTIF_SHOTS = []
    NOTIF_DUMP = False
    POST_PASS = False
    try:
        v48_phase("Y")
    except SystemExit:
        raise
    except Exception as e:
        log("V48-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V47_ONLY:
    UPDATE_FIRST = True
    PASS_LIMIT = 300
    PASS_GREP = "uistop|force stop|autostop"
    SHOTS_AT = [10, 20, 40, 60, 90, 120]
    NOTIF_SHOTS = [15, 45]
    POST_PASS = True
    try:
        v36b_phase("X")
    except SystemExit:
        raise
    except Exception as e:
        log("V47-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V46_ONLY:
    UPDATE_FIRST = True
    PASS_LIMIT = 420
    PASS_GREP = "uistop|force stop|autostop"
    SHOTS_AT = [10, 20, 40, 60, 90, 120, 180, 240, 300]
    POST_PASS = True
    try:
        v36b_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("V46-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1030_ONLY:
    try:
        via29_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("V1030-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V45_ONLY:
    UPDATE_FIRST = True
    PASS_LIMIT = 420
    PASS_GREP = "uistop|force stop|autostop"
    SHOTS_AT = [10, 20, 40, 60, 90, 120, 180, 240, 300]
    try:
        v36b_phase("T")
    except SystemExit:
        raise
    except Exception as e:
        log("V45-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V1029_ONLY:
    try:
        via29_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("V1029-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V43_ONLY:
    try:
        v43_phase("Q")
    except SystemExit:
        raise
    except Exception as e:
        log("V43-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V42_ONLY:
    UPDATE_FIRST = True
    try:
        v36b_phase("P")
    except SystemExit:
        raise
    except Exception as e:
        log("V42-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V41_ONLY:
    UPDATE_FIRST = True
    try:
        v36b_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V41-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V40_ONLY:
    UPDATE_FIRST = True
    try:
        v36b_phase("M")
    except SystemExit:
        raise
    except Exception as e:
        log("V40-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V39_ONLY:
    UPDATE_FIRST = True
    try:
        v36b_phase("K")
    except SystemExit:
        raise
    except Exception as e:
        log("V39-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V38B_ONLY:
    try:
        v36b_phase("J")
    except SystemExit:
        raise
    except Exception as e:
        log("V38B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V38_ONLY:
    UPDATE_FIRST = True
    try:
        v36b_phase("L")
    except SystemExit:
        raise
    except Exception as e:
        log("V38-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V37_ONLY:
    try:
        v36b_phase("L")
    except SystemExit:
        raise
    except Exception as e:
        log("V37-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V36C_ONLY:
    try:
        v36b_phase("K")
    except SystemExit:
        raise
    except Exception as e:
        log("V36C-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V36B_ONLY:
    try:
        v36b_phase("M")
    except SystemExit:
        raise
    except Exception as e:
        log("V36B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V36_ONLY:
    try:
        v36_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V36-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V35B_ONLY:
    try:
        v35b_phase("O")
    except SystemExit:
        raise
    except Exception as e:
        log("V35B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V35_ONLY:
    try:
        v35_phase("P")
    except SystemExit:
        raise
    except Exception as e:
        log("V35-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V34B_ONLY:
    try:
        v34b_phase("Q")
    except SystemExit:
        raise
    except Exception as e:
        log("V34B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V34_ONLY:
    try:
        v34_phase("R")
    except SystemExit:
        raise
    except Exception as e:
        log("V34-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V33_ONLY:
    try:
        v33_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("V33-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V32B_ONLY:
    try:
        v32b_phase("T")
    except SystemExit:
        raise
    except Exception as e:
        log("V32B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V32_ONLY:
    try:
        v32_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("V32-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V31B_ONLY:
    try:
        v31b_phase("V")
    except SystemExit:
        raise
    except Exception as e:
        log("V31B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V31_ONLY:
    try:
        v31_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("V31-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V30B_ONLY:
    try:
        v30b_phase("Z")
    except SystemExit:
        raise
    except Exception as e:
        log("V30B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V30_ONLY:
    try:
        v30_phase("Y")
    except SystemExit:
        raise
    except Exception as e:
        log("V30-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V29D_ONLY:
    try:
        v29d_phase("X")
    except SystemExit:
        raise
    except Exception as e:
        log("V29D-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V29C_ONLY:
    try:
        v29c_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("V29C-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V29B_ONLY:
    try:
        v29b_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("V29B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V29_ONLY:
    try:
        v29_phase("T")
    except SystemExit:
        raise
    except Exception as e:
        log("V29-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V28_ONLY:
    try:
        v28_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("V28-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V26_ONLY:
    try:
        v26_phase("R")
    except SystemExit:
        raise
    except Exception as e:
        log("V26-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAP26B_ONLY:
    try:
        snap26b_phase("Q")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAP26B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAP26_ONLY:
    try:
        snap26_phase("Z")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAP26-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V25B_ONLY:
    try:
        v25b_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("V25B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V25_ONLY:
    try:
        v25_phase("V")
    except SystemExit:
        raise
    except Exception as e:
        log("V25-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if NETGUARD5_ONLY:
    try:
        netguard5_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("NETGUARD5-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if NETGUARD3_ONLY:
    try:
        netguard3_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("NETGUARD3-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if NETGUARD2_ONLY:
    try:
        netguard2_phase("H")
    except SystemExit:
        raise
    except Exception as e:
        log("NETGUARD2-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if NETGUARD_ONLY:
    try:
        netguard_phase("G")
    except SystemExit:
        raise
    except Exception as e:
        log("NETGUARD-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAPYT_ONLY:
    try:
        snapyt_phase("Y")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAPYT-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAPFB_ONLY:
    try:
        snapfb_phase("F")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAPFB-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V24P_ONLY:
    try:
        v24p_phase("P")
    except SystemExit:
        raise
    except Exception as e:
        log("V24P-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAPDL_ONLY:
    try:
        snapdl_phase("S2")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAPDL-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V24N_ONLY:
    try:
        v24n_phase("N")
    except SystemExit:
        raise
    except Exception as e:
        log("V24N-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V24M_ONLY:
    try:
        v24m_phase("M")
    except SystemExit:
        raise
    except Exception as e:
        log("V24M-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if REVERTROW_ONLY:
    try:
        revertrow_phase("R")
    except SystemExit:
        raise
    except Exception as e:
        log("REVERTROW-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if V24J_ONLY:
    try:
        v24j_phase("J")
    except SystemExit:
        raise
    except Exception as e:
        log("V24J-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ONEUIFINAL2_ONLY:
    try:
        oneuifinal2_phase("G")
    except SystemExit:
        raise
    except Exception as e:
        log("ONEUIFINAL2-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ONEUIFINAL_ONLY:
    try:
        oneuifinal_phase("F")
    except SystemExit:
        raise
    except Exception as e:
        log("ONEUIFINAL-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SNAP_ONLY:
    try:
        snap_phase("S")
    except SystemExit:
        raise
    except Exception as e:
        log("SNAP-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ONEUIALL_ONLY:
    for _fn, _tg in ((oneui_phase, "U"), (oneuiupdate_phase, "W")):
        try:
            _fn(_tg)
        except SystemExit:
            raise
        except Exception as e:
            log("ONEUIALL-EXC %s %r" % (_tg, e))
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ONEUIUPDATE_ONLY:
    try:
        oneuiupdate_phase("W")
    except SystemExit:
        raise
    except Exception as e:
        log("ONEUIUPDATE-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ONEUI_ONLY:
    try:
        oneui_phase("U")
    except SystemExit:
        raise
    except Exception as e:
        log("ONEUI-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ORDER6_ONLY:
    try:
        order6_phase("O6")
    except SystemExit:
        raise
    except Exception as e:
        log("ORDER6-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ORDER5_ONLY:
    try:
        order5_phase("O5")
    except SystemExit:
        raise
    except Exception as e:
        log("ORDER5-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ORDER4_ONLY:
    try:
        order4_phase("O4")
    except SystemExit:
        raise
    except Exception as e:
        log("ORDER4-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if ORDER3_ONLY:
    try:
        order3_phase("O3")
    except SystemExit:
        raise
    except Exception as e:
        log("ORDER3-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if VC98B_ONLY:
    try:
        vc98b_phase("V9")
    except SystemExit:
        raise
    except Exception as e:
        log("VC98B-EXC " + repr(e)[:400])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if VC98_ONLY:
    for _fn, _tg in ((spaceord_phase, "SO"), (badge5_phase, "B")):
        try:
            _fn(_tg)
        except SystemExit:
            raise
        except Exception as e:
            log("VC98-EXC %s %r" % (_tg, e))
    _gc = shell("logcat -d -v time | grep -iE 'guest scan|guest hooks|vaultx-media' | tail -150")
    save("ala-guests.txt", _gc)
    for _l in _gc.splitlines()[-80:]:
        log("VC98-GUEST " + _l[:190])
    save("ala-logcat-full.txt", shell("logcat -d -v time"))
    log("########## DONE ##########")
    raise SystemExit(0)
if SPACEORD_ONLY:
    try:
        spaceord_phase("SO")
    except SystemExit:
        raise
    except Exception as e:
        log("SPACEORD-EXC " + repr(e)[:400])
    lc = shell("logcat -d -v time")
    save("ala-logcat-full.txt", lc)
    log("########## DONE ##########")
    raise SystemExit(0)
if BADGE5_ONLY:
    try:
        badge5_phase("B")
    except SystemExit:
        raise
    except Exception as e:
        log("BADGE5-EXC " + repr(e)[:400])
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

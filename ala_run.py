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


def media_test(tag="M"):
    """Local HTML page with images and a video, opened inside the vault, to test the media badge and downloads."""
    log(tag + "-start")
    if not os.path.exists("media-test.enc"):
        log(tag + "-no-enc")
        return
    log(tag + "-decrypt " + local("openssl enc -d -aes-256-cbc -pbkdf2 -iter 10000 -in media-test.enc -out /tmp/media.zip -pass env:CUE_KEY 2>&1").strip()[:200])
    local("rm -rf /tmp/media && mkdir -p /tmp/media && cd /tmp/media && unzip -o -q /tmp/media.zip 2>&1")
    shell("mkdir -p /sdcard/Download/mediatest")
    for f in ("index.html", "one.html", "hls.html", "ala-big-1600x1200.png", "ala-small-120x90.png", "ala-clip-6s.mp4", "ala-stream.m3u8", "ala-hls-0.ts"):
        run(["push", "/tmp/media/" + f, "/sdcard/Download/mediatest/" + f])
    log(tag + "-pushed " + shell("ls -l /sdcard/Download/mediatest").replace("\n", " ; ")[:300])
    log(tag + "-webview-pkgs " + shell("pm list packages | grep -i -E 'webview|chrome'").replace("package:", "").replace("\n", " ")[:200])
    log(tag + "-dl-before " + shell("ls -l /sdcard/Download").replace("\n", " ; ")[:400])
    r = open_keep(tag + "-wv", r"WebView|Browser|webview")
    show(r, tag + "-wv")
    log(tag + "-wv-TEXT " + top_text(r)[:400])
    et = find_class(r, "EditText")
    if not et:
        log(tag + "-no-urlbar")
    else:
        tap(et[0][0], et[0][1], tag + "-urlbar")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(60):
            shell("input keyevent 67")
        shell("input text 'file:///sdcard/Download/mediatest/index.html'")
        time.sleep(1)
        shell("input keyevent 66")
        time.sleep(12)
    shot(tag + "-page")
    rp = dump(tag + "-page")
    show(rp, tag + "-page")
    log(tag + "-page-TEXT " + top_text(rp)[:600])
    lc = shell("logcat -d -v time | grep -E 'vaultx-media' | tail -40")
    save("ala-media.txt", lc)
    for l in lc.splitlines()[-30:]:
        log(tag + "-MEDIA " + l[:190])
    b = badge_node(rp)
    log(tag + "-badge " + (str(b) if b else "none"))
    shot(tag + "-badge")
    if b:
        tap(b[0][0], b[0][1], tag + "-badge-tap")
        time.sleep(8)
        shot(tag + "-after-tap")
        log(tag + "-dl-after " + shell("ls -l /sdcard/Download").replace("\n", " ; ")[:600])
        newf = shell("ls -t /sdcard/Download | head -5").replace("\n", " ")
        log(tag + "-new-files " + newf[:200])
        for name in newf.split()[:3]:
            log(tag + "-file %s %s" % (name, shell("ls -l /sdcard/Download/%s" % name).strip()[:120]))
        crashlog(tag + "-tap")
    et2 = find_class(dump(tag + "-p2"), "EditText")
    if et2:
        tap(et2[0][0], et2[0][1], tag + "-urlbar2")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(80):
            shell("input keyevent 67")
        shell("input text 'file:///sdcard/Download/mediatest/one.html'")
        time.sleep(1)
        shell("input keyevent 66")
        time.sleep(10)
        r2 = dump(tag + "-one")
        log(tag + "-one-TEXT " + top_text(r2)[:400])
        shot(tag + "-one")
        b2 = badge_node(r2)
        log(tag + "-badge-one " + (str(b2) if b2 else "none"))
        if b2:
            tap(b2[0][0], b2[0][1], tag + "-badge-one-tap")
            time.sleep(8)
            shot(tag + "-one-after")
            log(tag + "-one-files " + shell("ls -t /sdcard/Download | head -4").replace("\n", " ")[:200])
    # HLS page: fetch the playlist so the catcher can see the m3u8
    et3 = find_class(dump(tag + "-p3"), "EditText")
    if et3:
        tap(et3[0][0], et3[0][1], tag + "-urlbar3")
        time.sleep(1)
        shell("input keyevent 123")
        for _ in range(90):
            shell("input keyevent 67")
        shell("input text 'file:///sdcard/Download/mediatest/hls.html'")
        time.sleep(1)
        shell("input keyevent 66")
        time.sleep(12)
        r3 = dump(tag + "-hls")
        log(tag + "-hls-TEXT " + top_text(r3)[:500])
        shot(tag + "-hls")
        b3 = badge_node(r3)
        log(tag + "-badge-hls " + (str(b3) if b3 else "none"))
        if b3:
            tap(b3[0][0], b3[0][1], tag + "-badge-hls-tap")
            time.sleep(10)
            shot(tag + "-hls-after")
            log(tag + "-hls-files " + shell("ls -l /sdcard/Download | tail -5").replace("\n", " ; ")[:400])
        crashlog(tag + "-hls")
    lc2 = shell("logcat -d -v time | grep -E 'vaultx-media' | tail -60")
    save("ala-media.txt", lc2)
    for l in lc2.splitlines()[-40:]:
        log(tag + "-MEDIA2 " + l[:190])
    shell("input keyevent 4")
    time.sleep(3)
    shell("input keyevent 4")
    time.sleep(3)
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

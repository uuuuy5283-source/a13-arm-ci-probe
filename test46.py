#!/usr/bin/env python3
"""Drive fm46 (vc 2105046) on redroid Android 13 over adb - pass 2.

Pass 1 showed the four flows but could not read two screens (uiautomator dump
crashes on some windows). This pass adds system-level diagnostics for the
installer flows, drives the save flow with coordinate taps, and captures the
file manager screens for the multi-select flow.
"""
import os, re, subprocess, time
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
    path = os.path.join(OUT, "shot-%s.png" % tag)
    with open(path, "wb") as f:
        f.write(data)
    log("SHOT %s bytes=%d" % (tag, len(data)))


def dump(tag):
    xml = ""
    for _ in range(3):
        shell("rm -f /sdcard/ui.xml")
        shell("uiautomator dump /sdcard/ui.xml")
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
        hay = " ".join([n.get("text", ""), n.get("content-desc", ""), n.get("resource-id", "")])
        if not rx.search(hay):
            continue
        if clickable and n.get("clickable") != "true":
            continue
        if c:
            return (c, (n.get("text", "") or n.get("content-desc", "")))
    return None


def tap(x, y, tag=""):
    log("TAP %s %d,%d" % (tag, x, y))
    shell("input tap %d %d" % (x, y))
    time.sleep(2)


def tap_text(root, pat, tag):
    hit = find(root, pat)
    if not hit:
        log("TAP-TEXT miss %s /%s" % (tag, pat))
        return False
    tap(hit[0][0], hit[0][1], "%s '%s'" % (tag, hit[1][:30]))
    return True


def share_uri():
    return AUTH + "/storage/emulated/0/Download/fm46.apk"


def start_intent(action, comp, extra=()):
    cmd = ("am start -a %s -t application/vnd.android.package-archive -d %s -n %s/%s %s"
           % (action, share_uri(), FMPKG, comp, extra))
    log("INTENT " + cmd)
    log(shell(cmd).strip()[:500])


def current_focus():
    return shell("dumpsys window 2>/dev/null | grep -E 'mCurrentFocus|mFocusedApp' | head -3").strip()


# ---------------------------------------------------------------- setup
log("########## SETUP ##########")
log(shell("getprop ro.build.version.release").strip() + " sdk=" +
    shell("getprop ro.build.version.sdk").strip())
log(run(["install", "-r", "/tmp/apk/fm46.apk"]).strip()[-600:])
log(shell("appops set %s REQUEST_INSTALL_PACKAGES allow" % FMPKG).strip())
log(run(["push", "/tmp/apk/fm46.apk", APK]).strip()[-200:])
shell("logcat -c")

# ---------------------------------------------------------------- diagnostics
log("########## DIAG: is there a package installer on this image? ##########")
log(shell("pm list packages | grep -i -E 'installer|packageinstall'").strip())
log("resolve VIEW package-archive:")
log(shell("cmd package resolve-activity --brief -a android.intent.action.VIEW "
          "-t application/vnd.android.package-archive 2>&1").strip()[:600])
log("query-activities VIEW package-archive:")
log(shell("cmd package query-activities --brief -a android.intent.action.VIEW "
          "-t application/vnd.android.package-archive 2>&1").strip()[:600])
log("shell VIEW of our content uri (control, no component):")
log(shell("am start -a android.intent.action.VIEW -t application/vnd.android.package-archive "
          "-d %s 2>&1" % share_uri()).strip()[:600])
time.sleep(2)
log("FOCUS " + current_focus())
shot("X0-shell-view-apk")
log("framework install via pm (control):")
log(shell("pm install -r -d %s 2>&1" % APK).strip()[:400])
log(shell("dumpsys package %s | grep -E 'versionCode|versionName' | head -3" % FMPKG).strip())

# ---------------------------------------------------------------- A: share -> install
log("########## A: share -> install ##########")
start_intent("android.intent.action.SEND", "local.camerafiles.merged.ApksInstall",
             "-e android.intent.extra.STREAM " + share_uri())
time.sleep(6)
shot("A1-after-share-install")
log("FOCUS " + current_focus())
ra = dump("A1")
show(ra, "A1")
save("A1-text.txt", top_text(ra))
foc = current_focus()
log("A1-VERDICT installer=%s" % ("YES" if re.search(r"packageinstall", foc, re.I) else "NO"))

# ---------------------------------------------------------------- D: open apk -> install
log("########## D: open apk -> install ##########")
shell("input keyevent 4")
time.sleep(1)
start_intent("android.intent.action.VIEW", "local.camerafiles.merged.ApksInstall")
time.sleep(6)
shot("D1-after-open-apk")
log("FOCUS " + current_focus())
rd = dump("D1")
show(rd, "D1")
save("D1-text.txt", top_text(rd))
foc = current_focus()
log("D1-VERDICT installer=%s" % ("YES" if re.search(r"packageinstall", foc, re.I) else "NO"))

# ---------------------------------------------------------------- B: share -> save
log("########## B: share -> save ##########")
shell("input keyevent 4")
time.sleep(1)
log("Download before: " + shell("ls -l /sdcard/Download").strip().replace("\n", " ; "))
start_intent("android.intent.action.SEND", "local.camerafiles.merged.SaveIn",
             "-e android.intent.extra.STREAM " + share_uri())
time.sleep(4)
shot("B1-savein-open")
log("FOCUS " + current_focus())
rb = dump("B1")
show(rb, "B1")
save("B1-text.txt", top_text(rb))
log("B1-VERDICT picker=%s" % ("YES" if "documentsui" in current_focus().lower() else "NO"))
# pick the Download folder in the system picker, then confirm
if not tap_text(rb, r"^Download$", "B2"):
    tap(477, 878, "B2 Download fallback")
shot("B2-picked-download")
rb2 = dump("B2")
show(rb2, "B2")
if not tap_text(rb2, r"USE THIS FOLDER|استخدام هذا المجلد", "B3"):
    tap(360, 1177, "B3 use-this-folder fallback")
time.sleep(2)
shot("B3-after-use-folder")
rb3 = dump("B3")
show(rb3, "B3")
# SAF confirmation dialog
if tap_text(rb3, r"^ALLOW$|^السماح$|Allow", "B3b allow"):
    time.sleep(2)
    shot("B3b-after-allow")
    rb3 = dump("B3b")
    show(rb3, "B3b")
save("B4-text.txt", top_text(rb3))
shot("B4-back-in-savein")
rb4 = dump("B4")
show(rb4, "B4")
save("B5-text.txt", top_text(rb4))
saved = tap_text(rb4, r"حفظ هنا|حفظ|Save|✔", "B5 save")
time.sleep(3)
shot("B5-after-save")
rb5 = dump("B5")
show(rb5, "B5")
log("SAVE-TAPPED %s" % saved)
log("Download after: " + shell("ls -l /sdcard/Download").strip().replace("\n", " ; "))
log("any saved copy: " + shell("find /sdcard -name '*fm46*' 2>/dev/null | head -20").strip().replace("\n", " ; "))

# ---------------------------------------------------------------- C: multi-select
log("########## C: multi-select ##########")
shell("input keyevent 4")
time.sleep(1)
log(shell("am start -n %s/local.camerafiles.merged.HubActivity 2>&1" % FMPKG).strip()[:300])
time.sleep(4)
shot("C0-home")
rc = dump("C0")
show(rc, "C0")
save("C0-text.txt", top_text(rc))
if not tap_text(rc, r"مدير الملفات", "C1 file manager"):
    tap(360, 321, "C1 file manager fallback")
time.sleep(4)
shot("C1-filemanager")
rc1 = dump("C1")
show(rc1, "C1")
save("C1-text.txt", top_text(rc1))
log("FOCUS " + current_focus())
# try to reach an apps / selection screen: scroll the file manager home
shell("input swipe 360 900 360 400 400")
time.sleep(2)
shot("C2-scrolled")
rc2 = dump("C2")
show(rc2, "C2")
save("C2-text.txt", top_text(rc2))

# ---------------------------------------------------------------- logcat
lc = shell("logcat -d -v time")
save("logcat.txt", lc)
fatal = [l for l in lc.splitlines() if "FATAL EXCEPTION" in l]
log("FATAL LINES: %d" % len(fatal))
for l in fatal[:5]:
    log(" " + l)
log("########## DONE ##########")

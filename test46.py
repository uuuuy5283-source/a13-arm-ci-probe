#!/usr/bin/env python3
"""Drive fm46 (vc 2105046) on redroid Android 13 over adb.

Exercises the four defects from the user's screen recording:
  A  share -> «تثبيت التطبيق»  must open the system package installer
  B  share -> «حفظ في مدير الملفات» must ask where, then save with the ✓
  C  apps screen multi-select must keep two apps selected at once
  D  opening an .apk (as the file manager does) must open the installer
Saves screenshots + UI dumps + logcat into out/.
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
    with open(os.path.join(OUT, "shot-%s.png" % tag), "wb") as f:
        f.write(data)
    log("SHOT %s bytes=%d" % (tag, len(data)))


def dump(tag):
    shell("rm -f /sdcard/ui.xml")
    shell("uiautomator dump /sdcard/ui.xml")
    run(["pull", "/sdcard/ui.xml", os.path.join(OUT, "ui-%s.xml" % tag)])
    try:
        return ET.parse(os.path.join(OUT, "ui-%s.xml" % tag)).getroot()
    except Exception as e:
        log("UI DUMP FAIL %s: %s" % (tag, e))
        return None


def items(root):
    res = []
    if root is None:
        return res
    for n in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        res.append((n, (x1, y1, x2, y2), ((x1 + x2) // 2, (y1 + y2) // 2)))
    return res


def show(root, tag, limit=80):
    log("---- UI %s ----" % tag)
    if root is None:
        log("  (no dump)")
        return
    k = 0
    for n, b, c in items(root):
        t = n.get("text", "")
        d = n.get("content-desc", "")
        cl = n.get("class", "").split(".")[-1]
        if not (t or d or n.get("clickable") == "true" or n.get("long-clickable") == "true"):
            continue
        log("  %s text=%r desc=%r id=%r click=%s long=%s bounds=%s" % (
            cl, t, d, n.get("resource-id", ""), n.get("clickable"),
            n.get("long-clickable"), b))
        k += 1
        if k >= limit:
            break


def tap(x, y, tag=""):
    log("TAP %s %d,%d" % (tag, x, y))
    shell("input tap %d %d" % (x, y))
    time.sleep(2)


def longpress(x, y, ms=1200, tag=""):
    log("LONGPRESS %s %d,%d %dms" % (tag, x, y, ms))
    shell("input swipe %d %d %d %d %d" % (x, y, x, y, ms))
    time.sleep(2)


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
        return (c, n.get("text", "") or n.get("content-desc", ""))
    return None


def top_text(root):
    if root is None:
        return ""
    parts = []
    for n, b, c in items(root):
        t = (n.get("text", "") or n.get("content-desc", "")).strip()
        if t:
            parts.append(t)
    return " | ".join(parts[:40])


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
log(run(["install", "-r", "/tmp/apk/fm46.apk"]).strip()[-800:])
log(run(["install", "-r", "/tmp/apk/fm46.apk"]).strip()[-800:])  # second time = update path
log(shell("appops set %s REQUEST_INSTALL_PACKAGES allow" % FMPKG).strip())
log(run(["push", "/tmp/apk/fm46.apk", APK]).strip()[-300:])
log(shell("ls -l /sdcard/Download").strip())
shell("logcat -c")

# ---------------------------------------------------------------- A: share -> install
log("########## A: share -> install ##########")
start_intent("android.intent.action.SEND", "local.camerafiles.merged.ApksInstall",
             "-e android.intent.extra.STREAM " + share_uri())
time.sleep(10)
shot("A1-after-share-install")
log("FOCUS " + current_focus())
ra = dump("A1")
show(ra, "A1")
save("A1-text.txt", top_text(ra))
log("A1-VERDICT installer=%s" % ("YES" if find(ra, r"تثبيت|Install|تحديث|Update|مثبّت|installer") else "NO"))

# ---------------------------------------------------------------- D: open apk -> install
log("########## D: open apk -> install ##########")
shell("input keyevent 4")
time.sleep(1)
start_intent("android.intent.action.VIEW", "local.camerafiles.merged.ApksInstall")
time.sleep(10)
shot("D1-after-open-apk")
log("FOCUS " + current_focus())
rd = dump("D1")
show(rd, "D1")
save("D1-text.txt", top_text(rd))
log("D1-VERDICT installer=%s" % ("YES" if find(rd, r"تثبيت|Install|تحديث|Update|مثبّت|installer") else "NO"))

# ---------------------------------------------------------------- B: share -> save
log("########## B: share -> save ##########")
shell("input keyevent 4")
time.sleep(1)
start_intent("android.intent.action.SEND", "local.camerafiles.merged.SaveIn",
             "-e android.intent.extra.STREAM " + share_uri())
time.sleep(9)
shot("B1-savein-open")
log("FOCUS " + current_focus())
rb = dump("B1")
show(rb, "B1")
save("B1-text.txt", top_text(rb))

# the folder picker should be up; pick Download then confirm
hit = find(rb, r"Download|التنزيل|تنزيلات")
if hit:
    tap(hit[0][0], hit[0][1], tag="picker-download")
    time.sleep(3)
    rb2 = dump("B2")
    show(rb2, "B2")
    use = find(rb2, r"استخدام هذا المجلد|Use this folder|USE THIS FOLDER")
    if use:
        tap(use[0][0], use[0][1], tag="use-this-folder")
        time.sleep(3)
        rb3 = dump("B3")
        show(rb3, "B3")
        allow = find(rb3, r"السماح|Allow")
        if allow:
            tap(allow[0][0], allow[0][1], tag="allow")
            time.sleep(3)
    else:
        log("NO 'use this folder' CONTROL")
else:
    log("NO Download entry in picker")

time.sleep(2)
shot("B4-savein-after-pick")
log("FOCUS " + current_focus())
rb4 = dump("B4")
show(rb4, "B4")
save("B4-text.txt", top_text(rb4))

sav = find(rb4, r"حفظ هنا|حفظ|Save")
if sav:
    log("SAVE BUTTON %r" % (sav[1],))
    tap(sav[0][0], sav[0][1], tag="save-here")
    time.sleep(6)
    shot("B5-after-save")
    rb5 = dump("B5")
    show(rb5, "B5")
    save("B5-text.txt", top_text(rb5))
else:
    log("NO SAVE BUTTON FOUND on the save screen")
log("DOWNLOAD DIR AFTER SAVE:")
log(shell("ls -l /sdcard/Download").strip())

# ---------------------------------------------------------------- C: multi-select
log("########## C: multi-select ##########")
shell("input keyevent 4")
time.sleep(1)
shell("am force-stop %s" % FMPKG)
time.sleep(1)
act = shell("cmd package resolve-activity --brief %s" % FMPKG).strip().splitlines()[-1].strip()
log("ACTIVITY %r" % act)
shell("am start -W -n %s" % act)
time.sleep(10)
shot("C0-home")
rc = dump("C0")
show(rc, "C0")
save("C0-text.txt", top_text(rc))

apps = find(rc, r"تطبيقات|Apps|app", clickable=True)
if apps:
    log("APPS CONTROL %r" % (apps[1],))
    tap(apps[0][0], apps[0][1], tag="apps")
    time.sleep(6)
    shot("C1-apps")
    rc1 = dump("C1")
    show(rc1, "C1")
    save("C1-text.txt", top_text(rc1))
    # long press the first tile-ish clickable in the grid area
    cand = [c for n, b, c in items(rc1)
            if n.get("clickable") == "true" and c[1] > 250 and c[1] < 1400]
    log("GRID CANDIDATES %d" % len(cand))
    if len(cand) >= 3:
        longpress(cand[0][0], cand[0][1], tag="tile1")
        shot("C2-one-selected")
        rc2 = dump("C2")
        show(rc2, "C2")
        save("C2-text.txt", top_text(rc2))
        tap(cand[2][0], cand[2][1], tag="tile2")
        time.sleep(2)
        shot("C3-two-selected")
        rc3 = dump("C3")
        show(rc3, "C3")
        save("C3-text.txt", top_text(rc3))
        log("C3-VERDICT %s" % top_text(rc3)[:200])
    else:
        log("NOT ENOUGH GRID CANDIDATES")
else:
    log("NO APPS CONTROL ON HOME")

# ---------------------------------------------------------------- logcat
lc = shell("logcat -d -v time")
save("logcat.txt", lc)
fatal = [l for l in lc.splitlines() if "FATAL EXCEPTION" in l or ("AndroidRuntime" in l and "E " in l)]
save("fatal.txt", "\n".join(fatal[:200]))
log("FATAL LINES: %d" % len(fatal))
for l in fatal[:20]:
    log("  " + l)
log("PID at end: %r" % shell("pidof %s" % FMPKG).strip())
log("########## DONE ##########")

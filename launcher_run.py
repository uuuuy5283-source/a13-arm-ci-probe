#!/usr/bin/env python3
"""Prove the launcher force-stop feature on redroid Android 13 over adb.

APK: $ALA_APK (v30). Optional $V29_APK for the update-over test. Optional $SHIZUKU_APK.
Every step logs PASS / FAIL / SKIP with the evidence it used, screenshots land in out/.
"""
import os, re, subprocess, sys, time
import xml.etree.ElementTree as ET

DEV = os.environ.get("ANDROID_SERIAL", "localhost:5555")
S = ["adb", "-s", DEV]
OUT = "out"
os.makedirs(OUT, exist_ok=True)
PKG = "com.oneuiport.launcher"
MAIN = PKG + "/com.almaham.app.MainActivity"
RECENTS = PKG + "/com.almaham.app.RecentAppsActivity"
APK = os.environ.get("ALA_APK") or "/tmp/apk/ala.apk"
V29 = os.environ.get("V29_APK") or ""
SHIZUKU = os.environ.get("SHIZUKU_APK") or ""
SHIZUKU_PKG = "moe.shizuku.privileged.api"
RESULTS = []


def log(m):
    print(m, flush=True)


def res(tag, ok, note=""):
    RESULTS.append((tag, "PASS" if ok else "FAIL", note))
    log("%s %s %s" % ("PASS" if ok else "FAIL", tag, note))


def run(args, timeout=240, binary=False):
    try:
        r = subprocess.run(S + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        log("TIMEOUT adb " + " ".join(args))
        return b"" if binary else ""
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def shell(cmd, timeout=240):
    return run(["shell", cmd], timeout)


def shot(tag):
    data = run(["exec-out", "screencap", "-p"], binary=True)
    p = os.path.join(OUT, "shot-%s.png" % tag)
    with open(p, "wb") as f:
        f.write(data)
    log("SHOT %s bytes=%d" % (tag, len(data)))
    return p


def dump(tag):
    xml = ""
    for i in range(4):
        shell("rm -f /sdcard/ui.xml")
        shell("uiautomator dump --compressed /sdcard/ui.xml")
        xml = shell("cat /sdcard/ui.xml")
        if xml.strip().startswith("<?xml"):
            break
        time.sleep(1)
    if not xml.strip().startswith("<?xml"):
        log("UI DUMP FAIL " + tag)
        return None
    try:
        return ET.fromstring(xml)
    except Exception as e:
        log("UI PARSE FAIL %s %s" % (tag, e))
        return None


def texts(root):
    out = []
    for n in root.iter("node"):
        t = (n.get("text") or "") + " " + (n.get("content-desc") or "")
        t = t.strip()
        if t:
            out.append((t, n.get("bounds") or "", n.get("class") or ""))
    return out


def show(root, tag):
    if root is None:
        return
    for t, b, c in texts(root):
        log("  [%s] %s %s" % (tag, t[:110], b))


def find(root, pat):
    if root is None:
        return None
    for n in root.iter("node"):
        hay = ((n.get("text") or "") + " " + (n.get("content-desc") or ""))
        if re.search(pat, hay):
            return n
    return None


def center(bounds):
    m = re.findall(r"\d+", bounds or "")
    if len(m) < 4:
        return None
    x1, y1, x2, y2 = [int(v) for v in m[:4]]
    return (x1 + x2) // 2, (y1 + y2) // 2


def tap_node(n, tag=""):
    if n is None:
        return False
    c = center(n.get("bounds"))
    if not c:
        return False
    shell("input tap %d %d" % c)
    log("TAP %s at %s" % (tag or (n.get("text") or "")[:30], c))
    time.sleep(1.2)
    return True


def tap_text(root, pat, tag=""):
    return tap_node(find(root, pat), tag)


def focus():
    return shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -2").strip()


def install(apk, tag):
    out = run(["install", "-r", "-g", apk], timeout=420)
    log("INSTALL %s: %s" % (tag, out.strip()[-300:]))
    return "Success" in out


def ver():
    o = shell("dumpsys package %s | grep -E 'versionCode|firstInstallTime' | head -3" % PKG)
    return o.strip()


def pslist():
    return shell("ps -A -o NAME")


def main():
    log("== device ==")
    log(shell("getprop ro.build.version.release; getprop ro.build.version.sdk; getprop ro.product.cpu.abi").strip())
    run(["root"])
    time.sleep(2)
    run(["wait-for-device"])
    log("whoami: " + shell("id").strip()[:80])

    # ---------- 1. install as update ----------
    if V29:
        ok29 = install(V29, "v29")
        v29info = ver()
        log("after v29: " + v29info.replace("\n", " | "))
    else:
        ok29 = False
        v29info = ""
    ok30 = install(APK, "v30")
    v30info = ver()
    log("after v30: " + v30info.replace("\n", " | "))
    res("install_v30", ok30, v30info.replace("\n", " | "))
    m30 = re.search(r"versionCode=(\d+)", v30info)
    res("versionCode_1000100082", bool(m30) and m30.group(1) == "1000100082", m30.group(1) if m30 else "none")
    if ok29:
        fi29 = re.search(r"firstInstallTime=([0-9\- :]+)", v29info)
        fi30 = re.search(r"firstInstallTime=([0-9\- :]+)", v30info)
        same = bool(fi29 and fi30 and fi29.group(1) == fi30.group(1))
        res("update_path_firstInstallTime_preserved", same, "%s -> %s" % (fi29.group(1) if fi29 else "?", fi30.group(1) if fi30 else "?"))

    # ---------- 2. open المهام ----------
    shell("am start -n %s" % MAIN)
    time.sleep(3)
    root = dump("tasks")
    show(root, "tasks")
    shot("01-tasks")
    has_sh = find(root, r"شيزوكو") is not None
    has_fs = find(root, r"الإيقاف الجبري") is not None
    has_auto = find(root, r"الإيقاف التلقائي") is not None
    res("row_shizuku_present", has_sh)
    res("row_forcestop_present", has_fs)
    res("row_autostop_present", has_auto)
    if not has_fs:
        # scroll down to the bottom rows
        for i in range(4):
            shell("input swipe 540 1600 540 500 300")
            time.sleep(1)
        root = dump("tasks-scrolled")
        show(root, "tasks2")
        shot("02-tasks-scrolled")
        has_sh = find(root, r"شيزوكو") is not None
        has_fs = find(root, r"الإيقاف الجبري") is not None
        has_auto = find(root, r"الإيقاف التلقائي") is not None
        res("row_shizuku_present_scrolled", has_sh)
        res("row_forcestop_present_scrolled", has_fs)
        res("row_autostop_present_scrolled", has_auto)

    # ---------- 3. Shizuku: start it, grant, row text ----------
    shiz_state = "down"
    if SHIZUKU and os.path.exists(SHIZUKU):
        install(SHIZUKU, "shizuku")
        log("start.sh: " + shell("sh /storage/emulated/0/Android/data/%s/start.sh" % SHIZUKU_PKG, timeout=90).strip()[-300:])
        for i in range(10):
            p = shell("ps -A | grep -i shizuku | head -3")
            log("  shizuku procs: " + p.strip().replace("\n", " ; ")[:200])
            if "shizuku" in p:
                break
            time.sleep(3)
        shiz_state = "started" if "shizuku" in p else "down"
    res("shizuku_started", shiz_state == "started", shiz_state)

    root = dump("shizuku-row")
    show(root, "shrow")
    shot("03-shizuku-row")
    row = find(root, r"شيزوكو")
    if row is not None:
        tap_node(row, "shizuku-row")
        time.sleep(1.5)
        d = dump("shizuku-dialog")
        show(d, "shdlg")
        shot("04-shizuku-dialog")
        grant = find(d, r"ادّي الإذن|ادي الاذن|أعط|Allow")
        if grant is not None:
            tap_node(grant, "grant")
            time.sleep(2.5)
            d2 = dump("shizuku-allow")
            show(d2, "shallow")
            shot("05-shizuku-allow")
            allow = find(d2, r"^Allow$|السماح|Allow")
            if allow is not None:
                tap_node(allow, "allow")
                time.sleep(2.5)
            ok = find(d2, r"تم الإذن") is not None or find(dump("sh-after"), r"متسجل") is not None
            res("shizuku_permission_flow", ok)
        else:
            res("shizuku_permission_flow", False, "no grant button")
    # settle: dismiss any dialog
    shell("input keyevent KEYCODE_BACK")
    time.sleep(1)
    root = dump("shizuku-state2")
    show(root, "sh2")
    shot("06-shizuku-state2")
    granted = find(root, r"متسجل") is not None
    res("shizuku_row_says_granted", granted, (find(root, r"شيزوكو").get("text") if find(root, r"شيزوكو") is not None else ""))

    # ---------- 4. force stop with Shizuku ----------
    victims = pick_victims()
    log("victims chosen: " + repr(victims))
    for v in victims:
        shell("am start -n %s" % launcher_activity(v))
        time.sleep(2)
    shell("input keyevent KEYCODE_HOME")
    time.sleep(2)
    before = pslist()
    alive_before = [v for v in victims if proc_of(v, before)]
    res("victims_running_before", len(alive_before) >= 1, repr(alive_before))

    shell("am start -n %s" % MAIN)
    time.sleep(2)
    root = dump("before-fs")
    if find(root, r"الإيقاف الجبري") is None:
        for i in range(4):
            shell("input swipe 540 1600 540 500 300")
            time.sleep(0.8)
        root = dump("before-fs2")
    tap_text(root, r"الإيقاف الجبري", "force-stop-row")
    time.sleep(1.5)
    d = dump("fs-confirm")
    show(d, "fsconfirm")
    shot("07-fs-confirm")
    tap_text(d, r"^أوقف$|^اوقف$", "confirm")
    time.sleep(6)
    d = dump("fs-result")
    show(d, "fsresult")
    shot("08-fs-result")
    body = " ".join(t for t, b, c in texts(d)) if d is not None else ""
    after = pslist()
    dead = [v for v in victims if proc_of(v, before) and not proc_of(v, after)]
    res("forcestop_shizuku_dialog", "شيزوكو" in body, body[:220])
    res("forcestop_shizuku_actually_killed", len(dead) >= 1, "killed=%r" % (dead,))
    log("result dialog text: " + body[:400])
    tap_text(d, r"تمام", "dismiss")

    # ---------- 5. no-Shizuku route ----------
    kill_shizuku()
    shell("am start -n %s" % MAIN)
    time.sleep(2)
    root = dump("nosh-row")
    show(root, "nosh")
    shot("09-noshizuku-row")
    for v in victims:
        shell("am start -n %s" % launcher_activity(v))
        time.sleep(2)
    shell("input keyevent KEYCODE_HOME")
    time.sleep(2)
    shell("am start -n %s" % MAIN)
    time.sleep(2)
    root = dump("nosh-fs")
    if find(root, r"الإيقاف الجبري") is None:
        for i in range(4):
            shell("input swipe 540 1600 540 500 300")
            time.sleep(0.8)
        root = dump("nosh-fs2")
    tap_text(root, r"الإيقاف الجبري", "fs-row-nosh")
    time.sleep(1.5)
    d = dump("nosh-confirm")
    tap_text(d, r"^أوقف$|^اوقف$", "confirm-nosh")
    time.sleep(5)
    d = dump("nosh-result")
    show(d, "noshresult")
    shot("10-noshizuku-result")
    body = " ".join(t for t, b, c in texts(d)) if d is not None else ""
    res("forcestop_system_route_dialog", "شيزوكو" in body and ("من غير" in body), body[:220])
    tap_text(d, r"تمام", "dismiss")

    # ---------- 6. auto mode + reboot ----------
    shell("am start -n %s" % MAIN)
    time.sleep(2)
    root = dump("auto")
    if find(root, r"الإيقاف التلقائي") is None:
        for i in range(5):
            shell("input swipe 540 1600 540 500 300")
            time.sleep(0.8)
        root = dump("auto2")
    show(root, "auto")
    shot("11-auto-row")
    sw = None
    if root is not None:
        for n in root.iter("node"):
            if (n.get("class") or "").endswith("Switch") and "الإيقاف التلقائي" in ((n.get("text") or "")):
                sw = n
    if sw is None:
        sw = find(root, r"الإيقاف التلقائي")
    tapped = tap_node(sw, "auto-switch")
    time.sleep(6)
    root = dump("auto-on")
    show(root, "autoon")
    shot("12-auto-on")
    body = " ".join(t for t, b, c in texts(root)) if root is not None else ""
    res("autostop_switch_on", tapped and ("شغال" in body), body[:200])

    shell("am force-stop %s" % PKG)
    time.sleep(2)
    log("launcher killed: " + shell("ps -A | grep oneuiport | head -2").strip()[:120])
    shell("am broadcast -a android.intent.action.BOOT_COMPLETED --receiver-include-background -n %s/com.almaham.app.BootReceiver" % PKG)
    time.sleep(8)
    log("logcat autostop: " + shell("logcat -d -s OneUI | grep -i autostop | tail -8").strip()[:600])
    boot_run = shell("logcat -d | grep -E 'autostop: boot run|autostop ran' | tail -5")
    res("autostop_after_boot", "boot run" in boot_run or "autostop ran" in boot_run, boot_run.strip().replace("\n", " ; ")[:300])
    shell("am start -n %s" % MAIN)
    time.sleep(3)
    root = dump("auto-status")
    body = " ".join(t for t, b, c in texts(root)) if root is not None else ""
    res("autostop_status_shows_last_run", "آخر مرة" in body, body[:250])
    shot("13-auto-status")

    # ---------- 7. existing features still alive ----------
    shell("am start -n %s" % RECENTS)
    time.sleep(3)
    f = focus()
    root = dump("recents")
    shot("14-recents")
    res("recents_screen_opens", PKG in f, f.replace("\n", " | ")[:200])
    crash = shell("logcat -d | grep -E 'FATAL EXCEPTION|AndroidRuntime.*%s' | tail -5" % PKG)
    res("no_fatal_crash", "FATAL" not in crash, crash.strip()[:200])
    log("OneUI log: " + shell("logcat -d -s OneUI | tail -12").strip()[:800])

    log("== SUMMARY ==")
    for t, s, n in RESULTS:
        log("%-42s %s %s" % (t, s, n[:120]))
    open(os.path.join(OUT, "summary.txt"), "w").write(
        "\n".join("%-42s %s %s" % (t, s, n) for t, s, n in RESULTS) + "\n")
    return 0


EXCL = ("com.android.systemui", "com.android.dialer", "com.android.phone", "com.android.settings",
        "com.android.server.telecom", "com.android.incallui", "com.google.android.dialer",
        "com.miui.home", "com.gogo.launcher", SHIZUKU_PKG, "com.oneuiport.launcher")


def launcher_activity(pkg):
    o = shell("cmd package resolve-activity --brief %s | tail -1" % pkg).strip()
    return o if "/" in o else pkg


def pick_victims():
    have = shell("pm list packages -3").split()
    have = [h.replace("package:", "").strip() for h in have]
    cands = [p for p in have if p and p not in EXCL]
    for extra in ("com.android.deskclock", "com.android.gallery3d", "com.android.calculator2",
                  "com.android.contacts", "com.android.camera2", "com.android.documentsui"):
        if extra not in cands and shell("pm list packages %s" % extra).strip():
            cands.append(extra)
    out = []
    for p in cands:
        a = launcher_activity(p)
        if "/" in a:
            out.append(p)
        if len(out) >= 2:
            break
    return out


def proc_of(pkg, psout):
    for line in psout.split("\n"):
        n = line.strip().split(" ")[-1]
        if n == pkg or n.startswith(pkg + ":"):
            return True
    return False


def kill_shizuku():
    for i in range(3):
        out = shell("ps -A -o NAME | grep -i shizuku")
        log("  shizuku before kill: " + out.strip().replace("\n", " ; ")[:150])
        shell("pkill -f shizuku; killall shizuku 2>/dev/null; am force-stop %s" % SHIZUKU_PKG)
        time.sleep(3)
        if "shizuku" not in shell("ps -A -o NAME | grep -i shizuku"):
            break
    log("  shizuku after kill: " + shell("ps -A -o NAME | grep -i shizuku").strip()[:150])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        import traceback
        traceback.print_exc()
        log("HARNESS EXCEPTION %s" % e)
        sys.exit(1)

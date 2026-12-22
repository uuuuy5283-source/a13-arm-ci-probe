import os, subprocess, time, sys

APK = os.environ.get('ALA_APK', '/tmp/apk/ala.apk')
PKG = 'com.oneuiport.launcher'


def sh(c, t=180):
    try:
        p = subprocess.run(['bash', '-lc', c], capture_output=True, text=True, timeout=t)
        return ((p.stdout or '') + (p.stderr or '')).strip()
    except Exception as e:
        return 'ERR ' + str(e)


def log(*a):
    print(*a, flush=True)


log('### PROBE START')
log('devices: ' + sh('adb devices').replace('\n', ' ; '))
log('boot=' + sh('adb shell getprop sys.boot_completed'))
log('install: ' + sh('adb install -r -d %s 2>&1 | tail -2' % APK))
log('ver: ' + sh('adb shell dumpsys package %s | grep -m2 -E "versionCode|firstInstallTime" | tr -d "\\r"' % PKG).replace('\n', ' ; '))

log('--- A) am start ToolsActivity (manifest proof)')
log(sh('adb shell am start -W -n %s/com.almaham.app.ToolsActivity 2>&1' % PKG))
log('--- A2) resolve-activity')
log(sh('adb shell cmd package resolve-activity --brief %s/com.almaham.app.ToolsActivity 2>&1' % PKG))
log('--- A3) declared com.almaham components on device')
log(sh('adb shell dumpsys package %s | grep -n "com.almaham" | head -30 | tr -d "\\r"' % PKG))

log('--- B) settingsrow detail lines')
sh('adb logcat -c')
log(sh('adb shell am start -W -n %s/com.oneuiport.launcher.activities.SettingsLauncherActivity 2>&1' % PKG))
time.sleep(4)
sh('adb shell screencap -p /sdcard/p0.png')
log('shot p0: ' + sh('adb pull /sdcard/p0.png /tmp/p0.png 2>&1 | tail -1'))
log('tap subtitle'); sh('adb shell input tap 360 144'); time.sleep(3)
log('tap title'); sh('adb shell input tap 360 99'); time.sleep(3)
log('--- B1) all settingsrow / tools lines')
log(sh("adb logcat -d -v time | grep -iE 'settingsrow|oneui-toolsrow|ActivityNotFound|ToolsActivity|bgrow' | head -120"))
log('--- B2) top activity')
log(sh('adb shell dumpsys activity activities | grep -m1 topResumedActivity | tr -d "\\r"'))
sh('adb shell screencap -p /sdcard/p1.png')
log('shot p1: ' + sh('adb pull /sdcard/p1.png /tmp/p1.png 2>&1 | tail -1'))

log('--- C) screenshot feature')
log('before Pictures/Screenshots:')
log(sh('adb shell ls -l /sdcard/Pictures/Screenshots 2>&1'))
sh('adb logcat -c')
log(sh('adb shell am start -W -n %s/com.almaham.app.ShotActivity 2>&1' % PKG))
time.sleep(6)
log('--- C1) shot: lines')
log(sh("adb logcat -d -v time | grep -iE 'shot:|ShotActivity|screenshot' | head -80"))
log('after Pictures/Screenshots:')
log(sh('adb shell ls -l /sdcard/Pictures/Screenshots 2>&1'))
log('after DCIM/Screenshots:')
log(sh('adb shell ls -l /sdcard/DCIM/Screenshots 2>&1'))
sh('adb shell screencap -p /sdcard/p2.png')
log('shot p2: ' + sh('adb pull /sdcard/p2.png /tmp/p2.png 2>&1 | tail -1'))
log('### PROBE DONE')

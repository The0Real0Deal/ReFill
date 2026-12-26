"""
מנגנון עדכון גרסה אוטומטי ברקע (Auto-Updater) עבור ReFill
1. בודק את הגרסה בכתובת ה-R2 בכל הפעלה (timeout=5 שניות):
   VERSION_URL = "https://pub-1cd9a3f7c61c454f9afca7f16e3a68d9.r2.dev/Ver.json"
2. משווה גרסאות לפי SemVer מול CURRENT_VERSION.
3. אם קיימת גרסה חדשה יותר — מוריד את הקובץ ל-%TEMP% בשם update_new.exe (תוך דיווח התקדמות לשורת המצב).
4. יוצר ומריץ את updater.bat (עם סביבה נקייה ממשתני _PYI_ / _MEIPASS של PyInstaller) שממתין לשחרור נעילת הקובץ,
   מחליף את ה-EXE הנוכחי, מפעיל מחדש ומוחק את עצמו.
5. אם אין חיבור לאינטרנט או שהבדיקה נכשלת — תופס את השגיאה בשקט וממשיך כרגיל.
"""

import contextlib
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

import requests
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QApplication

CURRENT_VERSION = "2.0.0"
__version__ = CURRENT_VERSION

ALLOWED_UPDATE_HOST = "pub-1cd9a3f7c61c454f9afca7f16e3a68d9.r2.dev"
VERSION_URL = f"https://{ALLOWED_UPDATE_HOST}/Ver.json"
UPDATE_CHECK_URL = VERSION_URL


def _is_trusted_update_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return (
            parsed.scheme == "https"
            and (parsed.hostname or "").lower() == ALLOWED_UPDATE_HOST
        )
    except Exception:
        return False


def get_clean_pyinstaller_env() -> dict:
    """
    מסיר את כל משתני הסביבה הפנימיים של PyInstaller (_PYI_*, _MEIPASS*)
    ומאפס את SetDllDirectoryW כדי שקובץ ה-EXE החדש שמופעל יחלץ לעצמו תיקיית _MEI חדשה
    ולא ינסה לטעון את python313.dll מתיקיית ה-_MEI הזמנית של התהליך הקודם שנמחקה.
    """
    if os.name == "nt":
        with contextlib.suppress(Exception):
            ctypes.windll.kernel32.SetDllDirectoryW(None)

    env = os.environ.copy()
    mei_dir = getattr(sys, "_MEIPASS", None)

    for k in list(env.keys()):
        ku = k.upper()
        if (
            ku.startswith("_PYI_")
            or ku.startswith("_MEI")
            or ku in ("TCL_LIBRARY", "TK_LIBRARY", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH")
        ):
            env.pop(k, None)

    if mei_dir and "PATH" in env:
        mei_norm = os.path.normcase(os.path.normpath(mei_dir))
        clean_parts = [
            p for p in env["PATH"].split(os.pathsep)
            if p and not os.path.normcase(os.path.normpath(p)).startswith(mei_norm)
        ]
        env["PATH"] = os.pathsep.join(clean_parts)

    return env


def is_newer_version(remote_ver: str, local_ver: str = CURRENT_VERSION) -> bool:
    """השוואת גרסאות SemVer (למשל '1.0.2' > '1.0.1')."""
    def _parse_semver(v: str) -> tuple[int, ...]:
        cleaned = (v or "").strip().lstrip("vV").split("-")[0]
        nums = []
        for part in cleaned.split("."):
            try:
                nums.append(int(part))
            except ValueError:
                nums.append(0)
        while len(nums) < 3:
            nums.append(0)
        return tuple(nums)

    return _parse_semver(remote_ver) > _parse_semver(local_ver)


class AutoUpdateWorker(QThread):
    """
    רץ ברקע בכל הפעלה של התוכנה:
    בודק עדכון -> מוריד ל-%TEMP%\\update_new.exe -> פולט אות מוכנות להחלפה והפעלה מחדש.
    כל שגיאת רשת או חוסר חיבור נתפסת בשקט מוחלט ללא הפרעה למשתמש.
    """
    update_progress = pyqtSignal(str)             # הודעת סטטוס עדינה לשורת המצב בזמן הורדת העדכון
    ready_to_apply_update = pyqtSignal(str, str)  # פולט (נתיב update_new.exe, מספר גרסה) כאשר ההורדה הסתיימה

    def __init__(self, check_url: str = VERSION_URL, lang: str = "he"):
        super().__init__()
        self.check_url = check_url.strip()
        self.lang = "en" if lang == "en" else "he"

    def run(self):
        temp_dir: str | None = None
        keep_temp_dir = False
        try:
            # 1. שליחת בקשת GET מהירה עם timeout של 5 שניות ומניעת מטמון ישן (Cache Busting)
            if not _is_trusted_update_url(self.check_url):
                return
            sep = "&" if "?" in self.check_url else "?"
            url_no_cache = f"{self.check_url}{sep}_t={int(time.time())}"
            headers = {
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
            }
            with requests.get(
                url_no_cache, headers=headers, timeout=5, allow_redirects=False
            ) as resp:
                if resp.status_code != 200:
                    return
                data = resp.json()

            if not isinstance(data, dict):
                return

            remote_version = str(data.get("version", "")).strip()
            download_url = str(data.get("url", "")).strip()
            expected_sha256 = str(data.get("sha256", "")).strip().lower()

            if not remote_version or not download_url or not _is_trusted_update_url(download_url):
                return

            # 2. השוואת גרסאות (SemVer)
            if not is_newer_version(remote_version, CURRENT_VERSION):
                return

            is_en = (self.lang == "en")
            self.update_progress.emit(
                f"Update available (v{remote_version})  ·  Downloading in background..."
                if is_en
                else f"נמצא עדכון חדש (v{remote_version})  ·  מוריד ברקע..."
            )

            # 3. הורדת קובץ ה-EXE החדש לתיקייה זמנית מבודדת
            temp_dir = tempfile.mkdtemp(prefix="refill_upd_")
            temp_part_path = os.path.join(temp_dir, "update_new.part")
            temp_new_exe_path = os.path.join(temp_dir, "update_new.exe")

            dl_sep = "&" if "?" in download_url else "?"
            dl_url_no_cache = f"{download_url}{dl_sep}_t={int(time.time())}"

            hasher = hashlib.sha256()
            with requests.get(
                dl_url_no_cache,
                headers=headers,
                stream=True,
                timeout=(10, 120),
                allow_redirects=False,
            ) as dl_resp:
                dl_resp.raise_for_status()
                total_bytes = int(dl_resp.headers.get("Content-Length", 0))
                downloaded = 0
                last_pct = -1

                with open(temp_part_path, "wb") as f:
                    for chunk in dl_resp.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
                            hasher.update(chunk)
                            downloaded += len(chunk)
                            if total_bytes > 0:
                                pct = int((downloaded * 100) / total_bytes)
                                if pct != last_pct and pct % 5 == 0:
                                    last_pct = pct
                                    self.update_progress.emit(
                                        f"Downloading update v{remote_version} in background... {pct}%"
                                        if is_en
                                        else f"מוריד עדכון גרסה v{remote_version} ברקע... {pct}%"
                                    )

            # וידוא שהקובץ ירד במלואו, תקין (PE header) ותואם SHA-256 אם סופק
            if os.path.exists(temp_part_path) and os.path.getsize(temp_part_path) > 1024 * 100:
                if total_bytes > 0 and os.path.getsize(temp_part_path) < total_bytes:
                    return
                with open(temp_part_path, "rb") as vf:
                    if vf.read(2) != b"MZ":
                        return
                if expected_sha256 and hasher.hexdigest().lower() != expected_sha256:
                    return
                if os.path.exists(temp_new_exe_path):
                    with contextlib.suppress(OSError):
                        os.remove(temp_new_exe_path)
                os.replace(temp_part_path, temp_new_exe_path)
                keep_temp_dir = True
                self.update_progress.emit(
                    f"Update v{remote_version} ready to install"
                    if is_en
                    else f"עדכון v{remote_version} מוכן להתקנה"
                )
                self.ready_to_apply_update.emit(temp_new_exe_path, remote_version)

        except Exception:
            # תפיסת כל שגיאה בשקט והמשך עבודה רגיל
            pass
        finally:
            if temp_dir and not keep_temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)


def _vbs_escape(value: str) -> str:
    return value.replace('"', '""')


def apply_update_and_restart(temp_new_exe_path: str, restart: bool = True, exit_app: bool = True):
    """
    מחליף את קובץ ה-EXE המקורי בקובץ החדש בצורה שקטה לחלוטין (ללא חלון CMD שחור):
    משתמש ב-wscript.exe (תהליך GUI ללא קונסול כלל) עם סביבה נקייה ממשתני PyInstaller,
    ממתין לשחרור נעילת הקובץ, מחליף במהירות, ואם restart=True מפעיל מחדש ומוחק את עצמו.
    """
    try:
        if not temp_new_exe_path or not os.path.exists(temp_new_exe_path):
            return

        if getattr(sys, "frozen", False):
            current_exe_path = os.path.abspath(sys.executable)
        else:
            installed_exe = os.path.join(
                os.environ.get("LOCALAPPDATA", ""), "Programs", "ReFill", "ReFill.exe"
            )
            project_dir = os.path.dirname(os.path.abspath(__file__))
            dist_exe = os.path.join(project_dir, "dist", "ReFill.exe")
            current_exe_path = installed_exe if os.path.exists(installed_exe) else dist_exe

        temp_dir = os.path.dirname(os.path.abspath(temp_new_exe_path))
        clean_env = get_clean_pyinstaller_env()
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        wscript_exe = shutil.which("wscript.exe") if os.name == "nt" else None

        if wscript_exe:
            vbs_path = os.path.join(temp_dir, "updater.vbs")
            restart_flag = "True" if restart else "False"
            vbs_content = (
                "Option Explicit\r\n"
                "Dim fso, shell, env, src, dst, tempDir, i, copied\r\n"
                'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
                'Set shell = CreateObject("WScript.Shell")\r\n'
                'Set env = shell.Environment("PROCESS")\r\n'
                'env("_PYI_APPLICATION_HOME_DIR") = ""\r\n'
                'env("_PYI_ARCHIVE_FILE") = ""\r\n'
                'env("_PYI_PARENT_PROCESS_LEVEL") = ""\r\n'
                'env("_PYI_SPLASH_IPC") = ""\r\n'
                'env("_MEIPASS") = ""\r\n'
                'env("_MEIPASS2") = ""\r\n'
                f'src = "{_vbs_escape(os.path.abspath(temp_new_exe_path))}"\r\n'
                f'dst = "{_vbs_escape(current_exe_path)}"\r\n'
                f'tempDir = "{_vbs_escape(temp_dir)}"\r\n'
                "copied = False\r\n"
                "WScript.Sleep 250\r\n"
                "For i = 1 To 40\r\n"
                "    On Error Resume Next\r\n"
                "    Err.Clear\r\n"
                "    fso.CopyFile src, dst, True\r\n"
                "    If Err.Number = 0 Then\r\n"
                "        copied = True\r\n"
                "        Exit For\r\n"
                "    End If\r\n"
                "    On Error GoTo 0\r\n"
                "    WScript.Sleep 150\r\n"
                "Next\r\n"
                "If copied Then\r\n"
                "    On Error Resume Next\r\n"
                "    fso.DeleteFile src, True\r\n"
                f"    If {restart_flag} Then\r\n"
                '        shell.Run """" & dst & """", 1, False\r\n'
                "    End If\r\n"
                "    On Error GoTo 0\r\n"
                "End If\r\n"
                "On Error Resume Next\r\n"
                "fso.DeleteFile WScript.ScriptFullName, True\r\n"
                "fso.DeleteFolder tempDir, True\r\n"
            )
            with open(vbs_path, "w", encoding="utf-16", errors="replace") as vf:
                vf.write(vbs_content)

            subprocess.Popen(
                [wscript_exe, "//B", "//Nologo", vbs_path],
                env=clean_env,
                cwd=os.path.dirname(current_exe_path),
                creationflags=creation_flags,
                close_fds=True,
            )
        else:
            bat_path = os.path.join(temp_dir, "updater.bat")
            restart_line = f'start "" "{current_exe_path}"\r\n' if restart else ""
            bat_content = (
                "@echo off\r\n"
                "set _PYI_APPLICATION_HOME_DIR=\r\n"
                "set _PYI_ARCHIVE_FILE=\r\n"
                "set _PYI_PARENT_PROCESS_LEVEL=\r\n"
                "set _PYI_SPLASH_IPC=\r\n"
                "set _MEIPASS=\r\n"
                "set _MEIPASS2=\r\n"
                "set /a _tries=0\r\n"
                "ping 127.0.0.1 -n 2 > nul\r\n"
                ":retry_move\r\n"
                "set /a _tries+=1\r\n"
                f'move /y "{temp_new_exe_path}" "{current_exe_path}" > nul 2>&1\r\n'
                f'if exist "{temp_new_exe_path}" (\r\n'
                "    if %_tries% GEQ 20 goto cleanup_exit\r\n"
                "    ping 127.0.0.1 -n 1 > nul\r\n"
                "    goto retry_move\r\n"
                ")\r\n"
                f"{restart_line}"
                ":cleanup_exit\r\n"
                'del "%~f0"\r\n'
            )
            with open(bat_path, "w", encoding="mbcs", errors="replace") as bf:
                bf.write(bat_content)

            subprocess.Popen(
                ["cmd.exe", "/c", bat_path],
                env=clean_env,
                cwd=os.path.dirname(current_exe_path),
                creationflags=creation_flags,
                close_fds=True,
            )

        if exit_app:
            app = QApplication.instance()
            if app:
                app.closeAllWindows()
                app.quit()
            os._exit(0)
    except Exception:
        pass

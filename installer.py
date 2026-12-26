"""
ReFill Modern Installer (PyQt6)
יוצר קובץ התקנה גרפי, יוקרתי ונקי שמתקין את ReFill ב-Program Files / Local AppData
ויוצר קיצור דרך בשולחן העבודה ובתפריט ההתחלה.
"""

import os
import shutil
import subprocess
import sys
import time

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

try:
    from updater import CURRENT_VERSION
except Exception:
    CURRENT_VERSION = "2.0.0"

APP_NAME = "ReFill"
APP_DISPLAY_NAME = "ReFill — PDF & Image Workspace"
APP_PUBLISHER = "ReFill"
UNINSTALL_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ReFill"
DEFAULT_INSTALL_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Programs",
    APP_NAME
)


def resource_path(rel_path: str) -> str:
    base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base_dir, rel_path)
    if os.path.exists(p):
        return p
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def create_windows_shortcut(target_exe: str, lnk_path: str, icon_path: str = ""):
    """יוצר קיצור דרך של Windows (.lnk) בעזרת PowerShell ו-WScript.Shell."""
    try:
        os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
        work_dir = os.path.dirname(target_exe)

        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$s = $ws.CreateShortcut($env:_REFILL_LNK); "
            "$s.TargetPath = $env:_REFILL_TARGET; "
            "$s.WorkingDirectory = $env:_REFILL_WORKDIR; "
            "if ($env:_REFILL_ICON) { $s.IconLocation = $env:_REFILL_ICON }; "
            "$s.Save();"
        )
        ps_env = os.environ.copy()
        ps_env["_REFILL_LNK"] = lnk_path
        ps_env["_REFILL_TARGET"] = target_exe
        ps_env["_REFILL_WORKDIR"] = work_dir
        ps_env["_REFILL_ICON"] = icon_path if (icon_path and os.path.exists(icon_path)) else ""

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            env=ps_env,
            capture_output=True,
            text=True,
            check=True,
            creationflags=creation_flags,
            timeout=15,
        )
    except Exception:
        pass


def get_windows_desktop_dir() -> str:
    """Returns the user's real Windows Desktop folder (supports OneDrive Known Folder Move)."""
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOPDIRECTORY = 0x0010
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0:
                resolved = buf.value.strip()
                if resolved:
                    return resolved
        except Exception:
            pass
    return os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")


def _write_uninstaller_and_register(target_dir: str, dest_exe: str, dest_icon: str):
    """יוצר סקריפט הסרה נקי (Uninstall_ReFill.bat) ורושם את ReFill בהגדרות Windows Apps."""
    uninst_bat = os.path.join(target_dir, "Uninstall_ReFill.bat")
    desktop_lnk = os.path.join(get_windows_desktop_dir(), f"{APP_NAME}.lnk")
    start_menu_dir = os.path.join(
        os.environ.get("APPDATA", ""),
        "Microsoft",
        "Windows",
        "Start Menu",
        "Programs",
        APP_NAME,
    )
    bat_content = (
        "@echo off\r\n"
        "title Uninstall ReFill\r\n"
        "taskkill /f /im ReFill.exe >nul 2>&1\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        f'if exist "{desktop_lnk}" del /f /q "{desktop_lnk}" >nul 2>&1\r\n'
        f'if exist "{start_menu_dir}" rmdir /s /q "{start_menu_dir}" >nul 2>&1\r\n'
        f'reg delete "HKCU\\{UNINSTALL_REG_PATH}" /f >nul 2>&1\r\n'
        f'if exist "{dest_exe}" del /f /q "{dest_exe}" >nul 2>&1\r\n'
        f'if exist "{dest_icon}" del /f /q "{dest_icon}" >nul 2>&1\r\n'
        'start "" /b cmd /c "timeout /t 1 /nobreak >nul & del /f /q ""%~f0"" >nul 2>&1 & rmdir ""%~dp0"" >nul 2>&1"\r\n'
    )
    try:
        with open(uninst_bat, "w", encoding="mbcs", errors="replace") as f:
            f.write(bat_content)
    except Exception:
        return

    if os.name == "nt":
        try:
            import winreg

            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH) as key:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_DISPLAY_NAME)
                winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, CURRENT_VERSION)
                winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_PUBLISHER)
                winreg.SetValueEx(key, "URLInfoAbout", 0, winreg.REG_SZ, "https://refill-website-one.vercel.app")
                winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, target_dir)
                winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, dest_icon)
                winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'cmd.exe /c "{uninst_bat}"')
                winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
                if os.path.exists(dest_exe):
                    size_kb = max(1, int(os.path.getsize(dest_exe) // 1024))
                    winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)
        except Exception:
            pass


class InstallWorker(QThread):
    progress_changed = pyqtSignal(int, str)
    finished = pyqtSignal(bool, str)

    def __init__(self, target_dir: str, create_desktop: bool, create_start: bool, parent=None):
        super().__init__(parent)
        self.target_dir = target_dir
        self.create_desktop = create_desktop
        self.create_start = create_start

    def run(self):
        try:
            clean_target = (self.target_dir or "").strip()
            if not clean_target:
                self.finished.emit(False, "נתיב ההתקנה ריק. אנא בחר תיקיית יעד תקינה.")
                return
            self.target_dir = clean_target
            self.progress_changed.emit(10, "מכין תיקיית התקנה...")
            os.makedirs(self.target_dir, exist_ok=True)

            source_exe = resource_path(os.path.join("payload", "ReFill.exe"))
            if not os.path.exists(source_exe):
                # אם מריצים ישירות מסביבת הפיתוח
                source_exe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist", "ReFill.exe")

            if not os.path.exists(source_exe):
                self.finished.emit(False, f"קובץ המקור {source_exe} לא נמצא.")
                return

            dest_exe = os.path.join(self.target_dir, "ReFill.exe")

            self.progress_changed.emit(30, "מעתיק קבצי יישום...")
            # אם התוכנה רצה, ננסה לסגור אותה תחילה ללא הבהוב חלון קונסול
            if os.name == "nt":
                try:
                    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                    subprocess.run(
                        ["taskkill", "/f", "/im", "ReFill.exe"],
                        capture_output=True,
                        creationflags=creation_flags,
                        timeout=10,
                    )
                except Exception:
                    pass

            last_copy_err = None
            for _attempt in range(10):
                try:
                    shutil.copy2(source_exe, dest_exe)
                    last_copy_err = None
                    break
                except (PermissionError, OSError) as exc:
                    last_copy_err = exc
                    time.sleep(0.3)
            if last_copy_err is not None:
                raise last_copy_err

            # העתקת אייקון
            icon_src = resource_path(os.path.join("assets", "app_icon.ico"))
            dest_icon = os.path.join(self.target_dir, "app_icon.ico")
            if os.path.exists(icon_src):
                shutil.copy2(icon_src, dest_icon)
            else:
                dest_icon = dest_exe

            self.progress_changed.emit(70, "יוצר קיצורי דרך...")

            # קיצור דרך בשולחן העבודה
            if self.create_desktop:
                desktop_dir = get_windows_desktop_dir()
                if desktop_dir and os.path.exists(desktop_dir):
                    desktop_lnk = os.path.join(desktop_dir, f"{APP_NAME}.lnk")
                    create_windows_shortcut(dest_exe, desktop_lnk, dest_icon)

            # קיצור דרך בתפריט התחלה
            if self.create_start:
                appdata = os.environ.get("APPDATA", "")
                if appdata:
                    start_menu_dir = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", APP_NAME)
                    start_lnk = os.path.join(start_menu_dir, f"{APP_NAME}.lnk")
                    create_windows_shortcut(dest_exe, start_lnk, dest_icon)

            self.progress_changed.emit(90, "רושם הסרת התקנה ב-Windows...")
            _write_uninstaller_and_register(self.target_dir, dest_exe, dest_icon)

            self.progress_changed.emit(100, "ההתקנה הושלמה בהצלחה!")
            self.finished.emit(True, dest_exe)

        except Exception:
            self.finished.emit(False, "לא ניתן להשלים את ההתקנה. ודא שהתוכנה סגורה ושיש הרשאות כתיבה לתיקיית היעד.")


class WelcomePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle(f"ברוכים הבאים ל-ReFill v{CURRENT_VERSION}")
        self.setSubTitle("תוכנת עיבוד ועריכת מסמכי PDF ותמונות סרוקות")

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        logo_lbl = QLabel()
        logo_path = resource_path(os.path.join("assets", "logo_header.png"))
        if os.path.exists(logo_path):
            pix = QPixmap(logo_path).scaledToHeight(60, Qt.TransformationMode.SmoothTransformation)
            logo_lbl.setPixmap(pix)
            layout.addWidget(logo_lbl)

        info_lbl = QLabel(
            "אשף זה יתקין את ReFill במחשבך.\n\n"
            "• התקנה מהירה ונקייה בתיקיית התוכנות של המשתמש\n"
            "• יצירת קיצור דרך בשולחן העבודה\n"
            "• תמיכה בעדכונים אוטומטיים ברקע\n\n"
            "לחץ על 'הבא' כדי להמשיך."
        )
        info_lbl.setStyleSheet("color: #D4D4D8; font-size: 13px;")
        layout.addWidget(info_lbl)


class OptionsPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("נתיב התקנה והגדרות")
        self.setSubTitle("בחר היכן להתקין את התוכנה ואילו קיצורי דרך ליצור")

        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)

        lbl_dir = QLabel("תיקיית יעד להתקנה:")
        lbl_dir.setStyleSheet("font-weight: 600; color: #FAFAFA;")
        layout.addWidget(lbl_dir)

        dir_row = QHBoxLayout()
        self.path_edit = QLineEdit(DEFAULT_INSTALL_DIR)
        self.path_edit.setStyleSheet("padding: 8px; background: #18181C; border: 1px solid #27272A; border-radius: 6px; color: #FAFAFA;")
        self.path_edit.textChanged.connect(lambda _: self.completeChanged.emit())
        btn_browse = QPushButton("עיון...")
        btn_browse.setStyleSheet("padding: 8px 16px; background: #27272A; border: none; border-radius: 6px; color: #FAFAFA;")
        btn_browse.clicked.connect(self._browse)
        dir_row.addWidget(self.path_edit, 1)
        dir_row.addWidget(btn_browse)
        layout.addLayout(dir_row)

        self.chk_desktop = QCheckBox("צור קיצור דרך בשולחן העבודה (Desktop Shortcut)")
        self.chk_desktop.setChecked(True)
        self.chk_desktop.setStyleSheet("color: #E4E4E7; font-size: 13px;")
        layout.addWidget(self.chk_desktop)

        self.chk_start = QCheckBox("הוסף קיצור דרך לתפריט התחלה (Start Menu)")
        self.chk_start.setChecked(True)
        self.chk_start.setStyleSheet("color: #E4E4E7; font-size: 13px;")
        layout.addWidget(self.chk_start)

    def isComplete(self) -> bool:
        return bool(self.path_edit.text().strip())

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "בחר תיקיית התקנה", self.path_edit.text())
        if folder:
            norm = os.path.normpath(folder)
            if os.path.basename(norm).lower() == APP_NAME.lower():
                self.path_edit.setText(norm)
            else:
                self.path_edit.setText(os.path.join(norm, APP_NAME))


class InstallPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("מתקין את ReFill...")
        self.setSubTitle("אנא המתן בזמן שהתוכנה מועתקת למחשבך")
        self.is_done = False
        self.installed_exe = ""
        self.worker: InstallWorker | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)

        self.status_lbl = QLabel("מתחיל התקנה...")
        self.status_lbl.setStyleSheet("color: #A1A1AA; font-size: 13px;")
        layout.addWidget(self.status_lbl)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setStyleSheet("""
            QProgressBar {
                background-color: #18181C;
                border: 1px solid #27272A;
                border-radius: 6px;
                height: 14px;
                text-align: center;
                color: transparent;
            }
            QProgressBar::chunk {
                background-color: #E11D48;
                border-radius: 5px;
            }
        """)
        layout.addWidget(self.progress)

    def is_installing(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def initializePage(self):
        self.is_done = False
        self.installed_exe = ""
        self.progress.setValue(0)
        self.status_lbl.setStyleSheet("color: #A1A1AA; font-size: 13px;")
        self.status_lbl.setText("מתחיל התקנה...")
        wiz = self.wizard()
        if wiz is not None:
            for btn_role in (QWizard.WizardButton.BackButton, QWizard.WizardButton.CancelButton):
                btn = wiz.button(btn_role)
                if btn is not None:
                    btn.setEnabled(False)
        opts: OptionsPage = wiz.page(1)
        self.worker = InstallWorker(
            target_dir=opts.path_edit.text().strip(),
            create_desktop=opts.chk_desktop.isChecked(),
            create_start=opts.chk_start.isChecked(),
            parent=self,
        )
        self.worker.progress_changed.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

    def _on_progress(self, val: int, msg: str):
        self.progress.setValue(val)
        self.status_lbl.setText(msg)

    def _on_finished(self, success: bool, result: str):
        wiz = self.wizard()
        if wiz is not None:
            for btn_role in (QWizard.WizardButton.BackButton, QWizard.WizardButton.CancelButton):
                btn = wiz.button(btn_role)
                if btn is not None:
                    btn.setEnabled(True)
        if success:
            self.is_done = True
            self.installed_exe = result
            self.status_lbl.setStyleSheet("color: #34D399; font-size: 13px; font-weight: 600;")
            self.status_lbl.setText("ההתקנה הסתיימה בהצלחה!")
            self.completeChanged.emit()
            if wiz is not None:
                wiz.next()
        else:
            self.is_done = False
            self.status_lbl.setStyleSheet("color: #FB7185; font-size: 13px; font-weight: 600;")
            self.status_lbl.setWordWrap(True)
            self.status_lbl.setText(f"שגיאה בהתקנה: {result}\nניתן לחזור אחורה ולבחור תיקיית יעד אחרת.")
            self.completeChanged.emit()

    def isComplete(self) -> bool:
        return self.is_done


class FinishedPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("ההתקנה הושלמה בהצלחה!")
        self.setSubTitle("ReFill מוכנה לשימוש")

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        self.info_lbl = QLabel("ReFill הותקנה בהצלחה במחשבך.")
        self.info_lbl.setStyleSheet("color: #FAFAFA; font-size: 13px;")
        self.info_lbl.setWordWrap(True)
        layout.addWidget(self.info_lbl)

        self.chk_launch = QCheckBox("הפעל את ReFill כעת")
        self.chk_launch.setChecked(True)
        self.chk_launch.setStyleSheet("color: #FAFAFA; font-size: 13px; font-weight: 600;")
        layout.addWidget(self.chk_launch)

    def initializePage(self):
        opts: OptionsPage = self.wizard().page(1)
        lines = ["ReFill הותקנה בהצלחה במחשבך."]
        if opts.chk_desktop.isChecked():
            lines.append("• קיצור דרך נוצר בשולחן העבודה.")
        if opts.chk_start.isChecked():
            lines.append("• קיצור דרך נוסף לתפריט התחלה.")
        self.info_lbl.setText("\n".join(lines))


class ReFillInstallerWizard(QWizard):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("התקנת ReFill")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setFixedSize(620, 420)

        icon_path = resource_path(os.path.join("assets", "app_icon.ico"))
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.setStyleSheet("""
            QWizard {
                background-color: #111113;
                color: #FAFAFA;
            }
            QLabel {
                color: #E4E4E7;
            }
            QPushButton {
                background-color: #18181C;
                color: #FAFAFA;
                border: 1px solid #27272A;
                border-radius: 6px;
                padding: 6px 18px;
                font-weight: 600;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #27272A;
                border-color: #3F3F46;
            }
            QPushButton:default {
                background-color: #E11D48;
                border: none;
                color: #FFFFFF;
            }
            QPushButton:default:hover {
                background-color: #BE123C;
            }
        """)

        self.setButtonText(QWizard.WizardButton.NextButton, "הבא ◀")
        self.setButtonText(QWizard.WizardButton.BackButton, "▶ הקודם")
        self.setButtonText(QWizard.WizardButton.FinishButton, "סיום")
        self.setButtonText(QWizard.WizardButton.CancelButton, "ביטול")

        self.p_welcome = WelcomePage()
        self.p_options = OptionsPage()
        self.p_install = InstallPage()
        self.p_finished = FinishedPage()

        self.addPage(self.p_welcome)
        self.addPage(self.p_options)
        self.addPage(self.p_install)
        self.addPage(self.p_finished)

    def reject(self):
        if self.p_install.is_installing():
            return
        super().reject()

    def closeEvent(self, event):
        if self.p_install.is_installing():
            event.ignore()
            return
        super().closeEvent(event)


def get_clean_pyinstaller_env() -> dict:
    """מנקה את משתני הסביבה הפנימיים של PyInstaller (_PYI_*, _MEI*) לפני הפעלת ReFill.exe מתוך אשף ההתקנה."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        except Exception:
            pass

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


def main():
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    wizard = ReFillInstallerWizard()
    code = wizard.exec()

    if (
        code == QDialog.DialogCode.Accepted
        and wizard.p_finished.chk_launch.isChecked()
        and wizard.p_install.installed_exe
        and os.path.exists(wizard.p_install.installed_exe)
    ):
        clean_env = get_clean_pyinstaller_env()
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", wizard.p_install.installed_exe],
            env=clean_env,
            cwd=os.path.dirname(wizard.p_install.installed_exe),
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
            close_fds=True
        )

    sys.exit(code)


if __name__ == "__main__":
    main()

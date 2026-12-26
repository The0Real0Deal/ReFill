"""
Background QThread Workers for ReFill Polar.sh License Activation, Validation & Deactivation.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from license_manager import LicenseManager, LicenseRecord


class LicenseActivateWorker(QThread):
    finished_result = pyqtSignal(object)

    def __init__(self, manager: LicenseManager, license_key: str, parent=None):
        super().__init__(parent)
        self._manager = manager
        self._license_key = license_key

    def run(self):
        result = self._manager.activate_license(self._license_key)
        self.finished_result.emit(result)


class LicenseBackgroundValidateWorker(QThread):
    finished_result = pyqtSignal(object)

    def __init__(self, manager: LicenseManager, record: LicenseRecord, parent=None):
        super().__init__(parent)
        self._manager = manager
        self._record = record

    def run(self):
        result = self._manager.validate_with_server(self._record)
        self.finished_result.emit(result)


class LicenseDeactivateWorker(QThread):
    finished_result = pyqtSignal(object)

    def __init__(self, manager: LicenseManager, parent=None):
        super().__init__(parent)
        self._manager = manager

    def run(self):
        result = self._manager.deactivate_current_device()
        self.finished_result.emit(result)

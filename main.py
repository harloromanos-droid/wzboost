"""Point d'entrée de LARP More Better Boost."""
import ctypes
import sys
from ctypes import wintypes


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def _relaunch_as_admin() -> None:
    params = " ".join(f'"{a}"' for a in sys.argv[1:]) if getattr(sys, "frozen", False) \
        else " ".join(f'"{a}"' for a in sys.argv)
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)


def main() -> int:
    if not _is_admin():
        # L'exe compilé demande déjà les droits (manifeste UAC) ; ceci couvre le lancement en .py.
        _relaunch_as_admin()
        return 0

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    # Même verrou que Vodka RDNA Boost et WZBoost : ces applis partagent leurs sauvegardes et ne doivent
    # pas tourner ensemble.
    _mutex = kernel32.CreateMutexW(None, False, "Local\\WZBoostSingleInstance")
    already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS

    from PySide6.QtWidgets import QApplication, QMessageBox

    from wzboost import APP_NAME

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if already:
        QMessageBox.information(None, APP_NAME, f"{APP_NAME}, Vodka RDNA Boost ou WZBoost est déjà "
                                                  "ouvert. Ferme-le d'abord.")
        return 0

    from PySide6.QtGui import QFont

    from wzboost.ui import STYLE, MainWindow

    # Thème Luna : style Fusion (rendu identique partout) + police Tahoma 8 pt de Windows XP.
    app.setStyle("Fusion")
    app.setFont(QFont("Tahoma", 8))
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

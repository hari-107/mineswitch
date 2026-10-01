import logging
import sys

from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from app.utils.logger import setup_logging


def main() -> int:
    setup_logging().info("Application startup")
    app = QApplication(sys.argv)
    app.setApplicationName("MineSwitch")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        logging.getLogger("mineswitch").exception("Fatal application error")
        raise

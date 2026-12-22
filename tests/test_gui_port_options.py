"""The Port tab's frame-rate boxes through real Qt widgets: one or neither is ticked, and each gives its porter argument."""
import os, sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None
if QApplication is not None:
    from gui.app import PortTab
from porter import config


@unittest.skipIf(QApplication is None, 'PySide6 is needed for the GUI tests')
class FrameRateBoxes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch.object(PortTab, 'refresh_devices'): self.tab = PortTab(None)
        self.addCleanup(self.tab.deleteLater)

    def fps_args(self):
        with patch.object(config, 'load', lambda: {'keys': 'prod.keys'}), patch.object(self.tab, 'run') as run: self.tab.start()   # no keys: a dialog instead
        return [a for a in run.call_args[0][0] if a.startswith('--fps')]

    def test_one_or_neither(self):
        self.assertEqual(self.fps_args(), [])
        self.tab.fps60.setChecked(True); self.assertEqual(self.fps_args(), ['--fps60'])
        self.tab.fps30.setChecked(True); self.assertFalse(self.tab.fps60.isChecked()); self.assertEqual(self.fps_args(), ['--fps30'])
        self.tab.fps60.setChecked(True); self.assertFalse(self.tab.fps30.isChecked()); self.assertEqual(self.fps_args(), ['--fps60'])
        self.tab.fps60.setChecked(False); self.assertEqual(self.fps_args(), [])


if __name__ == '__main__':
    unittest.main()

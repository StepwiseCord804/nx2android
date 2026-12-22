"""The Port tab's boxes through real Qt widgets: a ticked box gives its porter argument, and porter takes it."""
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
from porter import cli, config


@unittest.skipIf(QApplication is None, 'PySide6 is needed for the GUI tests')
class PortBoxes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch.object(PortTab, 'refresh_devices'): self.tab = PortTab(None)
        self.addCleanup(self.tab.deleteLater)

    def args(self):
        with patch.object(config, 'load', lambda: {'keys': 'prod.keys'}), patch.object(self.tab, 'run') as run: self.tab.start()   # no keys: a dialog instead
        return run.call_args[0][0]

    def test_fast_code(self):
        self.assertNotIn('--fast-code', self.args())   # off unless ticked
        self.tab.fast_code.setChecked(True); self.assertIn('--fast-code', self.args())
        self.assertTrue(cli._parser().parse_args(['port', 'x', '--fast-code']).fast_code)


if __name__ == '__main__':
    unittest.main()

import os
import sys
import tempfile

directory = tempfile.TemporaryDirectory(prefix="hearth-test-")
TEMP = directory.name
os.environ["HEARTH_ROOT"] = TEMP
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

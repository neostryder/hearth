import os
import sys
import tempfile

TEMP = tempfile.mkdtemp(prefix="hearth-test-")
os.environ["HEARTH_ROOT"] = TEMP
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

"""The parts that differ between Windows and a Mac. Both files offer the same names."""
import sys

MAC = sys.platform == "darwin"

if MAC:
    from .mac import *  # noqa: F403
else:
    from .windows import *  # noqa: F403

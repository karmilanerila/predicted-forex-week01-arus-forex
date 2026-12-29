"""Entry point for the Arus Forex Week paper-trading bot."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "python"))

from bot import main

if __name__ == "__main__":
    raise SystemExit(main())

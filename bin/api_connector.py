#!/usr/bin/env python3
"""Entry point: python3 bin/api_connector.py setup|doctor|request ..."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api_connector_kit.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

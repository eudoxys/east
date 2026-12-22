"""Shared test setup

Set `EAST_CACHEDIR` to keep downloaded data in a folder other than the
`cache` package default (inside site-packages, so lost on every fresh
install, e.g., in CI).
"""

import os

from cache import Cache

if os.environ.get("EAST_CACHEDIR"):
    Cache.CACHEDIR = os.environ["EAST_CACHEDIR"]

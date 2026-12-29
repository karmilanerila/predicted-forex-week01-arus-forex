"""Entry point for the Arus Forex Week paper-trading bot.

Sandbox contract (program/v1, no network, no env secrets): copy
PREDICTED.json from the repository root to /output/PREDICTED.json so
the house scorer can read the bind-by-receipt file; the copy is
byte-identical on every run. On our own infrastructure the launcher
supplies CT_API_KEY and RACE_COMMIT8, and only then does the live
paper-trading loop start after the copy.
"""

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "python"))


def copy_bind_file() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", str(ROOT)))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    if not src.exists():
        src = ROOT / "PREDICTED.json"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, output_dir / "PREDICTED.json")
    except OSError as exc:
        # A read-only or absent /output on the live host must not stop
        # trading; in the sandbox /output is writable and a failure
        # there is a real failure, so only tolerate it with creds set.
        if os.environ.get("CT_API_KEY"):
            print(f"bind copy skipped on live host: {exc}", flush=True)
            return 0
        print(f"PREDICTED.json could not be copied: {exc}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    rc = copy_bind_file()
    if rc != 0:
        return rc
    if not os.environ.get("CT_API_KEY") or not os.environ.get("RACE_COMMIT8"):
        print("bind file copied; no venue credentials, not trading", flush=True)
        return 0
    from bot import main as bot_main

    return bot_main()


if __name__ == "__main__":
    raise SystemExit(main())

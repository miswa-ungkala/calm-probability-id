"""Sandbox entrypoint: hand the bind receipt to the grader, byte for byte.

The live bot (bot.py) runs outside the sandbox. In here there is no network
and no secrets: the only job is copying PREDICTED.json from the repository
root to the output directory, unchanged, every run.
"""

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    source_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    receipt = source_dir / "PREDICTED.json"
    if not receipt.is_file():
        print(f"missing bind receipt: {receipt}", file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "PREDICTED.json"
    shutil.copyfile(receipt, target)
    if target.read_bytes() != receipt.read_bytes():
        print("copied receipt differs from source", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

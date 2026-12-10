#!/usr/bin/env python3
"""Count lines, words and characters in text files."""

import argparse
import json
import sys
from pathlib import Path


def count(text: str) -> dict:
    return {"lines": text.count("\n"), "words": len(text.split()), "chars": len(text)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="wcount", description="Count lines, words and characters.")
    ap.add_argument("files", nargs="+", help="files to read")
    ap.add_argument("-l", "--lines", action="store_true", help="print only line counts")
    ap.add_argument("-w", "--words", action="store_true", help="print only word counts")
    ap.add_argument("--json", action="store_true", help="print results as JSON")
    ap.add_argument("--encoding", default="utf-8", help="text encoding (default: utf-8)")
    args = ap.parse_args(argv)
    results, failed = {}, False
    for name in args.files:
        try:
            results[name] = count(Path(name).read_text(encoding=args.encoding))
        except (OSError, UnicodeDecodeError) as e:
            print(f"wcount: {name}: {e}", file=sys.stderr)
            failed = True
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
    else:
        for name, c in results.items():
            if args.lines:
                print(c["lines"], name)
            elif args.words:
                print(c["words"], name)
            else:
                print(c["lines"], c["words"], c["chars"], name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

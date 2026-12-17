#!/usr/bin/env python3
"""PPT template guard: inspect, populate, audit, render."""
import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

from pptx_audit import audit, read_json, render, write_json
from pptx_build import adapt
from pptx_opc import Deck


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    cat = sub.add_parser("catalog")
    cat.add_argument("template")
    for name in ("adapt", "audit"):
        p = sub.add_parser(name)
        p.add_argument("--template", required=True)
        p.add_argument("--source-root", required=True)
        if name == "adapt":
            p.add_argument("--plan", required=True)
            p.add_argument("--output", required=True)
        else:
            p.add_argument("--deck", required=True)
            p.add_argument("--contract", required=True)
            p.add_argument("--report", required=True)
            p.add_argument("--pdf")
            p.add_argument("--render-receipt")
            p.add_argument("--source-review-dir")
    p = sub.add_parser("render")
    p.add_argument("--deck", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--png", action="store_true")
    opts = parser.parse_args()
    try:
        if opts.mode == "catalog":
            deck = Deck(opts.template)
            result = {"slide_size_emu": deck.size, "layouts": list(deck.catalog().values())}
        elif opts.mode == "adapt":
            result = adapt(opts.template, read_json(opts.plan), opts.source_root, opts.output)
        elif opts.mode == "render":
            result = render(opts.deck, opts.out_dir, png=opts.png)
        else:
            if opts.render_receipt and not opts.pdf:
                raise ValueError("--render-receipt requires --pdf")
            result = audit(opts.template, opts.deck, read_json(opts.contract), opts.source_root,
                           opts.pdf, opts.render_receipt, opts.source_review_dir)
            write_json(opts.report, result)
    except (KeyError, OSError, ValueError, TypeError, AttributeError, ET.ParseError,
            zipfile.BadZipFile, subprocess.TimeoutExpired, RuntimeError) as e:
        print(json.dumps({"status": "failed", "message": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 2 if isinstance(result, dict) and result.get("status") == "needs_review" else 0


if __name__ == "__main__":
    raise SystemExit(main())


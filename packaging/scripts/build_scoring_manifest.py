#!/usr/bin/env python3
"""Generate the non-source scoring fingerprint included in the backend bundle."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def write_scoring_manifest(project_root, output_dir) -> Path:
    root = Path(project_root).resolve()
    # Run from the spec as well as from the command line, without importing any
    # scorers, network collectors, user configuration or database modules.
    sys.path.insert(0, str(root))
    try:
        from analysis.scoring_runtime import (
            SCORING_MANIFEST_FILENAME, build_scoring_code_manifest, write_json_atomic,
        )
        target = Path(output_dir) / SCORING_MANIFEST_FILENAME
        write_json_atomic(str(target), build_scoring_code_manifest(root))
        return target
    finally:
        sys.path.remove(str(root))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    print(write_scoring_manifest(args.project_root, args.output_dir))

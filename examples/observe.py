"""Capture one view from an explicitly selected profile, without sending input."""

import argparse
import json
from pathlib import Path

from three_ds_mcp import from_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    with from_config(args.config, workspace=args.workspace) as client:
        print(json.dumps(client.diagnostics(), indent=2))
        print(json.dumps(client.screenshot(), indent=2))


if __name__ == "__main__":
    main()

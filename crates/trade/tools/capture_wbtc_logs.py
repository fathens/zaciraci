"""Continuously archive shadow JSON events from Fly logs to daily local files."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

from analyze_wbtc_shadow import decode


def save(directory, payload):
    path = directory / (datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".jsonl")
    with path.open("a") as handle:
        handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
        handle.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="zaciraci")
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    while True:
        process = subprocess.Popen(["fly", "logs", "--app", args.app, "--json"], stdout=subprocess.PIPE, text=True)
        try:
            for line in process.stdout:
                try:
                    event = decode(line)
                except (ValueError, TypeError, KeyError) as error:
                    print(f"Cannot decode log: {error}", file=sys.stderr)
                    save(args.directory, dict(schema_version=1, event="archive_decode_error", timestamp=datetime.now(timezone.utc).isoformat(), details=dict(error=str(error))))
                    continue
                if event is not None:
                    save(args.directory, event)
            status = process.wait()
            save(args.directory, dict(schema_version=1, event="archive_disconnected", timestamp=datetime.now(timezone.utc).isoformat(), details=dict(exit_code=status)))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        time.sleep(5)


if __name__ == "__main__":
    main()

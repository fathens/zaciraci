"""Archive raw market observations from Fly logs to daily local files."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

from analyze_wbtc_shadow import decode


RECORD_LIMIT = 65536


def records(lines):
    """Yield one JSON document per Fly log entry.

    Current flyctl pretty-prints every entry over several lines, with the braces
    of the entry itself in column zero; older output was one compact document per
    line. A truncated or oversized entry is yielded as-is so that decoding fails
    and is counted, never repaired into a plausible event.
    """
    buffer = None
    size = 0
    oversized = False
    for line in lines:
        text = line.rstrip("\r\n")
        if buffer is None:
            if text == "{":
                buffer, size, oversized = [line], len(line), False
            elif text.strip():
                yield line
            continue
        if text == "{":
            yield "".join(buffer)
            buffer, size, oversized = [line], len(line), False
            continue
        size += len(line)
        if not oversized:
            buffer.append(line)
            oversized = size > RECORD_LIMIT
        if text == "}":
            yield "".join(buffer)
            buffer = None
    if buffer is not None:
        yield "".join(buffer)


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
        decode_errors = 0
        process = subprocess.Popen(
            ["fly", "logs", "--app", args.app, "--json"],
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            for line in records(process.stdout):
                try:
                    event = decode(line, strict=True, require_wrapper=True)
                except (ValueError, TypeError, KeyError, RecursionError) as error:
                    decode_errors += 1
                    if decode_errors == 1:
                        print(f"Cannot decode log: {str(error)[:200]}", file=sys.stderr)
                    continue
                if event is not None:
                    save(args.directory, event)
            status = process.wait()
            save(
                args.directory,
                dict(
                    schema_version=2,
                    event="archive_disconnected",
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    details=dict(exit_code=status, decode_errors=decode_errors),
                ),
            )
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

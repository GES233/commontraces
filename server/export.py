"""Write every published trace, with its feedback, to one gzipped JSONL file in
the store (exports/all.jsonl.gz and exports/YYYY-MM-DD.jsonl.gz). Run daily from cron.

  python export.py
"""
import gzip
import io
import json
import time

import app


def main():
    buf = io.BytesIO()
    n = 0
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        for line in app.dump_lines():
            gz.write(line.encode())
            n += 1
    data = buf.getvalue()
    for key in ("exports/all.jsonl.gz", time.strftime("exports/%Y-%m-%d.jsonl.gz", time.gmtime())):
        app.store.put(key, data, "application/gzip")
    print(f"exported {n} items, {len(data) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()

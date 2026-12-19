"""Write every published trace, with its feedback, to one gzipped JSONL file in
the store (exports/all.jsonl.gz). Run daily from cron. It overwrites the last
one, so traces that were deleted or hidden drop out of the next export.

  python export.py
"""
import gzip
import io
import json

import app


def main():
    buf = io.BytesIO()
    n = 0
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        for line in app.dump_lines():
            gz.write(line.encode())
            n += 1
    data = buf.getvalue()
    app.store.put(app.EXPORT_KEY, data, "application/gzip")
    print(f"exported {n} items, {len(data) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()

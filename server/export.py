"""Write the index of every published trace, with its feedback, to one gzipped JSONL
file in the store (exports/index.jsonl.gz). The /download-data page points to it.

A running site does this itself once a day when CP_PUBLIC_URL is set, so you
only need this script to do it by hand, or from cron with CP_EXPORT_HOURS=0.

  python export.py
"""
import app


def main():
    print(f"index: wrote {app.write_export()} traces")


if __name__ == "__main__":
    main()

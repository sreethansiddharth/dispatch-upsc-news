"""Copy every collection from your local MongoDB into MongoDB Atlas (one-off, before going live).

    python migrate_to_atlas.py "mongodb+srv://USER:PASS@cluster.xxxxx.mongodb.net/"

Existing documents in Atlas with the same _id are replaced, so it is safe to run again. Indexes are created by the app
itself on first start (db.py), including the TTL index on sessions.
"""
import sys

from pymongo import MongoClient, ReplaceOne

SRC_URI, DB = "mongodb://localhost:27017", "dispatch"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = MongoClient(SRC_URI, serverSelectionTimeoutMS=5000)[DB]
    dst = MongoClient(sys.argv[1], serverSelectionTimeoutMS=20000)[DB]
    dst.command("ping")
    for name in sorted(src.list_collection_names()):
        batch, total = [], 0
        for doc in src[name].find():
            batch.append(ReplaceOne({"_id": doc["_id"]}, doc, upsert=True))
            if len(batch) == 500:
                dst[name].bulk_write(batch, ordered=False)
                total, batch = total + len(batch), []
        if batch:
            dst[name].bulk_write(batch, ordered=False)
            total += len(batch)
        print(f"{name:20} {total:6} copied   (Atlas now has {dst[name].estimated_document_count()})")
    print("Done.")


if __name__ == "__main__":
    main()

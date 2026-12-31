"""Export the SQLite shipment read model to a JSON document store or MongoDB."""
import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SQL = """
SELECT s.id,s.created_at,s.blood_type,s.units,s.central_request,s.peer_offer,
       origin.name origin,destination.name destination
FROM shipment s JOIN hospital destination ON destination.id=s.destination
LEFT JOIN hospital origin ON origin.id=s.supplier ORDER BY s.id
"""

def export(database, output, mongo_uri=None):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        docs = [dict(_id=r["id"], dispatched_at_utc=r["created_at"],
                     cargo=dict(blood_group=r["blood_type"], units=r["units"]),
                     route=dict(origin=r["origin"] or "Central supply bank", destination=r["destination"]),
                     reference=dict(central_request=r["central_request"], peer_offer=r["peer_offer"]))
                for r in db.execute(SQL)]
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(docs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(output)
    if mongo_uri:
        from pymongo import MongoClient, ReplaceOne
        with MongoClient(mongo_uri, serverSelectionTimeoutMS=5000) as client:
            collection = client.bloodlink.shipments
            if docs:
                collection.bulk_write([ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in docs])
    return docs

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT.parent / "dispatch" / "dispatch-relational.sqlite3")
    parser.add_argument("--output", type=Path, default=ROOT / "shipment_documents.json")
    args = parser.parse_args()
    print(f"Exported {len(export(args.database,args.output,os.environ.get('BLOODLINK_MONGO_URI')))} shipment documents.")


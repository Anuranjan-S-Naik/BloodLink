"""Import the classroom CSV into the relational dispatch schema."""
import csv
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

TABLES = ("location", "user", "blood_group", "donor", "blood_bank", "hospital",
          "donation", "blood_unit", "inventory", "emergency_request", "donor_match",
          "blood_allocation", "alert", "audit_log")

def refresh_stock(db, today):
    db.execute("UPDATE blood_unit SET status='EXPIRED' WHERE status='AVAILABLE' AND expiry_date<?", (today,))
    db.execute("""INSERT INTO alert(blood_bank_id,blood_group_id,alert_type,message)
        SELECT i.blood_bank_id,i.blood_group_id,'LOW_INVENTORY','Available stock below minimum'
        FROM inventory i WHERE i.units_available<i.minimum_threshold AND NOT EXISTS(
        SELECT 1 FROM alert a WHERE a.blood_bank_id=i.blood_bank_id AND a.blood_group_id=i.blood_group_id
        AND a.alert_type='LOW_INVENTORY' AND NOT a.resolved)""")

def record_request(db, hospital, group, quantity, emergency, severity, slot, identifier=None):
    urgency = "CRITICAL" if severity >= 9 else "HIGH" if severity >= 7 else "MEDIUM" if severity >= 4 else "LOW"
    req = db.execute("""INSERT INTO emergency_request(id,hospital_id,blood_group_id,required_units,
        emergency,severity,urgency_level,created_at) VALUES(?,?,(SELECT id FROM blood_group WHERE group_name=?),?,?,?,?,?)""",
        (identifier,hospital,group,quantity,emergency,severity,urgency,slot)).lastrowid
    db.execute("""INSERT INTO donor_match(emergency_request_id,donor_id,match_score)
        SELECT DISTINCT r.id,d.donor_id,100 FROM emergency_request r JOIN blood_unit b ON b.blood_group_id=r.blood_group_id
        JOIN donation d ON d.id=b.donation_id WHERE r.id=?""",(req,))
    db.execute("INSERT INTO audit_log(action,table_name,record_id) VALUES('REQUEST_CREATED','emergency_request',?)",(req,))
    return req

def seed(db, source, legacy, groups, hospitals, today):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='blood_unit'").fetchone():
        refresh_stock(db,today)
        return
    statement = ""
    for line in Path(__file__).with_name("schema.sql").read_text(encoding="utf-8-sig").splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    db.execute("INSERT INTO location(city,state,country) VALUES('Bengaluru','Karnataka','India')")
    db.execute("INSERT INTO blood_bank(name,address,location_id) VALUES('Central supply bank','Central Bengaluru',1)")
    db.executemany("INSERT INTO hospital(name,address,location_id,lat,lon,km) VALUES(?,?,1,?,?,?)", hospitals)
    for group in groups:
        gid=db.execute("INSERT INTO blood_group(group_name,rh_factor) VALUES(?,?)",(group,group[-1])).lastrowid
        db.execute("INSERT INTO inventory(blood_bank_id,blood_group_id,minimum_threshold) VALUES(1,?,5)",(gid,))
    with source.open(encoding="utf-8",newline="") as f:
        for row in csv.DictReader(f):
            code=row["donor_code"]
            donor=db.execute("SELECT id FROM donor WHERE registration_number=?",(code,)).fetchone()
            if donor:
                donor_id=donor[0]
                db.execute("UPDATE donor SET last_donation_date=max(last_donation_date,?) WHERE id=?",(row["donated"],donor_id))
            else:
                uid=db.execute("""INSERT INTO user(username,email,password_hash,role,location_id)
                    VALUES(?,?,'disabled','donor',1)""",(code,code+"@example.invalid")).lastrowid
                year=date.fromisoformat(row["donated"]).year-int(row["age"])
                donor_id=db.execute("""INSERT INTO donor(user_id,date_of_birth,gender,registration_number,last_donation_date,location_id)
                    VALUES(?,?,?,?,?,1)""",(uid,f"{year}-01-01",row["sex"],code,row["donated"])).lastrowid
            donation=db.execute("INSERT INTO donation(donor_id,donation_date,volume_ml,notes) VALUES(?,?,?,?)",
                (donor_id,row["donated"],row["volume_ml"],"Synthetic single-unit donation")).lastrowid
            db.execute("""INSERT INTO blood_unit(id,donation_id,blood_bank_id,blood_group_id,component,volume_ml,collection_date,expiry_date)
                VALUES(?,?,1,(SELECT id FROM blood_group WHERE group_name=?),?,?,?,?)""",
                (row["id"],donation,row["blood_type"],row["component"],row["volume_ml"],row["donated"],row["expires"]))
    if legacy.exists():
        with closing(sqlite3.connect(legacy.as_uri()+"?mode=ro",uri=True)) as old:
            for req in old.execute("SELECT hospital_id,blood_type,quantity,emergency,severity,slot,id FROM request ORDER BY id"):
                record_request(db,*req)
            db.executemany("INSERT INTO blood_allocation(emergency_request_id,blood_unit_id,quantity) VALUES(?,?,1)",
                old.execute("SELECT request_id,id FROM unit WHERE request_id IS NOT NULL"))
    refresh_stock(db,today)
    db.execute("INSERT INTO audit_log(action,table_name,description) VALUES('DATA_IMPORTED','blood_unit','Bengaluru synthetic CSV')")


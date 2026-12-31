import exchange
import asyncio
import logging
import csv
import io
import json
import math
import os
import sqlite3
import urllib.request
from contextlib import closing, asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from accounts import install, provision
from fastapi.responses import FileResponse, Response
from html import escape
from fastapi.responses import HTMLResponse
from mapping import TABLES, record_request, refresh_stock, seed
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
DB = ROOT / "dispatch-relational.sqlite3"
LEGACY = ROOT / "dispatch.sqlite3"
SOURCE = ROOT.parent / "database" / "datasets" / "bengaluru_blood_units.csv"
BANK = (12.976, 77.595)
AREAS = [
    ("Shivajinagar",12.985,77.604), ("Whitefield",12.970,77.746),
    ("Indiranagar",12.978,77.640), ("Jayanagar",12.925,77.594),
    ("Hebbal",13.035,77.597), ("Yelahanka",13.100,77.596),
    ("Koramangala",12.935,77.624), ("Electronic City",12.845,77.662),
    ("JP Nagar",12.907,77.585), ("Malleshwaram",13.003,77.570),
    ("Rajajinagar",12.991,77.551), ("Kengeri",12.908,77.482)]
GROUPS = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"]
CASES = {"Trauma": 8, "Obstetric haemorrhage": 9, "Surgical bleeding": 7, "Gastrointestinal bleeding": 6, "Other emergency": 5}
IST = timezone(timedelta(hours=5, minutes=30))

def distance(lat, lon):
    p, q = map(math.radians, (BANK[0], lat))
    h = math.sin((q-p)/2)**2 + math.cos(p)*math.cos(q)*math.sin(math.radians(lon-BANK[1])/2)**2
    return 12742 * math.asin(math.sqrt(h))

def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db

def initialize():
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        hospitals = [(area+" Demo Hospital",area,lat,lon,distance(lat,lon)) for area,lat,lon in AREAS]
        seed(db, SOURCE, LEGACY, GROUPS, hospitals, datetime.now(IST).date().isoformat())
        provision(db)
        exchange.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS request_condition(
            request_id INTEGER NOT NULL REFERENCES emergency_request(id) ON DELETE CASCADE,
            emergency TEXT NOT NULL, severity INTEGER NOT NULL CHECK(severity BETWEEN 1 AND 10),
            PRIMARY KEY(request_id, emergency))""")
        db.execute("""INSERT INTO request_condition SELECT id,emergency,severity FROM emergency_request r
            WHERE NOT EXISTS(SELECT 1 FROM request_condition c WHERE c.request_id=r.id)""")

        db.execute("""CREATE VIEW IF NOT EXISTS request_stock AS
            WITH outstanding AS (
                SELECT r.id,r.blood_group_id,r.required_units-count(a.id) AS owed
                FROM emergency_request r LEFT JOIN blood_allocation a ON a.emergency_request_id=r.id
                WHERE r.status='OPEN' GROUP BY r.id
            ), demand AS (SELECT blood_group_id,sum(owed) AS pending FROM outstanding GROUP BY blood_group_id)
            SELECT g.group_name,i.units_available AS on_hand,coalesce(d.pending,0) AS pending,
                max(0,i.units_available-coalesce(d.pending,0)) AS remaining,
                max(0,coalesce(d.pending,0)-i.units_available) AS shortage
            FROM inventory i JOIN blood_group g ON g.id=i.blood_group_id
            LEFT JOIN demand d ON d.blood_group_id=g.id""")

async def dispatch_loop():
    while True:
        try:
            await asyncio.to_thread(allocate)
        except sqlite3.Error:
            logging.exception("Automatic allocation failed; retrying in five seconds")
        await asyncio.sleep(5)

@asynccontextmanager
async def lifespan(app):
    initialize()
    worker = asyncio.create_task(dispatch_loop())
    try:
        yield
    finally:
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass

app = FastAPI(lifespan=lifespan)
install(app,connect)
exchange.install(app,connect,GROUPS)
class Condition(BaseModel):
    emergency: str
    severity: int | None = Field(default=None, ge=1, le=10)

class BloodLine(BaseModel):
    blood_type: str
    quantity: int = Field(ge=1, le=1000)
    
class Order(BaseModel):
    hospital_id: int
    blood_type: str | None = None
    quantity: int | None = Field(default=None, ge=1, le=1000)
    lines: list[BloodLine] | None = Field(default=None,min_length=1,max_length=8)
    conditions: list[Condition] | None = None
    severity: int | None = Field(default=None,ge=1,le=10)
    emergency: str | None = None

@app.get("/doctor")
@app.get("/allocation")
@app.get("/")
def page():
    return FileResponse(ROOT/"index.html")

@app.get("/exchange.js")
def exchange_script():
    return FileResponse(ROOT/"exchange.js",media_type="application/javascript")

@app.get("/navigation.css")
def navigation_style():
    return FileResponse(ROOT/"navigation.css",media_type="text/css")

@app.get("/source.csv")
def source_file():
    return FileResponse(SOURCE, filename=SOURCE.name, media_type="text/csv")

@app.get("/state")
def state(request:Request):
    hospital = request.state.hospital
    with closing(connect()) as db, db:
        refresh_stock(db, datetime.now(IST).date().isoformat())
        return dict(exchange=exchange.board(db,hospital),signed_in_hospital=hospital,bank=BANK, groups=GROUPS, cases=list(CASES), defaults=CASES, hospitals=[dict(x) for x in db.execute("SELECT * FROM hospital")],
            requests=[dict(x) for x in db.execute("""SELECT r.*, h.name, h.km, count(u.id) allocated,
            (SELECT group_concat(c.emergency || ' (' || c.severity || '/10)', ', ') FROM request_condition c WHERE c.request_id=r.id) AS conditions_label FROM request r
            JOIN hospital h ON h.id=r.hospital_id LEFT JOIN unit u ON u.request_id=r.id WHERE (? IS NULL OR r.hospital_id=?) GROUP BY r.id
            ORDER BY severity DESC,slot,km,r.id""",(hospital,hospital))],
            balances={row["group_name"]:dict(row) for row in db.execute("SELECT * FROM request_stock")},
            stock=dict(db.execute("SELECT g.group_name,i.units_available FROM inventory i JOIN blood_group g ON g.id=i.blood_group_id")))

@app.post("/requests")
def order(r: Order, request:Request):
    if request.state.hospital is not None and r.hospital_id != request.state.hospital:
        raise HTTPException(403,"Choose your signed-in hospital")
    with closing(connect()) as db, db:
        conditions = r.conditions
        if conditions is None and r.emergency:
            conditions = [Condition(emergency=r.emergency, severity=r.severity)]
        if not conditions or any(c.emergency not in CASES for c in conditions):
            raise HTTPException(422,"Select at least one recognized emergency")
        scores = {c.emergency: c.severity or CASES[c.emergency] for c in conditions}
        if len(scores) != len(conditions):
            raise HTTPException(422,"Duplicate emergency")
        lines = r.lines
        if lines is None and r.blood_type and r.quantity:
            lines = [BloodLine(blood_type=r.blood_type,quantity=r.quantity)]
        elif lines is not None and (r.blood_type is not None or r.quantity is not None):
            raise HTTPException(422,"Use one request format")
        if not lines or any(line.blood_type not in GROUPS for line in lines):
            raise HTTPException(422,"Choose a valid blood group for every line")
        if len({line.blood_type for line in lines}) != len(lines):
            raise HTTPException(422,"Combine units of the same group into one line")
        if not db.execute("SELECT id FROM hospital WHERE id=?", (r.hospital_id,)).fetchone():
            raise HTTPException(422,"Unknown request value")
        primary = max(scores, key=scores.get)
        slot = datetime.now(IST).isoformat(timespec="minutes")
        ids = []
        for line in lines:
            req = record_request(db,r.hospital_id,line.blood_type,line.quantity,primary,scores[primary],slot)
            ids.append(req)
            db.executemany("INSERT INTO request_condition VALUES(?,?,?)",[(req,k,v) for k,v in scores.items()])
    return {"queued":True,"request_ids":ids}

@app.post("/allocate")
def allocate():
    deliveries = []
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        refresh_stock(db, datetime.now(IST).date().isoformat())
        for r in db.execute("""SELECT r.*,quantity-count(u.id) needed FROM request r JOIN hospital h ON h.id=r.hospital_id
                LEFT JOIN unit u ON u.request_id=r.id WHERE r.status='OPEN' AND r.slot<? GROUP BY r.id HAVING needed>0 ORDER BY severity DESC,slot,h.km,r.id""",
                (datetime.now(IST).isoformat(timespec='minutes'),)).fetchall():
            assigned = db.execute("""INSERT INTO blood_allocation(emergency_request_id,blood_unit_id,quantity)
                SELECT ?,b.id,1 FROM blood_unit b JOIN blood_group g ON g.id=b.blood_group_id
                WHERE b.status='AVAILABLE' AND g.group_name=? ORDER BY b.expiry_date,b.id LIMIT ?""",
                (r["id"],r["blood_type"],r["needed"]))
            if assigned.rowcount:
                db.execute("INSERT INTO audit_log(action,table_name,record_id,description) VALUES('UNITS_DISPATCHED','emergency_request',?,?)",
                           (r["id"],str(assigned.rowcount)+" units"))
                db.execute("INSERT INTO shipment(central_request,destination,blood_type,units) VALUES(?,?,?,?)",
                           (r["id"],r["hospital_id"],r["blood_type"],assigned.rowcount))
                deliveries.append(dict(request_id=r["id"], hospital_id=r["hospital_id"], units=assigned.rowcount))
        refresh_stock(db, datetime.now(IST).date().isoformat())
    return {"processed":True, "deliveries":deliveries}

@app.get("/units.csv")
def dataset():
    with closing(connect()) as db:
        rows = db.execute("SELECT * FROM unit ORDER BY id")
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([c[0] for c in rows.description])
        writer.writerows(rows)
        return Response(buf.getvalue(),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=bengaluru-blood-units.csv"})

@app.get("/eta/{hospital_id}")
def eta(hospital_id:int):
    if not 1 <= hospital_id <= len(AREAS):
        raise HTTPException(404)
    _,lat,lon = AREAS[hospital_id-1]
    km = distance(lat,lon)
    key = os.getenv("GOOGLE_ROUTES_API_KEY")
    if key:
        def point(lat,lon):
            return {"location":{"latLng":{"latitude":lat,"longitude":lon}}}
        payload = dict(origin=point(*BANK),destination=point(lat,lon),travelMode="DRIVE",routingPreference="TRAFFIC_AWARE")
        req = urllib.request.Request("https://routes.googleapis.com/directions/v2:computeRoutes", data=json.dumps(payload).encode(),
              headers={"Content-Type":"application/json","X-Goog-Api-Key":key,"X-Goog-FieldMask":"routes.duration,routes.distanceMeters"})
        try:
            with urllib.request.urlopen(req,timeout=5) as response:
                route = json.load(response)["routes"][0]
                return dict(minutes=math.ceil(float(route["duration"][:-1])/60),source="Google Maps traffic-aware drive time")
        except (OSError,ValueError,KeyError,IndexError):
            pass
    return dict(minutes=math.ceil(km*1.4/25*60),source="Model estimate · distance × 1.4 at 25 km/h")


@app.get("/schema", response_class=HTMLResponse)
def schema(table: str = "blood_unit"):
    tables = (*TABLES, "request_condition", "request_stock")
    if table not in tables:
        raise HTTPException(404)
    with closing(connect()) as db:
        cursor = db.execute(f'SELECT * FROM "{table}" ORDER BY 1')
        headings = "".join(f"<th>{c[0]}</th>" for c in cursor.description)
        rows = "".join("<tr>"+"".join(f"<td>{escape(str(v)) if v is not None else ''}</td>" for v in row)+"</tr>" for row in cursor)
        options = "".join(f'<option value="{name}" {"selected" if name == table else ""}>{name}</option>' for name in tables)
        keys = ", ".join(f"{r['from']} → {r['table']}.{r['to']}" for r in db.execute(f'PRAGMA foreign_key_list("{table}")'))
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
        <title>BloodLink | Database tables</title><style>body{{font:16px system-ui;background:#f4f3ec;color:#202f32;margin:4vw}}
        nav{{display:flex;gap:12px;flex-wrap:wrap}}a{{color:#176466}}section{{overflow:auto;background:white}}
        th,td{{padding:8px;text-align:left;border-bottom:1px solid #ddd}}h1{{font-family:Georgia}}</style>
        <link rel="stylesheet" href="/navigation.css"><nav class="workspace" aria-label="Main navigation"><strong>BloodLink</strong><a href="/doctor">Doctor portal</a><a href="/allocation">Allocation desk</a><a href="/schema" aria-current="page">Database tables</a><a href="http://localhost:5173/?from=schema">SQL console &#8599;</a><form method="post" action="/logout"><button type="submit">Sign out</button></form></nav>
        <main class="explorer"><h1>Dispatch database</h1>
        <form class="table-picker" action="/schema"><label for="table">Table or view</label>
        <select id="table" name="table">{options}</select><button>Open table</button></form>
        <h2>{table}</h2><p>{keys}</p><section><table>
        <thead><tr>{headings}</tr></thead><tbody>{rows}</tbody></table></section></main>"""

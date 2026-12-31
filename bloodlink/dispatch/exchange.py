"""Direct hospital requests use hospital-reported stock, independent of central inventory."""
from contextlib import closing
from fastapi import Request, HTTPException
from pydantic import BaseModel, Field

def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS peer_request(id INTEGER PRIMARY KEY,
        hospital INTEGER NOT NULL REFERENCES hospital, blood_type TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK(quantity>0))""")
    db.execute("""CREATE TABLE IF NOT EXISTS peer_offer(id INTEGER PRIMARY KEY,
        request_id INTEGER NOT NULL REFERENCES peer_request, supplier INTEGER NOT NULL REFERENCES hospital,
        quantity INTEGER NOT NULL CHECK(quantity>0), accepted INTEGER NOT NULL DEFAULT 0,
        UNIQUE(request_id,supplier))""")
    db.execute("""CREATE TABLE IF NOT EXISTS shipment(id INTEGER PRIMARY KEY, central_request INTEGER REFERENCES emergency_request,
        peer_offer INTEGER UNIQUE REFERENCES peer_offer, supplier INTEGER REFERENCES hospital,
        destination INTEGER NOT NULL REFERENCES hospital, blood_type TEXT NOT NULL, units INTEGER NOT NULL CHECK(units>0),
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,CHECK((central_request IS NULL)!=(peer_offer IS NULL)))""")

def board(db,hospital):
    needs=[dict(r) for r in db.execute("""SELECT p.*,p.quantity-coalesce(sum(o.accepted),0) AS remaining
        FROM peer_request p LEFT JOIN peer_offer o ON o.request_id=p.id GROUP BY p.id
        HAVING remaining>0 OR p.hospital=? ORDER BY p.id DESC""",(hospital,))]
    offers=[dict(r) for r in db.execute("""SELECT o.*,p.hospital FROM peer_offer o JOIN peer_request p ON p.id=o.request_id
        WHERE ? IS NULL OR p.hospital=? OR o.supplier=? ORDER BY o.id DESC""",(hospital,hospital,hospital))]
    shipments=[dict(r) for r in db.execute("""SELECT * FROM shipment WHERE ? IS NULL OR supplier=? OR destination=?
        ORDER BY id DESC LIMIT 30""",(hospital,hospital,hospital))]
    return dict(needs=needs,offers=offers,shipments=shipments)

class Need(BaseModel):
    blood_type:str
    quantity:int=Field(ge=1,le=1000)

class Offer(BaseModel):
    request_id:int
    quantity:int=Field(ge=1,le=1000)

def actor(request):
    if not request.state.hospital:
        raise HTTPException(403,"Sign in as a hospital")
    return request.state.hospital

def install(app,connect,groups):
    @app.post("/exchange/request")
    def need(body:Need,request:Request):
        hospital=actor(request)
        if body.blood_type not in groups:
            raise HTTPException(422,"Unknown blood group")
        with closing(connect()) as db,db:
            db.execute("INSERT INTO peer_request(hospital,blood_type,quantity) VALUES(?,?,?)",(hospital,body.blood_type,body.quantity))
        return {"posted":True}

    @app.post("/exchange/offer")
    def offer(body:Offer,request:Request):
        hospital=actor(request)
        with closing(connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT p.hospital,p.quantity-coalesce(sum(o.accepted),0) remaining FROM peer_request p
                LEFT JOIN peer_offer o ON o.request_id=p.id WHERE p.id=? GROUP BY p.id""",(body.request_id,)).fetchone()
            if not row or row["hospital"]==hospital or body.quantity>row["remaining"]:
                raise HTTPException(409,"Offer must fit another hospital's outstanding need")
            saved=db.execute("""INSERT INTO peer_offer(request_id,supplier,quantity) VALUES(?,?,?)
                ON CONFLICT(request_id,supplier) DO UPDATE SET quantity=excluded.quantity WHERE accepted=0""",
                (body.request_id,hospital,body.quantity))
            if not saved.rowcount:
                raise HTTPException(409,"This offer has already shipped")
        return {"offered":True}

    @app.post("/exchange/accept/{offer_id}")
    def accept(offer_id:int,request:Request):
        hospital=actor(request)
        with closing(connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT o.*,p.hospital,p.blood_type,p.quantity-(SELECT sum(accepted) FROM peer_offer
                WHERE request_id=p.id) remaining FROM peer_offer o JOIN peer_request p ON p.id=o.request_id
                WHERE o.id=? AND p.hospital=?""",(offer_id,hospital)).fetchone()
            if not row or row["accepted"] or row["remaining"]<=0:
                raise HTTPException(409,"Offer is unavailable")
            units=min(row["quantity"],row["remaining"])
            db.execute("UPDATE peer_offer SET accepted=? WHERE id=?",(units,offer_id))
            db.execute("INSERT INTO shipment(peer_offer,supplier,destination,blood_type,units) VALUES(?,?,?,?,?)",
                (offer_id,row["supplier"],hospital,row["blood_type"],units))
        return {"shipped":units}


import csv
import hashlib
import hmac
import os
import secrets
import time
from contextlib import closing
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
CREDENTIALS = ROOT / "hospital-logins.csv"
COOKIE = "bloodlink_session"
TTL = 8 * 3600

def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)

def provision(db, path=CREDENTIALS):
    db.execute("""CREATE TABLE IF NOT EXISTS portal_account(
        name TEXT PRIMARY KEY COLLATE NOCASE, hospital_id INTEGER UNIQUE REFERENCES hospital(id),
        salt BLOB NOT NULL, verifier BLOB NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS portal_session(
        digest TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES portal_account(name), expires INTEGER NOT NULL)""")
    hospitals = {row["name"]:row["id"] for row in db.execute("SELECT id,name FROM hospital")}
    accounts = {**hospitals, "Central supply bank":None}
    if not path.exists():
        if db.execute("SELECT 1 FROM portal_account LIMIT 1").fetchone():
            raise RuntimeError("Restore the original local hospital-logins.csv before starting the portal.")
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(["login_name","password","role"])
            for name,hospital in accounts.items():
                writer.writerow([name,secrets.token_urlsafe(15),"hospital" if hospital else "dispatcher"])
        os.replace(temporary,path)
    with path.open(newline="", encoding="utf-8-sig") as source:
        rows = list(csv.DictReader(source))
    if {r["login_name"] for r in rows} != accounts.keys() or len(rows)!=len(accounts):
        raise ValueError("Hospital login roster does not match the database")
    for row in rows:
        name=row["login_name"]
        if not db.execute("SELECT 1 FROM portal_account WHERE name=?",(name,)).fetchone():
            salt=os.urandom(16)
            db.execute("INSERT INTO portal_account VALUES(?,?,?,?)",(name,accounts[name],salt,derive(row["password"],salt)))

class Login(BaseModel):
    name: str = Field(max_length=160)
    password: str = Field(max_length=256)

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def install(app,connect):
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path=request.url.path.rstrip("/") or "/"
        if request.method=="POST" and request.headers.get("origin") not in (None,str(request.base_url).rstrip("/")):
            return JSONResponse({"detail":"Invalid origin"},403)
        if path in ("/login","/navigation.css"):
            return await call_next(request)
        token=request.cookies.get(COOKIE,"")
        with closing(connect()) as db:
            account=db.execute("""SELECT a.name,a.hospital_id FROM portal_session s JOIN portal_account a
                ON a.name=s.account WHERE s.digest=? AND s.expires>?""",(digest(token),time.time())).fetchone()
        if not account:
            if path in ("/","/doctor","/allocation","/schema","/logout"):
                return RedirectResponse("/login",303)
            return JSONResponse({"detail":"Sign in required"},401)
        hospital=account["hospital_id"]
        request.state.hospital=hospital
        if hospital is not None and path not in ("/doctor","/requests","/state","/logout","/source.csv") and path!="/exchange.js" and not path.startswith(("/eta/","/exchange/")):
            if path in ("/","/allocation","/schema"):
                return RedirectResponse("/doctor",303)
            return JSONResponse({"detail":"Dispatcher access required"},403)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        return response

    @app.get("/login")
    def login_page():
        return FileResponse(ROOT/"login.html")

    @app.post("/login")
    def login(credentials:Login,request:Request):
        with closing(connect()) as db,db:
            row=db.execute("SELECT * FROM portal_account WHERE name=?",(credentials.name.strip(),)).fetchone()
            candidate=derive(credentials.password,row["salt"] if row else bytes(16))
            if not row or not hmac.compare_digest(row["verifier"],candidate):
                return JSONResponse({"detail":"Incorrect login name or password"},401)
            token=secrets.token_urlsafe(32)
            db.execute("DELETE FROM portal_session WHERE expires<=? OR digest=?",(time.time(),digest(request.cookies.get(COOKIE,""))))
            db.execute("INSERT INTO portal_session VALUES(?,?,?)",(digest(token),row["name"],int(time.time())+TTL))
        response=JSONResponse({"next":"/doctor" if row["hospital_id"] else "/allocation"})
        response.set_cookie(COOKIE,token,max_age=TTL,httponly=True,samesite="strict",secure=request.url.scheme=="https")
        return response

    @app.get("/logout")
    def logout_page():
        from fastapi.responses import HTMLResponse
        return HTMLResponse('<!doctype html><title>BloodLink | Sign out</title><main style="max-width:420px;margin:12vh auto;font:18px system-ui"><h1>Sign out of BloodLink?</h1><form method="post" action="/logout"><button>Sign out</button></form></main>')

    @app.post("/logout")
    def logout(request:Request):
        with closing(connect()) as db,db:
            db.execute("DELETE FROM portal_session WHERE digest=?",(digest(request.cookies.get(COOKIE,"")),))
        response=RedirectResponse("/login",303)
        response.delete_cookie(COOKIE)
        return response


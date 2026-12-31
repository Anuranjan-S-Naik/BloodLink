# Bengaluru hospital dispatch

Run from this directory with Python 3.11+ and the existing project's FastAPI and Uvicorn dependencies installed.

```powershell
python -m uvicorn dispatch:app --host 127.0.0.1 --port 8011
```

Open http://localhost:8011/. First startup creates dispatch-relational.sqlite3 with 12 fictional facilities and 160 synthetic red-cell units. The source file is ../database/datasets/bengaluru_blood_units.csv. Its 160 synthetic records were originally generated locally for this demo and exported with fixed donation and expiry dates. On first startup, the importer splits the CSV across users, donors, donations, groups and blood units, and carries over requests and assigned units from the older dispatch.sqlite3 when present. Later startups retain the relational database. The source file is downloadable at /source.csv. The unit and donor identifiers, ages, sexes, volumes, 42-day expiry interval and hospital locations are classroom simulation data. Download the current unit table from /units.csv. Requests and allocations persist between runs.

The dispatcher selects exact-group units in earliest-expiry order. It excludes expired and previously allocated units. A SQLite write transaction serializes allocation. A request can be partially fulfilled. The queue ranks by descending severity, ascending IST submission minute, straight-line distance from the central bank, then request ID. The server checks the queue every five seconds and allocates automatically after each IST submission minute closes. The worker resumes pending requests on restart.

The map uses OpenStreetMap tiles and needs internet for the street background. Hospital selection and local travel estimates work independently of the tiles. For Google traffic-aware ETA, set GOOGLE_ROUTES_API_KEY in the server environment before starting the app. Use a server key authorized for the Google Routes API. Without a successful route response the page labels its deterministic estimate. Distance priority always uses straight-line distance.


Doctors queue requests at /doctor. The allocation desk at /allocation displays an accelerated delivery simulation for each newly allocated shipment.

## Schema mapping

Open /schema to inspect all 14 live tables and their foreign keys. The SQLite implementation in schema.sql follows ../database/schema/ddl.sql. Hospital coordinates, numeric severity, emergency category, component and unit volume extend the original fields. One synthetic donor account and one donation event represent each distinct donor and donation in this dataset. The importer derives a synthetic January 1 birthday from age at donation and carries unit volume into the single-unit demo donation.

The dispatcher records each assigned unit in blood_allocation. Triggers update unit status, stock counters and fulfillment. Requests create candidate donor_match rows based on the recorded blood group, with a score of 100 for exact matches. This score describes group agreement only. Stock below five available units creates a low-inventory alert. Audit rows track imports, requests and dispatch actions. The SQL console on port 5173 continues to use its original demonstration database.

A doctor can submit up to eight distinct blood groups together, each with its own quantity. The application creates one emergency_request row per group in the same transaction and copies the selected request_condition scores to each row. The request_stock SQL view calculates remaining stock for the central bank by subtracting unfilled open demand from available inventory. Shortages remain outstanding. Allocation records individual unit IDs and reduces physical inventory. See /schema?table=request_stock for the live balances.

## Portal accounts

Open /login. At first startup the server generates hospital-logins.csv in this directory with individually generated demo passwords for the 12 hospitals and the Central supply bank dispatcher. Keep the local file private. Hospital accounts submit and view their own requests. The dispatcher can review all requests, inventory exports and database tables. Sessions expire after eight hours or on sign-out.

## Direct hospital exchange and shipment map

Hospitals can post a separate peer request, offer an exact-group quantity from their own reported stock, and accept offers without dispatcher approval. Accepted quantities are recorded against peer demand only. Central requests retain the original allocation queue. A transaction caps each shipment at the outstanding demand and prevents duplicate acceptance. Sign in with two different hospital accounts in separate browser profiles to demonstrate both sides.

New central allocations and accepted peer offers create persistent shipment records. The map animates a simulated ambulance between the actual supplying and receiving sites. It requests driving geometry from the public OSRM demo service using the synthetic site coordinates. When that service is unavailable, a labelled dashed direct line is used. Dispatchers see all recent shipments; hospitals see their incoming and outgoing shipments. Replay is available after refresh.

-- Run on dispatch/dispatch-relational.sqlite3. Each query is read-only.
-- Q1 Inventory and outstanding demand by blood group.
SELECT group_name,on_hand,pending,remaining,shortage
FROM request_stock ORDER BY group_name;

-- Q2 Synthetic data coverage and integrity.
SELECT (SELECT COUNT(*) FROM donor) AS donors,
       (SELECT COUNT(*) FROM donation) AS donations,
       (SELECT COUNT(*) FROM blood_unit) AS units,
       (SELECT COUNT(*) FROM hospital) AS hospitals,
       (SELECT COUNT(*) FROM pragma_foreign_key_check) AS fk_errors;

-- Q3 Trace allocated units through donations and requests.
SELECT a.id AS allocation,r.id AS request,h.name AS hospital,
       g.group_name,b.id AS unit,d.registration_number AS donor
FROM blood_allocation a
JOIN emergency_request r ON r.id=a.emergency_request_id
JOIN hospital h ON h.id=r.hospital_id
JOIN blood_unit b ON b.id=a.blood_unit_id
JOIN blood_group g ON g.id=b.blood_group_id
JOIN donation n ON n.id=b.donation_id
JOIN donor d ON d.id=n.donor_id ORDER BY a.id LIMIT 8;

-- Q4 Earliest expiring available stock on 30 November 2026 IST.
SELECT b.id AS unit,g.group_name,b.expiry_date
FROM blood_unit b JOIN blood_group g ON g.id=b.blood_group_id
WHERE b.status='AVAILABLE' AND b.expiry_date BETWEEN '2026-11-30' AND '2026-12-07'
ORDER BY b.expiry_date,b.id LIMIT 8;

-- Q5 Check stored counters against unit state.
SELECT g.group_name,i.units_available,COUNT(b.id) AS available_rows
FROM inventory i JOIN blood_group g ON g.id=i.blood_group_id
LEFT JOIN blood_unit b ON b.blood_bank_id=i.blood_bank_id
AND b.blood_group_id=i.blood_group_id AND b.status='AVAILABLE'
GROUP BY i.id HAVING i.units_available<>COUNT(b.id);


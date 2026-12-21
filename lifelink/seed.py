"""Idempotent seed script for LifeLink.

Runs once and skips if data already exists. Pass --reset to wipe and re-seed.
Creates:
- 1 demo donor (blood group O-, 2 past verified donations -> Hero, 1 away from Guardian)
- 11 additional donors across 3 areas with mixed blood groups and statuses
- 4 fictional organizations of different types (first is the demo organization)
- 16 announcements covering all 8 blood groups, including several O- needs
- Community chat messages and a shared announcement card
- 3 clearly labelled sample patient recovery stories (consent=True)
"""

import json
import sys
from datetime import date, datetime, timedelta, timezone
from werkzeug.security import generate_password_hash
import config
from db import connect_db, init_db
from rules import city_room_slug

DEMO_DONOR_PHONE = "9840010001"
DEMO_DONOR_PASS = "donor123"
DEMO_ORG_PHONE = "9840020001"
DEMO_ORG_PASS = "org123"


def _iso_days_ago(days, hours=0):
    dt = datetime.now(timezone.utc) - timedelta(days=days, hours=hours)
    return dt.isoformat(timespec="seconds")


def _date_days_ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def _date_future(days, hours=4):
    dt = datetime.now(timezone.utc) + timedelta(days=days, hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M")


def seed(db_path=None, reset=False):
    init_db(db_path)
    conn = connect_db(db_path)
    try:
        if reset:
            for table in [
                "screening_answers",
                "donor_requests",
                "messages",
                "contacts",
                "certificates",
                "announcements",
                "organizations",
                "donor_profiles",
                "impact_stories",
                "users",
            ]:
                conn.execute(f"DELETE FROM {table}")
            conn.execute("DELETE FROM sqlite_sequence")

        existing = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if existing > 0:
            print("Seed skipped: database already contains data. Use --reset to rebuild.")
            return False

        now = _iso_days_ago(0)
        city = config.DEFAULT_CITY

        # ── 12 Donors across 3 areas (RS Puram, Gandhipuram, Peelamedu) ──
        # First donor is the demo donor: O-, Active, 2 verified donations (Hero -> 1 away from Guardian)
        donors = [
            {
                "name": "Karthik Subramanian",
                "phone": DEMO_DONOR_PHONE,
                "email": "karthik.demo@lifelink.local",
                "area": "RS Puram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "O-",
                "gender": "Male",
                "dob": f"1996-{date.today().strftime('%m-%d')}",  # birthday today for live celebration banner!
                "conditions": [],
                "last_donation": _date_days_ago(142),
                "feels_well": 1,
                "donations_count": 2,
            },
            {
                "name": "Ananya Krishnan",
                "phone": "9840010002",
                "email": "ananya@lifelink.local",
                "area": "Peelamedu",
                "password": DEMO_DONOR_PASS,
                "blood_group": "O-",
                "gender": "Female",
                "dob": "1998-04-14",
                "conditions": [],
                "last_donation": _date_days_ago(42),  # Not active: cooldown
                "feels_well": 1,
                "donations_count": 1,
            },
            {
                "name": "Praveen Raj",
                "phone": "9840010003",
                "email": "praveen@lifelink.local",
                "area": "Gandhipuram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "O+",
                "gender": "Male",
                "dob": "1994-09-22",
                "conditions": [],
                "last_donation": _date_days_ago(120),
                "feels_well": 1,
                "donations_count": 3,
            },
            {
                "name": "Meera Nair",
                "phone": "9840010004",
                "email": "meera@lifelink.local",
                "area": "RS Puram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "A-",
                "gender": "Female",
                "dob": "1997-01-19",
                "conditions": [],
                "last_donation": "",  # Never donated -> Active
                "feels_well": 1,
                "donations_count": 0,
            },
            {
                "name": "Arvind Menon",
                "phone": "9840010005",
                "email": "arvind@lifelink.local",
                "area": "Peelamedu",
                "password": DEMO_DONOR_PASS,
                "blood_group": "A+",
                "gender": "Male",
                "dob": "1991-06-08",
                "conditions": ["diabetes"],
                "last_donation": _date_days_ago(155),  # > 120d -> Active
                "feels_well": 1,
                "donations_count": 4,
            },
            {
                "name": "Divya Bharathi",
                "phone": "9840010006",
                "email": "divya@lifelink.local",
                "area": "Gandhipuram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "B-",
                "gender": "Female",
                "dob": "1995-11-03",
                "conditions": [],
                "last_donation": _date_days_ago(210),
                "feels_well": 1,
                "donations_count": 2,
            },
            {
                "name": "Senthil Kumar",
                "phone": "9840010007",
                "email": "senthil@lifelink.local",
                "area": "RS Puram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "B+",
                "gender": "Male",
                "dob": "1993-02-27",
                "conditions": ["anemia"],
                "last_donation": _date_days_ago(100),  # 100 < 150 (90+60) -> Not active
                "feels_well": 1,
                "donations_count": 1,
            },
            {
                "name": "Harini Selvam",
                "phone": "9840010008",
                "email": "harini@lifelink.local",
                "area": "Peelamedu",
                "password": DEMO_DONOR_PASS,
                "blood_group": "AB-",
                "gender": "Female",
                "dob": "1999-07-15",
                "conditions": ["regular_medication"],  # Blocked
                "last_donation": "",
                "feels_well": 1,
                "donations_count": 0,
            },
            {
                "name": "Vikramaditya Rao",
                "phone": "9840010009",
                "email": "vikram@lifelink.local",
                "area": "Gandhipuram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "AB+",
                "gender": "Male",
                "dob": "1990-12-02",
                "conditions": [],
                "last_donation": _date_days_ago(180),
                "feels_well": 1,
                "donations_count": 5,
            },
            {
                "name": "Nithya Ganesh",
                "phone": "9840010010",
                "email": "nithya@lifelink.local",
                "area": "RS Puram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "O+",
                "gender": "Female",
                "dob": "1996-08-30",
                "conditions": [],
                "last_donation": _date_days_ago(60),  # Not active: cooldown
                "feels_well": 1,
                "donations_count": 1,
            },
            {
                "name": "Rohan Deshmukh",
                "phone": "9840010011",
                "email": "rohan@lifelink.local",
                "area": "Peelamedu",
                "password": DEMO_DONOR_PASS,
                "blood_group": "A+",
                "gender": "Male",
                "dob": "1992-05-11",
                "conditions": [],
                "last_donation": _date_days_ago(130),
                "feels_well": 0,  # Not active: paused today
                "donations_count": 2,
            },
            {
                "name": "Deepika Natarajan",
                "phone": "9840010012",
                "email": "deepika@lifelink.local",
                "area": "Gandhipuram",
                "password": DEMO_DONOR_PASS,
                "blood_group": "B+",
                "gender": "Female",
                "dob": "1997-03-18",
                "conditions": [],
                "last_donation": _date_days_ago(112),
                "feels_well": 1,
                "donations_count": 1,
            },
        ]

        donor_ids = []
        for d in donors:
            cur = conn.execute(
                """
                INSERT INTO users (role, name, phone, email, city, area, password_hash, created_at)
                VALUES ('donor', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    d["name"],
                    d["phone"],
                    d["email"],
                    city,
                    d["area"],
                    generate_password_hash(d["password"]),
                    now,
                ),
            )
            uid = cur.lastrowid
            donor_ids.append(uid)
            conn.execute(
                """
                INSERT INTO donor_profiles
                (user_id, blood_group, gender, dob, conditions, other_condition, last_donation, feels_well, is_visible, donations_count, updated_at)
                VALUES (?, ?, ?, ?, ?, '', ?, ?, 1, ?, ?)
                """,
                (
                    uid,
                    d["blood_group"],
                    d["gender"],
                    d["dob"],
                    json.dumps(d["conditions"]),
                    d["last_donation"],
                    d["feels_well"],
                    d["donations_count"],
                    now,
                ),
            )

        demo_donor_id = donor_ids[0]

        # Seed demo donor's 2 past verified donations (one ~1 year ago for anniversary? Keep 142d & 365d!)
        past_don_dates = [_date_days_ago(365), _date_days_ago(142)]
        for idx, pdate in enumerate(past_don_dates):
            tree = config.DEMO_TREES[idx % len(config.DEMO_TREES)]
            conn.execute(
                """
                INSERT INTO certificates (donor_id, cert_type, title, details, is_demo, issued_at)
                VALUES (?, 'tree', ?, ?, 1, ?)
                """,
                (
                    demo_donor_id,
                    f"Green Legacy Tree Pledge — {tree['species']}",
                    json.dumps(
                        {
                            "donor_name": donors[0]["name"],
                            "blood_group": "O-",
                            "donation_date": pdate,
                            "species": tree["species"],
                            "location": tree["location"],
                            "note": "Demo pledge generated for verified donation record.",
                        }
                    ),
                    f"{pdate}T10:30:00+00:00",
                ),
            )

        # Hero milestone cert already earned (1 verified donation threshold)
        conn.execute(
            """
            INSERT INTO certificates (donor_id, cert_type, title, details, is_demo, issued_at)
            VALUES (?, 'milestone', ?, ?, 0, ?)
            """,
            (
                demo_donor_id,
                "Hero Milestone Appreciation",
                json.dumps(
                    {
                        "donor_name": donors[0]["name"],
                        "level": "Hero",
                        "donation_count": 1,
                        "summary": config.MILESTONES[0]["summary"],
                    }
                ),
                f"{past_don_dates[0]}T11:00:00+00:00",
            ),
        )

        # ── 4 Fictional Organizations ───────────────────────────────────────
        orgs = [
            {
                "name": "Noyyal Valley General Hospital",
                "org_type": "Hospital",
                "licence_no": "TN-CBE-DEMO-1042",
                "address": "18 Race Course Road, Near Clock Tower",
                "area": "RS Puram",
                "city": city,
                "pincode": "641002",
                "contact_person": "Dr. Kavitha Sundaram",
                "designation": "Blood Bank Medical Officer",
                "phone": DEMO_ORG_PHONE,
                "emergency_phone": "0422-2550199",
                "email": "bloodbank@noyyalvalley.local",
                "hours": "Open 24 hours",
                "website": "https://noyyalvalley.example",
                "about": "Community teaching hospital coordinating trauma, maternity, and planned surgery blood needs.",
                "password": DEMO_ORG_PASS,
            },
            {
                "name": "Marudham Regional Blood Bank",
                "org_type": "Blood bank",
                "licence_no": "TN-CBE-DEMO-2088",
                "address": "74 Cross Cut Road, Level 2",
                "area": "Gandhipuram",
                "city": city,
                "pincode": "641012",
                "contact_person": "Suresh Babu",
                "designation": "Regional Coordinator",
                "phone": "9840020002",
                "emergency_phone": "0422-2491108",
                "email": "desk@marudhamblood.local",
                "hours": "Mon–Sun, 7:00 AM – 10:00 PM",
                "website": "",
                "about": "Non-profit component storage and screening centre supporting clinics across Coimbatore.",
                "password": DEMO_ORG_PASS,
            },
            {
                "name": "Siruvani Care Trust",
                "org_type": "NGO",
                "licence_no": "TN-NGO-DEMO-3310",
                "address": "12 Avinashi Service Lane",
                "area": "Peelamedu",
                "city": city,
                "pincode": "641004",
                "contact_person": "Priya Venkatesh",
                "designation": "Volunteer Lead",
                "phone": "9840020003",
                "emergency_phone": "9840020099",
                "email": "hello@siruvanicare.local",
                "hours": "Mon–Sat, 9:00 AM – 7:00 PM",
                "website": "",
                "about": "Volunteer network helping families coordinate timely whole-blood and platelet donations.",
                "password": DEMO_ORG_PASS,
            },
            {
                "name": "Bharathi Campus Donor Drive",
                "org_type": "Camp organizer",
                "licence_no": "TN-CAMP-DEMO-4120",
                "address": "Auditorium Annex, East Wing",
                "area": "Peelamedu",
                "city": city,
                "pincode": "641004",
                "contact_person": "Manoj Kumar",
                "designation": "Camp Convener",
                "phone": "9840020004",
                "emergency_phone": "9840020104",
                "email": "camps@bharathidrive.local",
                "hours": "By camp schedule, 8:30 AM – 4:00 PM",
                "website": "",
                "about": "Organises quarterly voluntary donation camps in partnership with licensed hospital teams.",
                "password": DEMO_ORG_PASS,
            },
        ]

        org_ids = []
        for o in orgs:
            cur = conn.execute(
                """
                INSERT INTO users (role, name, phone, email, city, area, password_hash, created_at)
                VALUES ('org', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    o["name"],
                    o["phone"],
                    o["email"],
                    o["city"],
                    o["area"],
                    generate_password_hash(o["password"]),
                    now,
                ),
            )
            uid = cur.lastrowid
            org_ids.append(uid)
            conn.execute(
                """
                INSERT INTO organizations
                (user_id, name, org_type, licence_no, address, area, city, pincode, contact_person,
                 designation, phone, emergency_phone, email, hours, website, about)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    o["name"],
                    o["org_type"],
                    o["licence_no"],
                    o["address"],
                    o["area"],
                    o["city"],
                    o["pincode"],
                    o["contact_person"],
                    o["designation"],
                    o["phone"],
                    o["emergency_phone"],
                    o["email"],
                    o["hours"],
                    o["website"],
                    o["about"],
                ),
            )

        # Past donated request record for demo donor 1 year ago (so anniversary banner works!)
        conn.execute(
            """
            INSERT INTO donor_requests
            (org_id, donor_id, needed_blood_group, status, question_source, questions_json, note, created_at, accepted_at, donated_at)
            VALUES (?, ?, 'O-', 'Donated', 'static', '[]', 'Scheduled maternal care support.', ?, ?, ?)
            """,
            (
                org_ids[0],
                demo_donor_id,
                f"{past_don_dates[0]}T07:30:00+00:00",
                f"{past_don_dates[0]}T08:00:00+00:00",
                f"{past_don_dates[0]}T10:15:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO donor_requests
            (org_id, donor_id, needed_blood_group, status, question_source, questions_json, note, created_at, accepted_at, donated_at)
            VALUES (?, ?, 'O-', 'Donated', 'static', '[]', 'Emergency surgical support.', ?, ?, ?)
            """,
            (
                org_ids[1],
                demo_donor_id,
                f"{past_don_dates[1]}T09:00:00+00:00",
                f"{past_don_dates[1]}T09:20:00+00:00",
                f"{past_don_dates[1]}T12:10:00+00:00",
            ),
        )

        # ── 16 Announcements covering ALL 8 blood groups, several O- ──────
        announcements = [
            (org_ids[0], "O-", 2, "Critical", "Noyyal Valley General Hospital, Ward 3", "RS Puram", 0, 1, "Emergency trauma patient; ready donors please confirm via safety check.", "0422-2550199"),
            (org_ids[1], "O-", 1, "Urgent", "Marudham Regional Blood Bank", "Gandhipuram", 0, 4, "Standby universal red cell unit for overnight neonatal care.", "0422-2491108"),
            (org_ids[2], "O-", 2, "Planned", "Westside Maternity Clinic (via Siruvani Trust)", "Peelamedu", 2, 12, "Scheduled caesarean delivery later this week.", "9840020099"),
            (org_ids[0], "O+", 2, "Urgent", "Noyyal Valley General Hospital, OT-2", "RS Puram", 0, 6, "Orthopaedic surgery scheduled early tomorrow morning.", "0422-2550199"),
            (org_ids[1], "O+", 3, "Planned", "Marudham Regional Blood Bank", "Gandhipuram", 3, 24, "Replenishing weekly component reserve for district clinics.", "0422-2491108"),
            (org_ids[2], "A-", 1, "Critical", "Kovai Heart & Vascular Wing (via Siruvani Trust)", "Peelamedu", 0, 2, "Urgent requirement for post-operative recovery.", "9840020099"),
            (org_ids[3], "A-", 1, "Planned", "Bharathi Campus Donor Drive", "Peelamedu", 4, 30, "Pre-scheduled voluntary camp registration open.", "9840020104"),
            (org_ids[0], "A+", 2, "Urgent", "Noyyal Valley General Hospital, ICU", "RS Puram", 0, 8, "Dialysis patient requiring matched red cells.", "0422-2550199"),
            (org_ids[1], "A+", 1, "Planned", "Marudham Regional Blood Bank", "Gandhipuram", 5, 48, "Routine stock request for oncology day care.", "0422-2491108"),
            (org_ids[2], "B-", 1, "Critical", "Lakeside Surgical Centre (via Siruvani Trust)", "RS Puram", 0, 3, "Rare B- patient admitted this afternoon.", "9840020099"),
            (org_ids[0], "B-", 2, "Urgent", "Noyyal Valley General Hospital", "RS Puram", 1, 10, "Pre-op reserve needed before tomorrow evening.", "0422-2550199"),
            (org_ids[3], "B+", 4, "Planned", "Bharathi Campus Donor Drive", "Peelamedu", 6, 72, "Open voluntary drive; refreshments provided after screening.", "9840020104"),
            (org_ids[1], "B+", 2, "Urgent", "Marudham Regional Blood Bank", "Gandhipuram", 0, 14, "Supporting two planned procedures on the same morning.", "0422-2491108"),
            (org_ids[0], "AB-", 1, "Critical", "Noyyal Valley General Hospital, Emergency", "RS Puram", 0, 5, "Looking for an AB- or compatible negative donor ready today.", "0422-2550199"),
            (org_ids[2], "AB+", 1, "Planned", "Siruvani Care Trust Partner Ward", "Gandhipuram", 2, 36, "Planned transfusion for ongoing treatment.", "9840020099"),
            (org_ids[1], "AB+", 2, "Urgent", "Marudham Regional Blood Bank", "Gandhipuram", 1, 20, "Please check eligibility before heading to the centre.", "0422-2491108"),
        ]

        ann_ids = []
        for idx, a in enumerate(announcements):
            org_id, bg, units, urgency, place, area, days_ahead, hours_ago, note, phone = a
            cur = conn.execute(
                """
                INSERT INTO announcements
                (org_id, blood_group, units, urgency, place, area, city, needed_by, note, contact_phone, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?)
                """,
                (
                    org_id,
                    bg,
                    units,
                    urgency,
                    place,
                    area,
                    city,
                    _date_future(days_ahead, hours=6),
                    note,
                    phone,
                    _iso_days_ago(0, hours=hours_ago),
                ),
            )
            ann_ids.append(cur.lastrowid)

        # ── Seeded Community Messages ─────────────────────────────────────
        room = city_room_slug(city)
        chat_seed = [
            (org_ids[0], "Welcome to the Coimbatore community room. Please keep messages respectful and share urgent needs clearly.", None, 8),
            (donor_ids[2], "Just updated my last donation date—glad to see my status switched to Active again.", None, 6),
            (org_ids[1], "Sharing our standby O- need for tonight. Please answer the quick safety check before heading over.", ann_ids[1], 4),
            (donor_ids[3], "I have never donated before and just registered for A-. Happy to help whenever someone nearby needs it.", None, 3),
            (donor_ids[5], "Tip for first-time donors: eat a light meal and drink plenty of water before coming in.", None, 2),
        ]
        for sender_id, body, shared_id, hours_ago in chat_seed:
            conn.execute(
                """
                INSERT INTO messages (room, sender_id, recipient_id, body, shared_announcement_id, created_at)
                VALUES (?, ?, NULL, ?, ?, ?)
                """,
                (room, sender_id, body, shared_id, _iso_days_ago(0, hours=hours_ago)),
            )

        # ── 3 Sample Patient Recovery Stories (anonymised, consent=True) ──
        stories = [
            (
                "A calm morning before surgery",
                "A mother awaiting a planned delivery needed two matched units on short notice. Two nearby donors completed the readiness check the evening before, so the surgical team began on time without last-minute delays.",
            ),
            (
                "Honesty that helped both people",
                "When a regular donor received an alert while recovering from a mild fever, they answered the safety check honestly and stepped aside. The request moved smoothly to another eligible donor, and both recovered safely.",
            ),
            (
                "Quiet help after an accident",
                "An older patient admitted after a road injury required urgent negative-group blood. A donor who lived two streets away saw the exact match at the top of their feed and confirmed availability within minutes.",
            ),
        ]
        for title, body in stories:
            conn.execute(
                """
                INSERT INTO impact_stories (title, body, is_sample, consent, created_at)
                VALUES (?, ?, 1, 1, ?)
                """,
                (title, body, now),
            )

        print("LifeLink database seeded successfully.")
        print(f"  Demo donor login: {DEMO_DONOR_PHONE} / {DEMO_DONOR_PASS}  (Karthik Subramanian, O-, 2 verified donations)")
        print(f"  Demo org login:   {DEMO_ORG_PHONE} / {DEMO_ORG_PASS}  (Noyyal Valley General Hospital)")
        return True
    finally:
        conn.close()


if __name__ == "__main__":
    reset_flag = "--reset" in sys.argv
    seed(reset=reset_flag)

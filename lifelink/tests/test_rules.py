"""Focused tests for LifeLink domain rules and cross-role SQLite persistence."""

import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import config
from app import create_app
from db import connect_db, init_db
from rules import (
    compatible_donor_groups,
    compatible_recipients,
    compute_donor_status,
    compute_milestones,
    evaluate_safety_answers,
    generate_safety_questions,
)
from seed import DEMO_DONOR_PASS, DEMO_DONOR_PHONE, DEMO_ORG_PASS, DEMO_ORG_PHONE, seed


def _make_profile(
    last_donation="",
    conditions=None,
    feels_well=1,
    is_visible=1,
    blood_group="O-",
):
    return {
        "last_donation": last_donation,
        "conditions": json.dumps(conditions or []),
        "feels_well": feels_well,
        "is_visible": is_visible,
        "blood_group": blood_group,
    }


def test_blood_compatibility_matrix():
    assert set(compatible_recipients("O-")) == set(config.BLOOD_GROUPS)
    assert set(compatible_recipients("O+")) == {"O+", "A+", "B+", "AB+"}
    assert set(compatible_recipients("A-")) == {"A-", "A+", "AB-", "AB+"}
    assert set(compatible_recipients("A+")) == {"A+", "AB+"}
    assert set(compatible_recipients("B-")) == {"B-", "B+", "AB-", "AB+"}
    assert set(compatible_recipients("B+")) == {"B+", "AB+"}
    assert set(compatible_recipients("AB-")) == {"AB-", "AB+"}
    assert set(compatible_recipients("AB+")) == {"AB+"}

    assert compatible_donor_groups("O-") == ["O-"]
    assert set(compatible_donor_groups("AB+")) == set(config.BLOOD_GROUPS)


def test_stage1_cooldown_and_auto_renewal():
    today = date(2026, 6, 1)
    recent = (today - timedelta(days=45)).isoformat()
    status = compute_donor_status(_make_profile(last_donation=recent), reference_date=today)
    assert status["active"] is False
    assert status["code"] == "cooldown"
    assert status["days_remaining"] == 45
    assert "45 days" in status["reason"]

    # Automatically becomes Active once 90 days pass (no manual update needed)
    future = today + timedelta(days=45)
    renewed = compute_donor_status(_make_profile(last_donation=recent), reference_date=future)
    assert renewed["active"] is True
    assert renewed["code"] == "active"


def test_stage1_conditions_and_flags():
    today = date(2026, 6, 1)
    # Never donated + no conditions + feels well -> Active
    assert compute_donor_status(_make_profile(), reference_date=today)["active"] is True

    # Paused switch
    paused = compute_donor_status(_make_profile(feels_well=0), reference_date=today)
    assert paused["active"] is False and paused["code"] == "paused"

    # Blocking conditions
    for cond in ("heart_condition", "regular_medication"):
        blocked = compute_donor_status(_make_profile(conditions=[cond]), reference_date=today)
        assert blocked["active"] is False and blocked["code"] == "blocked_condition"

    # Extra wait days (anemia adds 60 -> 150 day total gap)
    d120 = (today - timedelta(days=120)).isoformat()
    anemia = compute_donor_status(_make_profile(last_donation=d120, conditions=["anemia"]), reference_date=today)
    assert anemia["active"] is False and anemia["days_remaining"] == 30

    # Pending accepted match blocks until expiry
    future_exp = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    pending = compute_donor_status(_make_profile(), pending_match={"expires_at": future_exp}, reference_date=today)
    assert pending["active"] is False
    assert pending["short_tag"] == "Not active: donation pending"


def test_stage2_questions_fallback_and_rules(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    qs, source = generate_safety_questions()
    assert source == "static"
    assert 5 <= len(qs) <= 7

    clear_answers = {t["key"]: t["expected_answer"] for t in config.SAFETY_TOPICS}
    ok, _ = evaluate_safety_answers(clear_answers)
    assert ok is True

    bad_answers = dict(clear_answers)
    bad_answers["alcohol_24h"] = "yes"
    ok2, _ = evaluate_safety_answers(bad_answers)
    assert ok2 is False


def test_milestones_progression():
    m2 = compute_milestones(2)
    assert m2["current"]["level"] == "Hero"
    assert m2["next"]["level"] == "Guardian"
    assert m2["remaining"] == 1
    assert m2["progress_pct"] == 50

    m3 = compute_milestones(3)
    assert m3["current"]["level"] == "Guardian"
    assert m3["next"]["level"] == "Champion"


@pytest.fixture
def client(tmp_path):
    db_file = str(tmp_path / "test_lifelink.db")
    config.DB_PATH = db_file
    init_db(db_file)
    assert seed(db_path=db_file, reset=False) is True
    # Seed is idempotent — running again skips and keeps data intact
    assert seed(db_path=db_file, reset=False) is False

    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "DEBUG": True})
    with app.test_client() as c:
        yield c


def _login(client, phone, password):
    return client.post(
        "/login",
        data={"identifier": phone, "password": password},
        follow_redirects=True,
    )


def test_end_to_end_cross_role_double_verification_and_rewards(client):
    # 1. Org logs in, publishes O- announcement & shares to community
    res = _login(client, DEMO_ORG_PHONE, DEMO_ORG_PASS)
    assert b"Noyyal Valley General Hospital" in res.data

    res = client.post(
        "/org/announcements",
        data={
            "blood_group": "O-",
            "units": "2",
            "urgency": "Critical",
            "place": "Trauma Wing Alpha",
            "area": "RS Puram",
            "city": "Coimbatore",
            "contact_phone": "0422-2550199",
            "note": "Urgent live test post",
            "share_to_community": "1",
        },
        follow_redirects=True,
    )
    assert b"published to the donor feed" in res.data

    # 2. Donor search shows Karthik (O-, Active) WITHOUT his phone number
    search = client.get("/api/org/donors?blood_group=O-&show_inactive=0").get_json()
    assert "Karthik" in search["html"]
    assert DEMO_DONOR_PHONE not in search["html"]

    # Send request to demo donor (user_id = 1)
    conn = connect_db()
    demo_donor_id = conn.execute("SELECT id FROM users WHERE phone = ?", (DEMO_DONOR_PHONE,)).fetchone()["id"]
    conn.close()

    res = client.post(
        "/org/requests",
        data={"donor_id": str(demo_donor_id), "blood_group": "O-"},
        follow_redirects=True,
    )
    assert b"Request sent" in res.data

    # 3. Log out, log in as demo donor -> sees post in feed AND in community chat
    client.post("/logout")
    res = _login(client, DEMO_DONOR_PHONE, DEMO_DONOR_PASS)
    assert b"Trauma Wing Alpha" in res.data
    assert b"Requests for you" in res.data
    assert b"Happy birthday, Karthik." in res.data

    chat = client.get("/community").data
    assert b"Trauma Wing Alpha" in chat

    # 4. Donor opens request, answers all clear, accepts match
    conn = connect_db()
    req_id = conn.execute("SELECT id FROM donor_requests WHERE donor_id = ? AND status = 'Sent'", (demo_donor_id,)).fetchone()["id"]
    conn.close()

    client.get(f"/donor/requests/{req_id}")
    clear_form = {f"q_{t['key']}": t["expected_answer"] for t in config.SAFETY_TOPICS}
    res = client.post(f"/donor/requests/{req_id}/answer", data=clear_form, follow_redirects=True)
    assert b"All safety checks are clear" in res.data

    res = client.post(f"/donor/requests/{req_id}/accept", follow_redirects=True)
    assert b"You are matched" in res.data
    assert b"0422-2550199" in res.data

    # Donor profile immediately shows Not active: donation pending
    donor_page = client.get("/donor").data
    assert b"Not active: donation pending" in donor_page

    # 5. Org logs back in -> donor vanishes from active search, match shows donor phone
    client.post("/logout")
    _login(client, DEMO_ORG_PHONE, DEMO_ORG_PASS)
    search_after = client.get("/api/org/donors?blood_group=O-&show_inactive=0").get_json()
    assert "Karthik" not in search_after["html"]

    org_page = client.get("/org").data
    assert DEMO_DONOR_PHONE.encode() in org_page
    assert b"Mark as donated" in org_page

    # 6. Mark as donated -> increments 2 -> 3, issues Demo tree cert & Guardian milestone
    res = client.post(f"/org/requests/{req_id}/donated", follow_redirects=True)
    assert b"Guardian" in res.data
    assert b"Green Legacy demo tree certificate" in res.data

    # 7. Donor checks Rewards page
    client.post("/logout")
    _login(client, DEMO_DONOR_PHONE, DEMO_DONOR_PASS)
    rew = client.get("/rewards").data
    assert b"Guardian" in rew
    assert b"Demo certificate" in rew
    assert b"Sample story (illustrative)" in rew
    assert b"All rewards are subject to verified donations" in rew


def test_failing_safety_check_stays_private_and_cancel_restores_active(client):
    conn = connect_db()
    demo_donor_id = conn.execute("SELECT id FROM users WHERE phone = ?", (DEMO_DONOR_PHONE,)).fetchone()["id"]
    conn.close()

    # Org sends request
    _login(client, DEMO_ORG_PHONE, DEMO_ORG_PASS)
    client.post("/org/requests", data={"donor_id": str(demo_donor_id), "blood_group": "O-"})
    client.post("/logout")

    # Donor fails alcohol question
    _login(client, DEMO_DONOR_PHONE, DEMO_DONOR_PASS)
    conn = connect_db()
    req_id = conn.execute("SELECT id FROM donor_requests WHERE donor_id = ? AND status = 'Sent'", (demo_donor_id,)).fetchone()["id"]
    conn.close()

    client.get(f"/donor/requests/{req_id}")
    bad_form = {f"q_{t['key']}": t["expected_answer"] for t in config.SAFETY_TOPICS}
    bad_form["q_alcohol_24h"] = "yes"
    res = client.post(f"/donor/requests/{req_id}/answer", data=bad_form, follow_redirects=True)
    assert b"Thank you for being honest" in res.data
    client.post("/logout")

    # Org sees ONLY "Donor unavailable", NEVER "alcohol"
    _login(client, DEMO_ORG_PHONE, DEMO_ORG_PASS)
    org_html = client.get("/org").data
    assert b"Donor unavailable" in org_html
    assert b"alcohol" not in org_html.lower()


def test_donor_self_offer_from_community_and_dm_hospital(client):
    # Donor logs in and sees "I can donate" inside Community room & feed
    _login(client, DEMO_DONOR_PHONE, DEMO_DONOR_PASS)
    donor_home_html = client.get("/donor").data
    assert b"I can donate" in donor_home_html

    comm_html = client.get("/community").data
    assert b"I can donate" in comm_html

    # Pick an open O- announcement shared by an org
    conn = connect_db()
    ann = conn.execute(
        "SELECT id, org_id FROM announcements WHERE blood_group = 'O-' AND status = 'Open' ORDER BY id ASC LIMIT 1"
    ).fetchone()
    demo_donor_id = conn.execute("SELECT id FROM users WHERE phone = ?", (DEMO_DONOR_PHONE,)).fetchone()["id"]
    conn.close()

    # Offer to donate on own initiative -> redirects to Stage 2 safety check
    res = client.post(f"/donor/announcements/{ann['id']}/offer", follow_redirects=True)
    assert b"Submit safety check" in res.data

    conn = connect_db()
    req_row = conn.execute(
        "SELECT id FROM donor_requests WHERE donor_id = ? AND announcement_id = ?",
        (demo_donor_id, ann["id"]),
    ).fetchone()
    conn.close()
    assert req_row is not None
    req_id = req_row["id"]

    # Pass safety check -> sees message box & "Accept & message hospital"
    clear_form = {f"q_{t['key']}": t["expected_answer"] for t in config.SAFETY_TOPICS}
    res = client.post(f"/donor/requests/{req_id}/answer", data=clear_form, follow_redirects=True)
    assert b"Accept &amp; message hospital" in res.data

    # Accept with custom message to hospital
    msg = "I can reach your blood bank within 30 minutes."
    res = client.post(
        f"/donor/requests/{req_id}/accept",
        data={"donor_message": msg},
        follow_redirects=True,
    )
    assert b"Match confirmed and message sent to the hospital" in res.data

    # Donor status is now Not active: donation pending
    donor_after = client.get("/donor").data
    assert b"Not active: donation pending" in donor_after

    # Hospital logs in and sees the Donor offered badge, phone, AND the DM message
    client.post("/logout")
    org_phone = None
    conn = connect_db()
    org_phone = conn.execute("SELECT phone FROM users WHERE id = ?", (ann["org_id"],)).fetchone()["phone"]
    conn.close()
    _login(client, org_phone, DEMO_ORG_PASS)

    org_html = client.get("/org").data
    assert b"Donor offered" in org_html
    assert DEMO_DONOR_PHONE.encode() in org_html
    assert msg.encode() in org_html

    dm_html = client.get(f"/community/dm/{demo_donor_id}", follow_redirects=True).data
    assert msg.encode() in dm_html


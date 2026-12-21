"""LifeLink — Flask application.

Single SQLite file on disk is the source of truth for all roles and sessions.
Signed Flask session cookies store ONLY the logged-in user_id and CSRF token.
"""

import json
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import config
from db import close_db, get_db, init_db, transaction
from rules import (
    city_room_slug,
    compatible_donor_groups,
    compatible_recipients,
    compute_donor_status,
    compute_milestones,
    daily_thought,
    dm_room_name,
    evaluate_safety_answers,
    expire_stale_matches,
    format_day_month,
    format_short_date,
    generate_safety_questions,
    get_celebrations,
    get_donor_live_status,
    get_pending_match,
    impact_message_for_donor,
    now_iso,
    parse_conditions,
    parse_iso_date,
    parse_iso_datetime,
    time_ago,
    today_date,
    utc_now,
)


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=config.SECRET_KEY,
        DEBUG=config.DEBUG,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    # Ensure DB schema exists on startup (never wipes existing data)
    init_db()

    app.teardown_appcontext(close_db)

    # Simple sliding-window rate limiter (per IP/user + bucket)
    rate_buckets = defaultdict(deque)

    def check_rate_limit(bucket, key, limit, window_seconds):
        now_t = time.monotonic()
        dq = rate_buckets[(bucket, str(key))]
        while dq and now_t - dq[0] > window_seconds:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now_t)
        return True

    def get_csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(24)
        return session["csrf_token"]

    @app.before_request
    def enforce_csrf():
        if request.method == "POST":
            if app.config.get("WTF_CSRF_ENABLED") is False:
                return
            expected = session.get("csrf_token")
            supplied = (
                request.form.get("csrf_token")
                or request.headers.get("X-CSRF-Token")
                or ""
            )
            if not expected or not supplied or not secrets.compare_digest(expected, supplied):
                if request.path.startswith("/api/") or request.is_json:
                    return jsonify({"error": "Invalid or missing security token. Please refresh."}), 403
                abort(403, description="Invalid or missing security token. Please reload the page and try again.")

    @app.context_processor
    def inject_globals():
        user = current_user()
        return {
            "APP_NAME": config.APP_NAME,
            "TAGLINE": config.TAGLINE,
            "TEAM_CREDIT": config.TEAM_CREDIT,
            "DISCLAIMER_TEXT": config.DISCLAIMER_TEXT,
            "REWARDS_FOOTER_NOTE": config.REWARDS_FOOTER_NOTE,
            "BLOOD_GROUPS": config.BLOOD_GROUPS,
            "URGENCY_LEVELS": config.URGENCY_LEVELS,
            "ORG_TYPES": config.ORG_TYPES,
            "CONDITION_RULES": config.CONDITION_RULES,
            "POLL_INTERVAL_MS": config.POLL_INTERVAL_MS,
            "DEBUG_MODE": bool(app.config.get("DEBUG")),
            "csrf_token": get_csrf_token,
            "current_user": user,
            "time_ago": time_ago,
            "format_short_date": format_short_date,
            "format_day_month": format_day_month,
        }

    # ── Auth helpers ────────────────────────────────────────────────────────
    def current_user():
        uid = session.get("user_id")
        if not uid:
            return None
        db = get_db()
        return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_user():
                flash("Please log in to continue.", "info")
                return redirect(url_for("login"))
            return fn(*args, **kwargs)
        return wrapper

    def role_required(role):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = current_user()
                if not user:
                    return redirect(url_for("login"))
                if user["role"] != role:
                    return redirect(url_for("donor_home" if user["role"] == "donor" else "org_home"))
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def _safe_next_home(user):
        return redirect(url_for("donor_home" if user["role"] == "donor" else "org_home"))

    # ── Query builders ──────────────────────────────────────────────────────
    def _build_donor_feed(db, donor_group):
        rows = db.execute(
            """
            SELECT a.*, u.name AS org_name, o.org_type
            FROM announcements a
            JOIN users u ON u.id = a.org_id
            LEFT JOIN organizations o ON o.user_id = a.org_id
            WHERE a.status = 'Open'
            ORDER BY a.created_at DESC, a.id DESC
            """
        ).fetchall()

        compat = set(compatible_recipients(donor_group))
        urgency_rank = {"Critical": 0, "Urgent": 1, "Planned": 2}

        exact_or_compat = []
        others = []
        for r in rows:
            item = dict(r)
            item["posted_ago"] = time_ago(r["created_at"])
            item["needed_by_display"] = _format_needed_by(r["needed_by"])
            if r["blood_group"] == donor_group:
                item["match_tier"] = "exact"
                exact_or_compat.append(item)
            elif r["blood_group"] in compat:
                item["match_tier"] = "compatible"
                exact_or_compat.append(item)
            else:
                item["match_tier"] = "other"
                others.append(item)

        # Sort matching: exact first, then compatible, then urgency, then newest
        exact_or_compat.sort(
            key=lambda x: (
                0 if x["match_tier"] == "exact" else 1,
                urgency_rank.get(x["urgency"], 9),
                -(parse_iso_datetime(x["created_at"]).timestamp() if parse_iso_datetime(x["created_at"]) else 0),
            )
        )
        return exact_or_compat, others

    def _build_donor_requests(db, donor_id):
        expire_stale_matches(db)
        rows = db.execute(
            """
            SELECT r.*, u.name AS org_name, u.phone AS org_account_phone,
                   o.org_type, o.emergency_phone AS org_emergency_phone,
                   o.contact_person, o.address AS org_address, o.area AS org_area,
                   a.blood_group AS ann_blood_group, a.units AS ann_units,
                   a.urgency AS ann_urgency, a.place AS ann_place
            FROM donor_requests r
            JOIN users u ON u.id = r.org_id
            LEFT JOIN organizations o ON o.user_id = r.org_id
            LEFT JOIN announcements a ON a.id = r.announcement_id
            WHERE r.donor_id = ?
            ORDER BY
                CASE r.status
                    WHEN 'Matched' THEN 0
                    WHEN 'Sent' THEN 1
                    WHEN 'Answering' THEN 2
                    WHEN 'Donated' THEN 3
                    ELSE 4
                END,
                r.id DESC
            LIMIT 25
            """,
            (donor_id,),
        ).fetchall()

        active_reqs = []
        past_reqs = []
        for r in rows:
            item = dict(r)
            item["created_ago"] = time_ago(r["created_at"])
            item["blood_group"] = r["needed_blood_group"] or r["ann_blood_group"] or ""
            # Phone only revealed once Matched or Donated
            if r["status"] in ("Matched", "Donated"):
                item["contact_phone"] = r["org_emergency_phone"] or r["org_account_phone"]
            else:
                item["contact_phone"] = ""
            if r["status"] in ("Sent", "Answering", "Matched"):
                active_reqs.append(item)
            else:
                past_reqs.append(item)
        return active_reqs, past_reqs

    def _search_donors_for_org(db, org_area, needed_group, show_inactive=False):
        expire_stale_matches(db)
        needed_group = (needed_group or "").strip().upper()
        if needed_group not in config.BLOOD_GROUPS:
            return []

        compat_groups = compatible_donor_groups(needed_group)
        placeholders = ",".join("?" for _ in compat_groups)
        rows = db.execute(
            f"""
            SELECT u.id, u.name, u.city, u.area, p.*
            FROM users u
            JOIN donor_profiles p ON p.user_id = u.id
            WHERE u.role = 'donor' AND p.blood_group IN ({placeholders})
            """,
            tuple(compat_groups),
        ).fetchall()

        # Check existing open requests sent by any org to hide duplicates cleanly
        pending_matches = {
            r["donor_id"]: r
            for r in db.execute(
                "SELECT * FROM donor_requests WHERE status = 'Matched'"
            ).fetchall()
        }

        results = []
        for r in rows:
            status = compute_donor_status(r, pending_match=pending_matches.get(r["id"]))
            # Respect donor visibility switch
            if not status["is_visible"]:
                continue
            if not show_inactive and not status["active"]:
                continue

            first_name = r["name"].strip().split()[0]
            same_area = r["area"].strip().lower() == (org_area or "").strip().lower()
            exact_group = r["blood_group"] == needed_group

            # NEVER expose donor phone number in search results!
            results.append(
                {
                    "id": r["id"],
                    "first_name": first_name,
                    "blood_group": r["blood_group"],
                    "area": r["area"],
                    "city": r["city"],
                    "status": status,
                    "exact_group": exact_group,
                    "same_area": same_area,
                }
            )

        # Sort: Active first, exact match first, same area first, alphabetical
        results.sort(
            key=lambda x: (
                0 if x["status"]["active"] else 1,
                0 if x["exact_group"] else 1,
                0 if x["same_area"] else 1,
                x["first_name"].lower(),
            )
        )
        return results

    def _build_org_requests(db, org_id):
        expire_stale_matches(db)
        rows = db.execute(
            """
            SELECT r.*, u.name AS donor_name, u.phone AS donor_phone,
                   u.area AS donor_area, u.city AS donor_city,
                   p.blood_group AS donor_blood_group
            FROM donor_requests r
            JOIN users u ON u.id = r.donor_id
            JOIN donor_profiles p ON p.user_id = r.donor_id
            WHERE r.org_id = ?
            ORDER BY
                CASE r.status
                    WHEN 'Matched' THEN 0
                    WHEN 'Sent' THEN 1
                    WHEN 'Answering' THEN 2
                    WHEN 'Donated' THEN 3
                    ELSE 4
                END,
                r.id DESC
            LIMIT 40
            """,
            (org_id,),
        ).fetchall()

        out = []
        for r in rows:
            item = dict(r)
            item["created_ago"] = time_ago(r["created_at"])
            first_name = r["donor_name"].strip().split()[0]
            # Show full name & phone ONLY when Matched or Donated.
            # NEVER reveal screening answers or failure reasons to org!
            if r["status"] in ("Matched", "Donated"):
                item["display_name"] = r["donor_name"]
                item["visible_phone"] = r["donor_phone"]
                item["status_note"] = (
                    "Matched — ready to coordinate directly."
                    if r["status"] == "Matched"
                    else f"Donation verified on {format_short_date(r['donated_at'])}"
                )
            elif r["status"] == "Unavailable":
                item["display_name"] = first_name
                item["visible_phone"] = ""
                item["status_note"] = "Donor unavailable"
            elif r["status"] == "Declined":
                item["display_name"] = first_name
                item["visible_phone"] = ""
                item["status_note"] = "Request declined or cancelled"
            else:
                item["display_name"] = first_name
                item["visible_phone"] = ""
                item["status_note"] = "Waiting for donor confirmation"
            out.append(item)
        return out

    def _format_needed_by(val):
        if not val:
            return ""
        dt = parse_iso_datetime(val)
        if not dt:
            return str(val)
        return dt.strftime("%d %b, %I:%M %p").lstrip("0")

    def _issue_donation_rewards(conn, req_row, donor_user, profile_row):
        """Issue Green Legacy demo tree certificate and check milestone thresholds."""
        today_str = today_date().isoformat()
        new_count = int(profile_row["donations_count"] or 0) + 1
        conn.execute(
            """
            UPDATE donor_profiles
            SET last_donation = ?, donations_count = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (today_str, new_count, now_iso(), donor_user["id"]),
        )

        # Green Legacy tree pledge certificate (labelled Demo certificate)
        tree = config.DEMO_TREES[(new_count - 1) % len(config.DEMO_TREES)]
        conn.execute(
            """
            INSERT INTO certificates (donor_id, cert_type, title, details, is_demo, issued_at, donor_request_id)
            VALUES (?, 'tree', ?, ?, 1, ?, ?)
            """,
            (
                donor_user["id"],
                f"Green Legacy Tree Pledge — {tree['species']}",
                json.dumps(
                    {
                        "donor_name": donor_user["name"],
                        "blood_group": profile_row["blood_group"],
                        "donation_date": today_str,
                        "species": tree["species"],
                        "location": tree["location"],
                        "note": "Demo pledge generated for verified donation record.",
                    }
                ),
                now_iso(),
                req_row["id"],
            ),
        )

        # Check milestones reached
        new_milestones = []
        for m in config.MILESTONES:
            if new_count >= m["threshold"]:
                exists = conn.execute(
                    """
                    SELECT id FROM certificates
                    WHERE donor_id = ? AND cert_type = 'milestone' AND title = ?
                    """,
                    (donor_user["id"], f"{m['level']} Milestone Appreciation"),
                ).fetchone()
                if not exists:
                    conn.execute(
                        """
                        INSERT INTO certificates (donor_id, cert_type, title, details, is_demo, issued_at, donor_request_id)
                        VALUES (?, 'milestone', ?, ?, 0, ?, ?)
                        """,
                        (
                            donor_user["id"],
                            f"{m['level']} Milestone Appreciation",
                            json.dumps(
                                {
                                    "donor_name": donor_user["name"],
                                    "level": m["level"],
                                    "donation_count": new_count,
                                    "summary": m["summary"],
                                }
                            ),
                            now_iso(),
                            req_row["id"],
                        ),
                    )
                    new_milestones.append(m["level"])
        return new_count, new_milestones

    # ── Routes: Entry & Auth ────────────────────────────────────────────────
    @app.route("/")
    def splash():
        user = current_user()
        if user:
            return _safe_next_home(user)
        return render_template("splash.html")

    @app.route("/register")
    def register_choice():
        user = current_user()
        if user:
            return _safe_next_home(user)
        return render_template("register_choice.html")

    @app.route("/register/donor", methods=["GET", "POST"])
    def register_donor():
        user = current_user()
        if user:
            return _safe_next_home(user)

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            blood_group = request.form.get("blood_group", "").strip().upper()
            phone = request.form.get("phone", "").strip()
            password = request.form.get("password", "")
            city = request.form.get("city", "").strip() or config.DEFAULT_CITY
            area = request.form.get("area", "").strip()
            dob = request.form.get("dob", "").strip()
            gender = request.form.get("gender", "").strip()
            never_donated = request.form.get("never_donated") == "1"
            last_donation = "" if never_donated else request.form.get("last_donation", "").strip()
            conditions = [
                c for c in request.form.getlist("conditions") if c in config.CONDITION_RULES
            ]
            other_condition = request.form.get("other_condition", "").strip()

            errors = []
            if len(name) < 2:
                errors.append("Please enter your full name.")
            if blood_group not in config.BLOOD_GROUPS:
                errors.append("Please select a valid blood group.")
            if len(phone) < 7:
                errors.append("Please enter a valid phone number.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters.")
            if not area:
                errors.append("Please enter your area or neighbourhood.")
            if not never_donated and last_donation:
                parsed = parse_iso_date(last_donation)
                if not parsed or parsed > today_date():
                    errors.append("Last donation date must be a valid date not in the future.")

            db = get_db()
            if not errors:
                dup = db.execute("SELECT id FROM users WHERE phone = ?", (phone,)).fetchone()
                if dup:
                    errors.append("An account with this phone number already exists. Try logging in.")

            if errors:
                return render_template(
                    "register_donor.html",
                    errors=errors,
                    form=request.form,
                    selected_conditions=conditions,
                ), 400

            ts = now_iso()
            with transaction(db):
                cur = db.execute(
                    """
                    INSERT INTO users (role, name, phone, email, city, area, password_hash, created_at)
                    VALUES ('donor', ?, ?, '', ?, ?, ?, ?)
                    """,
                    (name, phone, city, area, generate_password_hash(password), ts),
                )
                uid = cur.lastrowid
                db.execute(
                    """
                    INSERT INTO donor_profiles
                    (user_id, blood_group, gender, dob, conditions, other_condition,
                     last_donation, feels_well, is_visible, donations_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, 0, ?)
                    """,
                    (uid, blood_group, gender, dob, json.dumps(conditions), other_condition, last_donation, ts),
                )

            session.clear()
            session["user_id"] = uid
            session["csrf_token"] = secrets.token_hex(24)
            flash("Welcome to LifeLink. Your readiness status has been calculated.", "success")
            return redirect(url_for("donor_home"))

        return render_template("register_donor.html", errors=[], form={}, selected_conditions=[])

    @app.route("/register/org", methods=["GET", "POST"])
    def register_org():
        user = current_user()
        if user:
            return _safe_next_home(user)

        if request.method == "POST":
            f = request.form
            name = f.get("name", "").strip()
            org_type = f.get("org_type", "").strip()
            licence_no = f.get("licence_no", "").strip()
            address = f.get("address", "").strip()
            area = f.get("area", "").strip()
            city = f.get("city", "").strip() or config.DEFAULT_CITY
            pincode = f.get("pincode", "").strip()
            contact_person = f.get("contact_person", "").strip()
            designation = f.get("designation", "").strip()
            phone = f.get("phone", "").strip()
            emergency_phone = f.get("emergency_phone", "").strip()
            email = f.get("email", "").strip()
            hours = f.get("hours", "").strip()
            website = f.get("website", "").strip()
            about = f.get("about", "").strip()
            password = f.get("password", "")

            errors = []
            if len(name) < 2:
                errors.append("Please enter the organization name.")
            if org_type not in config.ORG_TYPES:
                errors.append("Please choose an organization type.")
            if not licence_no:
                errors.append("Please enter your registration or licence number.")
            if not address or not area or not pincode:
                errors.append("Please enter the full address, area, and pincode.")
            if not contact_person or not designation:
                errors.append("Please enter the contact person's name and designation.")
            if len(phone) < 7 or len(emergency_phone) < 7:
                errors.append("Please enter both contact phone and 24x7 emergency phone.")
            if not email or "@" not in email:
                errors.append("Please enter a valid email address.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters.")

            db = get_db()
            if not errors:
                dup = db.execute("SELECT id FROM users WHERE phone = ?", (phone,)).fetchone()
                if dup:
                    errors.append("An organization or user with this phone number already exists.")

            if errors:
                return render_template("register_org.html", errors=errors, form=f), 400

            ts = now_iso()
            with transaction(db):
                cur = db.execute(
                    """
                    INSERT INTO users (role, name, phone, email, city, area, password_hash, created_at)
                    VALUES ('org', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (name, phone, email, city, area, generate_password_hash(password), ts),
                )
                uid = cur.lastrowid
                db.execute(
                    """
                    INSERT INTO organizations
                    (user_id, name, org_type, licence_no, address, area, city, pincode,
                     contact_person, designation, phone, emergency_phone, email, hours, website, about)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uid, name, org_type, licence_no, address, area, city, pincode,
                        contact_person, designation, phone, emergency_phone, email, hours, website, about,
                    ),
                )

            session.clear()
            session["user_id"] = uid
            session["csrf_token"] = secrets.token_hex(24)
            flash("Organization account created. You can post needs and search donors now.", "success")
            return redirect(url_for("org_home"))

        return render_template("register_org.html", errors=[], form={})

    @app.route("/login", methods=["GET", "POST"])
    def login():
        user = current_user()
        if user:
            return _safe_next_home(user)

        if request.method == "POST":
            ip = request.remote_addr or "local"
            if not check_rate_limit("login", ip, limit=15, window_seconds=60):
                return render_template(
                    "login.html",
                    error="Too many login attempts. Please wait a minute and try again.",
                ), 429

            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")
            db = get_db()
            found = db.execute(
                "SELECT * FROM users WHERE phone = ? OR lower(email) = lower(?)",
                (identifier, identifier),
            ).fetchone()
            if not found or not check_password_hash(found["password_hash"], password):
                return render_template(
                    "login.html",
                    error="Phone/email or password did not match. Please try again.",
                ), 401

            session.clear()
            session["user_id"] = found["id"]
            session["csrf_token"] = secrets.token_hex(24)
            return _safe_next_home(found)

        return render_template("login.html", error="")

    @app.route("/demo-login/<role>", methods=["POST"])
    def demo_login(role):
        if not app.config.get("DEBUG"):
            abort(404)
        phone_map = {"donor": "9840010001", "org": "9840020001"}
        phone = phone_map.get(role)
        if not phone:
            abort(404)
        db = get_db()
        found = db.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        if not found:
            flash("Demo account not seeded yet. Run python seed.py first.", "error")
            return redirect(url_for("login"))
        session.clear()
        session["user_id"] = found["id"]
        session["csrf_token"] = secrets.token_hex(24)
        return _safe_next_home(found)

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ── Routes: Donor Home & Profile ────────────────────────────────────────
    @app.route("/donor")
    @role_required("donor")
    def donor_home():
        user = current_user()
        db = get_db()
        expire_stale_matches(db)
        profile = db.execute(
            "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
        pending = get_pending_match(db, user["id"])
        status = compute_donor_status(profile, pending_match=pending)
        conditions = parse_conditions(profile["conditions"])
        matching_feed, other_feed = _build_donor_feed(db, profile["blood_group"])
        active_reqs, past_reqs = _build_donor_requests(db, user["id"])
        celebrations = get_celebrations(db, user, profile)
        city_room = city_room_slug(user["city"])
        return render_template(
            "donor_home.html",
            profile=profile,
            status=status,
            conditions=conditions,
            matching_feed=matching_feed,
            other_feed=other_feed,
            active_reqs=active_reqs,
            past_reqs=past_reqs,
            celebrations=celebrations,
            city_room=city_room,
            today_str=today_date().isoformat(),
        )

    @app.route("/donor/profile", methods=["POST"])
    @role_required("donor")
    def update_donor_profile():
        user = current_user()
        db = get_db()
        never_donated = request.form.get("never_donated") == "1"
        last_donation = "" if never_donated else request.form.get("last_donation", "").strip()
        feels_well = 1 if request.form.get("feels_well") == "1" else 0
        is_visible = 1 if request.form.get("is_visible") == "1" else 0
        conditions = [
            c for c in request.form.getlist("conditions") if c in config.CONDITION_RULES
        ]
        other_condition = request.form.get("other_condition", "").strip()
        dob = request.form.get("dob", "").strip()

        if not never_donated and last_donation:
            parsed = parse_iso_date(last_donation)
            if not parsed or parsed > today_date():
                flash("Last donation date must be valid and not in the future.", "error")
                return redirect(url_for("donor_home"))

        with transaction(db):
            db.execute(
                """
                UPDATE donor_profiles
                SET last_donation = ?, feels_well = ?, is_visible = ?,
                    conditions = ?, other_condition = ?, dob = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    last_donation,
                    feels_well,
                    is_visible,
                    json.dumps(conditions),
                    other_condition,
                    dob,
                    now_iso(),
                    user["id"],
                ),
            )

        status = get_donor_live_status(db, user["id"])
        flash(f"Profile updated. Current status: {status['short_tag']}.", "success")
        return redirect(url_for("donor_home"))

    # ── Routes: Stage 2 Double Verification ─────────────────────────────────
    @app.route("/donor/announcements/<int:ann_id>/offer", methods=["POST"])
    @role_required("donor")
    def offer_to_donate(ann_id):
        """Allow an Active compatible donor to initiate Stage 2 from a feed or community announcement."""
        user = current_user()
        db = get_db()
        fallback_url = request.referrer or url_for("donor_home")

        with transaction(db):
            expire_stale_matches(db)
            ann = db.execute(
                "SELECT * FROM announcements WHERE id = ? AND status = 'Open'",
                (ann_id,),
            ).fetchone()
            if not ann:
                flash("This blood announcement is no longer open.", "info")
                return redirect(fallback_url)

            profile = db.execute(
                "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
            ).fetchone()
            pending_match = db.execute(
                "SELECT * FROM donor_requests WHERE donor_id = ? AND status = 'Matched'",
                (user["id"],),
            ).fetchone()
            status = compute_donor_status(profile, pending_match=pending_match)
            if not status["active"]:
                flash(f"You cannot offer to donate right now: {status['reason']}", "error")
                return redirect(fallback_url)

            if ann["blood_group"] not in compatible_recipients(profile["blood_group"]):
                flash(
                    f"Your blood group ({profile['blood_group']}) cannot donate red cells to {ann['blood_group']}.",
                    "error",
                )
                return redirect(fallback_url)

            existing = db.execute(
                """
                SELECT id FROM donor_requests
                WHERE donor_id = ? AND announcement_id = ? AND status IN ('Sent', 'Answering', 'Matched')
                ORDER BY id DESC LIMIT 1
                """,
                (user["id"], ann_id),
            ).fetchone()
            if existing:
                return redirect(url_for("request_answer_page", req_id=existing["id"]))

            questions, source = generate_safety_questions()
            cur = db.execute(
                """
                INSERT INTO donor_requests
                (announcement_id, org_id, donor_id, needed_blood_group, status, question_source, questions_json, note, created_at)
                VALUES (?, ?, ?, ?, 'Answering', ?, ?, ?, ?)
                """,
                (
                    ann_id,
                    ann["org_id"],
                    user["id"],
                    ann["blood_group"],
                    source,
                    json.dumps(questions),
                    "Donor offered to donate via announcement",
                    now_iso(),
                ),
            )
            req_id = cur.lastrowid

        flash("Answer these quick safety questions to confirm you are ready and message the hospital.", "info")
        return redirect(url_for("request_answer_page", req_id=req_id))

    @app.route("/donor/requests/<int:req_id>")
    @role_required("donor")
    def request_answer_page(req_id):
        user = current_user()
        db = get_db()
        expire_stale_matches(db)
        req_row = db.execute(
            """
            SELECT r.*, u.name AS org_name, u.phone AS org_account_phone,
                   o.org_type, o.emergency_phone AS org_emergency_phone,
                   o.address AS org_address, o.area AS org_area,
                   a.units AS ann_units, a.urgency AS ann_urgency, a.place AS ann_place
            FROM donor_requests r
            JOIN users u ON u.id = r.org_id
            LEFT JOIN organizations o ON o.user_id = r.org_id
            LEFT JOIN announcements a ON a.id = r.announcement_id
            WHERE r.id = ? AND r.donor_id = ?
            """,
            (req_id, user["id"]),
        ).fetchone()
        if not req_row:
            abort(404)

        questions = json.loads(req_row["questions_json"] or "[]")
        source = req_row["question_source"] or "static"

        if req_row["status"] in ("Sent", "Answering") and not questions:
            questions, source = generate_safety_questions()
            with transaction(db):
                db.execute(
                    """
                    UPDATE donor_requests
                    SET status = 'Answering', questions_json = ?, question_source = ?
                    WHERE id = ? AND donor_id = ? AND status IN ('Sent', 'Answering')
                    """,
                    (json.dumps(questions), source, req_id, user["id"]),
                )
            req_row = db.execute(
                """
                SELECT r.*, u.name AS org_name, u.phone AS org_account_phone,
                       o.org_type, o.emergency_phone AS org_emergency_phone,
                       o.address AS org_address, o.area AS org_area,
                       a.units AS ann_units, a.urgency AS ann_urgency, a.place AS ann_place
                FROM donor_requests r
                JOIN users u ON u.id = r.org_id
                LEFT JOIN organizations o ON o.user_id = r.org_id
                LEFT JOIN announcements a ON a.id = r.announcement_id
                WHERE r.id = ? AND r.donor_id = ?
                """,
                (req_id, user["id"]),
            ).fetchone()

        cleared = req_row["status"] == "Answering" and req_row["closed_reason"] == "CLEARED"
        contact_phone = ""
        if req_row["status"] in ("Matched", "Donated"):
            contact_phone = req_row["org_emergency_phone"] or req_row["org_account_phone"]

        return render_template(
            "request_answer.html",
            req=req_row,
            questions=questions,
            question_source=source,
            cleared=cleared,
            contact_phone=contact_phone,
        )

    @app.route("/donor/requests/<int:req_id>/answer", methods=["POST"])
    @role_required("donor")
    def submit_safety_answers(req_id):
        user = current_user()
        db = get_db()
        req_row = db.execute(
            "SELECT * FROM donor_requests WHERE id = ? AND donor_id = ?",
            (req_id, user["id"]),
        ).fetchone()
        if not req_row or req_row["status"] not in ("Sent", "Answering"):
            flash("This request is no longer open for answers.", "info")
            return redirect(url_for("donor_home"))

        questions = json.loads(req_row["questions_json"] or "[]")
        answers = {}
        for t in config.SAFETY_TOPICS:
            val = request.form.get(f"q_{t['key']}", "").strip().lower()
            if val not in ("yes", "no"):
                flash("Please answer every safety question before continuing.", "error")
                return redirect(url_for("request_answer_page", req_id=req_id))
            answers[t["key"]] = val

        all_passed, details = evaluate_safety_answers(answers)
        q_text_map = {q["key"]: q["question"] for q in questions}
        ts = now_iso()

        with transaction(db):
            db.execute("DELETE FROM screening_answers WHERE donor_request_id = ?", (req_id,))
            for d in details:
                db.execute(
                    """
                    INSERT INTO screening_answers
                    (donor_request_id, question_key, question_text, answer, passed, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        req_id,
                        d["key"],
                        q_text_map.get(d["key"], d["key"]),
                        d["answer"],
                        1 if d["passed"] else 0,
                        ts,
                    ),
                )
            if all_passed:
                db.execute(
                    """
                    UPDATE donor_requests
                    SET status = 'Answering', closed_reason = 'CLEARED'
                    WHERE id = ? AND donor_id = ?
                    """,
                    (req_id, user["id"]),
                )
            else:
                db.execute(
                    """
                    UPDATE donor_requests
                    SET status = 'Unavailable', closed_reason = 'SAFETY_CHECK_NOT_CLEAR'
                    WHERE id = ? AND donor_id = ?
                    """,
                    (req_id, user["id"]),
                )

        if all_passed:
            flash("All safety checks are clear. Review the details and tap Accept to confirm.", "success")
        else:
            flash("Thank you for being honest. You're not able to donate right now.", "info")
        return redirect(url_for("request_answer_page", req_id=req_id))

    @app.route("/donor/requests/<int:req_id>/accept", methods=["POST"])
    @role_required("donor")
    def accept_request(req_id):
        user = current_user()
        db = get_db()
        ts = utc_now()
        accepted_str = ts.isoformat(timespec="seconds")
        expires_str = (ts + timedelta(hours=config.MATCH_HOLD_HOURS)).isoformat(timespec="seconds")
        donor_message = request.form.get("donor_message", "").strip()

        with transaction(db):
            expire_stale_matches(db)
            req_row = db.execute(
                "SELECT * FROM donor_requests WHERE id = ? AND donor_id = ?",
                (req_id, user["id"]),
            ).fetchone()
            if not req_row or req_row["status"] != "Answering" or req_row["closed_reason"] != "CLEARED":
                flash("Please complete and pass the safety questions before accepting.", "error")
                return redirect(url_for("request_answer_page", req_id=req_id))

            # Verify donor has no other pending match and still passes Stage 1
            profile = db.execute(
                "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
            ).fetchone()
            existing_match = db.execute(
                "SELECT id FROM donor_requests WHERE donor_id = ? AND status = 'Matched'",
                (user["id"],),
            ).fetchone()
            status = compute_donor_status(profile, pending_match=existing_match)
            if not status["active"]:
                flash(f"Cannot accept right now: {status['reason']}", "error")
                return redirect(url_for("donor_home"))

            is_self_offer = (req_row["note"] or "").startswith("Donor offered")
            updated_note = req_row["note"] or ""
            if is_self_offer and donor_message:
                updated_note = f"Donor offered: {donor_message}"
            elif donor_message:
                updated_note = donor_message

            db.execute(
                """
                UPDATE donor_requests
                SET status = 'Matched', accepted_at = ?, expires_at = ?, closed_reason = '', note = ?
                WHERE id = ? AND donor_id = ?
                """,
                (accepted_str, expires_str, updated_note, req_id, user["id"]),
            )
            # Mark all other pending requests to this donor as Unavailable
            db.execute(
                """
                UPDATE donor_requests
                SET status = 'Unavailable', closed_reason = 'Donor accepted another match.'
                WHERE donor_id = ? AND id != ? AND status IN ('Sent', 'Answering')
                """,
                (user["id"], req_id),
            )

            # Notify the hospital directly in app chat when donor sends a message or self-offers
            if donor_message or is_self_offer:
                msg_text = donor_message or (
                    f"I passed the safety check and I can donate {req_row['needed_blood_group'] or profile['blood_group']} blood."
                )
                room = dm_room_name(user["id"], req_row["org_id"])
                db.execute(
                    "INSERT OR IGNORE INTO contacts (user_id, contact_user_id, created_at) VALUES (?, ?, ?)",
                    (user["id"], req_row["org_id"], accepted_str),
                )
                db.execute(
                    "INSERT OR IGNORE INTO contacts (user_id, contact_user_id, created_at) VALUES (?, ?, ?)",
                    (req_row["org_id"], user["id"], accepted_str),
                )
                db.execute(
                    """
                    INSERT INTO messages (room, sender_id, recipient_id, body, shared_announcement_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (room, user["id"], req_row["org_id"], msg_text, req_row["announcement_id"], accepted_str),
                )

        if donor_message or is_self_offer:
            flash("Match confirmed and message sent to the hospital. Both sides can now coordinate directly.", "success")
        else:
            flash("Match confirmed. Both sides can now see each other's phone number and message in app.", "success")
        return redirect(url_for("request_answer_page", req_id=req_id))

    @app.route("/donor/requests/<int:req_id>/decline", methods=["POST"])
    @role_required("donor")
    def decline_request(req_id):
        user = current_user()
        db = get_db()
        with transaction(db):
            db.execute(
                """
                UPDATE donor_requests
                SET status = 'Declined', closed_reason = 'Declined by donor.'
                WHERE id = ? AND donor_id = ? AND status IN ('Sent', 'Answering')
                """,
                (req_id, user["id"]),
            )
        flash("Request declined. Thank you for letting the organization know.", "info")
        return redirect(url_for("donor_home"))

    @app.route("/requests/<int:req_id>/cancel", methods=["POST"])
    @login_required
    def cancel_match(req_id):
        user = current_user()
        db = get_db()
        with transaction(db):
            req_row = db.execute(
                "SELECT * FROM donor_requests WHERE id = ?", (req_id,)
            ).fetchone()
            if not req_row or req_row["status"] != "Matched":
                flash("Only active matches can be cancelled.", "info")
                return _safe_next_home(user)
            if user["id"] not in (req_row["donor_id"], req_row["org_id"]):
                abort(403)
            who = "donor" if user["id"] == req_row["donor_id"] else "organization"
            db.execute(
                """
                UPDATE donor_requests
                SET status = 'Declined', expires_at = NULL, closed_reason = ?
                WHERE id = ?
                """,
                (f"Match cancelled by {who}.", req_id),
            )
        flash("Match cancelled. The donor returns to Active if eligibility rules still pass.", "info")
        return _safe_next_home(user)

    # ── Routes: Organization Home ───────────────────────────────────────────
    @app.route("/org")
    @role_required("org")
    def org_home():
        user = current_user()
        db = get_db()
        org = db.execute(
            "SELECT * FROM organizations WHERE user_id = ?", (user["id"],)
        ).fetchone()
        my_posts = db.execute(
            "SELECT * FROM announcements WHERE org_id = ? ORDER BY created_at DESC, id DESC",
            (user["id"],),
        ).fetchall()
        org_requests = _build_org_requests(db, user["id"])
        default_group = request.args.get("blood_group", "O-").strip().upper()
        if default_group not in config.BLOOD_GROUPS:
            default_group = "O-"
        show_inactive = request.args.get("show_inactive") == "1"
        donors = _search_donors_for_org(db, user["area"], default_group, show_inactive)
        return render_template(
            "org_home.html",
            org=org,
            my_posts=my_posts,
            org_requests=org_requests,
            search_group=default_group,
            show_inactive=show_inactive,
            donors=donors,
            city_room=city_room_slug(user["city"]),
        )

    @app.route("/org/announcements", methods=["POST"])
    @role_required("org")
    def create_announcement():
        user = current_user()
        db = get_db()
        f = request.form
        blood_group = f.get("blood_group", "").strip().upper()
        try:
            units = max(1, min(20, int(f.get("units", "1"))))
        except ValueError:
            units = 1
        urgency = f.get("urgency", "Urgent").strip()
        place = f.get("place", "").strip() or user["name"]
        area = f.get("area", "").strip() or user["area"]
        city = f.get("city", "").strip() or user["city"]
        needed_by = f.get("needed_by", "").strip()
        contact_phone = f.get("contact_phone", "").strip() or user["phone"]
        note = f.get("note", "").strip()
        also_share = f.get("share_to_community") == "1"

        if blood_group not in config.BLOOD_GROUPS or urgency not in config.URGENCY_LEVELS:
            flash("Please choose a valid blood group and urgency level.", "error")
            return redirect(url_for("org_home"))

        ts = now_iso()
        with transaction(db):
            cur = db.execute(
                """
                INSERT INTO announcements
                (org_id, blood_group, units, urgency, place, area, city, needed_by, note, contact_phone, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?)
                """,
                (user["id"], blood_group, units, urgency, place, area, city, needed_by, note, contact_phone, ts),
            )
            ann_id = cur.lastrowid
            if also_share:
                db.execute(
                    """
                    INSERT INTO messages (room, sender_id, recipient_id, body, shared_announcement_id, created_at)
                    VALUES (?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        city_room_slug(city),
                        user["id"],
                        f"Sharing a {urgency.lower()} {blood_group} request from {user['name']}.",
                        ann_id,
                        ts,
                    ),
                )

        flash(f"Announcement for {blood_group} ({units} unit{'s' if units != 1 else ''}) published to the donor feed.", "success")
        return redirect(url_for("org_home", blood_group=blood_group))

    @app.route("/org/announcements/<int:ann_id>/close", methods=["POST"])
    @role_required("org")
    def close_announcement(ann_id):
        user = current_user()
        db = get_db()
        with transaction(db):
            db.execute(
                "UPDATE announcements SET status = 'Closed' WHERE id = ? AND org_id = ?",
                (ann_id, user["id"]),
            )
        flash("Announcement closed.", "info")
        return redirect(url_for("org_home"))

    @app.route("/org/requests", methods=["POST"])
    @role_required("org")
    def send_donor_request():
        user = current_user()
        if not check_rate_limit("send_request", user["id"], limit=20, window_seconds=60):
            flash("Please wait a moment before sending more requests.", "error")
            return redirect(url_for("org_home"))

        donor_id = request.form.get("donor_id", type=int)
        needed_group = request.form.get("blood_group", "").strip().upper()
        note = request.form.get("note", "").strip()
        if not donor_id:
            flash("Missing donor.", "error")
            return redirect(url_for("org_home"))

        db = get_db()
        with transaction(db):
            expire_stale_matches(db)
            donor_profile = db.execute(
                "SELECT * FROM donor_profiles WHERE user_id = ?", (donor_id,)
            ).fetchone()
            if not donor_profile:
                flash("Donor not found.", "error")
                return redirect(url_for("org_home"))

            pending_match = db.execute(
                "SELECT * FROM donor_requests WHERE donor_id = ? AND status = 'Matched'",
                (donor_id,),
            ).fetchone()
            status = compute_donor_status(donor_profile, pending_match=pending_match)
            if not status["active"] or not status["is_visible"]:
                flash("This donor is not currently active and cannot receive requests.", "error")
                return redirect(url_for("org_home", blood_group=needed_group or donor_profile["blood_group"]))

            dup = db.execute(
                """
                SELECT id FROM donor_requests
                WHERE org_id = ? AND donor_id = ? AND status IN ('Sent', 'Answering', 'Matched')
                """,
                (user["id"], donor_id),
            ).fetchone()
            if dup:
                flash("You already have an open request with this donor.", "info")
                return redirect(url_for("org_home", blood_group=needed_group or donor_profile["blood_group"]))

            db.execute(
                """
                INSERT INTO donor_requests
                (org_id, donor_id, needed_blood_group, status, note, created_at)
                VALUES (?, ?, ?, 'Sent', ?, ?)
                """,
                (user["id"], donor_id, needed_group or donor_profile["blood_group"], note, now_iso()),
            )

        flash("Request sent. The donor will answer the short safety check before a match is confirmed.", "success")
        return redirect(url_for("org_home", blood_group=needed_group or "O-"))

    @app.route("/org/requests/<int:req_id>/donated", methods=["POST"])
    @role_required("org")
    def mark_as_donated(req_id):
        user = current_user()
        db = get_db()
        with transaction(db):
            req_row = db.execute(
                "SELECT * FROM donor_requests WHERE id = ? AND org_id = ?",
                (req_id, user["id"]),
            ).fetchone()
            if not req_row or req_row["status"] != "Matched":
                flash("Only a Matched request can be marked as donated.", "error")
                return redirect(url_for("org_home"))

            donor_user = db.execute(
                "SELECT * FROM users WHERE id = ?", (req_row["donor_id"],)
            ).fetchone()
            profile_row = db.execute(
                "SELECT * FROM donor_profiles WHERE user_id = ?", (req_row["donor_id"],)
            ).fetchone()

            db.execute(
                """
                UPDATE donor_requests
                SET status = 'Donated', donated_at = ?, expires_at = NULL
                WHERE id = ?
                """,
                (now_iso(), req_id),
            )
            new_count, new_milestones = _issue_donation_rewards(db, req_row, donor_user, profile_row)

        extra = f" New milestone unlocked: {', '.join(new_milestones)}." if new_milestones else ""
        flash(
            f"Marked as donated. {donor_user['name']} now has {new_count} verified donation(s) "
            f"and received a Green Legacy demo tree certificate.{extra}",
            "success",
        )
        return redirect(url_for("org_home"))

    # ── Routes: Community Chat ──────────────────────────────────────────────
    def _load_room_messages(db, room, after_id=0):
        rows = db.execute(
            """
            SELECT m.*, u.name AS sender_name, u.role AS sender_role,
                   a.blood_group AS ann_bg, a.units AS ann_units,
                   a.urgency AS ann_urgency, a.place AS ann_place,
                   a.area AS ann_area, a.status AS ann_status,
                   ou.name AS ann_org_name
            FROM messages m
            JOIN users u ON u.id = m.sender_id
            LEFT JOIN announcements a ON a.id = m.shared_announcement_id
            LEFT JOIN users ou ON ou.id = a.org_id
            WHERE m.room = ? AND m.id > ?
            ORDER BY m.id ASC
            LIMIT 120
            """,
            (room, after_id),
        ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["time_label"] = time_ago(r["created_at"])
            out.append(item)
        return out

    def _donor_offer_context(db, user):
        if not user or user["role"] != "donor":
            return None, "", set()
        expire_stale_matches(db)
        profile = db.execute(
            "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
        if not profile:
            return None, "", set()
        pending = get_pending_match(db, user["id"])
        d_status = compute_donor_status(profile, pending_match=pending)
        return d_status, profile["blood_group"], set(compatible_recipients(profile["blood_group"]))

    def _authorized_room(user, room):
        if room.startswith("city:"):
            return True
        if room.startswith("dm:"):
            parts = room.split(":")
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                return user["id"] in (int(parts[1]), int(parts[2]))
        return False

    @app.route("/community")
    @login_required
    def community():
        user = current_user()
        db = get_db()
        city_room = city_room_slug(user["city"])
        active_room = request.args.get("room", city_room).strip() or city_room
        if not _authorized_room(user, active_room):
            active_room = city_room

        messages = _load_room_messages(db, active_room)
        donor_status, donor_blood_group, donor_compat = _donor_offer_context(db, user)
        contacts = db.execute(
            """
            SELECT u.id, u.name, u.role, u.area, u.city
            FROM contacts c
            JOIN users u ON u.id = c.contact_user_id
            WHERE c.user_id = ?
            ORDER BY u.name ASC
            """,
            (user["id"],),
        ).fetchall()

        active_title = f"{user['city']} Community Room"
        dm_partner = None
        if active_room.startswith("dm:"):
            parts = active_room.split(":")
            other_id = int(parts[2]) if int(parts[1]) == user["id"] else int(parts[1])
            dm_partner = db.execute(
                "SELECT id, name, role, area, city FROM users WHERE id = ?", (other_id,)
            ).fetchone()
            if dm_partner:
                active_title = dm_partner["name"]

        contact_items = [
            {**dict(c), "room": dm_room_name(user["id"], c["id"])} for c in contacts
        ]

        # Open announcements available to share quickly
        shareable = db.execute(
            """
            SELECT a.id, a.blood_group, a.units, a.urgency, a.place, a.area, u.name AS org_name
            FROM announcements a
            JOIN users u ON u.id = a.org_id
            WHERE a.status = 'Open'
            ORDER BY a.created_at DESC LIMIT 12
            """
        ).fetchall()

        return render_template(
            "community.html",
            city_room=city_room,
            active_room=active_room,
            active_title=active_title,
            dm_partner=dm_partner,
            messages=messages,
            contacts=contact_items,
            shareable=shareable,
            donor_status=donor_status,
            donor_blood_group=donor_blood_group,
            donor_compat=donor_compat,
        )

    @app.route("/community/dm/<int:other_user_id>")
    @login_required
    def open_dm(other_user_id):
        user = current_user()
        if other_user_id == user["id"]:
            return redirect(url_for("community"))
        db = get_db()
        other = db.execute("SELECT id FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not other:
            abort(404)
        ts = now_iso()
        with transaction(db):
            db.execute(
                "INSERT OR IGNORE INTO contacts (user_id, contact_user_id, created_at) VALUES (?, ?, ?)",
                (user["id"], other_user_id, ts),
            )
            db.execute(
                "INSERT OR IGNORE INTO contacts (user_id, contact_user_id, created_at) VALUES (?, ?, ?)",
                (other_user_id, user["id"], ts),
            )
        return redirect(url_for("community", room=dm_room_name(user["id"], other_user_id)))

    @app.route("/community/contacts", methods=["POST"])
    @login_required
    def add_contact():
        user = current_user()
        query = request.form.get("query", "").strip()
        if not query:
            flash("Enter a name or phone number to find someone.", "error")
            return redirect(url_for("community"))
        db = get_db()
        like = f"%{query}%"
        found = db.execute(
            """
            SELECT id, name, role FROM users
            WHERE id != ? AND (phone = ? OR lower(name) LIKE lower(?))
            ORDER BY CASE WHEN phone = ? THEN 0 ELSE 1 END, name ASC
            LIMIT 1
            """,
            (user["id"], query, like, query),
        ).fetchone()
        if not found:
            flash(f"No one matched '{query}'. Try their full name or phone number.", "info")
            return redirect(url_for("community"))
        return redirect(url_for("open_dm", other_user_id=found["id"]))

    @app.route("/community/send", methods=["POST"])
    @login_required
    def send_message():
        user = current_user()
        db = get_db()
        room = request.form.get("room", "").strip() or city_room_slug(user["city"])
        body = request.form.get("body", "").strip()
        shared_id = request.form.get("shared_announcement_id", type=int)

        if not _authorized_room(user, room):
            abort(403)
        if not body and not shared_id:
            if request.headers.get("X-Requested-With") == "fetch":
                return jsonify({"error": "Message cannot be empty."}), 400
            return redirect(url_for("community", room=room))

        recipient_id = None
        if room.startswith("dm:"):
            parts = room.split(":")
            recipient_id = int(parts[2]) if int(parts[1]) == user["id"] else int(parts[1])

        if shared_id and not body:
            body = "Shared a blood need from the feed."

        with transaction(db):
            db.execute(
                """
                INSERT INTO messages (room, sender_id, recipient_id, body, shared_announcement_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (room, user["id"], recipient_id, body, shared_id, now_iso()),
            )

        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify({"ok": True, "room": room})
        flash("Shared to community." if shared_id else "Message sent.", "success")
        return redirect(url_for("community", room=room))

    # ── Routes: Rewards & Certificates ──────────────────────────────────────
    @app.route("/rewards")
    @login_required
    def rewards():
        user = current_user()
        db = get_db()
        stories = db.execute(
            """
            SELECT * FROM impact_stories
            WHERE consent = 1
            ORDER BY id ASC
            """
        ).fetchall()
        thought = daily_thought()

        if user["role"] == "donor":
            profile = db.execute(
                "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
            ).fetchone()
            milestone_info = compute_milestones(profile["donations_count"])
            tree_certs = db.execute(
                """
                SELECT * FROM certificates
                WHERE donor_id = ? AND cert_type = 'tree'
                ORDER BY issued_at DESC
                """,
                (user["id"],),
            ).fetchall()
            milestone_certs = db.execute(
                """
                SELECT * FROM certificates
                WHERE donor_id = ? AND cert_type = 'milestone'
                ORDER BY issued_at DESC
                """,
                (user["id"],),
            ).fetchall()
            parsed_trees = [
                {**dict(c), "data": json.loads(c["details"])} for c in tree_certs
            ]
            parsed_milestones = [
                {**dict(c), "data": json.loads(c["details"])} for c in milestone_certs
            ]
            impact_msg = (
                impact_message_for_donor(user["name"], profile["blood_group"])
                if profile["donations_count"] > 0
                else ""
            )
            celebrations = get_celebrations(db, user, profile)
        else:
            profile = None
            milestone_info = compute_milestones(0)
            parsed_trees = []
            parsed_milestones = []
            impact_msg = ""
            celebrations = None

        return render_template(
            "rewards.html",
            profile=profile,
            milestone_info=milestone_info,
            tree_certs=parsed_trees,
            milestone_certs=parsed_milestones,
            impact_msg=impact_msg,
            stories=stories,
            celebrations=celebrations,
            thought=thought,
        )

    @app.route("/certificates/<int:cert_id>")
    @login_required
    def view_certificate(cert_id):
        user = current_user()
        db = get_db()
        cert = db.execute("SELECT * FROM certificates WHERE id = ?", (cert_id,)).fetchone()
        if not cert or cert["donor_id"] != user["id"]:
            abort(404)
        data = json.loads(cert["details"])
        return render_template("certificate.html", cert=cert, data=data)

    # ── Polling APIs ────────────────────────────────────────────────────────
    @app.route("/api/donor/updates")
    @role_required("donor")
    def api_donor_updates():
        user = current_user()
        db = get_db()
        expire_stale_matches(db)
        profile = db.execute(
            "SELECT * FROM donor_profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
        pending = get_pending_match(db, user["id"])
        status = compute_donor_status(profile, pending_match=pending)
        matching_feed, other_feed = _build_donor_feed(db, profile["blood_group"])
        active_reqs, past_reqs = _build_donor_requests(db, user["id"])
        city_room = city_room_slug(user["city"])
        return jsonify(
            {
                "status": status,
                "active_count": len(active_reqs),
                "requests_html": render_template(
                    "_partials/donor_requests.html", active_reqs=active_reqs
                ),
                "feed_html": render_template(
                    "_partials/feed_cards.html",
                    matching_feed=matching_feed,
                    other_feed=other_feed,
                    city_room=city_room,
                    status=status,
                ),
            }
        )

    @app.route("/api/org/donors")
    @role_required("org")
    def api_org_donors():
        user = current_user()
        db = get_db()
        blood_group = request.args.get("blood_group", "O-").strip().upper()
        show_inactive = request.args.get("show_inactive") == "1"
        donors = _search_donors_for_org(db, user["area"], blood_group, show_inactive)
        return jsonify(
            {
                "blood_group": blood_group,
                "count": len(donors),
                "html": render_template(
                    "_partials/donor_results.html",
                    donors=donors,
                    search_group=blood_group,
                ),
            }
        )

    @app.route("/api/org/updates")
    @role_required("org")
    def api_org_updates():
        user = current_user()
        db = get_db()
        org_requests = _build_org_requests(db, user["id"])
        return jsonify(
            {
                "requests_html": render_template(
                    "_partials/org_requests.html", org_requests=org_requests
                ),
            }
        )

    @app.route("/api/community/messages")
    @login_required
    def api_community_messages():
        user = current_user()
        db = get_db()
        room = request.args.get("room", "").strip() or city_room_slug(user["city"])
        if not _authorized_room(user, room):
            return jsonify({"error": "Forbidden"}), 403
        after_id = request.args.get("after_id", 0, type=int)
        msgs = _load_room_messages(db, room, after_id=after_id)
        donor_status, donor_blood_group, donor_compat = _donor_offer_context(db, user)
        last_id = msgs[-1]["id"] if msgs else after_id
        return jsonify(
            {
                "last_id": last_id,
                "count": len(msgs),
                "html": render_template(
                    "_partials/messages.html",
                    messages=msgs,
                    donor_status=donor_status,
                    donor_blood_group=donor_blood_group,
                    donor_compat=donor_compat,
                ),
            }
        )

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("error.html", code=403, title="Access denied", message=str(e.description or "Please reload the page and try again.")), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template("error.html", code=404, title="Page not found", message="We could not find that page."), 404

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=config.DEBUG, host="0.0.0.0", port=5000)

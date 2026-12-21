"""Domain rules for LifeLink:
- Blood compatibility (red cell donation)
- Stage 1 Active Status engine (always recomputed live)
- Stage 2 safety question generation (AI with deterministic static fallback)
- Stage 2 pass/fail evaluation (strictly deterministic, never AI)
- Match hold expiry sweep
- Milestones, celebrations, impact message, and daily thought
"""

import json
import re
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone
import config


def utc_now():
    return datetime.now(timezone.utc)


def now_iso():
    return utc_now().isoformat(timespec="seconds")


def today_date():
    return date.today()


def parse_iso_date(val):
    if not val:
        return None
    val = str(val).strip()
    if len(val) >= 10:
        val = val[:10]
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


def parse_iso_datetime(val):
    if not val:
        return None
    s = str(val).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def format_short_date(d):
    if not d:
        return ""
    if isinstance(d, str):
        d = parse_iso_date(d)
    if not d:
        return ""
    return d.strftime("%d %b %Y")


def format_day_month(d):
    if not d:
        return ""
    if isinstance(d, str):
        d = parse_iso_date(d)
    if not d:
        return ""
    return d.strftime("%d %b")


def time_ago(iso_str, now=None):
    dt = parse_iso_datetime(iso_str)
    if not dt:
        return ""
    now = now or utc_now()
    seconds = max(0, int((now - dt).total_seconds()))
    if seconds < 60:
        return "Just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    if days == 1:
        return "Yesterday"
    if days < 7:
        return f"{days}d ago"
    return dt.strftime("%d %b")


def city_room_slug(city):
    slug = re.sub(r"[^a-z0-9]+", "-", (city or config.DEFAULT_CITY).strip().lower()).strip("-")
    return f"city:{slug or 'default'}"


def dm_room_name(user_a, user_b):
    lo, hi = sorted([int(user_a), int(user_b)])
    return f"dm:{lo}:{hi}"


def compatible_recipients(donor_group):
    return list(config.CAN_DONATE_TO.get(donor_group, []))


def compatible_donor_groups(needed_group):
    return [g for g, recips in config.CAN_DONATE_TO.items() if needed_group in recips]


def parse_conditions(raw_conditions):
    if isinstance(raw_conditions, list):
        return [str(c) for c in raw_conditions if c]
    if not raw_conditions:
        return []
    try:
        data = json.loads(raw_conditions)
        return [str(c) for c in data if c] if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def compute_donor_status(
    profile,
    pending_match=None,
    reference_date=None,
    reference_dt=None,
):
    """Recalculate Stage 1 Active status strictly from current rules and DB state.

    Returns a dict:
        active (bool)
        code ('active' | 'pending_match' | 'paused' | 'blocked_condition' | 'cooldown')
        label ('Active' | 'Not active')
        short_tag ('Active' | 'Not active: donation pending' | 'Not active until ...' | ...)
        reason (str)
        ready_again_date (str YYYY-MM-DD or '')
        ready_again_display (str e.g. '12 Mar 2027' or '')
        days_remaining (int or None)
        is_visible (bool)
    """
    today = reference_date or today_date()
    now = reference_dt or utc_now()
    is_visible = bool(profile["is_visible"]) if profile and "is_visible" in profile.keys() else True

    # 1. Pending accepted match takes highest priority
    if pending_match:
        expires_at = parse_iso_datetime(pending_match["expires_at"])
        if expires_at is None or expires_at > now:
            hold_until = ""
            if expires_at:
                local_exp = expires_at.astimezone()
                hold_until = local_exp.strftime("%d %b, %H:%M")
            return {
                "active": False,
                "code": "pending_match",
                "label": "Not active",
                "short_tag": "Not active: donation pending",
                "reason": (
                    "Donation pending — you accepted a match."
                    + (f" Hold expires {hold_until}." if hold_until else "")
                ),
                "ready_again_date": "",
                "ready_again_display": hold_until or "After match ends",
                "days_remaining": None,
                "is_visible": is_visible,
            }

    # 2. Donor toggled off "I feel well today"
    if not bool(profile["feels_well"]):
        return {
            "active": False,
            "code": "paused",
            "label": "Not active",
            "short_tag": "Not active: paused today",
            "reason": "You marked that you are not feeling well today. Switch it back on when ready.",
            "ready_again_date": "",
            "ready_again_display": "When you feel well",
            "days_remaining": None,
            "is_visible": is_visible,
        }

    # 3. Blocking medical conditions & extra wait days from config
    conditions = parse_conditions(profile["conditions"])
    extra_wait = 0
    extra_reasons = []
    for cond_key in conditions:
        rule = config.CONDITION_RULES.get(cond_key)
        if not rule:
            continue
        if rule.get("blocked"):
            return {
                "active": False,
                "code": "blocked_condition",
                "label": "Not active",
                "short_tag": f"Not active: {rule['label']}",
                "reason": rule["reason"],
                "ready_again_date": "",
                "ready_again_display": "After medical clearance",
                "days_remaining": None,
                "is_visible": is_visible,
            }
        if rule.get("extra_wait_days"):
            days = int(rule["extra_wait_days"])
            if days > extra_wait:
                extra_wait = days
            extra_reasons.append(rule["label"])

    # 4. Donation recovery gap (default 90 days + any extra wait days)
    last_don_str = profile["last_donation"] or ""
    last_don = parse_iso_date(last_don_str)
    if last_don:
        required_gap = config.DEFAULT_GAP_DAYS + extra_wait
        ready_date = last_don + timedelta(days=required_gap)
        if ready_date > today:
            days_left = (ready_date - today).days
            day_word = "day" if days_left == 1 else "days"
            reason = f"Recovery gap after your last donation on {format_short_date(last_don)} (ready in {days_left} {day_word})."
            if extra_reasons:
                reason += f" Includes extended guideline for {', '.join(extra_reasons)}."
            return {
                "active": False,
                "code": "cooldown",
                "label": "Not active",
                "short_tag": f"Not active until {format_day_month(ready_date)}",
                "reason": reason,
                "ready_again_date": ready_date.isoformat(),
                "ready_again_display": format_short_date(ready_date),
                "days_remaining": days_left,
                "is_visible": is_visible,
            }

    # All checks pass!
    note = "Ready to donate today"
    if extra_reasons:
        note += f" (confirm {', '.join(extra_reasons).lower()} at centre)"
    return {
        "active": True,
        "code": "active",
        "label": "Active",
        "short_tag": "Active",
        "reason": note,
        "ready_again_date": today.isoformat(),
        "ready_again_display": "Ready now",
        "days_remaining": 0,
        "is_visible": is_visible,
    }


def expire_stale_matches(conn):
    """Release any Matched requests whose hold window (MATCH_HOLD_HOURS) has expired."""
    now_str = now_iso()
    conn.execute(
        """
        UPDATE donor_requests
        SET status = 'Unavailable',
            closed_reason = 'Match hold expired automatically after waiting window.'
        WHERE status = 'Matched' AND expires_at IS NOT NULL AND expires_at <= ?
        """,
        (now_str,),
    )


def get_pending_match(conn, donor_id):
    expire_stale_matches(conn)
    return conn.execute(
        """
        SELECT * FROM donor_requests
        WHERE donor_id = ? AND status = 'Matched'
        ORDER BY accepted_at DESC LIMIT 1
        """,
        (donor_id,),
    ).fetchone()


def get_donor_live_status(conn, donor_id, reference_date=None):
    expire_stale_matches(conn)
    profile = conn.execute(
        "SELECT * FROM donor_profiles WHERE user_id = ?",
        (donor_id,),
    ).fetchone()
    if not profile:
        return None
    pending = get_pending_match(conn, donor_id)
    return compute_donor_status(profile, pending_match=pending, reference_date=reference_date)


def _static_questions():
    return [
        {
            "key": t["key"],
            "question": t["fallback_question"],
            "helper": t["helper"],
        }
        for t in config.SAFETY_TOPICS
    ]


def _try_gemini_questions():
    api_key = config.GEMINI_API_KEY
    if not api_key:
        return None
    topics_list = "\n".join(
        f'- key="{t["key"]}": {t["topic"]}' for t in config.SAFETY_TOPICS
    )
    prompt = (
        "Write one calm, clear, plain-English yes/no screening question for a blood donor "
        "for each topic below. Do not add advice, fear, or medical diagnoses. "
        "Keep each question under 18 words. Return ONLY a JSON array of objects with "
        'keys "key" and "question" matching the exact keys listed.\n\n'
        f"{topics_list}"
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.0-flash:generateContent?key={api_key}"
    )
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=4) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
        return _merge_ai_questions(parsed)


def _try_openai_questions():
    api_key = config.OPENAI_API_KEY
    if not api_key:
        return None
    topics_list = "\n".join(
        f'- key="{t["key"]}": {t["topic"]}' for t in config.SAFETY_TOPICS
    )
    prompt = (
        "Write one calm, clear, plain-English yes/no screening question for a blood donor "
        "for each topic below. Keep each question under 18 words. Return ONLY a JSON array "
        'of objects with keys "key" and "question".\n\n'
        f"{topics_list}"
    )
    payload = json.dumps(
        {
            "model": "gpt-4o-mini",
            "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=4) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"].strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
        parsed = json.loads(text)
        return _merge_ai_questions(parsed)


def _merge_ai_questions(parsed):
    if not isinstance(parsed, list):
        return None
    by_key = {}
    for item in parsed:
        if isinstance(item, dict) and item.get("key") and item.get("question"):
            q = str(item["question"]).strip()
            if 8 <= len(q) <= 180:
                by_key[str(item["key"])] = q
    result = []
    for t in config.SAFETY_TOPICS:
        q_text = by_key.get(t["key"])
        if not q_text:
            return None
        result.append(
            {
                "key": t["key"],
                "question": q_text,
                "helper": t["helper"],
            }
        )
    return result


def generate_safety_questions():
    """Return (questions_list, source_label). Always succeeds with static fallback."""
    if config.GEMINI_API_KEY:
        try:
            q = _try_gemini_questions()
            if q:
                return q, "ai_gemini"
        except Exception:
            pass
    if config.OPENAI_API_KEY:
        try:
            q = _try_openai_questions()
            if q:
                return q, "ai_openai"
        except Exception:
            pass
    return _static_questions(), "static"


def evaluate_safety_answers(answers_by_key):
    """Deterministically evaluate Stage 2 answers using config.SAFETY_TOPICS.

    Returns (all_passed: bool, details: list[dict]).
    AI is NEVER used for pass/fail decisions.
    """
    all_passed = True
    details = []
    for t in config.SAFETY_TOPICS:
        key = t["key"]
        ans = str(answers_by_key.get(key, "")).strip().lower()
        passed = ans == t["expected_answer"]
        if not passed:
            all_passed = False
        details.append(
            {
                "key": key,
                "answer": ans,
                "expected": t["expected_answer"],
                "passed": passed,
            }
        )
    return all_passed, details


def compute_milestones(verified_count):
    """Return current level, next level, progress percent, and full ladder."""
    count = max(0, int(verified_count or 0))
    current = None
    next_level = None
    ladder = []

    for m in config.MILESTONES:
        unlocked = count >= m["threshold"]
        if unlocked:
            current = m
        elif next_level is None:
            next_level = m
        ladder.append({**m, "unlocked": unlocked})

    if next_level:
        prev_threshold = current["threshold"] if current else 0
        span = max(1, next_level["threshold"] - prev_threshold)
        progress_pct = min(100, int(((count - prev_threshold) / span) * 100))
        remaining = next_level["threshold"] - count
    else:
        progress_pct = 100
        remaining = 0

    return {
        "verified_count": count,
        "current": current,
        "next": next_level,
        "progress_pct": progress_pct,
        "remaining": remaining,
        "ladder": ladder,
    }


def daily_thought(reference_date=None):
    today = reference_date or today_date()
    idx = today.toordinal() % len(config.DAILY_THOUGHTS)
    return config.DAILY_THOUGHTS[idx]


def impact_message_for_donor(name, blood_group):
    first = (name or "Donor").strip().split()[0]
    return (
        f"Thank you, {first}. Your verified {blood_group} donation arrived at a moment "
        "when careful timing made all the difference. Because you kept your profile up to "
        "date and answered the safety check honestly, a care team could plan with calm certainty. "
        "No number captures the relief of a family waiting for good news—thank you for stepping forward."
    )


def get_celebrations(conn, user_row, profile_row, reference_date=None):
    """Check birthday, verified donation anniversaries, and 'Your year' summary."""
    today = reference_date or today_date()
    birthday_today = False
    dob = parse_iso_date(profile_row["dob"]) if profile_row else None
    if dob and dob.month == today.month and dob.day == today.day:
        birthday_today = True

    donated_rows = conn.execute(
        """
        SELECT donated_at FROM donor_requests
        WHERE donor_id = ? AND status = 'Donated' AND donated_at IS NOT NULL
        ORDER BY donated_at DESC
        """,
        (user_row["id"],),
    ).fetchall()

    anniversaries = []
    this_year_count = 0
    for row in donated_rows:
        dt = parse_iso_date(row["donated_at"])
        if not dt:
            continue
        if dt.year == today.year:
            this_year_count += 1
        if dt.month == today.month and dt.day == today.day and dt.year < today.year:
            years = today.year - dt.year
            anniversaries.append({"date": dt.isoformat(), "years": years})

    # Include any pre-existing seeded verified count from prior years in total
    tree_count = conn.execute(
        "SELECT COUNT(*) FROM certificates WHERE donor_id = ? AND cert_type = 'tree'",
        (user_row["id"],),
    ).fetchone()[0]

    year_trees = conn.execute(
        """
        SELECT COUNT(*) FROM certificates
        WHERE donor_id = ? AND cert_type = 'tree' AND substr(issued_at, 1, 4) = ?
        """,
        (user_row["id"], str(today.year)),
    ).fetchone()[0]

    milestone_info = compute_milestones(profile_row["donations_count"] if profile_row else 0)

    return {
        "birthday_today": birthday_today,
        "dob_display": format_day_month(dob) if dob else "",
        "anniversaries": anniversaries,
        "year": today.year,
        "year_donations": this_year_count,
        "year_trees": year_trees,
        "total_trees": tree_count,
        "current_level": milestone_info["current"]["level"] if milestone_info["current"] else "Starter",
    }

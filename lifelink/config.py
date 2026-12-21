"""LifeLink configuration — rules, guidelines, copy, and app constants.

All medical/eligibility intervals and condition rules below are DEFAULT GUIDELINES
for hackathon demonstration purposes, NOT medical advice. Final eligibility is
always confirmed by the hospital at donation time.
"""

import os
from dotenv import load_dotenv

load_dotenv()

APP_NAME = "LifeLink"
TAGLINE = "The right donor at the right time"
TEAM_CREDIT = "Team Zenith (SRIET)"
DISCLAIMER_TEXT = (
    f"{APP_NAME} helps you connect. Final eligibility is confirmed by the hospital "
    "at the time of donation. This is not medical advice."
)
REWARDS_FOOTER_NOTE = (
    "All rewards are subject to verified donations and medical eligibility guidelines."
)

# Runtime settings
SECRET_KEY = os.getenv("SECRET_KEY", "dev-lifelink-secret-change-in-production")
DEBUG = os.getenv("DEBUG", "1") == "1"
DB_PATH = os.getenv("LIFELINK_DB", os.path.join(os.path.dirname(__file__), "lifelink.db"))

# Polling intervals (milliseconds) for client-side live updates
POLL_INTERVAL_MS = 4000

# Stage 1 — Default eligibility guidelines (not medical advice)
DEFAULT_GAP_DAYS = 90  # ~3 months between whole-blood donations
MATCH_HOLD_HOURS = int(os.getenv("MATCH_HOLD_HOURS", "24"))

# Condition -> rule (either {"blocked": True, "label": ..., "reason": ...}
# or {"extra_wait_days": int, "label": ..., "reason": ...})
CONDITION_RULES = {
    "heart_condition": {
        "blocked": True,
        "label": "Heart condition",
        "reason": "Heart condition requires direct medical clearance before donation.",
    },
    "regular_medication": {
        "blocked": True,
        "label": "Regular medication",
        "reason": "Current regular medication must be reviewed by a doctor before donating.",
    },
    "anemia": {
        "extra_wait_days": 60,
        "label": "Anemia / low iron",
        "reason": "Extended recovery period recommended for anemia or low iron.",
    },
    "diabetes": {
        "extra_wait_days": 30,
        "label": "Diabetes",
        "reason": "Extended waiting guideline applies; confirm stability at the centre.",
    },
}

# Blood groups and exact red-cell donation compatibility (donor -> recipients)
BLOOD_GROUPS = ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"]

CAN_DONATE_TO = {
    "O-": ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"],
    "O+": ["O+", "A+", "B+", "AB+"],
    "A-": ["A-", "A+", "AB-", "AB+"],
    "A+": ["A+", "AB+"],
    "B-": ["B-", "B+", "AB-", "AB+"],
    "B+": ["B+", "AB+"],
    "AB-": ["AB-", "AB+"],
    "AB+": ["AB+"],
}

# Urgency levels in priority order
URGENCY_LEVELS = ["Critical", "Urgent", "Planned"]
ORG_TYPES = ["Hospital", "Blood bank", "NGO", "Camp organizer"]

# Stage 2 — Safety question topics & deterministic pass rules
# The AI model (if configured) only rephrases the wording; it NEVER decides pass/fail.
SAFETY_TOPICS = [
    {
        "key": "medication",
        "topic": "Taken any medication recently or today (including painkillers, antibiotics, or prescription drugs)",
        "expected_answer": "no",
        "fallback_question": "Have you taken any medication recently or today?",
        "helper": "Answer Yes if you took any prescription or over-the-counter medicine in the past 7 days.",
    },
    {
        "key": "alcohol_24h",
        "topic": "Consumed alcohol in the last 24 hours",
        "expected_answer": "no",
        "fallback_question": "Have you consumed alcohol in the last 24 hours?",
        "helper": "Please avoid donating within 24 hours of drinking alcohol.",
    },
    {
        "key": "feeling_fit",
        "topic": "Feeling well, rested, and fit to give blood today",
        "expected_answer": "yes",
        "fallback_question": "Are you feeling fit and well enough to donate blood today?",
        "helper": "Check how you feel right now—no dizziness, weakness, or discomfort.",
    },
    {
        "key": "infection_2w",
        "topic": "Had fever, cold, cough, or any infection in the last 2 weeks",
        "expected_answer": "no",
        "fallback_question": "Have you had a fever, cold, or infection in the last 2 weeks?",
        "helper": "Even mild infections need a short recovery gap before donating.",
    },
    {
        "key": "tattoo_surgery_6m",
        "topic": "Had a tattoo, body piercing, or surgery in the last 6 months",
        "expected_answer": "no",
        "fallback_question": "Have you had a tattoo, piercing, or surgery in the last 6 months?",
        "helper": "Standard safety guideline after skin-breaking procedures.",
    },
    {
        "key": "sleep_ok",
        "topic": "Had at least 6 hours of sleep last night and eaten a proper meal recently",
        "expected_answer": "yes",
        "fallback_question": "Did you get at least 6 hours of sleep last night?",
        "helper": "Good rest helps prevent lightheadedness after donation.",
    },
]

# AI question generation settings (optional — falls back cleanly to static text)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()

# Rewards — Milestones (thresholds based on verified donations only)
MILESTONES = [
    {
        "level": "Hero",
        "threshold": 1,
        "summary": "Completed your first verified blood donation.",
    },
    {
        "level": "Guardian",
        "threshold": 3,
        "summary": "Three verified donations—steady, dependable support for patients.",
    },
    {
        "level": "Champion",
        "threshold": 5,
        "summary": "Five verified donations—a quiet pillar of care for your community.",
    },
    {
        "level": "Legend",
        "threshold": 10,
        "summary": "Ten verified donations—years of turning up when people needed help most.",
    },
]

# Rewards — Green Legacy demo tree pledge options (no real partner yet)
DEMO_TREES = [
    {"species": "Neem (Azadirachta indica)", "location": "Coimbatore Green Belt (Demo Site A)"},
    {"species": "Pongamia (Millettia pinnata)", "location": "Nilgiris Foothills Buffer (Demo Site B)"},
    {"species": "Banyan (Ficus benghalensis)", "location": "Kovai Lakefront Reserve (Demo Site C)"},
    {"species": "Tamarind (Tamarindus indica)", "location": "Palladam Rural Corridor (Demo Site D)"},
    {"species": "Peepal (Ficus religiosa)", "location": "Sulur Community Grove (Demo Site E)"},
    {"species": "Indian Gooseberry (Amla)", "location": "Pollachi Watershed Zone (Demo Site F)"},
]

# Original daily motivational lines (18 lines, warm & sincere, unattributed)
DAILY_THOUGHTS = [
    "Being ready when someone calls is one of the quietest kinds of kindness.",
    "A single hour of your morning can give a family weeks of relief.",
    "Good timing matters just as much as a matching blood group.",
    "Honesty about not being ready today protects both you and the patient.",
    "Rest well, drink water, and take care of yourself—you matter here too.",
    "Small, steady habits keep a whole community prepared for hard days.",
    "The calmest help often comes from people who simply planned ahead.",
    "You do not need to know a patient's name to make their day lighter.",
    "Every pause between donations is part of caring responsibly.",
    "Saying yes when you are well—and no when you are not—is real commitment.",
    "Health emergencies feel smaller when neighbours look out for one another.",
    "Strength is knowing when to step forward and when to recover.",
    "Care takes many forms; showing up prepared is one of the simplest.",
    "Behind every urgent message is a family hoping someone nearby is ready.",
    "Consistency builds trust far more than a single dramatic gesture.",
    "Thank you for keeping your details current—it spares everyone precious time.",
    "When you donate safely, you leave room to help again another season.",
    "Quiet reliability is how communities carry each other through difficult nights.",
]

# Cities / areas used for demo defaults
DEFAULT_CITY = "Coimbatore"
DEMO_AREAS = ["RS Puram", "Gandhipuram", "Peelamedu"]

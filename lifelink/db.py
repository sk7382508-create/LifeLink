"""SQLite database connection, schema initialization, and transaction helpers.

One SQLite file on disk (config.DB_PATH) is the single source of truth shared by
all users and roles. WAL mode and foreign keys are enabled per connection.
"""

import sqlite3
from contextlib import contextmanager
from flask import g
import config


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL CHECK (role IN ('donor', 'org')),
    name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    email TEXT DEFAULT '',
    city TEXT NOT NULL,
    area TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS donor_profiles (
    user_id INTEGER PRIMARY KEY,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('O-', 'O+', 'A-', 'A+', 'B-', 'B+', 'AB-', 'AB+')),
    gender TEXT DEFAULT '',
    dob TEXT DEFAULT '',
    conditions TEXT NOT NULL DEFAULT '[]',
    other_condition TEXT DEFAULT '',
    last_donation TEXT DEFAULT '',
    feels_well INTEGER NOT NULL DEFAULT 1,
    is_visible INTEGER NOT NULL DEFAULT 1,
    donations_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS organizations (
    user_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    org_type TEXT NOT NULL,
    licence_no TEXT NOT NULL,
    address TEXT NOT NULL,
    area TEXT NOT NULL,
    city TEXT NOT NULL,
    pincode TEXT NOT NULL,
    contact_person TEXT NOT NULL,
    designation TEXT NOT NULL,
    phone TEXT NOT NULL,
    emergency_phone TEXT NOT NULL,
    email TEXT NOT NULL,
    hours TEXT DEFAULT '',
    website TEXT DEFAULT '',
    about TEXT DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('O-', 'O+', 'A-', 'A+', 'B-', 'B+', 'AB-', 'AB+')),
    units INTEGER NOT NULL DEFAULT 1,
    urgency TEXT NOT NULL CHECK (urgency IN ('Critical', 'Urgent', 'Planned')),
    place TEXT NOT NULL,
    area TEXT NOT NULL,
    city TEXT NOT NULL,
    needed_by TEXT DEFAULT '',
    note TEXT DEFAULT '',
    contact_phone TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Closed')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (org_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS donor_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_id INTEGER,
    org_id INTEGER NOT NULL,
    donor_id INTEGER NOT NULL,
    needed_blood_group TEXT DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('Sent', 'Answering', 'Matched', 'Unavailable', 'Declined', 'Donated')),
    question_source TEXT DEFAULT 'static',
    questions_json TEXT DEFAULT '[]',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    accepted_at TEXT,
    expires_at TEXT,
    donated_at TEXT,
    closed_reason TEXT DEFAULT '',
    FOREIGN KEY (announcement_id) REFERENCES announcements (id) ON DELETE SET NULL,
    FOREIGN KEY (org_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (donor_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS screening_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_request_id INTEGER NOT NULL,
    question_key TEXT NOT NULL,
    question_text TEXT NOT NULL,
    answer TEXT NOT NULL CHECK (answer IN ('yes', 'no')),
    passed INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (donor_request_id) REFERENCES donor_requests (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room TEXT NOT NULL,
    sender_id INTEGER NOT NULL,
    recipient_id INTEGER,
    body TEXT NOT NULL DEFAULT '',
    shared_announcement_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_id) REFERENCES users (id) ON DELETE SET NULL,
    FOREIGN KEY (shared_announcement_id) REFERENCES announcements (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    contact_user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, contact_user_id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (contact_user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS certificates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    cert_type TEXT NOT NULL CHECK (cert_type IN ('tree', 'milestone', 'anniversary', 'yearly')),
    title TEXT NOT NULL,
    details TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 0,
    issued_at TEXT NOT NULL,
    donor_request_id INTEGER,
    FOREIGN KEY (donor_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (donor_request_id) REFERENCES donor_requests (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS impact_stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 1,
    consent INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_announcements_created ON announcements (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_requests_donor ON donor_requests (donor_id, status);
CREATE INDEX IF NOT EXISTS idx_requests_org ON donor_requests (org_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_room ON messages (room, id);
CREATE INDEX IF NOT EXISTS idx_certificates_donor ON certificates (donor_id, cert_type);
"""


def connect_db(db_path=None):
    path = db_path or config.DB_PATH
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(db_path=None):
    conn = connect_db(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
    finally:
        conn.close()


def get_db():
    if "db" not in g:
        g.db = connect_db()
    return g.db


def close_db(e=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@contextmanager
def transaction(conn):
    """Run atomic writes under BEGIN IMMEDIATE to prevent double-accept/request races."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

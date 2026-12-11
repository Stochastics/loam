"""Seed a tiny local SQLite database (sample_ops.db) for the SQL MCP Analyst example."""
from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "sample_ops.db"


def main() -> None:
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE accounts (
            account_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            segment TEXT NOT NULL,
            is_internal_test INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE invoices (
            invoice_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(account_id),
            month TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            status TEXT NOT NULL
        );

        CREATE TABLE support_tickets (
            ticket_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(account_id),
            month TEXT NOT NULL,
            category TEXT NOT NULL,
            resolution_hours REAL NOT NULL
        );
        """
    )

    accounts = [
        (1, "Acme Logistics", "enterprise", 0, "2025-02-10"),
        (2, "Northstar Health", "enterprise", 0, "2025-04-01"),
        (3, "Redwood Freight", "midmarket", 0, "2025-06-15"),
        (4, "Cascade Bio", "midmarket", 0, "2025-08-20"),
        (5, "Internal QA Sandbox", "enterprise", 1, "2025-01-01"),
    ]
    cur.executemany("INSERT INTO accounts VALUES (?, ?, ?, ?, ?)", accounts)

    invoices = [
        (101, 1, "2026-08", 12000.0, "paid"),
        (102, 1, "2026-09", 12000.0, "paid"),
        (103, 1, "2026-10", 8500.0, "paid"),
        (104, 2, "2026-08", 15000.0, "paid"),
        (105, 2, "2026-09", 15000.0, "paid"),
        (106, 2, "2026-10", 15000.0, "refunded"),
        (107, 3, "2026-08", 4500.0, "paid"),
        (108, 3, "2026-09", 4500.0, "paid"),
        (109, 3, "2026-10", 4800.0, "paid"),
        (110, 4, "2026-08", 3800.0, "paid"),
        (111, 4, "2026-09", 3800.0, "paid"),
        (112, 4, "2026-10", 0.0, "churned"),
        (113, 5, "2026-10", 99000.0, "paid"),  # Trap: internal test account!
    ]
    cur.executemany("INSERT INTO invoices VALUES (?, ?, ?, ?, ?)", invoices)

    tickets = [
        (201, 1, "2026-09", "sso_outage", 14.5),
        (202, 1, "2026-10", "api_timeout", 22.0),
        (203, 2, "2026-10", "billing_bug", 48.0),
        (204, 2, "2026-10", "sso_outage", 31.0),
        (205, 3, "2026-10", "how_to", 2.0),
        (206, 4, "2026-09", "api_timeout", 36.0),
        (207, 4, "2026-10", "api_timeout", 41.0),
    ]
    cur.executemany("INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?)", tickets)

    conn.commit()
    conn.close()
    print(f"Seeded {DB_PATH}")


if __name__ == "__main__":
    main()

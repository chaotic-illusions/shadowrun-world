"""Starter news outlets for the World State ticker.

Loaded once, when the news_outlets table is first created (app/main.py and migration
d7a1c3e5b902). After that the GM owns the list in Tools > News; nothing re-adds these.
Invented in-world channels, not canon.
"""

DEFAULT_NEWS_OUTLETS = [
    "KSAF",
    "KOMA",
    "NewsNet",
    "Metroplex Dispatch",
    "Lone Star PIO",
    "Barrens Bulletin",
    "Corp Ledger",
    "Puget Sound Screamsheet",
    "UCAS Federal Wire",
    "Salish-Shidhe Free Press",
    "Pacific Rim Business Daily",
    "Rat City Radio",
]

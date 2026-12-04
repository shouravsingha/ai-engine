"""
News Calendar & Blackout Manager — Module 1.3
Manages high-impact news event blackout windows.
Sources:
  1. Manual config list in config.yaml (always works, no network needed)
  2. Future: Optional Forex Factory / Investing.com calendar API

Blackout rule: No new trades within [blackout_before] minutes before
and [blackout_after] minutes after a high-impact event.
"""

from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
import time
import requests

from app.config import cfg


class NewsCalendar:
    def __init__(self):
        self.events: List[datetime] = []
        self._last_fetch_ts: float = 0.0
        self._load_events_from_config()

    def _load_events_from_config(self):
        """Loads high-impact events from config.yaml."""
        self.events = []
        for evt_str in cfg.news.high_impact_events:
            try:
                # Support formats: "YYYY-MM-DD HH:MM" or "YYYY-MM-DDTHH:MM"
                evt_str_clean = evt_str.strip().replace("T", " ")
                dt = datetime.strptime(evt_str_clean, "%Y-%m-%d %H:%M")
                self.events.append(dt.replace(tzinfo=timezone.utc))
            except (ValueError, AttributeError):
                continue

    def fetch_forexfactory_events(self, currencies=("USD",), impact=("High",)) -> int:
        """Fetches weekly economic calendar JSON and merges High-Impact USD events."""
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        added = 0
        try:
            resp = requests.get(url, timeout=5)
            if resp.status_code != 200:
                return 0
            items = resp.json()
            if not isinstance(items, list):
                return 0
            existing = set(self.events)
            for item in items:
                if str(item.get("country", "")).upper() not in currencies:
                    continue
                if str(item.get("impact", "")).capitalize() not in impact:
                    continue
                date_str = str(item.get("date", "")).strip()
                if not date_str:
                    continue
                try:
                    dt = datetime.fromisoformat(date_str)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    else:
                        dt = dt.astimezone(timezone.utc)
                    if dt not in existing:
                        self.events.append(dt)
                        existing.add(dt)
                        added += 1
                except ValueError:
                    continue
            self._last_fetch_ts = time.time()
        except Exception:
            pass
        return added

    def maybe_refresh_feed(self):
        """Refreshes Forex Factory events if enabled and cache expired."""
        if not getattr(cfg.news, "auto_fetch_forexfactory", False):
            return
        refresh_sec = getattr(cfg.news, "refresh_interval_hours", 6) * 3600.0
        if (time.time() - self._last_fetch_ts) >= refresh_sec:
            self.fetch_forexfactory_events()

    def add_event(self, dt_utc: datetime):
        """Manually adds a high-impact event time (UTC)."""
        if dt_utc.tzinfo is None:
            dt_utc = dt_utc.replace(tzinfo=timezone.utc)
        self.events.append(dt_utc)

    def reload_config(self):
        """Reloads events from config (call after config.yaml changes)."""
        self._load_events_from_config()

    def is_in_blackout(self, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
        """
        Checks if the current time falls within any news blackout window.

        Returns:
            {
                "blackout": bool,
                "event": Optional[datetime],
                "reason": str,
                "minutes_until_clear": Optional[int]
            }
        """
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        if now_utc is None:
            self.maybe_refresh_feed()

        before_td = timedelta(minutes=cfg.news.blackout_before_minutes)
        after_td = timedelta(minutes=cfg.news.blackout_after_minutes)

        for evt in self.events:
            window_start = evt - before_td
            window_end = evt + after_td

            if window_start <= now <= window_end:
                minutes_until_clear = int((window_end - now).total_seconds() / 60) + 1
                return {
                    "blackout": True,
                    "event": evt,
                    "reason": f"High-impact news at {evt.strftime('%Y-%m-%d %H:%M')} UTC. "
                              f"Blackout window: {cfg.news.blackout_before_minutes}min before / "
                              f"{cfg.news.blackout_after_minutes}min after.",
                    "minutes_until_clear": minutes_until_clear,
                }

        return {
            "blackout": False,
            "event": None,
            "reason": "No high-impact news blackout active.",
            "minutes_until_clear": None,
        }

    def get_upcoming_events(self, hours_ahead: int = 24) -> List[Dict[str, Any]]:
        """Returns events within the next N hours."""
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(hours=hours_ahead)
        upcoming = []
        for evt in sorted(self.events):
            if now <= evt <= cutoff:
                mins_away = int((evt - now).total_seconds() / 60)
                upcoming.append({
                    "time_utc": evt.strftime("%Y-%m-%d %H:%M"),
                    "minutes_away": mins_away,
                    "in_blackout": mins_away <= cfg.news.blackout_before_minutes,
                })
        return upcoming

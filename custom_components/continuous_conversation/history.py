"""Opt-in text history from Vietnamese Assist debug events, independent of routing."""

import asyncio
from datetime import timedelta

import voluptuous as vol
from homeassistant.components.assist_pipeline import pipeline
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

LIMIT = 200


def summarize(name, run):
    """Extract only text and status, never audio, context or target metadata."""
    raw = command = reply = code = ""
    completed = False
    for event in run.events:
        data = event.data or {}
        if event.type == "stt-end":
            raw = data["stt_output"]["text"]
        elif event.type == "intent-start":
            command = data["intent_input"]
        elif event.type == "intent-end":
            completed = True
            response = data["intent_output"]["response"]
            speech = response.get("speech") or {}
            reply = (speech.get("plain") or speech.get("ssml") or {}).get("speech", "")
            if response.get("response_type") == "error":
                code = (response.get("data") or {}).get("code") or "unknown"
        elif event.type == "error" and not completed:
            code = data.get("code") or "unknown"
            completed = True
    if not completed or not (raw or command or code.startswith("stt-")):
        return None
    return {
        "time": run.timestamp,
        "pipeline": name,
        "stt": raw[:2048],
        "intent": command[:2048],
        "reply": reply[:4096],
        "error": code,
    }


class History:
    """Read the short-lived run buffer without intercepting or delaying commands."""

    def __init__(self, hass: HomeAssistant, entry_id: str):
        self.hass = hass
        self.store = Store(hass, 1, f"{DOMAIN}.{entry_id}.history", private=True)
        self.rows = []
        self.seen = set()
        self.lock = asyncio.Lock()
        self.cancel = None

    async def start(self):
        self.rows = await self.store.async_load() or []
        self.since = dt_util.utcnow().isoformat()
        self.cancel = async_track_time_interval(
            self.hass, self.collect, timedelta(seconds=5)
        )
        async_register_admin_service(
            self.hass,
            DOMAIN,
            "get_history",
            self.read,
            vol.Schema(
                {
                    vol.Optional("errors_only", default=False): bool,
                    vol.Optional("limit", default=30): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=LIMIT)
                    ),
                }
            ),
            supports_response=SupportsResponse.ONLY,
        )
        async_register_admin_service(self.hass, DOMAIN, "clear_history", self.clear)

    async def collect(self, now=None):
        async with self.lock:
            debug = self.hass.data[pipeline.KEY_ASSIST_PIPELINE].pipeline_debug
            current = set()
            added = []
            for item in pipeline.async_get_pipelines(self.hass):
                if item.language.split("-")[0] != "vi":
                    continue
                for key, run in debug.get(item.id, {}).items():
                    current.add(key)
                    if key in self.seen or run.timestamp < self.since:
                        continue
                    if row := summarize(item.name, run):
                        self.seen.add(key)
                        added.append(row)
            self.seen.intersection_update(current)
            if added:
                self.rows = sorted(
                    added + self.rows, key=lambda row: row["time"], reverse=True
                )[:LIMIT]
                await self.store.async_save(self.rows)

    async def read(self, call: ServiceCall):
        await self.collect()
        rows = [
            row.copy()
            for row in self.rows
            if row["error"] or not call.data["errors_only"]
        ]
        for row in rows:
            row["time"] = dt_util.as_local(
                dt_util.parse_datetime(row["time"])
            ).isoformat(timespec="seconds")
        return {"history": rows[: call.data["limit"]]}

    async def clear(self, call: ServiceCall):
        async with self.lock:
            self.since = dt_util.utcnow().isoformat()
            self.rows = []
            await self.store.async_remove()

    def unregister(self):
        if self.cancel is None:
            return
        self.cancel()
        self.cancel = None
        for service in ("get_history", "clear_history"):
            self.hass.services.async_remove(DOMAIN, service)

    async def stop(self):
        self.unregister()
        await self.collect()

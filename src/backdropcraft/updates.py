"""Read public BackdropCraft releases. No installer execution or access to job data."""

import hashlib
import json
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from http.client import HTTPException

from packaging.version import Version

from . import __version__
from .storage import Store

PROJECT = "pengd215/BackdropCraft"
RELEASES = f"https://github.com/{PROJECT}/releases"
API = f"https://api.github.com/repos/{PROJECT}/releases?per_page=100"
FEED = RELEASES + ".atom"
TAG = r"^v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:[.-]?(?:dev|a|b|alpha|beta|rc)\.?[0-9]{1,6})?$"
MAX_BYTES = 2 * 1024 * 1024
NETWORK_ERRORS = (OSError, HTTPException, ValueError, TypeError, RecursionError, ET.ParseError)


def _read(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "BackdropCraft-UpdateCheck"})
    with urllib.request.urlopen(request, timeout=8) as response:
        data = response.read(MAX_BYTES + 1)
        if response.geturl() != url or len(data) > MAX_BYTES:
            raise ValueError("Unexpected release response")
        return data


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "li", "h1", "h2", "h3", "pre"}:
            self.parts.append("\n")
        if tag == "h2":
            self.parts.append("## ")


def _feed(data: bytes) -> list[dict]:
    root = ET.fromstring(data)
    if root.tag != "{http://www.w3.org/2005/Atom}feed":
        raise ValueError("Unexpected feed")
    entries = []
    for entry in root.findall("{*}entry")[:100]:
        link = entry.find("{*}link")
        if link is None or not link.get("href", "").startswith(RELEASES + "/tag/"):
            continue
        parser = _Text()
        parser.feed(entry.findtext("{*}content") or "")
        parser.close()
        entries.append(
            {
                "tag_name": link.get("href").removeprefix(RELEASES + "/tag/"),
                "published_at": entry.findtext("{*}updated"),
                "body": "".join(parser.parts),
            }
        )
    return entries


def _installer(release: dict, tag: str, version: Version):
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    files = {}
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("state") != "uploaded":
            continue
        name = asset.get("name")
        size = asset.get("size")
        if not isinstance(name, str) or type(size) is not int or size <= 0:
            continue
        if asset.get("browser_download_url") == f"{RELEASES}/download/{tag}/{name}":
            files[name] = size
    for suffix in ("", "-Full"):
        name = f"BackdropCraft-Setup-{version}-x64{suffix}.exe"
        if name in files and name + ".sha256" in files:
            return {"name": name, "size": files[name]}
    return None


def _parse(items: list, source: str) -> list[dict]:
    if not isinstance(items, list):
        raise TypeError("Expected release list")
    results = {}
    for item in items[:100]:
        if not isinstance(item, dict):
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str) or not re.fullmatch(TAG, tag):
            continue
        version = Version(tag)
        channel = "unknown"
        if source == "api":
            if item.get("draft") is not False or type(item.get("prerelease")) is not bool:
                continue
            channel = "preview" if version.is_prerelease or item["prerelease"] else "stable"
        date = item.get("published_at")
        body = item.get("body")
        results.setdefault(
            version,
            {
                "tag": tag,
                "channel": channel,
                "date": date[:10] if isinstance(date, str) else "",
                "notes": body[:12000].strip() if isinstance(body, str) else "",
                "installer": _installer(item, tag, version) if source == "api" else None,
            },
        )
    if items and not results:
        raise ValueError("No recognized releases")
    return [results[v] for v in sorted(results, reverse=True)]


def _fetch():
    try:
        data = json.loads(_read(API))
        return "api", _parse(data, "api")
    except NETWORK_ERRORS:
        # Atom does not distinguish stable and prerelease or describe assets.
        return "feed", _parse(_feed(_read(FEED)), "feed")


class Updates:
    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.Lock()
        self.completed = 0.0

    def _get(self, key, default):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT value FROM application_metadata WHERE key=?", (key,)
            ).fetchone()
            return json.loads(row["value"]) if row else default

    def preferences(self):
        return self._get("update_preferences", {"automatic": False, "skipped": None})

    def save(self, payload, scope):
        encoded = json.dumps(payload, sort_keys=True)
        fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            replay = self.store.replay(db, scope, fingerprint)
            if replay:
                return replay
            db.execute(
                "INSERT OR REPLACE INTO application_metadata VALUES ('update_preferences', ?)",
                (encoded,),
            )
            db.execute(
                "INSERT INTO idempotency VALUES (?, ?, 200, ?)", (scope, fingerprint, encoded)
            )
            return 200, payload, False

    def snapshot(self):
        cache = self._get("update_cache", {})
        current = Version(__version__)
        items = cache.get("items", [])
        return {
            "current": __version__,
            "preferences": self.preferences(),
            "source": cache.get("source"),
            "offline": cache.get("offline", False),
            "checked_at": cache.get("success"),
            "latest": next((r["tag"] for r in items if r["channel"] == "stable"), None),
            "recent": items[0]["tag"] if items else None,
            "releases": [r for r in items if Version(r["tag"]) > current],
        }

    def download_target(self, tag: str) -> dict | None:
        """Return a cached, newer release installer that may be downloaded in-app."""
        if not isinstance(tag, str) or not re.fullmatch(TAG, tag):
            return None
        try:
            version = Version(tag)
        except ValueError:
            return None
        if version <= Version(__version__):
            return None
        cache = self._get("update_cache", {})
        items = cache.get("items", []) if isinstance(cache, dict) else []
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict) or item.get("tag") != tag:
                continue
            installer = item.get("installer")
            if not isinstance(installer, dict):
                return None
            name = installer.get("name")
            size = installer.get("size")
            if not isinstance(name, str) or type(size) is not int:
                return None
            if size <= 0 or size > 1024 * 1024 * 1024:
                return None
            expected_names = {
                f"BackdropCraft-Setup-{version}-x64{suffix}.exe" for suffix in ("", "-Full")
            }
            if name not in expected_names:
                return None
            url = f"{RELEASES}/download/{tag}/{name}"
            return {
                "tag": tag,
                "name": name,
                "size": size,
                "url": url,
                "checksum_url": url + ".sha256",
            }
        return None

    def check(self, automatic: bool):
        # Serialize refreshes without holding a database transaction during network I/O.
        started = time.monotonic()
        with self.lock:
            cache = self._get("update_cache", {})
            now = int(time.time())
            if automatic and not self.preferences()["automatic"]:
                return self.snapshot()
            if started < self.completed or (
                automatic and 0 <= now - cache.get("attempt", 0) < 86400
            ):
                return self.snapshot()
            cache["attempt"] = now
            try:
                source, items = _fetch()
                cache.update(source=source, items=items, success=now, offline=False)
            except NETWORK_ERRORS:
                cache["offline"] = True
            with self.store.connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO application_metadata VALUES ('update_cache', ?)",
                    (json.dumps(cache, ensure_ascii=False),),
                )
            self.completed = time.monotonic()
            return self.snapshot()

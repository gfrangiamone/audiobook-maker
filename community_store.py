"""JSON file persistence for community widgets (news, feedback).

Atomic write (tmp + rename), per-file lock, single backup .bak.
No SQLite — small datasets, simple deployment.

Riesporta `atomic_write_json` (ora in `fileio`, modulo foglia) per i
chiamanti storici; il codice nuovo importa direttamente da `fileio`.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any


_data_dir: Path | None = None
_stores: dict[str, "JsonStore"] = {}
_init_lock = threading.Lock()


# Il primitivo vive nella foglia fileio; qui resta l'alias per i chiamanti
# storici (`from community_store import atomic_write_json`).
from fileio import atomic_write_json, atomic_write_text  # noqa: E402,F401


def init(data_dir: str | os.PathLike) -> None:
    """Initialize the module pointing at the persistent data directory."""
    global _data_dir
    p = Path(data_dir)
    p.mkdir(parents=True, exist_ok=True)
    _data_dir = p


class JsonStore:
    """Append-mostly JSON store with id-keyed items list."""

    def __init__(self, filename: str, on_write=None):
        """`filename` e' relativo al data dir e puo' stare in una sottocartella.
        `on_write`, se dato, viene chiamato (sotto il lock dello store) dopo
        ogni scrittura, esclusa la creazione del file vuoto: deve solo
        segnalare, mai fare I/O lento. Un suo errore non ferma la scrittura."""
        if _data_dir is None:
            raise RuntimeError("community_store.init() must be called first")
        self.path = _data_dir / filename
        self.bak = _data_dir / (filename + ".bak")
        self._lock = threading.Lock()
        self._on_write = None
        if not self.path.exists():
            if not self._restore_from_bak():
                self._write_unlocked({"items": []})
        self._on_write = on_write

    def _restore_from_bak(self) -> bool:
        """File principale assente ma .bak leggibile: si riparte dal .bak.

        Incidente 03/12/2026: un SIGTERM fra lo spostamento del file sul .bak
        e la scrittura del nuovo lasciava lo store senza file; il boot dopo lo
        ricreava vuoto e `_pending_jobs.json` perdeva 36 job da recuperare."""
        if not self.bak.exists():
            return False
        try:
            with open(self.bak, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict):
            return False
        atomic_write_json(self.path, data, fsync=False, indent=2)
        print(f"[community_store] {self.path.name} assente: ripristinato dal .bak "
              f"({len(data.get('items', []))} elementi)", flush=True)
        return True

    def _read_unlocked(self) -> dict[str, Any]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            if self.bak.exists():
                try:
                    with open(self.bak, "r", encoding="utf-8") as f:
                        return json.load(f)
                except (OSError, json.JSONDecodeError):
                    pass
            return {"items": []}

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        # Backup per copia, non per spostamento: il file principale non deve
        # mai mancare, nemmeno per un istante (un kill in quella finestra
        # faceva ripartire lo store vuoto, vedi `_restore_from_bak`).
        if self.path.exists():
            try:
                atomic_write_text(self.bak, self.path.read_text(encoding="utf-8"),
                                  fsync=False)
            except (OSError, UnicodeDecodeError):
                pass
        # fsync=False: comportamento storico di questo store (dataset piccoli,
        # best-effort); il .bak sopra copre il recovery.
        atomic_write_json(self.path, data, fsync=False, indent=2)
        if self._on_write is not None:
            try:
                self._on_write()
            except Exception as e:      # noqa: BLE001
                print(f"[community_store] on_write fallito per {self.path.name}: {e}")

    def raw_bytes(self) -> bytes | None:
        """Il contenuto del file cosi' com'e' su disco, letto sotto il lock
        (nessuna scrittura a meta'). None se il file non si legge."""
        with self._lock:
            try:
                return self.path.read_bytes()
            except OSError:
                return None

    def all(self, include_archived: bool = False) -> list[dict]:
        with self._lock:
            data = self._read_unlocked()
        items = data.get("items", [])
        if not include_archived:
            items = [it for it in items if not it.get("archived")]
        return items

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            data = self._read_unlocked()
        for it in data.get("items", []):
            if it.get("id") == item_id:
                return it
        return None

    def add(self, item: dict) -> dict:
        item = dict(item)
        item.setdefault("id", secrets.token_hex(8))
        item.setdefault("created_at", int(time.time()))
        item.setdefault("archived", False)
        with self._lock:
            data = self._read_unlocked()
            data.setdefault("items", []).insert(0, item)
            self._write_unlocked(data)
        return item

    def update(self, item_id: str, patch: dict) -> dict | None:
        with self._lock:
            data = self._read_unlocked()
            for it in data.get("items", []):
                if it.get("id") == item_id:
                    it.update(patch)
                    self._write_unlocked(data)
                    return it
        return None

    def upsert(self, item: dict) -> dict:
        """Sostituisce i campi dell'item con lo stesso id, o lo aggiunge:
        un solo lock, nessuna finestra fra `get` e `add`/`update`."""
        item = dict(item)
        with self._lock:
            data = self._read_unlocked()
            for it in data.get("items", []):
                if it.get("id") == item.get("id"):
                    it.update(item)
                    self._write_unlocked(data)
                    return it
            item.setdefault("created_at", int(time.time()))
            item.setdefault("archived", False)
            data.setdefault("items", []).insert(0, item)
            self._write_unlocked(data)
            return item

    def modify(self, item_id: str, fn) -> dict | None:
        """Applica `fn(item)` all'item sotto il lock e persiste. None se l'id
        non esiste. Per gli incrementi (attempts += 1) che con get+update
        separati potevano perdersi fra due thread."""
        with self._lock:
            data = self._read_unlocked()
            for it in data.get("items", []):
                if it.get("id") == item_id:
                    fn(it)
                    self._write_unlocked(data)
                    return it
        return None

    def archive(self, item_id: str) -> bool:
        return self.update(item_id, {"archived": True}) is not None

    def unarchive(self, item_id: str) -> bool:
        return self.update(item_id, {"archived": False}) is not None

    def delete(self, item_id: str) -> bool:
        """Hard delete — for admin use only."""
        with self._lock:
            data = self._read_unlocked()
            items = data.get("items", [])
            new_items = [it for it in items if it.get("id") != item_id]
            if len(new_items) == len(items):
                return False
            data["items"] = new_items
            self._write_unlocked(data)
            return True


def news() -> JsonStore:
    with _init_lock:
        if "news" not in _stores:
            _stores["news"] = JsonStore("news.json")
        return _stores["news"]


def feedback() -> JsonStore:
    with _init_lock:
        if "feedback" not in _stores:
            _stores["feedback"] = JsonStore("feedback.json")
        return _stores["feedback"]

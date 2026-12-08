"""Modes: each has one system prompt and any number of documents, kept under data/."""

import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

DEFAULT_PROMPT = (
    "Help me answer clearly and confidently. Keep it short and natural, "
    "the way a person actually talks."
)
ID = re.compile(r"[0-9a-f]{12}")
MAX_NOTES_CHARS = 600_000  # roughly 150k tokens


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.modes_dir = self.root / "modes"
        self.docs_dir = self.root / "docs"
        self.settings = self.root / "settings.json"
        self.modes_dir.mkdir(parents=True, exist_ok=True)
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        if not list(self.modes_dir.glob("*.json")):
            self.create_mode("General", DEFAULT_PROMPT)

    @staticmethod
    def _write(path, text):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(10):
            try:
                tmp.replace(path)  # never leaves a half-written file behind
                return
            except PermissionError:  # Windows: a scanner briefly has the file open
                if attempt == 9:
                    raise
                time.sleep(0.05)

    def _mode_path(self, mode_id):
        if not ID.fullmatch(str(mode_id)):
            raise ValueError("Unknown mode.")
        return self.modes_dir / f"{mode_id}.json"

    def reset(self):
        """Delete every mode and note, leaving one empty default mode."""
        with self.lock:
            for path in self.modes_dir.glob("*.json"):
                path.unlink()
            shutil.rmtree(self.docs_dir, ignore_errors=True)
            self.docs_dir.mkdir(parents=True, exist_ok=True)
            self.settings.unlink(missing_ok=True)
            self.create_mode("General", DEFAULT_PROMPT)

    def mode(self, mode_id):
        path = self._mode_path(mode_id)
        with self.lock:
            if not path.exists():
                raise ValueError("Unknown mode.")
            return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, mode):
        self._write(self._mode_path(mode["id"]), json.dumps(mode, indent=2))

    def modes(self):
        with self.lock:
            found = [json.loads(p.read_text(encoding="utf-8")) for p in self.modes_dir.glob("*.json")]
        for mode in found:
            fitting = {d["id"] for d in self._fitting(mode)}
            for doc in mode["docs"]:
                doc["too_large"] = doc["enabled"] and doc["id"] not in fitting
        return sorted(found, key=lambda m: (m["order"], m["name"].lower()))

    @staticmethod
    def _fitting(mode):
        """Enabled documents that fit the size limit; whole documents only."""
        used = 0
        for doc in mode["docs"]:
            size = doc["chars"] + len(doc["name"]) + 40
            if doc["enabled"] and used + size <= MAX_NOTES_CHARS:
                used += size
                yield doc

    def active_id(self):
        with self.lock:
            try:
                chosen = json.loads(self.settings.read_text(encoding="utf-8"))["mode"]
                return self.mode(chosen)["id"]
            except (OSError, ValueError, KeyError):
                return self.modes()[0]["id"]

    def select(self, mode_id):
        with self.lock:
            self.mode(mode_id)
            self._write(self.settings, json.dumps({"mode": mode_id}))

    def create_mode(self, name, prompt=DEFAULT_PROMPT):
        with self.lock:
            order = max((m["order"] for m in self.modes()), default=0) + 1
            mode = {"id": secrets.token_hex(6), "order": order, "name": name.strip()[:80] or "New mode",
                    "prompt": prompt, "use_notes": True, "docs": []}
            self._save(mode)
            self.select(mode["id"])
            return mode

    def update_mode(self, mode_id, changes):
        with self.lock:
            mode = self.mode(mode_id)
            if "name" in changes:
                mode["name"] = str(changes["name"]).strip()[:80] or mode["name"]
            if "prompt" in changes:
                mode["prompt"] = str(changes["prompt"])[:50_000]
            if "use_notes" in changes:
                mode["use_notes"] = bool(changes["use_notes"])
            self._save(mode)

    def delete_mode(self, mode_id):
        with self.lock:
            self.mode(mode_id)
            if len(self.modes()) == 1:
                raise ValueError("Keep at least one mode.")
            self._mode_path(mode_id).unlink()
            shutil.rmtree(self.docs_dir / mode_id, ignore_errors=True)

    def _doc_path(self, mode_id, doc_id):
        mode = self.mode(mode_id)
        doc = next((d for d in mode["docs"] if d["id"] == doc_id), None)
        if doc is None:
            raise ValueError("Unknown document.")
        return mode, doc, self.docs_dir / mode_id / f"{doc_id}.txt"

    def add_doc(self, mode_id, name, text):
        with self.lock:
            mode = self.mode(mode_id)
            doc = {"id": secrets.token_hex(6), "name": name.strip()[:120] or "Note",
                   "enabled": True, "chars": len(text)}
            folder = self.docs_dir / mode_id
            folder.mkdir(exist_ok=True)
            self._write(folder / f"{doc['id']}.txt", text)
            mode["docs"].append(doc)
            self._save(mode)

    def read_doc(self, mode_id, doc_id):
        with self.lock:
            _, doc, path = self._doc_path(mode_id, doc_id)
            return {"name": doc["name"], "text": path.read_text(encoding="utf-8")}

    def update_doc(self, mode_id, doc_id, changes):
        with self.lock:
            mode, doc, path = self._doc_path(mode_id, doc_id)
            if "enabled" in changes:
                doc["enabled"] = bool(changes["enabled"])
            if "name" in changes:
                doc["name"] = str(changes["name"]).strip()[:120] or doc["name"]
            if "text" in changes:
                text = str(changes["text"])
                self._write(path, text)
                doc["chars"] = len(text)
            self._save(mode)

    def delete_doc(self, mode_id, doc_id):
        with self.lock:
            mode, doc, path = self._doc_path(mode_id, doc_id)
            mode["docs"].remove(doc)
            self._save(mode)
            path.unlink(missing_ok=True)

    def context(self, mode_id):
        """Return (system prompt, notes text) for a mode."""
        with self.lock:
            mode = self.mode(mode_id)
            parts = []
            if mode["use_notes"]:
                for doc in self._fitting(mode):
                    path = self.docs_dir / mode_id / f"{doc['id']}.txt"
                    if path.exists():
                        name = doc["name"].replace('"', "'")
                        parts.append(f'<document name="{name}">\n{path.read_text(encoding="utf-8")}\n</document>')
            return mode["prompt"], "\n\n".join(parts)

"""Chat history. Each chat keeps its transcript, the questions and answers, and its mode."""

import json
import secrets
import threading
import time
from pathlib import Path

from store import ID, Store


class Chats:
    def __init__(self, root):
        self.folder = Path(root) / "chats"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.current_file = Path(root) / "current_chat.txt"
        self.lock = threading.RLock()
        self.items = {}
        for path in self.folder.glob("*.json"):
            try:
                chat = json.loads(path.read_text(encoding="utf-8"))
                self.items[chat["id"]] = chat
            except (OSError, ValueError, KeyError):
                print(f"Skipping unreadable chat file: {path.name}")

    def _path(self, chat_id):
        if not ID.fullmatch(str(chat_id)):
            raise ValueError("Unknown chat.")
        return self.folder / f"{chat_id}.json"

    def _get(self, chat_id):
        if chat_id not in self.items:
            raise ValueError("Unknown chat.")
        return self.items[chat_id]

    def _save(self, chat):
        Store._write(self._path(chat["id"]), json.dumps(chat))

    def get(self, chat_id):
        """A copy, safe to read while speech is still being added."""
        with self.lock:
            chat = self._get(chat_id)
            return {**chat, "lines": list(chat["lines"]), "turns": list(chat["turns"])}

    def summaries(self):
        with self.lock:
            ordered = sorted(self.items.values(), key=lambda c: c["updated"], reverse=True)
            return [{"id": c["id"], "title": c["title"], "updated": c["updated"]} for c in ordered]

    def create(self, mode_id):
        with self.lock:
            now = time.time()
            chat = {"id": secrets.token_hex(6), "title": "", "mode": mode_id,
                    "created": now, "updated": now, "lines": [], "turns": []}
            self.items[chat["id"]] = chat
            self._save(chat)
            return chat["id"]

    def current_id(self, mode_id):
        with self.lock:
            try:
                chosen = self.current_file.read_text(encoding="utf-8").strip()
            except OSError:
                chosen = ""
            if chosen not in self.items:
                found = self.summaries()
                chosen = found[0]["id"] if found else self.create(mode_id)
                self.select(chosen)
            return chosen

    def select(self, chat_id):
        with self.lock:
            self._get(chat_id)
            Store._write(self.current_file, chat_id)

    def is_empty(self, chat_id):
        with self.lock:
            chat = self._get(chat_id)
            return not chat["lines"] and not chat["turns"]

    @staticmethod
    def _title(chat, text):
        if not chat["title"] and len(text.split()) >= 3:
            chat["title"] = text.strip()[:48]
            return True
        return False

    def add_line(self, chat_id, line):
        """Returns True if the chat just got its title."""
        with self.lock:
            chat = self._get(chat_id)
            chat["lines"].append(line)
            chat["lines"].sort(key=lambda x: x["time"])
            chat["updated"] = time.time()
            titled = self._title(chat, line["text"])
            self._save(chat)
            return titled

    def add_turn(self, chat_id, turn):
        with self.lock:
            chat = self._get(chat_id)
            chat["turns"].append(turn)
            chat["updated"] = time.time()
            if turn["kind"] == "custom":
                self._title(chat, turn["question"])
            self._save(chat)

    def set_summary(self, chat_id, summary):
        with self.lock:
            chat = self._get(chat_id)
            chat["summary"] = summary
            self._save(chat)

    def rename(self, chat_id, title):
        with self.lock:
            chat = self._get(chat_id)
            chat["title"] = str(title).strip()[:80]
            self._save(chat)

    def set_mode(self, chat_id, mode_id):
        with self.lock:
            chat = self._get(chat_id)
            if chat["mode"] != mode_id:
                chat["mode"] = mode_id
                self._save(chat)

    def delete(self, chat_id):
        with self.lock:
            self._get(chat_id)
            self._path(chat_id).unlink(missing_ok=True)
            del self.items[chat_id]

    def delete_all(self):
        with self.lock:
            for chat_id in list(self.items):
                self.delete(chat_id)

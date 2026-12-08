"""Meeting Copilot: local web app. Run `python app.py`."""

import argparse
import json
import queue
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import audio
import brain
import chats
import extract
import store

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
TRANSCRIPT_DIR = ROOT / "transcripts"
MAX_UPLOAD = 40 * 1024 * 1024


class State:
    def __init__(self, args):
        self.lock = threading.Lock()
        self.switching = threading.RLock()  # one chat change at a time
        self.clients = []
        self.status = "Starting..."
        self.model = "sonnet"
        self.warm_timer = None
        self.click = 0    # only the newest answer is kept
        self.store = store.Store(DATA_DIR)
        self.chats = chats.Chats(DATA_DIR)
        self.chat_id = self.chats.current_id(self.store.active_id())
        self.periods = [(0.0, self.chat_id)]  # which chat was open from when
        self.use_chat_mode()
        self.claude = brain.Claude()
        self.claude_status = self.claude.auth_status()
        self.transcriber = audio.Transcriber(args.whisper, args.language, self.add_line, self.set_status)

    # ---- chats
    def use_chat_mode(self):
        """Each chat goes back to the mode it was using, if that mode still exists."""
        try:
            self.store.select(self.chats.get(self.chat_id)["mode"])
        except ValueError:
            self.chats.set_mode(self.chat_id, self.store.active_id())

    def view(self):
        with self.switching:
            return {
                "chats": self.chats.summaries(), "current": self.chat_id,
                "chat": self.chats.get(self.chat_id), "listening": self.transcriber.listening,
                "modes": self.store.modes(), "active": self.store.active_id(),
            }

    def leave_chat(self):
        """Stop listening and let the last words reach the chat they were said in."""
        self.transcriber.stop()
        self.transcriber.catch_up(timeout=3)
        self.click += 1
        self.claude.cancel_answer()

    def enter_chat(self, chat_id):
        with self.lock:
            self.chats.select(chat_id)
            self.chat_id = chat_id
            self.periods.append((time.time(), chat_id))
        self.use_chat_mode()
        self.broadcast({"type": "view", **self.view()})
        self.set_status("Ready.")
        self.warm_soon(0)

    def new_chat(self):
        with self.switching:
            if self.chats.is_empty(self.chat_id):
                return  # already on a blank chat
            self.leave_chat()
            self.enter_chat(self.chats.create(self.store.active_id()))

    def open_chat(self, chat_id):
        with self.switching:
            self.chats.get(chat_id)  # fail before stopping anything
            if chat_id != self.chat_id:
                self.leave_chat()
                self.enter_chat(chat_id)

    def delete_chat(self, chat_id):
        with self.switching:
            if chat_id != self.chat_id:
                self.chats.delete(chat_id)
                self.broadcast({"type": "view", **self.view()})
                return
            self.leave_chat()
            self.chats.delete(chat_id)
            left = self.chats.summaries()
            self.enter_chat(left[0]["id"] if left else self.chats.create(self.store.active_id()))

    def reset(self, delete_chats=False, delete_notes=False):
        with self.switching:
            self.leave_chat()
            if delete_chats:
                self.chats.delete_all()
                for path in TRANSCRIPT_DIR.glob("meeting-*.txt"):  # from older versions
                    path.unlink(missing_ok=True)
            if delete_notes:
                self.store.reset()
            blank = next((c["id"] for c in self.chats.summaries() if self.chats.is_empty(c["id"])), None)
            self.enter_chat(blank or self.chats.create(self.store.active_id()))

    def summarize(self, chat_id, model):
        self.chats.get(chat_id)
        if chat_id == self.chat_id:
            self.transcriber.catch_up(timeout=5)  # include the last words said
        lines = self.chats.get(chat_id)["lines"]
        if not lines:
            raise ValueError("Nothing was heard in this chat, so there is nothing to summarize.")
        text = self.claude.summarize(model, lines)
        summary = {"text": text, "time": time.time(), "lines": len(lines)}
        self.chats.set_summary(chat_id, summary)
        return summary

    def system_prompt(self):
        return brain.build_system(*self.store.context(self.store.active_id()))

    def warm_now(self):
        try:
            self.claude.prepare(self.model, self.system_prompt())
        except (OSError, ValueError) as e:
            print(f"Could not prepare Claude: {e}")

    def warm_soon(self, delay=1.0):
        """Reload Claude after the mode, notes or model change (debounced while typing)."""
        with self.lock:
            if self.warm_timer:
                self.warm_timer.cancel()
            self.warm_timer = threading.Timer(delay, self.warm_now)
            self.warm_timer.daemon = True
            self.warm_timer.start()

    def broadcast(self, event):
        with self.lock:
            for q in self.clients:
                q.put(event)

    def set_status(self, text):
        self.status = text
        print(text)
        self.broadcast({"type": "status", "text": text})

    def add_line(self, speaker, started, text):
        line = {"speaker": speaker, "time": started, "text": text}
        with self.lock:
            chat_id = next(c for since, c in reversed(self.periods) if since <= started)
            try:
                titled = self.chats.add_line(chat_id, line)
            except ValueError:
                return  # that chat has been deleted
        self.broadcast({"type": "line", "chat": chat_id, "line": line})
        if titled:
            self.broadcast({"type": "chats", "chats": self.chats.summaries()})


def make_handler(state, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body, content_type="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            # Blocks other websites (including DNS rebinding) from reading the meeting.
            if self.headers.get("Host") in hosts:
                return True
            self.send(403, {"error": "forbidden"})
            return False

        def library(self):
            return {"modes": state.store.modes(), "active": state.store.active_id()}

        def do_GET(self):
            if not self.allowed():
                return
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    self.send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/state":
                    mics, speakers = audio.list_devices()
                    self.send(200, {
                        "mics": mics, "speakers": speakers, "listening": state.transcriber.listening,
                        "status": state.status, "claude": state.claude_status, **state.view(),
                    })
                elif url.path == "/doc":
                    self.send(200, state.store.read_doc(query.get("mode"), query.get("doc")))
                elif url.path == "/events":
                    self.events()
                else:
                    self.send(404, {"error": "not found"})
            except ValueError as e:
                self.send(400, {"error": str(e)})

        def events(self):
            q = queue.Queue()
            with state.lock:
                state.clients.append(q)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                # Resend the status: it may have changed between page load and now.
                for event in [{"type": "view", **state.view()}, {"type": "status", "text": state.status}]:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        msg = f"data: {json.dumps(q.get(timeout=15))}\n\n"
                    except queue.Empty:
                        msg = ": ping\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                with state.lock:
                    state.clients.remove(q)

        def do_POST(self):
            if not self.allowed():
                return
            # A custom header cannot be sent cross-site without permission we never grant.
            if self.headers.get("X-Copilot") != "1":
                return self.send(403, {"error": "forbidden"})
            url = urlparse(self.path)
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_UPLOAD:
                return self.send(413, {"error": "File too large (40 MB max)."})
            raw = self.rfile.read(size)
            try:
                if url.path == "/doc/upload":
                    query = {k: v[0] for k, v in parse_qs(url.query).items()}
                    mode_id, name = query.get("mode"), Path(query.get("name", "file.txt")).name
                    state.store.mode(mode_id)  # fail before the slow part
                    text = extract.extract_text(name, raw, state.claude.read_pages)
                    state.store.add_doc(mode_id, name, text)
                    state.warm_soon()
                    return self.send(200, self.library())

                body = json.loads(raw or b"{}")
                if url.path == "/ask":
                    return self.ask(body)
                if url.path == "/start":
                    if not state.transcriber.ready.is_set():
                        raise ValueError("Speech model is still loading. Try again shortly.")
                    state.transcriber.start(body.get("mic"), body.get("speaker"))
                    state.set_status("Listening.")
                    state.warm_soon(0)
                elif url.path == "/stop":
                    state.transcriber.stop()
                    state.set_status("Stopped.")
                elif url.path == "/reset":
                    state.reset(bool(body.get("chats")), bool(body.get("notes")))
                elif url.path == "/chat/new":
                    state.new_chat()
                elif url.path == "/chat/open":
                    state.open_chat(body.get("id"))
                elif url.path == "/chat/delete":
                    state.delete_chat(body.get("id"))
                elif url.path == "/chat/summary":
                    return self.send(200, state.summarize(body.get("id"), body.get("model")))
                elif url.path == "/chat/rename":
                    state.chats.rename(body.get("id"), body.get("title", ""))
                    state.broadcast({"type": "chats", "chats": state.chats.summaries()})
                elif url.path == "/model":
                    if body.get("model") in brain.MODELS:
                        state.model = body["model"]
                    state.warm_soon()
                else:
                    s = state.store
                    action = {
                        "/mode/create": lambda: s.create_mode(str(body.get("name", ""))),
                        "/mode/select": lambda: s.select(body.get("id")),
                        "/mode/update": lambda: s.update_mode(body.get("id"), body),
                        "/mode/delete": lambda: s.delete_mode(body.get("id")),
                        "/doc/add": lambda: s.add_doc(body.get("mode"), str(body.get("name", "")),
                                                      str(body.get("text", ""))),
                        "/doc/update": lambda: s.update_doc(body.get("mode"), body.get("doc"), body),
                        "/doc/delete": lambda: s.delete_doc(body.get("mode"), body.get("doc")),
                    }.get(url.path)
                    if not action:
                        return self.send(404, {"error": "not found"})
                    action()
                    state.chats.set_mode(state.chat_id, s.active_id())
                    # While a prompt is being typed, wait for a longer pause before reloading.
                    state.warm_soon(4.0 if url.path == "/mode/update" else 0.5)
                    return self.send(200, self.library())
                self.send(200, {"ok": True})
            except Exception as e:
                self.send(400, {"error": str(e)})

        def ask(self, body):
            clicked = time.time()
            if body.get("model") in brain.MODELS:
                state.model = body["model"]
            system = state.system_prompt()
            state.click += 1
            mine, chat_id = state.click, state.chat_id
            state.claude.cancel_answer()
            # Starts Claude now if it is not already waiting, while speech is being finished.
            state.claude.prepare(state.model, system)
            state.transcriber.catch_up(timeout=1.8)
            heard = time.time() - clicked
            kind = body.get("mode", "next")
            question = str(body.get("question", ""))
            chat = state.chats.get(chat_id)
            prompt = brain.build_prompt(chat["lines"], kind, question, chat["turns"])
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            answer = state.claude.ask(state.model, system, prompt)
            first, said = None, []
            try:
                for piece in answer:
                    if first is None:
                        first = time.time() - clicked
                        state.warm_soon(0)  # get ready for another click straight away
                    said.append(piece)
                    self.wfile.write(piece.encode("utf-8"))
                    self.wfile.flush()
                if said and state.click == mine:  # not replaced by a newer click or chat
                    turn = {"id": str(body.get("rid", ""))[:40], "time": clicked, "kind": kind,
                            "question": question, "answer": "".join(said).strip()}
                    state.chats.add_turn(chat_id, turn)
                    state.broadcast({"type": "turn", "chat": chat_id, "turn": turn})
                    state.broadcast({"type": "chats", "chats": state.chats.summaries()})
                print(f"Answer: speech {heard:.1f}s, first words {first or 0:.1f}s, "
                      f"complete {time.time() - clicked:.1f}s")
            except ConnectionError:
                pass  # the browser cancelled this answer
            except Exception as e:  # headers are already sent, so report inside the answer
                try:
                    self.wfile.write(f"[Claude error] {e}".encode("utf-8"))
                except OSError:
                    pass
            finally:
                answer.close()
                state.warm_soon(0)  # get the next click ready

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, reuse would let two copies share the port


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--speech", "--whisper", dest="whisper", default="parakeet", metavar="MODEL",
                    help="parakeet (English, most accurate and fastest, default); Whisper models: "
                         "base.en, small.en, or base / small (multilingual)")
    ap.add_argument("--language", default="en",
                    help="Whisper only: spoken language code; empty = auto-detect")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    try:
        server = Server(("127.0.0.1", args.port), BaseHTTPRequestHandler)
    except OSError:
        raise SystemExit(f"Port {args.port} is busy. Is the app already running? Or use --port.")
    state = State(args)
    server.RequestHandlerClass = make_handler(state, args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(state.claude_status)
    print(f"Meeting Copilot: {url}   (Ctrl+C to quit)")
    state.warm_soon(0)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.transcriber.stop()
        state.claude.close()


if __name__ == "__main__":
    main()

"""A call that carries a key runs once (the Idempotency-Key header on POST /v1/tools/<name>).

An agent that got no answer (its connection dropped, or its client gave up while a slow plugin was still
working) can't tell whether the call ran. With a key it sends the same call again and gets the first one's
answer, instead of a second note, calendar entry or approval. A key belongs to one agent key and to one call:
the same tool with the same arguments."""

import threading
from datetime import timedelta

from . import clock
from .plugin_api import Denied
from .util import canonical, dumps, loads, sha256_hex

KEPT_HOURS = 24      # after that a key is forgotten, and the same text would be a new call
ASK_AGAIN = 5        # seconds: what a repeat is told while the first call still runs
MAX_KEY = 200
MAX_ANSWER = 1_000_000  # characters of a kept answer; a longer one is kept as its entry id and status


class StillRunning(Denied):
    """The first call under this key hasn't answered yet (errors.py makes it a 429 with Retry-After)."""

    def __init__(self) -> None:
        super().__init__(f"the call with this key is still running; ask again in about {ASK_AGAIN} s with the "
                         "same key to get its answer", "busy")
        self.retry_after = ASK_AGAIN


class CallKeys:
    def __init__(self, db) -> None:
        self.db = db
        self.lock = threading.Lock()  # two requests with one key at the same moment: one of them begins

    def begin(self, key_id: int, request_key: str, name: str, body: dict) -> dict | None:
        """None: this is the key's first use, and it is marked as running. Otherwise the kept answer of the
        call that ran under it. Refuses a key that stands for another call, one whose call still runs, and
        one whose call a restart cut off."""
        if not request_key.strip() or len(request_key) > MAX_KEY:
            raise Denied(f"an Idempotency-Key is 1 to {MAX_KEY} characters", "invalid")
        digest = sha256_hex(canonical({"tool": name, "args": body.get("args") or {},
                                       "task_id": body.get("task_id")}).encode())
        with self.lock:
            row = self.db.one("SELECT * FROM call_keys WHERE key_id=? AND request_key=?", (key_id, request_key))
            if row is None:
                cutoff = clock.iso(clock.now() - timedelta(hours=KEPT_HOURS))
                self.db.exec("DELETE FROM call_keys WHERE created < ?", (cutoff,))
                self.db.exec("INSERT INTO call_keys(key_id, request_key, digest, state, created) VALUES(?,?,?,?,?)",
                             (key_id, request_key, digest, "running", clock.iso()))
                return None
        if row["digest"] != digest:
            raise Denied("this key was used for another call (another tool or other arguments). A key stands "
                         "for one call: use a new one for a new call", "invalid")
        if row["state"] == "running":
            raise StillRunning()
        if row["state"] == "interrupted":
            raise Denied("Doorman stopped while the call with this key ran, so it isn't known how far it got. "
                         "Look at the journal (doorman journal) for what it did before you call again, with a "
                         "new key", "interrupted")
        return loads(row["answer"])

    def finish(self, key_id: int, request_key: str, answer: dict) -> None:
        kept = dumps(answer)
        if len(kept) > MAX_ANSWER:
            kept = dumps({k: answer[k] for k in ("entry_id", "status", "approval_id") if k in answer}
                         | {"note": "the first answer was too long to keep: the journal has the entry"})
        self.db.exec("UPDATE call_keys SET state='done', answer=? WHERE key_id=? AND request_key=?",
                     (kept, key_id, request_key))

    def release(self, key_id: int, request_key: str) -> None:
        """The call was refused or broke off before anything ran: the key is free for the corrected call."""
        self.db.exec("DELETE FROM call_keys WHERE key_id=? AND request_key=?", (key_id, request_key))

    def once(self, key_id: int, request_key: str, name: str, body: dict, run) -> dict:
        """`run()` under the key: its answer on first use, the kept answer (marked `repeat`) after that."""
        kept = self.begin(key_id, request_key, name, body)
        if kept is not None:
            return {**kept, "repeat": True}
        try:
            answer = run()
        except BaseException:
            self.release(key_id, request_key)
            raise
        self.finish(key_id, request_key, answer)
        return answer

    def recover(self) -> int:
        """At server start: calls that were running when Doorman stopped. How many there were."""
        cut_off = self.db.one("SELECT COUNT(*) AS n FROM call_keys WHERE state='running'")["n"]
        self.db.exec("UPDATE call_keys SET state='interrupted' WHERE state='running'")
        return cut_off

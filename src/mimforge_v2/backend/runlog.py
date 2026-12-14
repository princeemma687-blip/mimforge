"""Provenance run log: every station call the app makes, with evidence."""
from __future__ import annotations

import hashlib
import json
import time


class RunLog:
    def __init__(self, path=None):
        self.path = path
        self.entries = []
        self.run_id = time.strftime("%Y%m%d-%H%M%S")
        self._fh = open(path, "a", encoding="utf-8") if path else None
        self.log("run_start", run_id=self.run_id)

    def log(self, event, **fields):
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
        self.entries.append(entry)
        if self._fh:
            self._fh.write(json.dumps(entry) + "\n")
            self._fh.flush()
        return entry

    def station(self, route, status, latency_s, request_summary, response_obj):
        digest = hashlib.sha256(json.dumps(response_obj, sort_keys=True, default=str).encode()).hexdigest()[:16]
        excerpt = json.dumps(response_obj, default=str)[:400]
        return self.log("station_call", route=route, status=status,
                        latency_s=round(latency_s, 2), request=request_summary,
                        response_sha256_16=digest, response_excerpt=excerpt)

    def close(self):
        self.log("run_end", entries=len(self.entries))
        if self._fh:
            self._fh.close()
            self._fh = None

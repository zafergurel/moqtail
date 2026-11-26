#!/usr/bin/env python3
# Copyright 2026 The MOQtail Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Serves the harness pages on localhost and appends what they POST to /log to a file.

  serve.py <port> <log file> [<video file>]

The video file, if given, is served at /media.mp4 for the publisher page. Localhost is a
secure context, so the pages may use WebTransport and WebCodecs.
"""

import shutil
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DIST = Path(__file__).resolve().parent / "dist"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, log, video, **kwargs):
        self.log, self.video = log, video
        super().__init__(*args, directory=str(DIST), **kwargs)

    def do_GET(self):
        if self.path != "/media.mp4" or not self.video:
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(self.video.stat().st_size))
        self.end_headers()
        with open(self.video, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def do_POST(self):
        if self.path != "/log":
            return self.send_error(404)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        with open(self.log, "ab") as f:
            f.write(body)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def main():
    port, log = int(sys.argv[1]), Path(sys.argv[2])
    video = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    handler = partial(Handler, log=log, video=video)
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    main()

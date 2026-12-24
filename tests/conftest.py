import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from guide.agent import Guide
from guide.config import ROOT, Settings
from guide.memory import Memory
from guide.places import Places


class FakeClaude:
    """Plays back scripted replies over the real streaming protocol, and records what it was sent."""

    def __init__(self):
        self.script, self.requests, self.delay, self.usage = [], [], 0, {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                fake.requests.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                step = fake.script.pop(0)
                if isinstance(step, int):
                    self.send_response(step)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"type":"error","error":{"type":"x","message":"no"}}')
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                try:
                    self.play(step(body) if callable(step) else step)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def event(self, kind, **data):
                self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())
                self.wfile.flush()

            def play(self, blocks):
                self.event("message_start", message={
                    "id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                    "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}})
                stop = "end_turn"
                for i, block in enumerate(blocks):
                    if isinstance(block, str):
                        self.event("content_block_start", index=i, content_block={"type": "text", "text": ""})
                        for word in block.split(" "):
                            self.event("content_block_delta", index=i, delta={"type": "text_delta", "text": word + " "})
                            time.sleep(fake.delay)
                    elif block is None:
                        self.event("content_block_start", index=i, content_block={"type": "thinking", "thinking": "", "signature": ""})
                        self.event("content_block_delta", index=i, delta={"type": "signature_delta", "signature": "sig"})
                    else:
                        name, args = block
                        stop = "tool_use"
                        self.event("content_block_start", index=i,
                                   content_block={"type": "tool_use", "id": f"t{len(fake.requests)}{i}", "name": name, "input": {}})
                        self.event("content_block_delta", index=i,
                                   delta={"type": "input_json_delta", "partial_json": json.dumps(args)})
                    self.event("content_block_stop", index=i)
                self.event("message_delta", delta={"stop_reason": stop, "stop_sequence": None},
                           usage={"output_tokens": 100, **fake.usage})
                self.event("message_stop")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def claude():
    fake = FakeClaude()
    yield fake
    fake.server.shutdown()


@pytest.fixture
def memory(tmp_path):
    return Memory(tmp_path / "test.db")


@pytest.fixture
def places(memory):
    return Places(ROOT / "data" / "chennai.json", memory)


@pytest.fixture
def guide(claude, memory, places):
    settings = Settings("openrouter", "sk-or-test", claude.url, "anthropic/claude-haiku-5.5", "low", 1.5, None, Path(), Path())
    return Guide(settings, memory, places, "asha")


@pytest.fixture
def ask(guide):
    def run(text):
        turn = guide.hear(text)
        guide._thread.join(10)
        assert turn.done
        return turn
    return run

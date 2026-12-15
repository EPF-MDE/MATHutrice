import json
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALLER_HEADER = "X-Load-Caller"
QCM = {
    "question": "Que vaut cos(0) ?",
    "options": ["1", "0", "-1", "2"],
    "answer": "1",
}
QRO = {"question": "Que vaut sin(0) ?", "correct_answer": "0"}
STEPS = {
    "enonce": "On étudie cos(0).",
    "questions": ["Que vaut cos(0) ?"],
    "correct_answers": ["1"],
}
OTHER = {"correct": False, "feedback": "Revois la définition."}


def valid_reply(prompt):
    if '"enonce"' in prompt:
        return STEPS
    if '"options": [' in prompt:
        return QCM
    if '"correct_answer"' in prompt:
        return QRO
    return OTHER


class LLMStub:
    def __init__(self, delay=0.0, mode="normal", first_reply_invalid=False):
        self.delay = delay
        self.mode = mode
        self.first_reply_invalid = first_reply_invalid
        self.retry_after = None
        self.mode_of_call = lambda number: self.mode
        self.released = threading.Event()
        self.lock = threading.Lock()
        self.calls = 0
        self.running = 0
        self.most_running = 0
        self.replies = defaultdict(int)

    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *error):
        self.released.set()
        self.server.shutdown()
        self.server.server_close()

    def _handler(stub):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                size = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(size))
                with stub.lock:
                    stub.calls += 1
                    mode = stub.mode_of_call(stub.calls)
                    stub.running += 1
                    stub.most_running = max(stub.most_running, stub.running)
                try:
                    status, reply = stub._answer(
                        body, mode, self.headers.get(CALLER_HEADER)
                    )
                finally:
                    with stub.lock:
                        stub.running -= 1
                try:
                    self.send_response(status)
                    kind = "event-stream" if body.get("stream") else "json"
                    self.send_header("Content-Type", f"text/{kind}")
                    if mode != "keep-alive":
                        self.send_header("Content-Length", str(len(reply)))
                    if status == 429 and stub.retry_after is not None:
                        self.send_header("Retry-After", str(stub.retry_after))
                    self.end_headers()
                    while mode == "trickle" and not stub.released.wait(0.05):
                        self.wfile.write(b" ")
                    if mode == "keep-alive":
                        for _ in range(120):
                            if stub.released.wait(0.05):
                                break
                            self.wfile.write(b": ping\n\n")
                    self.wfile.write(reply)
                except OSError:
                    self.close_connection = True

        return Handler

    def _answer(self, body, mode, caller):
        if mode == "hang":
            self.released.wait()
        elif mode in ("402", "429", "503"):
            error = {"error": {"message": f"stub {mode}"}}
            return int(mode), json.dumps(error).encode()
        elif mode == "empty":
            return 200, b'{"choices": []}'
        else:
            time.sleep(self.delay)

        prompt = body["messages"][-1]["content"]
        content = json.dumps(valid_reply(prompt))

        if self.first_reply_invalid:
            with self.lock:
                self.replies[caller, prompt] += 1
                if self.replies[caller, prompt] % 2:
                    content = "ceci n'est pas du JSON"

        if body.get("stream"):
            part = json.dumps({"choices": [{"delta": {"content": "réponse"}}]})
            return 200, f"data: {part}\n\ndata: [DONE]\n\n".encode()

        message = {"role": "assistant", "content": content}
        return 200, json.dumps({"choices": [{"message": message}]}).encode()

import argparse
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from llm_stub import CALLER_HEADER, LLMStub

ROOT = Path(__file__).resolve().parent.parent
MODES = ("normal", "hang", "429", "402")


def serve(port):
    import uvicorn

    sys.path.insert(0, str(ROOT))
    from mathutrice.app import app
    from mathutrice.llm_client import client, request_deadline

    def name_the_caller(request):
        request.headers[CALLER_HEADER] = str(request_deadline.get())

    client._client.event_hooks = {"request": [name_the_caller]}
    uvicorn.run(app, host="127.0.0.1", port=port, workers=1, access_log=False)


def start_app(stub, database_url, log):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    process = subprocess.Popen(
        [sys.executable, __file__, "--serve", str(port)],
        env={
            **os.environ,
            "PYTHON_DOTENV_DISABLED": "1",
            "AUTH_MODE": "dev",
            "DEV_LOGIN_KEY": "",
            "SESSION_SECRET": "load-test",
            "POSTHOG_PROJECT_TOKEN": "",
            "DATABASE_URL": database_url,
            "LLM_BASE_URL": stub.url,
            "LLM_API_KEY": "load-test",
            "LLM_MODEL": "stub",
        },
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, f"http://127.0.0.1:{port}"


def wait_until_ready(process, url):
    for _ in range(120):
        if process.poll() is not None:
            sys.exit("the application did not start, see its log")
        try:
            httpx.get(url + "/test_login", timeout=2)
            return
        except httpx.TransportError:
            time.sleep(0.5)
    sys.exit("the application did not answer within a minute")


def signed_in(url, email):
    browser = httpx.Client(base_url=url, timeout=httpx.Timeout(1800))
    browser.post("/dev/login", data={"email": email})
    return browser


def ask_for_a_test(browser, barrier, notion, questions):
    body = {"notion_key": notion, "n_questions": questions}
    barrier.wait()
    start = time.monotonic()
    response = browser.post("/session/evaluation", json=body)
    seconds = time.monotonic() - start
    answer = response.json()
    return (
        response.status_code,
        seconds,
        len(answer.get("questions", [])),
        answer.get("error"),
    )


def watch_the_home_page(browser, finished, waits):
    while not finished.is_set():
        start = time.monotonic()
        status = browser.get("/").status_code
        waits.append((time.monotonic() - start, status))
        finished.wait(max(0, 1 - waits[-1][0]))


def run(options, database_url, log):
    stub = LLMStub(options.delay, options.mode, first_reply_invalid=True)
    with stub:
        process, url = start_app(stub, database_url, log)
        try:
            wait_until_ready(process, url)
            users = [
                signed_in(url, f"load{i}@epfedu.fr") for i in range(options.users)
            ]
            visitor = signed_in(url, "visitor@epfedu.fr")
            barrier = threading.Barrier(options.users)
            finished, waits = threading.Event(), []
            watcher = threading.Thread(
                target=watch_the_home_page, args=(visitor, finished, waits)
            )
            load_before = os.getloadavg()[0]
            watcher.start()
            with ThreadPoolExecutor(options.users) as pool:
                results = list(
                    pool.map(
                        lambda user: ask_for_a_test(
                            user, barrier, options.notion, options.questions
                        ),
                        users,
                    )
                )
            finished.set()
            watcher.join()
        finally:
            process.terminate()
            process.wait()

    seconds = [result[1] for result in results]
    home = [wait for wait, _ in waits]
    print(f"mode {options.mode}, {options.users} users, {options.questions} questions")
    print(f"statuses: {dict(Counter(result[0] for result in results))}")
    print(
        f"answers: fastest {min(seconds):.1f} s, "
        f"median {statistics.median(seconds):.1f} s, slowest {max(seconds):.1f} s"
    )
    print(f"questions delivered: {sorted(result[2] for result in results)}")
    print(f"errors shown: {dict(Counter(r[3] for r in results if r[3]))}")
    print(
        f"GET /: {len(home)} requests, slowest {max(home):.2f} s, "
        f"statuses {dict(Counter(status for _, status in waits))}"
    )
    print(f"LLM calls: {stub.calls}, at most {stub.most_running} at once")
    print(f"load average: {load_before:.1f} before, {os.getloadavg()[0]:.1f} after")

    return (
        max(seconds) < 300
        and max(home) < 1
        and all(status != 500 and (held or error) for status, _, held, error in results)
        and (options.mode != "normal" or all(result[0] == 200 for result in results))
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=30)
    parser.add_argument("--questions", type=int, default=20)
    parser.add_argument("--delay", type=float, default=2.3)
    parser.add_argument("--mode", choices=MODES, default="normal")
    parser.add_argument("--notion", default="trigonometrie")
    parser.add_argument("--database-url")
    parser.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    options = parser.parse_args()

    if options.serve:
        serve(options.serve)
        return

    folder = tempfile.mkdtemp(prefix="mathutrice-load-")
    database_url = options.database_url or f"sqlite:///{folder}/load.db"

    with open(f"{folder}/app.log", "w") as log:
        print(f"log of the application: {log.name}")
        passed = run(options, database_url, log)

    print("passed" if passed else "failed")
    sys.exit(not passed)


if __name__ == "__main__":
    main()

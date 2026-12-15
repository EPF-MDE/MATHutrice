import gzip
import json
import logging
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from uuid import uuid4

import httpx
import psycopg2
from fastapi.testclient import TestClient
from openai import APIStatusError, APITimeoutError, InternalServerError, OpenAI
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

TOKEN = "s3cr3t-path-token"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


class _ChatCompletionStub(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps(
            {
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _FailingLLMStub(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps(
            {
                "object": "error",
                "message": "Internal server error",
                "type": "internal_server_error",
                "param": None,
                "code": None,
            }
        ).encode()
        self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _PostHogStub(BaseHTTPRequestHandler):
    events = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        self.events.extend(json.loads(body).get("batch", []))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


_llm = _serve(_FailingLLMStub)

os.environ.update(
    {
        "PYTHON_DOTENV_DISABLED": "1",
        "SESSION_SECRET": "test-session-secret",
        "AUTH_MODE": "dev",
        "DATABASE_URL": f"sqlite:///{tempfile.mkdtemp()}/mathutrice.db",
        "LLM_BASE_URL": f"http://127.0.0.1:{_llm.server_port}/v1",
        "LLM_API_KEY": "k",
        "LLM_MODEL": "m",
        "POSTHOG_PROJECT_TOKEN": "phc_test",
        "POSTHOG_HOST": "http://posthog.invalid",
        "POSTHOG_ENVIRONMENT": "test",
    }
)

from mathutrice import (  # noqa: E402
    app,
    llm_client,
    migrations,
    models,
    production_signals,
)
from mathutrice.conversations import cleanup  # noqa: E402
from mathutrice.database import get_session  # noqa: E402
from mathutrice.fonctions_python import (  # noqa: E402
    base_generator,
    main,
    session_generator,
    verifier,
)
from mathutrice.fonctions_python.type_questions import (  # noqa: E402
    qcm_generator,
    qro_generator,
)

app.create_db_and_tables()
app.seed_missing(app.engine, demo_accounts=True)

EMAIL = "eleve@epfedu.fr"
MESSAGE_TABLE = models.Message.__tablename__
POSTHOG_UNSET = {
    "POSTHOG_PROJECT_TOKEN": "",
    "POSTHOG_HOST": "",
    "POSTHOG_ENVIRONMENT": "",
}


def _signed_in():
    browser = TestClient(app.app)
    browser.post("/dev/login", data={"email": EMAIL})
    return browser


def _exceptions():
    return [
        (e["distinct_id"], e["properties"]["$exception_list"][0]["type"])
        for e in _PostHogStub.events
        if e["event"] == "$exception"
    ]


def _ask_the_chat(question):
    browser = TestClient(app.app)
    browser.post("/dev/login", data={"email": EMAIL})
    response = browser.post("/chat/stream", json={"message": question})

    chunks = [
        line.removeprefix("data: ")
        for line in response.text.split("\n\n")
        if line.startswith("data: ")
    ]
    return "".join(c for c in chunks if not c.startswith(("[CONV_ID:", "[DONE]")))


def _llm_replying(reply):
    llm = mock.Mock()
    llm.chat.completions.create.return_value.choices = [
        mock.Mock(message=mock.Mock(content=reply))
    ]
    return llm


def _llm_streaming(reply):
    llm = mock.Mock()
    events = [
        mock.Mock(choices=[mock.Mock(delta=mock.Mock(content=reply))])
    ]
    llm.chat.completions.create.return_value = (event for event in events)
    return llm


NOTION = {"notion_key": "trigonometrie"}
ANSWER = "réponse-élève"
QUESTION = {"question": "q", "correct_answer": "1", "user_answer": ANSWER}
FEEDBACK = {
    **QUESTION,
    **NOTION,
    "attempt": 2,
    "competence": {"code": "tr01", "nom": "n", "niveau": "basique"},
    "notion_nom": "Trigonométrie",
    "question_type": "qro",
}
HISTORY = {
    **NOTION,
    "session_type": "entrainement",
    "score_total": 1,
    "score_max": 2,
    "type_stats": {},
}
SUBMIT = {
    **NOTION,
    "competences_dict": {"tr01": True},
    "question_type": "qcm",
    "question_niveau": "basique",
}
ROUTES_AND_THE_TABLE_THEY_NEED = [
    ("POST", "/session/reset", NOTION, "progression"),
    ("POST", "/session/positioning", NOTION, "progression"),
    ("POST", "/session/next", NOTION, "progression"),
    ("POST", "/session/submit", SUBMIT, "progression"),
    ("POST", "/session/history", HISTORY, "session_history"),
    ("GET", "/session/history", NOTION, "session_history"),
    (
        "POST",
        "/session/next_targeted",
        {**NOTION, "competence_code": "tr01"},
        "progression",
    ),
    ("POST", "/session/training_started", NOTION, "notion_progress"),
    ("POST", "/session/evaluation", NOTION, "progression"),
    ("GET", "/session/recommendations", NOTION, "module_recommendation"),
]


def _send(browser, method, path, body):
    if method == "GET":
        return browser.get(path, params=body)
    return browser.post(path, json=body)


def _refused_by_the_provider(quoted):
    request = httpx.Request("POST", "http://llm.invalid/v1")
    return APIStatusError(
        f"Error code: 402 - {{'input': '{quoted}'}}",
        response=httpx.Response(402, request=request),
        body=None,
    )


def _llm_failing(*errors):
    llm = mock.Mock()
    llm.chat.completions.create.side_effect = errors
    return llm


class ProductionSignalsLogExport(unittest.TestCase):
    def setUp(self):
        root = logging.getLogger()
        self.addCleanup(root.setLevel, root.level)
        self.addCleanup(setattr, root, "handlers", list(root.handlers))
        access = logging.getLogger(app.ACCESS_LOGGER)
        self.addCleanup(setattr, access, "handlers", list(access.handlers))
        root.setLevel(logging.INFO)

        self.exported = InMemoryLogRecordExporter()
        with mock.patch.object(app, "OTLPLogExporter", return_value=self.exported):
            client, self.provider = app.start_production_signals()
        self.addCleanup(client.shutdown)
        self.addCleanup(self.provider.shutdown)

        self.reached_root = _Capture()
        root.addHandler(self.reached_root)

    def exported_bodies(self):
        self.provider.force_flush()
        return [str(log.log_record.body) for log in self.exported.get_finished_logs()]

    def test_an_llm_call_exports_no_record_containing_the_path_token(self):
        stub = ThreadingHTTPServer(("127.0.0.1", 0), _ChatCompletionStub)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(stub.server_close)
        self.addCleanup(stub.shutdown)
        llm = OpenAI(
            base_url=f"http://127.0.0.1:{stub.server_port}/mathutrice/{TOKEN}/v1",
            api_key="k",
        )

        llm.chat.completions.create(
            model="m", messages=[{"role": "user", "content": "hi"}]
        )

        self.assertTrue(
            any(TOKEN in r.getMessage() for r in self.reached_root.records)
        )
        self.assertFalse([b for b in self.exported_bodies() if TOKEN in b])

    def test_application_records_are_still_exported(self):
        logging.getLogger("mathutrice.app").info("application record")

        self.assertIn("application record", self.exported_bodies())

    def test_each_access_record_is_exported_once(self):
        line = '127.0.0.1:5000 - "GET /session/scores HTTP/1.1" 500'
        logging.getLogger("uvicorn.access").info(line)

        self.assertEqual(self.exported_bodies().count(line), 1)

    def test_each_access_record_is_exported_once_where_uvicorn_stops_it(self):
        access = logging.getLogger("uvicorn.access")
        self.addCleanup(setattr, access, "propagate", access.propagate)
        access.propagate = False
        line = '127.0.0.1:5000 - "GET /upload/list HTTP/1.1" 200'

        access.info(line)

        self.assertEqual(self.exported_bodies().count(line), 1)

    def test_no_exported_record_carries_a_query_string_whatever_its_logger(self):
        url = "/auth?code=s1gn-in&state=st4te"
        access = logging.getLogger("uvicorn.access")
        ours = logging.getLogger("mathutrice.app")

        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", url, "1.1", 302)
        ours.warning("sign-in failed on %s", url)
        ours.warning({"url": url})
        ours.warning("sign-in failed", extra={"url": url, "urls": [url]})
        try:
            raise RuntimeError(f"no token for {url}")
        except RuntimeError:
            ours.exception("sign-in failed")

        bodies = self.exported_bodies()
        self.assertIn(
            '127.0.0.1:1 - "GET /auth?[redacted] HTTP/1.1" 302', bodies
        )
        self.assertEqual(len(bodies), 5)
        for log in self.exported.get_finished_logs():
            self.assertNotIn("s1gn-in", log.to_json())
            self.assertNotIn("st4te", log.to_json())

    def test_a_correction_that_is_not_json_is_exported_without_its_text(self):
        reply = "Tu as répondu « réponse-élève », ce qui est faux."

        with mock.patch.object(llm_client, "client", _llm_replying(reply)):
            qro_generator.evaluate_answer(
                {"question": "q", "correct_answer": "1"}, "réponse-élève"
            )

        exported = "\n".join(self.exported_bodies())
        self.assertIn("JSON invalide", exported)
        self.assertIn(f"{len(reply)} caractères", exported)
        self.assertNotIn("réponse-élève", exported)

    def test_a_disagreement_is_exported_without_the_answers(self):
        question = {
            "question": "Quelle est la valeur de cos(π/2) ?",
            "options": ["0", "réponse-fausse"],
            "answer": "réponse-fausse",
        }
        disagreement = {"status": "disagreement", "reason": "réponse-juste"}

        with mock.patch.object(verifier, "verify_trigonometrie", return_value=disagreement):
            checked = verifier.apply_verification(question)

        self.assertEqual(checked["answer"], "réponse-fausse")
        exported = "\n".join(self.exported_bodies())
        self.assertIn("SymPy contredit la réponse (trigonometrie)", exported)
        self.assertNotIn("réponse-", exported)

    def test_a_failed_verification_is_exported_by_its_type_only(self):
        question = {
            "question": "Quelle est la valeur de cos(π/2) ?",
            "options": ["0"],
            "answer": "0",
        }
        error = ValueError("cannot parse 'réponse-fausse'")

        with mock.patch.object(verifier, "verify_trigonometrie", side_effect=error):
            verifier.apply_verification(question)

        exported = "\n".join(self.exported_bodies())
        self.assertIn("ValueError", exported)
        self.assertNotIn("réponse-", exported)

    def test_a_question_refused_for_its_answer_is_exported_without_it(self):
        reply = json.dumps(
            {
                "question": "q",
                "options": ["1", "2", "3", "4"],
                "answer": "réponse-fausse",
            }
        )

        with mock.patch.object(llm_client, "client", _llm_replying(reply)):
            base_generator.call_llm("p", "n", qcm_generator.parse_and_validate)

        exported = "\n".join(self.exported_bodies())
        self.assertIn("'answer' doit être identique", exported)
        self.assertNotIn("réponse-", exported)

    def test_a_retried_llm_call_is_exported_without_what_the_provider_quotes(self):
        refusal = InternalServerError(
            f"Error code: 503 - {{'input': '{ANSWER}'}}",
            response=httpx.Response(
                503,
                headers={"retry-after": "0"},
                request=httpx.Request("POST", "http://llm.invalid/v1"),
            ),
            body=None,
        )
        llm = _llm_replying("ok")
        reply = llm.chat.completions.create.return_value
        llm.chat.completions.create.side_effect = [refusal, reply]

        with mock.patch.object(llm_client, "client", llm):
            self.assertEqual(llm_client.complete("p"), "ok")

        self.assertEqual(
            self.exported_bodies(),
            ["LLM call retried in 0 s: InternalServerError: Error code: 503"],
        )

    def test_a_lost_question_is_exported_without_what_the_provider_quotes(self):
        generate = mock.Mock(side_effect=_refused_by_the_provider(ANSWER))

        main.generate_what_the_llm_allows(generate, "n", [{}])

        self.assertEqual(
            self.exported_bodies(),
            ["Question abandonnée, APIStatusError: Error code: 402"],
        )

    def test_a_refused_correction_is_exported_without_what_the_provider_quotes(self):
        llm = _llm_failing(_refused_by_the_provider(ANSWER))

        with mock.patch.object(llm_client, "client", llm):
            qro_generator.is_correct_llm("q", "1", ANSWER)

        self.assertEqual(
            self.exported_bodies(),
            [
                "Correction LLM échouée, APIStatusError: Error code: 402. "
                "Fallback sur comparaison simple."
            ],
        )


class CaughtLLMFailureReport(unittest.TestCase):
    def setUp(self):
        _PostHogStub.events = []
        posthog = _serve(_PostHogStub)
        self.addCleanup(posthog.server_close)
        self.addCleanup(posthog.shutdown)
        self.posthog_host = f"http://127.0.0.1:{posthog.server_port}"

    def start_signals(self, settings):
        with mock.patch.multiple(app.settings, **settings):
            client, provider = app.start_production_signals()
        if provider:
            self.addCleanup(provider.shutdown)
        patch = mock.patch.object(production_signals, "posthog_client", client)
        patch.start()
        self.addCleanup(patch.stop)
        return client

    def test_a_caught_provider_failure_is_reported_with_the_users_identity(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})

        answer = _ask_the_chat("Combien font 2 + 2 ?")
        client.shutdown()

        self.assertTrue(answer.startswith("Erreur: Error code: 500"), answer)
        exceptions = [e for e in _PostHogStub.events if e["event"] == "$exception"]
        self.assertEqual(len(exceptions), 1, _PostHogStub.events)
        self.assertEqual(exceptions[0]["distinct_id"], EMAIL)
        self.assertEqual(exceptions[0]["properties"]["environment"], "test")
        self.assertEqual(
            exceptions[0]["properties"]["$exception_list"][0]["type"],
            "InternalServerError",
        )

    def test_a_caught_error_on_the_scores_route_is_reported_with_the_users_identity(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        browser = _signed_in()

        with mock.patch.object(
            session_generator,
            "get_competence_map_by_codes",
            side_effect=RuntimeError("scores"),
        ):
            response = browser.get("/session/scores?notion_key=trigonometrie")
        client.shutdown()

        self.assertEqual(response.status_code, 500)
        self.assertEqual(_exceptions(), [(EMAIL, "RuntimeError")])

    def test_a_caught_error_on_the_open_answer_route_is_reported_with_the_users_identity(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        browser = _signed_in()

        with mock.patch.object(
            qro_generator, "is_correct_llm", side_effect=RuntimeError("evaluation")
        ):
            response = browser.post(
                "/session/evaluate_qro",
                json={"question": "q", "correct_answer": "1", "user_answer": "2"},
            )
        client.shutdown()

        self.assertEqual(response.status_code, 500)
        self.assertEqual(_exceptions(), [(EMAIL, "RuntimeError")])

    def refuse_messages_of(self, role):
        with app.engine.begin() as connection:
            connection.exec_driver_sql(
                f"CREATE TRIGGER refuse_message BEFORE INSERT ON {MESSAGE_TABLE} "
                f"WHEN NEW.role = '{role}' "
                "BEGIN SELECT RAISE(ABORT, 'refused'); END"
            )
        self.addCleanup(self.accept_messages)

    def accept_messages(self):
        with app.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER refuse_message")

    def test_a_failed_query_is_reported_without_its_values(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        self.refuse_messages_of("user")

        with self.assertRaises(IntegrityError):
            _ask_the_chat("message-élève")
        client.shutdown()

        self.assertEqual(_exceptions(), [(EMAIL, "IntegrityError")])
        sent = json.dumps(_PostHogStub.events, ensure_ascii=False)
        self.assertIn("INSERT INTO", sent)
        self.assertNotIn("message-élève", sent)

    def test_a_failed_save_after_the_stream_is_reported_then_raised(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        self.refuse_messages_of("assistant")

        with mock.patch.object(
            llm_client, "client", _llm_streaming("réponse-tuteur")
        ):
            with self.assertRaises(IntegrityError):
                _ask_the_chat("Combien font 2 + 2 ?")
        client.shutdown()

        self.assertEqual(_exceptions(), [(EMAIL, "IntegrityError")])
        self.assertNotIn(
            "réponse-tuteur", json.dumps(_PostHogStub.events, ensure_ascii=False)
        )

    def test_what_the_cleanup_job_reports_goes_under_its_own_name(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})

        def fail_and_report():
            try:
                raise RuntimeError("cleanup")
            except RuntimeError as e:
                production_signals.report_caught_exception(e)

        with mock.patch.object(
            cleanup, "delete_old_conversations", side_effect=fail_and_report
        ):
            cleanup.cleanup_old_conversations()
        client.shutdown()

        self.assertEqual(_exceptions(), [("mathutrice-cleanup", "RuntimeError")])

    def fail_queries_on(self, table):
        def refuse(connection, cursor, statement, *rest):
            if f" {table}" in statement.replace("\n", " "):
                raise RuntimeError("refused")

        event.listen(app.engine, "before_cursor_execute", refuse)
        return lambda: event.remove(app.engine, "before_cursor_execute", refuse)

    def sent(self):
        return json.dumps(_PostHogStub.events, ensure_ascii=False)

    def test_an_error_each_route_catches_is_reported_once(self):
        for method, path, body, table in ROUTES_AND_THE_TABLE_THEY_NEED:
            with self.subTest(f"{method} {path}"):
                _PostHogStub.events = []
                client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
                browser = _signed_in()
                accept = self.fail_queries_on(table)
                try:
                    response = _send(browser, method, path, body)
                finally:
                    accept()
                client.shutdown()

                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.json(), {"ok": False, "error": "refused"})
                self.assertEqual(_exceptions(), [(EMAIL, "RuntimeError")])

    def test_a_refused_llm_call_is_reported_without_what_the_provider_quotes(self):
        error = _refused_by_the_provider(ANSWER)
        in_error = {"ok": False, "error": str(error)}
        corrected = {"ok": True, "correct": False, "feedback": ""}
        for path, body, status, answer in [
            ("/session/next", NOTION, 500, in_error),
            ("/session/feedback", FEEDBACK, 500, in_error),
            ("/session/evaluate_qro", QUESTION, 200, corrected),
        ]:
            with self.subTest(path):
                _PostHogStub.events = []
                client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
                llm = _llm_failing(_refused_by_the_provider(ANSWER))
                with mock.patch.object(llm_client, "client", llm):
                    response = _signed_in().post(path, json=body)
                client.shutdown()

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), answer)
                self.assertEqual(_exceptions(), [(EMAIL, "APIStatusError")])
                self.assertIn("Error code: 402", self.sent())
                self.assertNotIn(ANSWER, self.sent())

    def test_a_reply_that_cannot_be_read_is_reported_without_its_text(self):
        for path, body, error in [
            ("/session/feedback", FEEDBACK, "JSONDecodeError"),
            ("/session/evaluate_qro", QUESTION, "ValueError"),
        ]:
            with self.subTest(path):
                _PostHogStub.events = []
                client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
                llm = _llm_replying(f"Tu as répondu {ANSWER}")
                with mock.patch.object(llm_client, "client", llm):
                    response = _signed_in().post(path, json=body)
                client.shutdown()

                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["ok"])
                self.assertEqual(len(_exceptions()), 1)
                self.assertIn(f'"type": "{error}"', self.sent())
                self.assertNotIn(ANSWER, self.sent())

    def test_a_refused_row_is_reported_without_its_values(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        with app.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER refuse_message BEFORE INSERT ON session_history "
                "BEGIN SELECT RAISE(ABORT, 'refused'); END"
            )
        self.addCleanup(self.accept_messages)

        response = _signed_in().post(
            "/session/history", json={**HISTORY, "session_type": ANSWER}
        )
        client.shutdown()

        self.assertEqual(response.status_code, 500)
        self.assertEqual(len(_exceptions()), 1)
        self.assertIn("INSERT INTO", self.sent())
        self.assertNotIn(ANSWER, self.sent())

    def test_a_postgresql_refusal_is_reported_without_the_text_it_quotes(self):
        for refusal, text in [
            (
                psycopg2.errors.CheckViolation,
                f"new row violates a check\nDETAIL:  Failing row contains ({ANSWER}).\n",
            ),
            (
                psycopg2.errors.InvalidTextRepresentation,
                f'invalid input syntax for type uuid: "a\n[SQL: {ANSWER}"\n',
            ),
        ]:
            with self.subTest(refusal.__name__):
                _PostHogStub.events = []
                client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
                error = IntegrityError(
                    "INSERT INTO t", {}, refusal(text), hide_parameters=True
                )
                error.__cause__ = error.orig
                browser = _signed_in()

                with mock.patch.object(
                    session_generator, "get_competence_map_by_codes", side_effect=error
                ):
                    browser.get("/session/scores?notion_key=trigonometrie")
                client.shutdown()

                self.assertEqual(len(_exceptions()), 1)
                self.assertIn(refusal.__name__, self.sent())
                self.assertIn("[SQL: INSERT INTO t]", self.sent())
                self.assertNotIn(ANSWER, self.sent())

    @unittest.skipUnless(
        os.environ.get("TEST_POSTGRES_URL"), "TEST_POSTGRES_URL is not set"
    )
    def test_a_row_postgresql_refuses_is_reported_without_its_values(self):
        url = os.environ["TEST_POSTGRES_URL"]
        schema = f"test_{uuid4().hex}"
        server = create_engine(url)
        self.addCleanup(server.dispose)
        with server.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
        engine = create_engine(
            url,
            hide_parameters=True,
            connect_args={"options": f"-csearch_path={schema}"},
        )

        def drop_the_schema():
            engine.dispose()
            with server.begin() as connection:
                connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")

        self.addCleanup(drop_the_schema)
        migrations.upgrade(engine)
        app.seed_missing(engine, demo_accounts=True)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE session_history ADD CHECK (length(session_type) < 5)"
            )

        def session_on_postgresql():
            with Session(engine) as session:
                yield session

        app.app.dependency_overrides[get_session] = session_on_postgresql
        self.addCleanup(app.app.dependency_overrides.pop, get_session)
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})

        response = _signed_in().post(
            "/session/history", json={**HISTORY, "session_type": ANSWER}
        )
        client.shutdown()

        self.assertEqual(response.status_code, 500)
        self.assertIn("Failing row contains", response.json()["error"])
        self.assertEqual(_exceptions(), [(EMAIL, "IntegrityError")])
        self.assertIn("CheckViolation", self.sent())
        self.assertIn("INSERT INTO", self.sent())
        self.assertNotIn(ANSWER, self.sent())

    def test_a_test_reports_each_cause_of_its_missing_questions_once(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        timeout = APITimeoutError(httpx.Request("POST", "http://llm.invalid/v1"))
        errors = [timeout] + [_refused_by_the_provider(ANSWER) for _ in range(30)]
        llm = _llm_failing(*errors)
        browser = _signed_in()
        causes = [(EMAIL, "APITimeoutError"), (EMAIL, "APIStatusError")]

        with mock.patch.object(llm_client, "client", llm):
            response = browser.post(
                "/session/evaluation", json={**NOTION, "n_questions": 20}
            )
            second = browser.post("/session/positioning", json=NOTION)
        client.shutdown()

        self.assertEqual((response.status_code, second.status_code), (503, 503))
        self.assertGreater(llm.chat.completions.create.call_count, 20)
        self.assertEqual(_exceptions(), [*causes, causes[1]])
        self.assertNotIn(ANSWER, self.sent())

    def test_an_expected_refusal_sends_nothing(self):
        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        browser = _signed_in()
        unknown = {"notion_key": "inconnue"}

        refused = [
            browser.get("/session/check", params=unknown),
            browser.post("/session/positioning", json=unknown),
            browser.post("/session/next", json=unknown),
        ]
        saved = browser.post(
            "/session/history", json={**HISTORY, "started_at": "hier"}
        )
        client.shutdown()

        self.assertEqual([r.status_code for r in refused], [400, 400, 400])
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(_exceptions(), [])

    def test_the_answer_is_the_same_with_production_signals_on_or_off(self):
        self.assertIsNone(self.start_signals(POSTHOG_UNSET))
        answer_off = _ask_the_chat("Combien font 2 + 2 ?")

        client = self.start_signals({"POSTHOG_HOST": self.posthog_host})
        answer_on = _ask_the_chat("Combien font 2 + 2 ?")
        client.shutdown()

        self.assertEqual(answer_on, answer_off)

    def test_with_the_posthog_settings_unset_nothing_is_sent(self):
        self.assertIsNone(self.start_signals(POSTHOG_UNSET))

        answer = _ask_the_chat("Combien font 2 + 2 ?")

        self.assertTrue(answer.startswith("Erreur: Error code: 500"), answer)
        self.assertEqual(_PostHogStub.events, [])


if __name__ == "__main__":
    unittest.main()

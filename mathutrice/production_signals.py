import re
from contextvars import ContextVar

posthog_client = None
_causes_reported = ContextVar("causes_reported", default=None)
_STATUS = re.compile(r"Error code: \d+")
_POSTGRESQL_REFUSAL = re.compile(
    r"(?P<class>\(psycopg2\.errors\.\w+\))(?P<text>.*)", re.DOTALL
)


def start_a_request():
    _causes_reported.set(set())


def report_caught_exception(exception):
    if posthog_client:
        posthog_client.capture_exception(exception)


def report_once_per_request(exception):
    cause = type(exception), getattr(exception, "status_code", None)
    reported = _causes_reported.get()

    if reported is not None:
        if cause in reported:
            return
        reported.add(cause)

    report_caught_exception(exception)


def _without_quoted_text(module, text):
    module = module or ""
    text = text or ""
    if module.split(".")[0] == "openai":
        status = _STATUS.match(text)
        return status.group() if status else "[redacted]"
    if module == "psycopg2.errors":
        return "[redacted]"
    return _POSTGRESQL_REFUSAL.sub(_class_and_query, text)


def _class_and_query(refusal):
    _, query_mark, query = refusal["text"].rpartition("\n[SQL: ")
    return f"{refusal['class']} [redacted]{query_mark}{query if query_mark else ''}"


def described(error):
    kind = type(error)
    return f"{kind.__name__}: {_without_quoted_text(kind.__module__, str(error))}"


def without_quoted_texts(event):
    for error in event.get("properties", {}).get("$exception_list", []):
        error["value"] = _without_quoted_text(error.get("module"), error.get("value"))
    return event

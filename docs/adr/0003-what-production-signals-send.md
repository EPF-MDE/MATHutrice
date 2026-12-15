# Production signals leave out secrets and what Students write

When `POSTHOG_PROJECT_TOKEN` is set, MATHutrice sends its errors and logs to PostHog, a third party: what is sent cannot be taken back. An LLM endpoint can carry a secret in its URL path, Entra sends a sign-in code back in a query string, a failed query's error text holds its values, such as a Student's message, and an LLM reply can repeat a Student's answer. So these stay out of what is sent, at the cost of less detail when looking into an error:

- Logs: only the application's own records, and uvicorn's access log, are exported. HTTP libraries log full URLs, and a list of the loggers to refuse missed one, so every third-party record stays on the host.
- URLs: every exported log record loses its query strings, whichever logger wrote it. The redaction sits just before the export, so that a log handler added later is covered too.
- Database errors: SQLAlchemy hides the query's values.
- Messages: a log line or an error message about an LLM reply or a Student's answer describes it (its length, the kind of failure) and never quotes it.

## Consequences

- Nothing filters the content of the application's own records, nor an error's message: a new one must follow the last rule by itself.
- An LLM reply that is not valid JSON is diagnosed from its length and the parser's error, not from its text.
- The host's own log lines are not redacted.
- Within a request, PostHog captures by itself only an error that leaves it. An error the code catches, or one raised while a response is streaming, must be reported explicitly.
- A request's errors go under the signed-in user's email address. The conversation cleanup runs outside any request, so its errors go under a name of its own.

# Production signals leave out secrets and what Students write

When `POSTHOG_PROJECT_TOKEN` is set, MATHutrice sends its errors and logs to PostHog, a third party: what is sent cannot be taken back. An LLM endpoint can carry a secret in its URL path, Entra sends a sign-in code back in a query string, a failed query's error text holds its values, such as a Student's message, and an LLM reply can repeat a Student's answer. So these stay out of what is sent, at the cost of less detail when looking into an error:

- Logs: only the application's own records, and uvicorn's access log, are exported. HTTP libraries log full URLs, and a list of the loggers to refuse missed one, so every third-party record stays on the host.
- URLs: every exported log record loses its query strings, whichever logger wrote it. The redaction sits just before the export, so that a log handler added later is covered too.
- Database errors: SQLAlchemy hides the query's values. PostgreSQL's own text can quote a row or a value, so PostHog gets the class of its refusal and the query, never that text.
- Messages: a log line or an error message about an LLM reply or a Student's answer describes it (its length, the kind of failure) and never quotes it.
- LLM provider errors: a provider can quote the prompt, so the Student's answer, in its refusal. Of an error raised by the `openai` library, PostHog gets the type and the HTTP status, never the provider's text.

For database and LLM provider errors, the redaction sits just before the sending to error tracking, so that it covers the errors PostHog captures by itself and the causes of another error. A log line gets the same reduced text from `production_signals.described`.

## Consequences

- Nothing filters the content of the application's own records, nor an error's message: a new one must follow the rule on messages by itself, and a log line about a caught error must use `described`.
- An LLM reply that is not valid JSON is diagnosed from its length and the parser's error, not from its text.
- The host's own log lines are not redacted.
- Within a request, PostHog captures by itself only an error that leaves it. An error the code catches, or one raised while a response is streaming, must be reported explicitly.
- A request's errors go under the signed-in user's email address. The conversation cleanup runs outside any request, so its errors go under a name of its own.
- An evaluation or positioning test goes on when an LLM call fails. Each cause, an error type with its HTTP status, is reported once per request: an outage during a 20-question test sends one error, or one per distinct cause, not one per question. The log still has a line for each.
- The provider's own explanation of a refusal is not in PostHog, nor is PostgreSQL's: the name of a violated constraint, for instance, is not sent.

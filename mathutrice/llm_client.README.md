# The LLM client, `llm_client.py`

Every runtime LLM call goes through `complete` or `stream`, which hold the
`client` built from the three settings ADR-0002 describes. No other module calls
it. [ADR 0004](../docs/adr/0004-how-long-a-request-waits-for-the-llm.md) says why
the limits below are what they are.

## How long a user waits

- **One call** lasts at most `LLM_CALL_TIMEOUT` seconds, whole answer included,
  even if the LLM sends a byte from time to time.
- **One request** spends at most `LLM_REQUEST_DEADLINE` seconds: its calls, its
  waits for a place and its pauses before a retry all count. The clock starts
  with the request, in `start_the_request_deadline`. Outside a request, as on the
  command line, there is no deadline.
- **A chat** ends at the deadline too, even if the LLM's server only sends lines
  that keep the connection open. Before it, a chat ends when the server sends
  nothing for `LLM_CALL_TIMEOUT`; its whole answer may last longer than that.
- **Retries**: a 429, a 5xx or a lost connection is tried again twice, after the
  `Retry-After` the LLM gives, or 1 then 2 seconds. A call that lasted too long,
  or any other refusal such as a 402, is not. A pause that would pass the deadline
  is not waited.

At most `LLM_MAX_PARALLEL_CALLS` calls run at once in the whole application; the
others wait in order of arrival. A call that pauses gives its place back. Every
route runs its LLM work in a thread, through `in_a_thread` or `each_in_a_thread`,
and closes its database session first: the event loop and the database
connections stay free for other users.

## What a failure becomes

`LLMError` covers every failure of the LLM or of its limits. An empty reply is a
`ValueError`, like a reply that is not the JSON asked for.

| Who calls | On failure |
| --- | --- |
| `fonctions_python/base_generator.py`, `call_llm` | An invalid reply is asked again, up to `MAX_RETRIES`. An `LLMError` goes up to the caller |
| `fonctions_python/main.py`, `generate_mixed_test` | The two tests lose that question, the log says why, the next one is tried. The answer holds `n_questions_asked` and `n_questions`, the number delivered, and the page shows both before the first question of a shorter test. With no question at all the route answers 503 and an error the page shows |
| `sessions/_routes.py`, the training routes | 500 with the error: an empty list would make the page ask again without end |
| `sessions/_routes.py`, `feedback_endpoint` | 500 for the feedback itself; the diagnosis that follows is left out |
| `fonctions_python/chatbot.py`, `chat_stream_with_history` | `Erreur: ...` in the stream, as if it were the answer, and a report to PostHog when it is on |
| `fonctions_python/type_questions/qro_generator.py`, `is_correct_llm` | A warning, then the plain string comparison |

## Not to be confused with

[`README.md`](README.md) in this same directory, which documents the package
boundary rules enforced by `tach check`. It is a different document about a
different thing and is unaffected by any of this.

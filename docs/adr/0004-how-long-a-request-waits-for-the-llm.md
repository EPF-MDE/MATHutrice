# A request waits at most 270 seconds for the LLM, and answers with what it has

A test makes one LLM call or more per question while its request waits. With the `openai` library's defaults, ten minutes per call and two retries, one hung call held a Student for half an hour, and one refused call threw away every question already prepared. A Student must have an answer within 5 minutes. So each call now lasts at most `LLM_CALL_TIMEOUT` (60 seconds), and each request at most `LLM_REQUEST_DEADLINE` (270 seconds), which leaves 30 seconds to answer. At the deadline a test is delivered with the questions ready by then, or with an error when there is none.

## Considered options

- The library's own timeout and retries: its timeout applies to each read, so an LLM that sends one byte at a time never reaches it, and its pauses would hold one of the `LLM_MAX_PARALLEL_CALLS` places. Each call therefore runs in its own thread, which is abandoned when the time is up, and the retries are ours. A chat waits for each piece of its answer the same way, until the deadline of its request.
- A background job with a page that asks for its progress: no request would be long, but it needs a job store and a new page. To be reconsidered if the reverse proxy cannot wait 330 seconds.

## Consequences

- The reverse proxy must wait longer than the deadline on `/session/`.
- An abandoned call may still run at the LLM after its place was given to another.

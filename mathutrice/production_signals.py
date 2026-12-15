"""The PostHog client, and the reports sent through it.

app.py starts the client in its lifespan and sets it here; the packages report
through it without importing app.py.
"""

# None unless POSTHOG_PROJECT_TOKEN is set. Read it as
# production_signals.posthog_client: an imported name would keep the None.
posthog_client = None


def report_caught_exception(exception):
    """Reports an exception the code catches and answers for itself.

    The request's context captures only an exception that leaves it, so one
    caught on the way never reaches Error tracking unless it is reported here.
    The report carries the context's identity, like any other. Does nothing
    when POSTHOG_PROJECT_TOKEN is unset.
    """
    if posthog_client:
        posthog_client.capture_exception(exception)

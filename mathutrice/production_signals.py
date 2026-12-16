posthog_client = None


def report_caught_exception(exception):
    if posthog_client:
        posthog_client.capture_exception(exception)

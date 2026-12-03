"""The window of the Insights charts: ?days=7|30|90, 30 when it is missing or not one of them."""

WINDOWS = (7, 30, 90)
DEFAULT_WINDOW = 30


def window_days(request):
    try:
        days = int(request.query_params.get('days', DEFAULT_WINDOW))
    except (TypeError, ValueError):
        return DEFAULT_WINDOW
    return days if days in WINDOWS else DEFAULT_WINDOW

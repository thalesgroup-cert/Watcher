import threading

_thread_locals = threading.local()


def get_current_user():
    return getattr(_thread_locals, 'user', None)


class CurrentUserMiddleware:
    """Keep the request user in thread-local storage for the signals. Knox tokens (cookie or header) are resolved by DRF after the middleware, so its authenticator is called here."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            _thread_locals.user = user
        else:
            # Knox token auth happens at DRF view level; resolve it manually here.
            try:
                from knox.auth import TokenAuthentication
                from accounts.core import KNOX_COOKIE
                cookie = request.COOKIES.get(KNOX_COOKIE)
                if cookie:
                    result = TokenAuthentication().authenticate_credentials(cookie.encode('utf-8'))
                else:
                    result = TokenAuthentication().authenticate(request)
                _thread_locals.user = result[0] if result else None
            except Exception:
                _thread_locals.user = None

        response = self.get_response(request)
        _thread_locals.user = None
        return response

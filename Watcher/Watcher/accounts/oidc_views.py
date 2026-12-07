import logging

from django.contrib.auth.models import update_last_login
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from mozilla_django_oidc.views import OIDCAuthenticationCallbackView
from knox.models import AuthToken

from .core import set_auth_cookies

logger = logging.getLogger('watcher')


class SSOCallbackView(OIDCAuthenticationCallbackView):
    """
    The OIDC callback issues a Knox token instead of a session and hands it to the SPA as an httpOnly cookie (never in the
    address, history or logs); the SPA sees ?sso=1 and asks who is signed in.
    """

    def login_success(self):
        user = self.user

        if not user or not user.is_authenticated:
            logger.error("OIDC: user is not authenticated")
            return self.login_failure()

        update_last_login(None, user)
        _, raw_token = AuthToken.objects.create(user)
        logger.info('OIDC SSO: Knox token issued for user %s', user.username)

        response = redirect('/?sso=1')
        set_auth_cookies(self.request, response, raw_token)
        get_token(self.request)
        return response

    def login_failure(self):
        logger.warning('OIDC SSO: authentication failure')
        return redirect('/?sso_error=1#/login')

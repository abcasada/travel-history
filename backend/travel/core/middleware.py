from django.db import transaction

from .rls import set_context


class RlsContextMiddleware:
    """Wraps each request in a transaction carrying the RLS user context.

    Must sit after SessionMiddleware and replace AuthenticationMiddleware's position: it seeds
    `app.user_id` from the session so the user row itself is readable, resolves `request.user`,
    then re-sets the context to the resolved user (or clears it for anonymous/inactive users).

    Responses are fully rendered inside the transaction. Streaming responses must not query the
    database while streaming (they would run without a context and see nothing).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.contrib.auth import get_user, logout
        from django.contrib.auth.models import AnonymousUser

        from travel.accounts import sessions

        session_uid = request.session.get("_auth_user_id")
        with transaction.atomic():
            set_context(int(session_uid) if session_uid else None)
            user = get_user(request)
            request.user = user
            check = sessions.recheck(request) if user.is_authenticated else sessions.Recheck.ALLOW
            if check is not sessions.Recheck.ALLOW:
                # The provider hasn't vouched for this session recently enough (F-3): this
                # request is signed out, so the next sign-in asks the provider again. Within the
                # grace the session stays for the writes still on their way (D-122); past it, it
                # ends.
                if check is sessions.Recheck.END:
                    logout(request)
                else:
                    request.user = AnonymousUser()
                request.sign_in_check_due = True
                user = request.user
            set_context(user.pk if user.is_authenticated else None)
            response = self.get_response(request)
            if hasattr(response, "render") and callable(response.render):
                response = response.render()
        return response


API_CACHE_CONTROL = "private, no-store"


class ApiNoStoreMiddleware:
    """`Cache-Control: private, no-store` on every `/api/` answer that doesn't set its own (41a
    F-13, delta review M-8, D-410): JSON answers can carry secrets (a new upload token and its
    pairing link, an invite link) and private data, and neither the browser's disk cache nor
    any proxy should keep them. Endpoints that may be reused set their own value and keep it:
    photo files (`private, max-age=3600`) and history tiles (`private, max-age=300`). It sits
    near the top of MIDDLEWARE, so the guard's and the body limit's answers get it too."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path_info.startswith("/api/") and not response.has_header("Cache-Control"):
            response["Cache-Control"] = API_CACHE_CONTROL
        return response

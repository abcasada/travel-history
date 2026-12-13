"""Public pages carry no session and set no cookie (permissions.md §6.5, D-420)."""

from django.http import HttpRequest, HttpResponse

PUBLIC_PAGE_PREFIXES = ("/t/", "/u/", "/pm/")


def is_public_page(path: str) -> bool:
    return path.startswith(PUBLIC_PAGE_PREFIXES)


class PublicPagesMiddleware:
    """Before the session and CSRF middleware: a public page's request loses its cookies, so a
    signed-in visitor's session is never loaded, re-checked or ended there, and its response
    sets none."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not is_public_page(request.path_info):
            return self.get_response(request)
        request.META.pop("HTTP_COOKIE", None)
        request.COOKIES = {}
        response = self.get_response(request)
        response.cookies.clear()
        return response

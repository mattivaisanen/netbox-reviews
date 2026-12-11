from django.core.exceptions import PermissionDenied
from django.utils.http import url_has_allowed_host_and_scheme

PAGE_SIZE = 50


def safe_return_url(request, default):
    """The return_url the page was given, if it stays on this site."""
    url = request.POST.get('return_url') or request.GET.get('return_url')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}):
        return url
    return default


def require(request, *perms):
    if not request.user.has_perms(perms):
        raise PermissionDenied


def error_text(error):
    """A ValidationError or PermissionDenied as one line for messages."""
    return ' '.join(getattr(error, 'messages', None) or [str(error)])

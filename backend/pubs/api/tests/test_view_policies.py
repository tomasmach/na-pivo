"""DRF defaults to no authentication, so every endpoint must decide auth, permissions and throttling itself."""

from django.urls import URLResolver, get_resolver
from rest_framework.views import APIView

POLICY = (
    ("authentication_classes",),
    ("permission_classes",),
    ("throttle_classes", "throttle_scope"),
)


def _views(patterns):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _views(pattern.url_patterns)
            continue
        view = getattr(pattern.callback, "cls", None)
        if view and issubclass(view, APIView):
            yield view


def _declares(view, attrs):
    return any(attr in cls.__dict__ for cls in view.__mro__ if cls.__module__.startswith("pubs.") for attr in attrs)


def test_every_api_view_declares_auth_permissions_and_throttle():
    missing = sorted(
        {
            f"{view.__module__}.{view.__name__} lacks {attrs[0]}"
            for view in _views(get_resolver().url_patterns)
            for attrs in POLICY
            if not _declares(view, attrs)
        }
    )
    assert missing == []

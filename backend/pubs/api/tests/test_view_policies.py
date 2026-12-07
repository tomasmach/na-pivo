"""DRF defaults to no authentication and no throttle, so every endpoint must set auth, permissions and throttles itself."""

from django.urls import URLResolver, get_resolver
from rest_framework.views import APIView

POLICIES = ("authentication_classes", "permission_classes", "throttle_classes")


def _views(patterns):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _views(pattern.url_patterns)
            continue
        view = getattr(pattern.callback, "cls", None)
        if view and issubclass(view, APIView):
            yield view


def test_every_api_view_sets_auth_permissions_and_throttles():
    missing = sorted(
        {
            f"{view.__module__}.{view.__name__} lacks {policy}"
            for view in _views(get_resolver().url_patterns)
            for policy in POLICIES
            if getattr(view, policy) is getattr(APIView, policy)
        }
    )
    assert missing == []

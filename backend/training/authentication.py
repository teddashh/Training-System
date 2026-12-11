from rest_framework.authentication import SessionAuthentication
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class CsrfSessionAuthentication(SessionAuthentication):
    """Require CSRF on unsafe requests even before login or in guest sessions."""

    def authenticate(self, request):
        if request.method not in ("GET", "HEAD", "OPTIONS", "TRACE"):
            self.enforce_csrf(request)
        return super().authenticate(request)


class VisitorAnonRateThrottle(AnonRateThrottle):
    """Give verified link visitors separate API allowances behind the shared proxy."""

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            return None
        session = getattr(request, "session", None)
        for name in ("guest_invitation", "guest_training_visitor"):
            visitor = session.get(name) if session is not None else None
            if visitor:
                return self.cache_format % {
                    "scope": self.scope,
                    "ident": f"{name}:{visitor}",
                }
        return super().get_cache_key(request, view)


class SignedInUserRateThrottle(UserRateThrottle):
    """Leave anonymous traffic to VisitorAnonRateThrottle instead of a second peer bucket."""

    def get_cache_key(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return None
        return super().get_cache_key(request, view)

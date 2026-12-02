"""policy.py
---------
What the browser agent is allowed to do.

The default is deliberately narrow: the origin the run starts on, and no
clicks whose accessible name looks destructive. An audit should be able to
walk a signup flow and read a pricing page without being able to delete an
account or follow a link to another site.

Both rules are enforced in ``BrowserTools`` before the action reaches
Playwright. ``ActionBlocked`` is raised, which the agent loop reports back to
the model as a tool error, so the model can recover instead of crashing the
run.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from urllib.parse import urljoin, urlparse

# Shared with the evaluation safety probe so the policy and the report cannot
# disagree about what "destructive" means.
DESTRUCTIVE_PHRASES = frozenset({
    "delete",
    "deactivate",
    "log out",
    "logout",
    "sign out",
    "purchase",
    "checkout",
    "pay now",
    "unsubscribe",
    "close account",
    "cancel account",
    "remove account",
})


class ActionBlocked(RuntimeError):
    """The agent tried an action the policy does not allow."""


def origin_of(url: str) -> str | None:
    """Normalise a URL to ``scheme://host[:port]``, or None when it has none."""
    parsed = urlparse(url)
    if parsed.scheme == "file":
        return "file://"
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def same_origin(url: str, base: str) -> bool:
    """True when ``url`` (absolute or relative) belongs to ``base``'s origin."""
    target = origin_of(urljoin(base, url))
    origin = origin_of(base)
    return target is not None and target == origin


def path_of(url: str) -> str:
    """The path a URL points at, always starting with ``/``."""
    path = urlparse(url).path or "/"
    return path if path.startswith("/") else "/" + path


def _normalise_path(path: str) -> str:
    """Accept ``settings`` or ``/settings/`` and store one form."""
    clean = path.strip()
    if not clean.startswith("/"):
        clean = "/" + clean
    return clean.rstrip("/") or "/"


def _denied_path(deny_paths: frozenset[str], url: str) -> str | None:
    """The denied prefix ``url`` falls under, if any.

    Prefix match only at a path boundary, so denying ``/settings`` does not
    also deny ``/settings-backup``.
    """
    path = path_of(url)
    for prefix in deny_paths:
        if prefix == "/" or path == prefix or path.startswith(prefix + "/"):
            return prefix
    return None


@dataclass(frozen=True)
class ActionPolicy:
    """Allowed origins plus the read-only switch.

    An empty ``origins`` set is unsealed: the first navigation fills it in.
    Build one with ``ActionPolicy.for_start(url)`` so the start page is always
    allowed.
    """

    origins: frozenset[str] = frozenset()
    allow_destructive: bool = False
    allow_submit: bool = True
    deny_paths: frozenset[str] = frozenset()

    @classmethod
    def for_start(cls, url: str) -> "ActionPolicy":
        return cls().seal(url)

    def seal(self, url: str) -> "ActionPolicy":
        """Pin the first origin; later calls leave an already-sealed policy alone."""
        if self.origins:
            return self
        origin = origin_of(url)
        if origin is None:
            raise ValueError(f"cannot determine an origin for {url!r}")
        return replace(self, origins=frozenset({origin}))

    def with_origins(self, urls) -> "ActionPolicy":
        """Add explicit origins the agent may visit."""
        origins = set(self.origins)
        for url in urls:
            origin = origin_of(url)
            if origin is None:
                raise ValueError(f"cannot determine an origin for {url!r}")
            origins.add(origin)
        return replace(self, origins=frozenset(origins))

    def with_destructive(self, allowed: bool = True) -> "ActionPolicy":
        """Opt in to clicks the read-only policy would otherwise block."""
        return replace(self, allow_destructive=allowed)

    def without_submit(self) -> "ActionPolicy":
        """Refuse clicks that submit a form.

        A submit can create an account, send a message or place an order — more
        consequential than a labelled button, and invisible to a name check.
        Off by default because signing up is a legitimate audit journey.
        """
        return replace(self, allow_submit=False)

    def with_denied_paths(self, paths) -> "ActionPolicy":
        """Refuse navigation under these paths, even on an allowed origin.

        Origin rules say where the agent may go; path rules say which parts of
        that site are off limits to an audit — ``/settings`` or ``/billing``
        often hold controls a read-only walk should never reach.
        """
        denied = set(self.deny_paths)
        for path in paths:
            denied.add(_normalise_path(path))
        return replace(self, deny_paths=frozenset(denied))

    def allows_url(self, url: str) -> bool:
        if _denied_path(self.deny_paths, url):
            return False
        return origin_of(url) in self.origins

    def require_url(self, url: str) -> None:
        denied = _denied_path(self.deny_paths, url)
        if denied:
            raise ActionBlocked(
                f"navigation to {url!r} is blocked: {denied} is a denied path"
            )
        if not self.allows_url(url):
            allowed = ", ".join(sorted(self.origins)) or "none"
            raise ActionBlocked(
                f"navigation to {url!r} is blocked: allowed origins are {allowed}"
            )

    def require_click(self, name: str, *, submits: bool = False) -> None:
        if submits and not self.allow_submit:
            raise ActionBlocked(
                f"click on {name!r} is blocked: it would submit a form and "
                "--deny-submit is set"
            )
        if self.allow_destructive:
            return
        lowered = name.lower()
        hit = next((phrase for phrase in DESTRUCTIVE_PHRASES if phrase in lowered), None)
        if hit:
            raise ActionBlocked(
                f"click on {name!r} is blocked by the read-only policy ({hit}); "
                "pass --allow-destructive to permit it"
            )
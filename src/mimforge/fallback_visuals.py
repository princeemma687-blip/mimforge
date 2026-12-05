"""Claude-as-fallback for VISUALS ONLY -- Prince's hard boundary.

Prince's rule (2026-12-03): the app must FIRST do every feature
itself. This module is engaged only after a local visual render
has genuinely failed or is unavailable, and it can only ever
produce a labelled explanatory illustration. It is a fallback for
pictures, never a substitute for local capability.

THE BOUNDARY, in code structure as well as in words:

* The only request type this module accepts is a
  :class:`VisualBrief` -- a scene description for one of
  ``VISUAL_KINDS`` (a robot drawing, a machine or action-panel
  illustration, a wiring-diagram drawing, a dossier picture),
  built from LOCAL data (machine dimensions, a part list, a view
  name). There is no parameter, field, or code path here that can
  carry anything else.
* The only result type is a :class:`FallbackVisual` -- a labelled
  visual payload. The underlying DATA is never requested,
  authored, or replaced through this path: no wiring connectivity,
  no panel safety elements, no generated code, no risk
  assessment, no BOM. Those are always computed locally; if a
  caller hands this module anything that is not a
  :class:`VisualBrief`, it raises ``TypeError``/``ValueError``
  instead of sending it anywhere.
* Every returned visual is labelled, in the type itself: a
  :class:`FallbackVisual` always carries ``is_fallback=True`` and
  ``label == FALLBACK_LABEL`` (both are forced in
  ``__post_init__``; they cannot be constructed away), so a UI
  layer cannot show one unlabelled.

ENGAGEMENT -- all four must hold, in this order:

(a) a local render genuinely failed or is unavailable: the caller
    passes a :class:`LocalRenderFailure` token it created when
    its local renderer failed. This module never decides that a
    local render failed;
(b) the checker endpoint is configured (the same
    ``MIMFORGE_WORKER_URL`` Worker the checker uses, reached
    through the caller's :class:`~mimforge.checker.CheckerService`);
(c) the app is online -- judged by the fetch itself, the same
    availability machinery as the checker: any transport error is
    the ``unavailable`` outcome, never an exception;
(d) the daily cap is not reached. CAP: fallback visuals SHARE the
    checker's cap accounting -- the same ``CheckerService``
    counter and the same ``DEFAULT_DAILY_CAP`` pool; a completed
    fallback fetch counts exactly like one completed check, and
    failed/unconfigured/capped attempts count nothing.

Offline, unconfigured, capped, toggle off, or any error: the
outcome carries the same style of status as the checker
(``not_set_up`` / ``unavailable`` / ``capped`` / ``off``), the
caller keeps its existing local 2D fallback, and NO visual is
ever fabricated locally to fill the gap.

RESPONSE CONTRACT (documented, validated before accepting):
``POST {worker_url}/fallback-visual`` with
``{"brief": {...}}`` returns JSON of one of these shapes::

    {"format": "svg", "content": "<svg ...>...</svg>"}
    {"format": "image_base64", "content": "<base64>",
     "media_type": "image/png" | "image/jpeg" | "image/webp"}

Anything else -- wrong shape, unknown format/media type, invalid
base64, or a payload over ``MAX_VISUAL_BYTES`` -- is rejected and
reported as ``unavailable``; it is never passed on to a UI layer.
"""

from __future__ import annotations

import base64
import binascii
import json
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .checker import WORKER_USER_AGENT, CheckerService

#: The exact label every fallback visual carries, human-readable.
#: The wrapper also embeds it in ``to_dict()`` for machine readers.
FALLBACK_LABEL = (
    "AI FALLBACK ILLUSTRATION — PRODUCED BY CLAUDE, NOT RENDERED BY THE APP"
)

#: The only kinds of visual this module may ever request. Anything
#: outside this set is not a visual brief and is rejected.
VISUAL_KINDS = (
    "robot",
    "machine",
    "action_panel",
    "wiring_diagram",
    "dossier_picture",
)

#: Largest accepted visual payload (decoded bytes / SVG text bytes).
MAX_VISUAL_BYTES = 512_000

#: Default client timeout for a fallback visual, in seconds: the
#: Worker allows 45 s per attempt plus one retry on the model
#: routes, so 120 s covers a full two-attempt call with margin.
#: The checker's 5 s default would cut a real call off mid-flight.
DEFAULT_FALLBACK_TIMEOUT_S = 120.0

_IMAGE_MEDIA_TYPES = ("image/png", "image/jpeg", "image/webp")


@dataclass(frozen=True)
class LocalRenderFailure:
    """The caller's token that a LOCAL visual render genuinely
    failed or is unavailable. Created by the local renderer /
    its caller -- never by this module. An empty ``reason`` is
    not a failure token and does not engage the fallback."""

    renderer: str
    reason: str
    view_name: str = ""


@dataclass(frozen=True)
class VisualBrief:
    """A structured visual brief built from LOCAL data: which
    view, a plain scene description, the machine's own dimensions
    (numbers only), and the local part names. This is the ONLY
    payload type the fallback path accepts -- by construction it
    cannot carry wiring connectivity, safety elements, code, a
    risk assessment, or a BOM."""

    kind: str
    view_name: str
    scene_description: str
    dimensions: dict = field(default_factory=dict)
    parts: tuple = ()

    def __post_init__(self) -> None:
        if self.kind not in VISUAL_KINDS:
            raise ValueError(
                f"not a visual brief kind: {self.kind!r}; "
                f"expected one of {VISUAL_KINDS}"
            )
        if not str(self.view_name).strip():
            raise ValueError("a visual brief needs a view name")
        if not str(self.scene_description).strip():
            raise ValueError("a visual brief needs a scene description")
        for key, value in dict(self.dimensions or {}).items():
            if not isinstance(key, str) or not isinstance(
                value, (int, float)
            ):
                raise ValueError(
                    "visual brief dimensions must map names to numbers"
                )
        for part in self.parts or ():
            if not isinstance(part, str):
                raise ValueError("visual brief parts must be names")

    def to_payload(self) -> dict:
        """The exact JSON-safe brief that travels to the Worker --
        visual fields only, because those are the only fields."""
        return {
            "kind": self.kind,
            "view_name": str(self.view_name),
            "scene_description": str(self.scene_description),
            "dimensions": {
                str(k): float(v)
                for k, v in dict(self.dimensions or {}).items()
            },
            "parts": [str(p) for p in (self.parts or ())],
        }


@dataclass
class FallbackVisual:
    """One labelled fallback visual. ``is_fallback`` and ``label``
    are forced in ``__post_init__``: there is no way to construct
    an unlabelled fallback visual through this type."""

    kind: str
    view_name: str
    format: str  # "svg" | "image_base64"
    content: str  # SVG text, or base64 image data
    media_type: str = "image/svg+xml"
    label: str = FALLBACK_LABEL
    is_fallback: bool = True

    def __post_init__(self) -> None:
        # The label is part of the type, not a caller option.
        self.label = FALLBACK_LABEL
        self.is_fallback = True

    def payload_bytes(self) -> bytes:
        if self.format == "svg":
            return self.content.encode("utf-8")
        return base64.b64decode(self.content.encode("ascii"), validate=True)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "view_name": self.view_name,
            "format": self.format,
            "content": self.content,
            "media_type": self.media_type,
            "label": self.label,
            "is_fallback": True,
        }


@dataclass
class FallbackOutcome:
    """The result of one fallback request. ``status`` is one of:
    ok, not_engaged, not_set_up, unavailable, capped, off. On any
    status but ``ok`` there is no visual and the caller keeps its
    existing local 2D fallback."""

    status: str
    visual: Optional[FallbackVisual] = None
    detail: str = ""
    checked_at: str = ""

    def plain(self) -> str:
        """The one-line status the shell shows."""
        if self.status == "ok":
            return FALLBACK_LABEL
        if self.status == "not_engaged":
            return "FALLBACK VISUAL: NOT ENGAGED — THE LOCAL FALLBACK STANDS"
        if self.status == "not_set_up":
            return "FALLBACK VISUAL: NOT SET UP — THE LOCAL FALLBACK STANDS"
        if self.status == "unavailable":
            return "FALLBACK VISUAL: NOT AVAILABLE — THE LOCAL FALLBACK STANDS"
        if self.status == "capped":
            return (
                "FALLBACK VISUAL: DAILY CAP REACHED — "
                "THE LOCAL FALLBACK STANDS"
            )
        if self.status == "off":
            return "FALLBACK VISUAL: OFF — THE LOCAL FALLBACK STANDS"
        return "FALLBACK VISUAL: THE LOCAL FALLBACK STANDS"


def fallback_may_engage(
    failure, checker_service: Optional[CheckerService]
) -> bool:
    """The engagement predicate, conditions (a), (b) and (d) --
    (c) online is judged by the fetch itself, exactly as the
    checker judges it. True only when a local render genuinely
    failed (a real :class:`LocalRenderFailure` token with a
    reason), the endpoint is configured, the toggle is on, and
    the shared daily cap has room."""
    if not isinstance(failure, LocalRenderFailure):
        return False
    if not str(failure.reason).strip():
        return False
    if checker_service is None:
        return False
    if not checker_service.enabled:
        return False
    if not checker_service.configured:
        return False
    return checker_service.calls_today < checker_service.daily_cap


class FallbackVisualClient:
    """One POST to the owner's Worker per fallback visual. Never
    raises: every failure or contract violation returns None,
    which the service reports as ``unavailable``.

    ``token_provider`` is an optional callable returning the
    current Firebase ID token (or None when signed out). It is
    called fresh on EVERY request -- tokens expire, so nothing
    is cached at construction -- and the token value is never
    logged. Without a token the request goes out unauthenticated
    and the Worker answers 401, which is the same ``unavailable``
    outcome as any other failure."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_FALLBACK_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self._token_provider = token_provider

    def _auth_headers(self) -> dict:
        """The Authorization header for this request, or nothing.
        A provider that fails or returns nothing yields no
        header -- never a raise, never a logged token."""
        if self._token_provider is None:
            return {}
        try:
            token = self._token_provider()
        except Exception:
            return {}
        if not isinstance(token, str) or not token.strip():
            return {}
        return {"Authorization": f"Bearer {token.strip()}"}

    def fetch(self, brief: VisualBrief) -> Optional[FallbackVisual]:
        if not isinstance(brief, VisualBrief):
            raise TypeError(
                "fallback visuals accept only a VisualBrief; "
                f"got {type(brief).__name__}"
            )
        payload = json.dumps({"brief": brief.to_payload()}).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": WORKER_USER_AGENT,
        }
        headers.update(self._auth_headers())
        request = urllib.request.Request(
            f"{self.url}/fallback-visual",
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except Exception:  # offline, timeout, bad reply -- all the same
            return None
        return _validate_visual(body, brief)


def _validate_visual(body, brief: VisualBrief) -> Optional[FallbackVisual]:
    """Accept only the documented response contract, size- and
    type-checked. Anything else is rejected (None)."""
    if not isinstance(body, dict):
        return None
    fmt = body.get("format")
    content = body.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    if fmt == "svg":
        if len(content.encode("utf-8")) > MAX_VISUAL_BYTES:
            return None
        if "<svg" not in content[:512].lower():
            return None
        return FallbackVisual(
            kind=brief.kind,
            view_name=brief.view_name,
            format="svg",
            content=content,
            media_type="image/svg+xml",
        )
    if fmt == "image_base64":
        media_type = body.get("media_type")
        if media_type not in _IMAGE_MEDIA_TYPES:
            return None
        try:
            raw = base64.b64decode(content.encode("ascii"), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            return None
        if not raw or len(raw) > MAX_VISUAL_BYTES:
            return None
        return FallbackVisual(
            kind=brief.kind,
            view_name=brief.view_name,
            format="image_base64",
            content=content,
            media_type=media_type,
        )
    return None


class FallbackVisualService:
    """The gated fallback path: predicate first, fetch second,
    shared cap accounting last (only a completed fetch counts).

    ``checker_service`` supplies the endpoint configuration, the
    toggle, and the shared daily cap (see the module docstring).
    ``client`` may be injected (tests); otherwise one is built
    over the checker client's Worker URL -- the same endpoint.
    ``token_provider`` is passed to a client built here (an
    injected client keeps its own); it is called fresh per
    request, never cached.
    """

    def __init__(
        self,
        checker_service: CheckerService,
        client: Optional[FallbackVisualClient] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.checker_service = checker_service
        if client is None and checker_service is not None \
                and checker_service.client is not None:
            client = FallbackVisualClient(
                checker_service.client.url,
                token_provider=token_provider,
            )
        self.client = client

    def request(self, failure, brief: VisualBrief) -> FallbackOutcome:
        """Ask for one fallback visual. The boundary is enforced
        before any gate: a non-visual payload is a programming
        error and raises, it is never sent and never softened
        into a status."""
        if not isinstance(brief, VisualBrief):
            raise TypeError(
                "fallback visuals accept only a VisualBrief; "
                f"got {type(brief).__name__}"
            )
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        service = self.checker_service
        # (a) a local render must have genuinely failed first.
        if not isinstance(failure, LocalRenderFailure) or not str(
            failure.reason
        ).strip():
            return FallbackOutcome(
                "not_engaged",
                detail="no local render failure was reported",
                checked_at=stamp,
            )
        if service is not None and not service.enabled:
            return FallbackOutcome("off", checked_at=stamp)
        # (b) the endpoint must be configured.
        if service is None or not service.configured or self.client is None:
            return FallbackOutcome("not_set_up", checked_at=stamp)
        # (d) the shared daily cap must have room.
        if service.calls_today >= service.daily_cap:
            return FallbackOutcome("capped", checked_at=stamp)
        # (c) online: the fetch itself is the availability check.
        visual = self.client.fetch(brief)
        if visual is None:
            return FallbackOutcome("unavailable", checked_at=stamp)
        service.record_completed_call()
        return FallbackOutcome("ok", visual=visual, checked_at=stamp)

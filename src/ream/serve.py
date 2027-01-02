"""The production entrypoint. `Dockerfile`'s CMD runs uvicorn against
`ream.serve:app_from_env` with `--factory`, so uvicorn calls this once
at startup instead of importing a module-level `app` object -- the app
cannot exist until `DATABASE_URL` has been read and the schema migrated.
"""

import logging
import os
import signal
import sys
import threading

from ream import (
    comments,
    envnames,
    events,
    icons,
    internal_port,
    mail,
    maintenance,
    owner,
    partner,
    partner_in,
    plugin_api,
    rendercore,
    repack,
    scanners,
    settings,
    sinks,
    webhook,
)
from ream.app import create_app
from ream.db import Database

log = logging.getLogger("ream.serve")


def _arm_shutdown_signals(app, internal=None):
    """Wrap `app` so every held /events request ends as soon as this process is
    asked to stop.

    Why a signal handler and not a shutdown event: uvicorn runs the lifespan
    shutdown AFTER it has waited for in-flight requests to finish, and a
    request sleeping out a 280-second hold is exactly the in-flight request
    being waited for. By the time a shutdown handler ran, the platform would
    already have killed the process -- 30 seconds is the default grace period,
    and every waiting agent would see a request that simply never answers
    (measured 19 Sep 2026; `ream.events._shutdown` carries the evidence).

    The handler is installed when the LIFESPAN STARTUP arrives rather than at
    import, because uvicorn installs its own handlers first and would otherwise
    replace ours. Ours sets the flag and then delegates to whatever was there,
    so uvicorn's graceful shutdown still runs exactly as it did -- it just finds
    no request left to wait for.

    Arming happens through the ASGI scope, not through `add_event_handler`,
    because what `create_app` returns is a bare host-routing function and not a
    FastAPI object. The first version of this called `add_event_handler` on it
    and failed at startup with an AttributeError; the test that was supposed to
    cover it passed a stand-in that HAD that method, so the fake was the bug.
    A wrapper works against whatever `create_app` returns and cannot drift from
    it.
    """

    def install() -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                previous = signal.getsignal(sig)
            except (ValueError, OSError):  # pragma: no cover -- not the main thread
                continue

            def handler(signum, frame, _previous=previous):
                events.begin_shutdown()
                if callable(_previous):
                    _previous(signum, frame)

            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):  # pragma: no cover -- not the main thread
                continue

    async def armed(scope, receive, send):
        if scope["type"] == "lifespan":
            install()

            async def watching(message):
                # The app has finished shutting down: stop the core outbox sender.
                if message["type"] == "lifespan.startup.complete" and internal:
                    # The internal port answers only once the app has started.
                    await internal.start()
                if message["type"].startswith("lifespan.shutdown"):
                    if internal is not None:
                        await internal.stop()
                    plugin_api.stop_all()
                    sinks.stop(timeout=2.0)
                    comments.stop_sweeper(timeout=2.0)
                await send(message)

            await app(scope, receive, watching)
            return
        await app(scope, receive, send)

    return armed


def _arm_gallery_access_log() -> None:
    """Give the gallery access logger a handler, at INFO, on stdout.

    Required, not decorative. uvicorn runs with `--no-access-log` (a
    content-page URL carries its capability token in the path), and its logging
    config leaves the ROOT logger with no handlers at WARNING — so a plain
    `logging.getLogger(...).info(...)` anywhere in this app emits absolutely
    nothing. Measured, not assumed: applying uvicorn's own LOGGING_CONFIG and
    asking gives `effective level: WARNING, handlers on root: []`.

    That is the same shape as the bug this logging exists to fix — a thing that
    looks present and produces silence — so it gets its own handler and its own
    level rather than inheriting whatever the process happens to have.

    `propagate = False` keeps these lines out of any root handler a future
    change adds, so they cannot be duplicated or accidentally re-routed into a
    file alongside content-origin logging.
    """
    # `ream.auth` rides along: failed agent keys, one line each, never the
    # key (homelab-ij8.100). A burst of them is the thing worth seeing after the
    # fact, and it must not depend on logging's last-resort stderr handler.
    for name in ("ream.gallery.access", "ream.auth"):
        logger = logging.getLogger(name)
        if logger.handlers:
            continue
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False


def _warn_second_scan_off() -> None:
    """One warning when the retired ggshield variables are set and no `gitguardian` scanner
    is registered: the GitGuardian second scan then does not run at all (pages publish on the
    built-in scan only; agent comments are shown unscanned). Call it after the plug-ins load.

    A warning, not a refusal: a core-bare install (`REAM_PLUGINS=none`, no house plug-in) must
    still start, and a deployment may leave these two behind after moving the scan elsewhere.
    The line names the variables and never a value (presence only:
    `settings.retired_ggshield_set`)."""
    stale = settings.retired_ggshield_set()
    if not stale or scanners.SECOND_OPINION in scanners.registered():
        return
    log.warning(
        "%s set, but no %r scanner plug-in is loaded: the GitGuardian second scan is OFF"
        " (pages publish on the built-in scan only; agent comments are shown unscanned)."
        " The core no longer reads these; install the plug-in that registers the scanner,"
        " or unset them",
        ", ".join(stale),
        scanners.SECOND_OPINION,
    )


def _warn_mail_off() -> None:
    """One warning when the retired mail variables are set and no mail backend is registered:
    mail is then OFF (share-by-email is hidden). Call it after the plug-ins load. A warning,
    not a refusal, as `_warn_second_scan_off`; names the variables, never a value."""
    stale = settings.retired_mail_set()
    if not stale or mail.has_backend():
        return
    log.warning(
        "%s set, but no mail backend plug-in is loaded: mail is OFF (share-by-email is"
        " hidden). The core no longer reads these; install the plug-in that registers the"
        " mail backend, or unset them",
        ", ".join(stale),
    )


# The after-commit sink the house plug-in registers for the doorbell (step 9d).
DOORBELL_SINK = "doorbell"


def _warn_doorbell_off() -> None:
    """One warning when the retired doorbell variables are set and no sink named `doorbell` is
    registered: nothing then rings the owning agent's inbox (every event still reaches it
    through the journal, `GET /api/v1/events`). Call it after the plug-ins and the webhook
    sinks load. A warning, not a refusal, as `_warn_second_scan_off`; names the variables,
    never a value."""
    stale = settings.retired_nudge_set()
    if not stale or any(s.name == DOORBELL_SINK for s in sinks.registered()):
        return
    log.warning(
        "%s set, but no %r sink plug-in is loaded: the doorbell is OFF (agents still get"
        " every event from the journal). The core no longer reads these; install the"
        " plug-in that registers the sink, or unset them",
        ", ".join(stale),
        DOORBELL_SINK,
    )


def _warn_renderer_off() -> None:
    """One warning when no renderer is named (`REAM_RENDERER_URL`) and this process finds no
    browser either: thumbnails, the render checks and screenshots are then off. A warning, not
    a refusal: an image with no browser is a valid install when a renderer is named, and a
    fresh install without either still serves. Reads the settings at call time."""
    if settings.current().renderer_url or rendercore.available():
        return
    log.warning(
        "no REAM_RENDERER_URL is set and no browser was found: thumbnails, render checks"
        " and screenshots are OFF. Name a renderer (REAM_RENDERER_URL), or use an image"
        " that carries a browser"
    )


def app_from_env():
    """Read `DATABASE_URL`, migrate, and return the fail-closed host router
    `create_app` builds. Never includes the DSN -- or anything else read from
    the environment -- in the SystemExit message: a DSN carries the database
    password, and this message is the one thing a broken deploy is guaranteed
    to put in a log."""
    _arm_gallery_access_log()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL is not set")
    # Every problem with the settings at once (owner, origins, the partner groups),
    # before any connection is made; the message names variables and never a value.
    configured = settings.validate_for_serve()
    defaulted = settings.defaulted()
    if defaulted:
        log.warning(
            "fresh-install defaults in use for: %s (a deployment sets these)",
            ", ".join(defaulted),
        )
    if (
        not settings.is_loopback(configured.bind_host)
        and not configured.trusted_ip_header
    ):
        log.warning(
            "REAM_TRUSTED_IP_HEADER is not set and the server binds to a non-loopback"
            " address: rate limiting will key on the proxy's address, not the visitor's."
            " Behind a proxy, set it to the header your proxy writes (for example X-Real-IP);"
            " with no proxy, ignore this"
        )
    # The key files: a missing or malformed one stops the start the same way.
    try:
        partner_config = partner.config_from_env()
        inbound = partner_in.config_from_env(partner_config)
    except (partner.PartnerConfigError, partner_in.PartnerInboundConfigError) as exc:
        raise SystemExit(str(exc)) from None
    db = Database(dsn)
    db.migrate()
    # The owner id is stored in rows: a pod started with another one refuses to start
    # rather than read the owner's rows as a stranger's (owner.py).
    try:
        owner.check(db, configured.owner_id)
    except (owner.OwnerMismatch, owner.IdentityHeld) as exc:
        raise SystemExit(str(exc)) from None
    # Plug-ins register before anything serves; one that cannot stops the start.
    try:
        plugin_api.load()
        plugin_api.apply_schema(db)  # the plug-ins' own tables (API 1.2)
    except plugin_api.PluginError as exc:
        raise SystemExit(str(exc)) from None
    # The webhook sinks of REAM_SINKS_FILE, after the plug-ins so a name clash with one of
    # theirs is caught here too; a bad file stops the start (webhook.py).
    try:
        webhook.register_all()
    except webhook.WebhookConfigError as exc:
        raise SystemExit(str(exc)) from None
    # Step 9e-3: the database says a plug-in holds the partner bridge, but its stage is
    # not loaded here (removed without `artifacts-admin partner-bridge --release`?).
    partner.warn_if_owner_absent(db)
    _warn_second_scan_off()
    _warn_mail_off()
    _warn_doorbell_off()
    _warn_renderer_off()
    comments.start_sweeper(db)
    # The nightly backup and purge (maintenance.py). REAM_MAINTENANCE=off
    # turns it off, for tests that build the real app.
    if envnames.get("MAINTENANCE") != "off":
        maintenance.start(db)
        maintenance.start_image_sweep(db)
        threading.Thread(
            target=icons.draw_every_page, args=(db,), name="old-icons", daemon=True
        ).start()
    # The backfill of old versions into deltas, in the background, only when asked for
    # (REAM_PACK_VERSIONS=startup): the first run is watched, not automatic
    # (docs/agent/specs/2026-10-26-delta-versions-design.md, rollout step 2).
    if envnames.get("PACK_VERSIONS") == "startup":
        repack.start(db)
    # The partner bridge's sender: only when fully configured (partner.py).
    partner.start(db, partner_config)
    # The core outbox's sender, for every sink that delivers through it (sinks.py).
    # Breaker state and plug-in failure counts in the database: one view over all workers.
    sinks.bind(db)
    sinks.start(db)
    plugin_api.start_all(db)  # plug-in start hooks (API 1.2)
    # The optional second listener (REAM_INTERNAL_PORT): /healthz and the partner endpoint
    # only. Bound here, so a taken port stops the start; it starts serving on the main loop
    # when the lifespan startup completes, so it never answers before the app is up.
    internal = internal_port.maybe_create(db, inbound, configured)
    return _arm_shutdown_signals(create_app(db, inbound), internal)

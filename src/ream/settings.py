"""The service's settings, read at call time (docs/agent/specs/2026-11-04-core-and-plugins-design.md, 3.1).

Every `os.environ` read the SERVER makes goes through here (`scripts/guards/no-environ-guard.sh`
refuses one anywhere else, bar the start-up switches in serve.py and the command-line tools'
own variables). The variables are `REAM_*`; the old `ARTIFACTS_*` forms still work (envnames.py).

`current()` builds the object from the environment on every call and caches nothing, so a
test or a pod can change a value without an import-time freeze. There is no module-level
`SETTINGS`. `override(...)` layers values over the environment for one block (tests).

A blank variable is unset. Unset means NEUTRAL: nothing of the house is a default. A few
settings carry a fresh-install default (loopback gallery, owner `owner`); `defaulted()` names
the ones in use and the server logs them at start-up. A deployment that is not on loopback and
leaves `gallery_origin` unset refuses to start (`validate_for_serve`).

`owner_id` is a STORED value (`by`, `author`, `answered_by`, `actor`, folder owner), not
only a label: `owner.check` records it in `service_meta` and refuses to start on a database
written for another one.

SECRETS. Settings hold paths and ids (`..._KEY_FILE`), never a secret's value, and are never
printed: `Settings` has no field-listing `__repr__`. (The ggshield relay's address and token,
the Mailgun key with its API, domain and sender, and the doorbell's URL, agent, token and
timeout are no longer core settings: the house plug-in's `gitguardian` scanner, mail backend
and `doorbell` sink read their own, and core ignores them.)
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, fields
from urllib.parse import urlsplit

from ream import envnames

PRONOUNS = ("they", "he", "she")
# Validated like an agent name (`keys.AGENT_NAME`): the id is typed on command lines and
# stored where agent names live. Kept here too so this module imports nothing of the service.
OWNER_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_NAME_MAX = 80
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")

DEFAULT_OWNER_ID = "owner"
DEFAULT_OWNER_NAME = "the owner"
DEFAULT_OWNER_PRONOUN = "they"
# A fresh install: one port on loopback.
DEFAULT_GALLERY_ORIGIN = "http://localhost:8000"
DEFAULT_SCAN_SLOTS = 4
DEFAULT_BIND_HOST = "127.0.0.1"
# The port the image's CMD serves the main listener on: it mirrors the Dockerfile CMD's
# `--port` (`tests/test_internal_port.py` fails when they differ). The settings check
# refuses the internal port when it is this one. A main listener started on any other
# `--port` is not known here: a clash with it stops start-up when the internal
# listener binds (`internal_port.InternalListener`).
MAIN_PORT = 8000
# The command-line tools' endpoint when `REAM_API` is unset. This is OUR house's address,
# kept here so the many agents on several machines that run the tools with no variable set
# keep working (core-and-plugins design, slice 2). It moves into the house plug-in's client
# hook in slice 7, and the tools then have no default endpoint.
# Ream's own name since 23 Dec 2026: the old one, artifacts.tenfourty.site, answers for good, but
# a machine that shares it in the house DNS made every call wait 30 seconds.
HOUSE_DEFAULT_API = "https://ream.tenfourty.site/api/v1"

# The owner the command-line tools name in their own `--help` and news when the machine has
# no `REAM_OWNER_*` variables, which is nearly every agent's machine. OUR house's, kept
# here for the same reason as HOUSE_DEFAULT_API and removed with it in slice 7 (when the
# plug-in's client hook supplies them).
HOUSE_DEFAULT_OWNER = {
    "owner_id": "jeremy",
    "owner_name": "Jeremy",
    "owner_pronoun": "he",
}

# The all-or-none groups: a half-set group is a start-up problem naming the variables.
PARTNER_OUT = (
    "REAM_PARTNER_NAME",
    "REAM_PARTNER_EVENTS_URL",
    "REAM_PARTNER_SIGNING_KEY_FILE",
    "REAM_PARTNER_KEY_ID",
)
# Who may sign in to the gallery (`REAM_SIGN_IN_WHO`).
SIGN_IN_WHO = ("owner", "anyone")
# The values an on/off setting takes.
_SWITCH = {
    "1": True,
    "on": True,
    "true": True,
    "0": False,
    "off": False,
    "false": False,
}


def mcp_origin(url: str) -> str:
    """`url` as an origin to compare: lower-case scheme and host, the port only when it is
    not the scheme's default, no trailing slash. An `Origin` header and the setting compare
    equal through this whatever their case or an explicit default port."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        return url.strip().lower()
    if port is None or port == {"https": 443, "http": 80}.get(scheme):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


PARTNER_IN = ("REAM_PARTNER_INBOUND_KEYS_FILE", "REAM_PARTNER_INBOUND_HOST")

# Cove's trusted client hosts: an app from one of these is labelled Verified (MCP spec 5).
MCP_TRUSTED_DEFAULT = frozenset(
    {
        "claude.ai",
        "chatgpt.com",
        "vscode.dev",
        "zed.dev",
        "opencode.ai",
        "goose-docs.ai",
        "pi.dev",
    }
)
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST_NAME = re.compile(rf"^(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*$")
# What `host_list` answers for an entry that is not a bare host name.
BAD_LIST = object()


_RENDERER_HOST = re.compile(r"[A-Za-z0-9.-]+")


def _renderer_host_ok(host: str | None) -> bool:
    """A renderer's host: letters, digits, dots and hyphens only, or an IP address."""
    if not host:
        return False
    if _RENDERER_HOST.fullmatch(host):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def host_list(value: str):
    """A comma-separated host list setting: None when unset, an empty set for `none`, the
    lower-cased names otherwise, or `BAD_LIST` when an entry is not a bare host name (a
    scheme, a path, a port) or `none` is mixed with names."""
    value = value.strip().lower()
    if not value:
        return None
    if value == "none":
        return frozenset()
    names = [n.strip().removesuffix(".") for n in value.split(",")]
    if any(n == "none" or not _HOST_NAME.match(n) for n in names):
        return BAD_LIST
    return frozenset(names)


@dataclass(frozen=True, repr=False)
class Settings:
    owner_id: str = DEFAULT_OWNER_ID
    owner_name: str = DEFAULT_OWNER_NAME
    owner_pronoun: str = DEFAULT_OWNER_PRONOUN
    # Where people open the gallery; every link the service writes starts here.
    gallery_origin: str = DEFAULT_GALLERY_ORIGIN
    # The domain page content is served under, as `<id>.<content_domain>`; may carry a port.
    # Unset: `localhost` on the gallery's port when the gallery is on localhost.
    content_domain: str = ""
    api_host: str = ""
    # The gallery's PREVIOUS host name, kept answering after a move: it serves the agent API
    # as ever (agents' clients refuse redirects) and forwards every other path to the
    # gallery origin with a 308. Unset: no former host exists, every other name 404s.
    former_host: str = ""
    # The host that serves link views (live pages slice 4): `https://<link_host>/l/<page id>`.
    # Unset: a link pass is refused (`content._serve`). Checked at start-up (`_link_host_problems`).
    link_host: str = ""
    # Self-updating tools (clientlevel.py, selfupdate.py). The version (a tag or commit hash) a
    # tool older than the minimum level is told it is out of date, and a note of where tools
    # are installed from (advertised, never installed from: each tool has its own fixed source
    # and installs only that source's main branch). Unset: no source is advertised.
    client_install_source: str = ""
    # Unset: the zone of the host.
    display_tz: str = ""
    # The request header the proxy sets to the caller's address. Unset: the socket address.
    trusted_ip_header: str = ""
    # What the server binds to (the image sets 0.0.0.0). Only used to tell a local try-out
    # from a deployment at start-up.
    bind_host: str = DEFAULT_BIND_HOST
    # A second listener that serves only /healthz and the partner inbound endpoint
    # (`internal_port.py`). Unset: no second listener.
    internal_port: str = ""
    partner_name: str = ""
    partner_events_url: str = ""
    partner_signing_key_file: str = ""
    partner_key_id: str = ""
    partner_allow_http: str = ""
    partner_inbound_keys_file: str = ""
    partner_inbound_host: str = ""
    # `agent=office` pairs, comma-separated: which agent is which office in the partner's hub.
    # Unset: none. Decides whose page a hub question may stand on, and who asks there (hubpage.py).
    partner_offices: str = ""
    backup_dir: str = ""
    tools_dir: str = "/app/dist"
    browser: str = ""
    # A renderer running as its own process (`python -m ream.renderd`), as http://host:port.
    # Set: renders are sent there and this process never starts a browser (REAM_BROWSER is
    # not read). Unset: the browser runs in this process, as on a fresh install.
    renderer_url: str = ""
    # The command-line tools' endpoint (`REAM_API`); see HOUSE_DEFAULT_API.
    api_url: str = HOUSE_DEFAULT_API
    # Served text (3.4): what the service calls itself, the line under every shipped template,
    # the word after the kind on a template's eyebrow ("DESIGN . <host label>"), and the file holding
    # the notes about a proxy in front (see textvars.proxy_notes).
    product: str = "artifacts"
    footer: str = ""
    host_label: str = ""
    proxy_notes_file: str = ""
    # Which installed plug-ins to load (`ream.plugins` or `artifacts.plugins` entry points): unset = all,
    # `none` = none, `a,b` = only those (plugin_api.py).
    plugins: str = ""
    # The generic signed webhook sinks: a TOML file of `[[sink]]` tables (webhook.py).
    sinks_file: str = ""
    # An install's look: a TOML file of colour and font overrides (theme.py). Unset: the
    # standard look. A file that is unreadable or invalid refuses to start.
    theme_file: str = ""
    # How many page scans (the publish checks, the render findings, and the readers of a
    # large page's markup) one server process runs at once; the rest wait a few seconds,
    # then give up (scanslots.py). A positive whole number. Unset: 4.
    scan_slots: str = ""
    # MCP for people's agents (docs/agent/specs/2026-11-08-mcp-oauth-design.md, 3 and 12).
    # The origin `/mcp` is served on: the gallery origin or https://<api host>. Unset: no
    # `/mcp` anywhere (404).
    mcp_public_url: str = ""
    # Whether `/mcp` takes agent keys. Unset: yes while sign-in is off, no while it is on;
    # `0` with sign-in off refuses to start (section 7).
    mcp_accept_keys: str = ""
    # `on` turns the authorization server on: the discovery documents, open registration
    # and the sign-in challenge at `/mcp` (sections 4, 5 and 7). Unset: off.
    mcp_sign_in: str = ""
    # Hosts whose apps are labelled Verified on the consent screen (section 5). Unset:
    # MCP_TRUSTED_DEFAULT; `none`: no host is.
    mcp_trusted_client_hosts: str = ""
    # The only hosts whose apps may ask to connect, refused before anything is fetched.
    # Unset: any https host; `none`: no app at all.
    mcp_allowed_client_hosts: str = ""
    # The return hosts open registration accepts; `localhost` means loopback. Unset:
    # `localhost`; `none`: registration is off.
    mcp_self_registration_redirects: str = ""
    # Token lifetimes (section 9): an access token's seconds, a refresh token's idle days,
    # and an app's absolute cap in days. Unset: 3600, 30, 90 (the cap is the owner's to
    # decide; 90 until he does). Each must be a positive integer.
    mcp_access_token_ttl_secs: str = ""
    mcp_refresh_token_ttl_days: str = ""
    mcp_app_max_lifetime_days: str = ""
    # The upstream OpenID Connect provider the one reader signs in with (section 12; oidc.py).
    # Needed, all three, when sign-in is on. The secret is a FILE's path, never a value.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret_file: str = ""
    # Where the server-to-server calls to the provider go (discovery, token, key set), when the
    # issuer's public address is not one Ream should reach: scheme://host[:port], nothing else.
    # Unset: those calls go to the issuer. Needs the issuer; checks against the issuer unchanged.
    oidc_backchannel_url: str = ""
    # Unset: `openid profile email groups`.
    oidc_scopes: str = ""
    # The ID-token claim that names the person (unset: `preferred_username`) and the value it
    # must have for the one reader (unset: the owner id).
    oidc_owner_claim: str = ""
    oidc_owner_value: str = ""
    # The provider's `sub` of the one reader. Unset: the first owner sign-in pins issuer+sub in
    # `service_meta` and a later different sub is refused. Set, it wins over the pin.
    oidc_owner_subject: str = ""
    # Stored on the app; unused in the core (unset: `groups`).
    oidc_groups_claim: str = ""
    # Gallery sign-in (people design, slice 4): `on` puts a gate in front of the whole gallery
    # host, so a request without a live session is sent to the provider (the same REAM_OIDC_*
    # client as MCP sign-in, with `<gallery origin>/signin/callback` registered as a second
    # redirect address). Unset: off, and nothing about the gallery changes.
    gallery_sign_in: str = ""
    # Who may sign in to the gallery: `owner` (default) or `anyone` (refused to start while
    # `people.OPEN_SIGN_IN` is False).
    sign_in_who: str = "owner"

    def __repr__(self) -> str:
        return "Settings(...)"

    def problems(self) -> list[str]:
        """Every reason these values cannot serve, each naming the variable, never a value
        that could be a secret."""
        found = []
        if not OWNER_ID.fullmatch(self.owner_id):
            found.append(
                f"REAM_OWNER_ID must match {OWNER_ID.pattern!r}"
                " (lower-case letters, digits and hyphens, no spaces)"
            )
        if not self.owner_name.strip() or len(self.owner_name) > _NAME_MAX:
            found.append(f"REAM_OWNER_NAME must be 1 to {_NAME_MAX} characters")
        if self.owner_pronoun not in PRONOUNS:
            found.append(f"REAM_OWNER_PRONOUN must be one of {', '.join(PRONOUNS)}")
        parts = urlsplit(self.gallery_origin)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            found.append(
                "REAM_GALLERY_ORIGIN must be an origin such as https://gallery.example"
                " (scheme and host, no path)"
            )
        if not self.content_domain:
            found.append(
                "REAM_CONTENT_DOMAIN must be set: the domain pages are served under"
                " as <id>.<domain> (only a gallery on localhost has a default)"
            )
        elif "/" in self.content_domain or "@" in self.content_domain:
            found.append(
                "REAM_CONTENT_DOMAIN must be a domain such as example.com,"
                " optionally with :port, no scheme or path"
            )
        if "/" in self.api_host or "://" in self.api_host:
            found.append("REAM_API_HOST must be a host name, no scheme or path")
        if self.former_host:
            former = self.former_host.strip().lower().removesuffix(".")
            if "/" in self.former_host or "://" in self.former_host or ":" in former:
                found.append(
                    "REAM_FORMER_HOST must be a host name, no scheme, port or path"
                )
            elif former == (parts.hostname or "").lower():
                found.append(
                    "REAM_FORMER_HOST must differ from the host of REAM_GALLERY_ORIGIN"
                )
            elif former == self.api_host.strip().lower().removesuffix("."):
                found.append("REAM_FORMER_HOST must differ from REAM_API_HOST")
        found.extend(self._link_host_problems(parts.hostname or ""))
        if self.client_install_source and not re.fullmatch(
            r"git\+https://[A-Za-z0-9._~/:-]+", self.client_install_source
        ):
            found.append("REAM_CLIENT_INSTALL_SOURCE must be a git+https:// address")
        if self.trusted_ip_header and not _HEADER_NAME.fullmatch(
            self.trusted_ip_header
        ):
            found.append("REAM_TRUSTED_IP_HEADER must be one header name")
        out = [n for n in PARTNER_OUT if _lookup(n)]
        if out and len(out) != len(PARTNER_OUT):
            found.append(
                "the partner bridge is half-configured: set all of "
                + ", ".join(PARTNER_OUT)
                + " or none; missing "
                + ", ".join(n for n in PARTNER_OUT if n not in out)
            )
        inbound = [n for n in PARTNER_IN if _lookup(n)]
        if inbound and len(inbound) != len(PARTNER_IN):
            found.append(
                "the inbound partner bridge is half-configured: set both of "
                + ", ".join(PARTNER_IN)
                + " or neither; missing "
                + ", ".join(n for n in PARTNER_IN if n not in inbound)
            )
        if inbound and not out:
            found.append(
                "the inbound partner bridge needs the outbound one: set "
                + ", ".join(PARTNER_OUT)
            )
        found.extend(self._office_problems())
        found.extend(self._renderer_problems(parts.hostname or ""))
        found.extend(self._mcp_problems())
        return found

    def _office_pairs(self) -> list[tuple[str, str]]:
        pairs = (p.partition("=") for p in self.partner_offices.split(",") if p.strip())
        return [(a.strip(), o.strip()) for a, _, o in pairs]

    def partner_office_map(self) -> dict[str, str]:
        """`REAM_PARTNER_OFFICES` as agent to office (start-up refuses a malformed one)."""
        return {a: o for a, o in self._office_pairs() if a and o}

    def _office_problems(self) -> list[str]:
        pairs = self._office_pairs()
        if not pairs:
            return []
        found = []
        if not all(OWNER_ID.fullmatch(a) and OWNER_ID.fullmatch(o) for a, o in pairs):
            found.append(
                "REAM_PARTNER_OFFICES must be agent=office pairs with commas between them,"
                " each name lower-case letters, digits and hyphens"
            )
        if len({a for a, _ in pairs}) != len(pairs):
            found.append("REAM_PARTNER_OFFICES names an agent twice")
        if not all(_lookup(n) for n in PARTNER_IN):
            found.append(
                "REAM_PARTNER_OFFICES needs the inbound partner bridge: set "
                + ", ".join(PARTNER_IN)
            )
        if not self.gallery_signs_in():
            found.append(
                "REAM_PARTNER_OFFICES needs REAM_GALLERY_SIGN_IN=on: the partner takes an"
                " answer from a page only with the id of the person who was signed in"
            )
        return found

    def _link_host_problems(self, gallery_host: str) -> list[str]:
        """`REAM_LINK_HOST` (live pages slice 4): a bare host name that is none of the gallery's,
        the API host, the former host, the content host itself or a page origin."""
        if not self.link_host:
            return []
        link = self.link_host.strip().lower().removesuffix(".")
        if (
            "/" in self.link_host
            or "://" in self.link_host
            or ":" in link
            or not _HOST_NAME.match(link)
        ):
            return ["REAM_LINK_HOST must be a host name, no scheme, port or path"]
        content = self.content_domain.partition(":")[0].strip().lower() or "localhost"
        content = content.removesuffix(".")
        clash = (
            (gallery_host.lower().removesuffix("."), "the host of REAM_GALLERY_ORIGIN"),
            (self.api_host.strip().lower().removesuffix("."), "REAM_API_HOST"),
            (self.former_host.strip().lower().removesuffix("."), "REAM_FORMER_HOST"),
            (content, "the content host (REAM_CONTENT_DOMAIN)"),
            (
                self.partner_inbound_host.strip().lower().removesuffix("."),
                "REAM_PARTNER_INBOUND_HOST",
            ),
        )
        for other, name in clash:
            if other and link == other:
                return [f"REAM_LINK_HOST must differ from {name}"]
        if re.fullmatch(rf"[a-z2-7]{{26}}\.{re.escape(content)}", link):
            return ["REAM_LINK_HOST must not be a page origin"]
        return []

    def _renderer_problems(self, gallery_host: str) -> list[str]:
        raw = self.renderer_url
        if not raw:
            return []
        try:
            parts = urlsplit(raw)
            port = parts.port
        except ValueError:  # a bracketed host that is not an IP address, or no port
            parts, port = urlsplit(""), None
        if (
            "\\" in raw
            or "%" in raw
            or "\0" in raw
            or any(c.isspace() for c in raw)
            or parts.scheme != "http"
            or not _renderer_host_ok(parts.hostname)
            or port is None
            or not 1 <= port <= 65535
            or parts.path
            or parts.query
            or parts.fragment
            or "?" in raw
            or "#" in raw
            or parts.username is not None
            or parts.password is not None
        ):
            return [
                (
                    "REAM_RENDERER_URL must be http://host:port (a host of letters,"
                    " digits, dots and hyphens or an IP address; a port from 1 to"
                    " 65535; no path, query, fragment, credentials, backslash, % or"
                    " space)"
                )
            ]
        host = parts.hostname.lower().removesuffix(".")
        others = {
            gallery_host.lower().removesuffix("."),
            self.api_host.strip().lower().removesuffix("."),
            self.former_host.strip().lower().removesuffix("."),
        } - {""}
        if host in others:
            return [
                (
                    "REAM_RENDERER_URL must name a host other than the gallery's,"
                    " REAM_API_HOST and REAM_FORMER_HOST"
                )
            ]
        return []

    def _mcp_problems(self) -> list[str]:
        found = []
        if self.mcp_public_url:
            parts = urlsplit(self.mcp_public_url)
            try:
                port = parts.port
            except ValueError:
                port = -1
            host = (parts.hostname or "").lower()
            api = self.api_host.strip().lower().removesuffix(".")
            if (
                parts.scheme not in ("http", "https")
                or not host
                or port == -1
                or parts.path
                or parts.query
                or parts.fragment
                or parts.username is not None
            ):
                found.append(
                    "REAM_MCP_PUBLIC_URL must be an origin such as https://ream.example"
                    " (scheme and host, no path, no trailing slash)"
                )
            elif parts.scheme != "https" and not is_loopback(host):
                found.append(
                    "REAM_MCP_PUBLIC_URL must be https (plain http only on loopback)"
                )
            elif mcp_origin(self.mcp_public_url) not in {
                mcp_origin(self.gallery_origin),
                *([mcp_origin(f"https://{api}")] if api else []),
            }:
                found.append(
                    "REAM_MCP_PUBLIC_URL must be the gallery origin"
                    " (REAM_GALLERY_ORIGIN) or https://<REAM_API_HOST>"
                )
        sign_in = self.mcp_sign_in.lower()
        if sign_in and sign_in not in _SWITCH:
            found.append("REAM_MCP_SIGN_IN must be on or off")
        elif _SWITCH.get(sign_in):
            if not self.mcp_public_url:
                found.append("REAM_MCP_SIGN_IN=on needs REAM_MCP_PUBLIC_URL")
            found.extend(self._oidc_problems("REAM_MCP_SIGN_IN=on"))
        gallery_in = self.gallery_sign_in.lower()
        if gallery_in and gallery_in not in _SWITCH:
            found.append("REAM_GALLERY_SIGN_IN must be on or off")
        elif _SWITCH.get(gallery_in):
            found.extend(
                p
                for p in self._oidc_problems("REAM_GALLERY_SIGN_IN=on")
                if p not in found
            )
            gallery = urlsplit(self.gallery_origin)
            if gallery.scheme != "https" and not is_loopback(
                (gallery.hostname or "").lower()
            ):
                found.append(
                    "REAM_GALLERY_ORIGIN must be https while REAM_GALLERY_SIGN_IN=on"
                    " (the session cookie is __Host- and Secure; plain http only on loopback)"
                )
        if self.sign_in_who not in SIGN_IN_WHO:
            found.append(f"REAM_SIGN_IN_WHO must be one of {', '.join(SIGN_IN_WHO)}")
        elif self.sign_in_who == "anyone":
            from ream import people

            if not people.OPEN_SIGN_IN:
                found.append(
                    "REAM_SIGN_IN_WHO=anyone is not available yet: only the owner may sign in"
                )
        if self.mcp_accept_keys and self.mcp_accept_keys.lower() not in _SWITCH:
            found.append("REAM_MCP_ACCEPT_KEYS must be 1 or 0")
        elif _SWITCH.get(self.mcp_accept_keys.lower()) is False and not _SWITCH.get(
            sign_in
        ):
            found.append(
                "REAM_MCP_ACCEPT_KEYS=0 needs sign-in (REAM_MCP_SIGN_IN=on): with"
                " sign-in off, agent keys are the only credential /mcp takes"
            )
        raw_port = self.internal_port
        if raw_port:
            if not (
                raw_port.isascii()
                and raw_port.isdigit()
                and 1 <= int(raw_port) <= 65535
            ):
                found.append(
                    f"{_ENV['internal_port']} must be a port number, 1 to 65535"
                )
            elif int(raw_port) == MAIN_PORT:
                found.append(
                    f"{_ENV['internal_port']} must differ from the main port the image"
                    f" serves ({MAIN_PORT})"
                )
        for field_name in (
            "mcp_access_token_ttl_secs",
            "mcp_refresh_token_ttl_days",
            "mcp_app_max_lifetime_days",
            "scan_slots",
        ):
            raw = getattr(self, field_name)
            if raw and not (raw.isascii() and raw.isdigit() and int(raw) > 0):
                found.append(f"{_ENV[field_name]} must be a positive whole number")
        for field_name in (
            "mcp_trusted_client_hosts",
            "mcp_allowed_client_hosts",
            "mcp_self_registration_redirects",
        ):
            if host_list(getattr(self, field_name)) is BAD_LIST:
                found.append(
                    f"{_ENV[field_name]} must be host names separated by commas,"
                    " or none"
                )
        if self.theme_file:
            from ream import theme

            found.extend(
                f"REAM_THEME_FILE: {problem}"
                for problem in theme.check_file(self.theme_file)[1]
            )
        return found

    def _oidc_problems(self, needed_by: str = "REAM_MCP_SIGN_IN=on") -> list[str]:
        """What sign-in needs of its upstream provider (section 12). Names settings, never
        values; the secret file is checked for being readable and not empty, not shown."""
        found = []
        for field_name in ("oidc_issuer", "oidc_client_id", "oidc_client_secret_file"):
            if not getattr(self, field_name):
                found.append(f"{needed_by} needs {_ENV[field_name]}")
        if self.oidc_issuer:
            parts = urlsplit(self.oidc_issuer)
            try:
                _ = parts.port
            except ValueError:
                parts = urlsplit("")
            host = (parts.hostname or "").lower()
            if (
                parts.scheme not in ("http", "https")
                or not host
                or parts.query
                or parts.fragment
                or parts.username is not None
            ):
                found.append(
                    "REAM_OIDC_ISSUER must be the provider's issuer URL (https, no query"
                    " or fragment)"
                )
            elif parts.scheme != "https" and not is_loopback(host):
                found.append(
                    "REAM_OIDC_ISSUER must be https (plain http only on loopback)"
                )
        if self.oidc_backchannel_url:
            parts = urlsplit(self.oidc_backchannel_url)
            try:
                _ = parts.port
            except ValueError:
                parts = urlsplit("")
            if not self.oidc_issuer:
                found.append("REAM_OIDC_BACKCHANNEL_URL needs REAM_OIDC_ISSUER")
            raw = self.oidc_backchannel_url
            if (
                "\\" in raw
                or any(c.isspace() for c in raw)
                or raw.endswith(":")
                or parts.scheme not in ("http", "https")
                or not parts.hostname
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or parts.username is not None
                or parts.password is not None
            ):
                found.append(
                    "REAM_OIDC_BACKCHANNEL_URL must be scheme://host[:port] (http or https,"
                    " no path, query, fragment, credentials, backslash or space)"
                )
        if self.oidc_client_secret_file:
            try:
                with open(self.oidc_client_secret_file, "rb") as handle:
                    empty = not handle.read(4096).strip()
            except OSError as exc:
                found.append(
                    f"REAM_OIDC_CLIENT_SECRET_FILE cannot be read ({type(exc).__name__})"
                )
            else:
                if empty:
                    found.append("REAM_OIDC_CLIENT_SECRET_FILE is empty")
        if "openid" not in self.oidc_scope_list():
            found.append("REAM_OIDC_SCOPES must include openid")
        if self.oidc_owner_value_or_default() == "":
            found.append("REAM_OIDC_OWNER_VALUE must not be blank")
        return found

    def oidc_scope_list(self) -> list[str]:
        return (self.oidc_scopes or "openid profile email groups").split()

    def oidc_owner_claim_name(self) -> str:
        return self.oidc_owner_claim or "preferred_username"

    def oidc_owner_value_or_default(self) -> str:
        return self.oidc_owner_value or self.owner_id

    def oidc_groups_claim_name(self) -> str:
        return self.oidc_groups_claim or "groups"

    def access_token_ttl_secs(self) -> int:
        return int(self.mcp_access_token_ttl_secs or 3600)

    def scan_slot_count(self) -> int:
        """`scan_slots` as a number, read at every scan: a value that is not a positive
        whole number (start-up refuses one) is the default rather than an error."""
        raw = self.scan_slots
        if raw.isascii() and raw.isdigit() and int(raw) > 0:
            return int(raw)
        return DEFAULT_SCAN_SLOTS

    def internal_port_number(self) -> int | None:
        """`internal_port` as a number, or None when unset (or malformed: start-up refuses
        that, so nothing here guesses)."""
        raw = self.internal_port
        if raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 65535:
            return int(raw)
        return None

    def refresh_token_ttl_days(self) -> int:
        return int(self.mcp_refresh_token_ttl_days or 30)

    def app_max_lifetime_days(self) -> int:
        return int(self.mcp_app_max_lifetime_days or 90)

    def mcp_signs_in(self) -> bool:
        """Whether the authorization server is on (section 7): `REAM_MCP_SIGN_IN=on`
        with `/mcp` itself on."""
        return bool(self.mcp_public_url) and bool(_SWITCH.get(self.mcp_sign_in.lower()))

    def gallery_signs_in(self) -> bool:
        """Whether the gallery host asks for a session (`REAM_GALLERY_SIGN_IN=on`)."""
        return bool(_SWITCH.get(self.gallery_sign_in.lower()))

    def mcp_accepts_keys(self) -> bool:
        """Whether `/mcp` takes agent keys (section 7). Unset: yes without sign-in, no
        with it; `1` takes them beside sign-in. Without sign-in, always."""
        if not self.mcp_signs_in():
            return True
        return bool(_SWITCH.get(self.mcp_accept_keys.lower()))

    def mcp_trusted_hosts(self) -> frozenset[str]:
        """The hosts labelled Verified. A malformed list (refused at start) trusts none."""
        found = host_list(self.mcp_trusted_client_hosts)
        if found is None:
            return MCP_TRUSTED_DEFAULT
        return found if isinstance(found, frozenset) else frozenset()

    def mcp_allowed_hosts(self) -> frozenset[str] | None:
        """The only hosts that may ask, or None for any. A malformed list allows none."""
        found = host_list(self.mcp_allowed_client_hosts)
        return found if found is None or isinstance(found, frozenset) else frozenset()

    def mcp_registration_hosts(self) -> frozenset[str]:
        """The return hosts open registration accepts (`localhost`: loopback); empty
        means registration is off. A malformed list allows none."""
        found = host_list(self.mcp_self_registration_redirects)
        if found is None:
            return frozenset({"localhost"})
        return found if isinstance(found, frozenset) else frozenset()


_ENV = {
    "owner_id": "REAM_OWNER_ID",
    "owner_name": "REAM_OWNER_NAME",
    "owner_pronoun": "REAM_OWNER_PRONOUN",
    "gallery_origin": "REAM_GALLERY_ORIGIN",
    "content_domain": "REAM_CONTENT_DOMAIN",
    "api_host": "REAM_API_HOST",
    "former_host": "REAM_FORMER_HOST",
    "link_host": "REAM_LINK_HOST",
    "client_install_source": "REAM_CLIENT_INSTALL_SOURCE",
    "display_tz": "REAM_DISPLAY_TZ",
    "trusted_ip_header": "REAM_TRUSTED_IP_HEADER",
    "bind_host": "REAM_BIND_HOST",
    "internal_port": "REAM_INTERNAL_PORT",
    "partner_name": "REAM_PARTNER_NAME",
    "partner_events_url": "REAM_PARTNER_EVENTS_URL",
    "partner_signing_key_file": "REAM_PARTNER_SIGNING_KEY_FILE",
    "partner_key_id": "REAM_PARTNER_KEY_ID",
    "partner_allow_http": "REAM_PARTNER_ALLOW_HTTP",
    "partner_inbound_keys_file": "REAM_PARTNER_INBOUND_KEYS_FILE",
    "partner_inbound_host": "REAM_PARTNER_INBOUND_HOST",
    "partner_offices": "REAM_PARTNER_OFFICES",
    "backup_dir": "REAM_BACKUP_DIR",
    "tools_dir": "REAM_TOOLS_DIR",
    "browser": "REAM_BROWSER",
    "renderer_url": "REAM_RENDERER_URL",
    "api_url": "REAM_API",
    "product": "REAM_PRODUCT",
    "footer": "REAM_FOOTER",
    "host_label": "REAM_HOST_LABEL",
    "proxy_notes_file": "REAM_PROXY_NOTES_FILE",
    "plugins": "REAM_PLUGINS",
    "sinks_file": "REAM_SINKS_FILE",
    "theme_file": "REAM_THEME_FILE",
    "scan_slots": "REAM_SCAN_SLOTS",
    "mcp_public_url": "REAM_MCP_PUBLIC_URL",
    "mcp_accept_keys": "REAM_MCP_ACCEPT_KEYS",
    "mcp_sign_in": "REAM_MCP_SIGN_IN",
    "mcp_trusted_client_hosts": "REAM_MCP_TRUSTED_CLIENT_HOSTS",
    "mcp_allowed_client_hosts": "REAM_MCP_ALLOWED_CLIENT_HOSTS",
    "mcp_self_registration_redirects": "REAM_MCP_SELF_REGISTRATION_REDIRECTS",
    "mcp_access_token_ttl_secs": "REAM_MCP_ACCESS_TOKEN_TTL_SECS",
    "mcp_refresh_token_ttl_days": "REAM_MCP_REFRESH_TOKEN_TTL_DAYS",
    "mcp_app_max_lifetime_days": "REAM_MCP_APP_MAX_LIFETIME_DAYS",
    "oidc_issuer": "REAM_OIDC_ISSUER",
    "oidc_client_id": "REAM_OIDC_CLIENT_ID",
    "oidc_client_secret_file": "REAM_OIDC_CLIENT_SECRET_FILE",
    "oidc_backchannel_url": "REAM_OIDC_BACKCHANNEL_URL",
    "oidc_scopes": "REAM_OIDC_SCOPES",
    "oidc_owner_claim": "REAM_OIDC_OWNER_CLAIM",
    "oidc_owner_value": "REAM_OIDC_OWNER_VALUE",
    "oidc_owner_subject": "REAM_OIDC_OWNER_SUBJECT",
    "oidc_groups_claim": "REAM_OIDC_GROUPS_CLAIM",
    "gallery_sign_in": "REAM_GALLERY_SIGN_IN",
    "sign_in_who": "REAM_SIGN_IN_WHO",
}
if set(_ENV) != {f.name for f in fields(Settings)}:
    raise RuntimeError("settings._ENV and Settings disagree")
# Named in the start-up line when unset: the ones a fresh install defaults to something.
_REPORTED = (
    "owner_id",
    "owner_name",
    "owner_pronoun",
    "gallery_origin",
    "content_domain",
)
_overrides: dict[str, str] = {}
_lock = threading.Lock()


def _env(field_name: str) -> str:
    """The environment's value for a setting, under either of its names; blank is unset.
    Two names set to different values refuse to start (envnames.EnvConflict)."""
    return envnames.get(_ENV[field_name].removeprefix(envnames.NEW_PREFIX)) or ""


def _lookup(env_name: str) -> str:
    """The stripped value of a variable by its ENV name, honouring `override`."""
    for field_name, name in _ENV.items():
        if name == env_name and field_name in _overrides:
            return _overrides[field_name]
    return envnames.get(env_name.removeprefix(envnames.NEW_PREFIX)) or ""


def _port_of(origin: str) -> int:
    parts = urlsplit(origin)
    try:
        port = parts.port
    except ValueError:
        port = None
    return port or (443 if parts.scheme == "https" else 80)


def current() -> Settings:
    """The settings now: the environment, then any `override`. A blank variable is unset."""
    values = {}
    for f in fields(Settings):
        raw = _env(f.name)
        if raw:
            values[f.name] = raw
    values.update(_overrides)
    if not values.get("content_domain"):
        # A fresh install on localhost serves page content on a sibling origin of the
        # gallery, `<id>.localhost:8000`, which a browser resolves to loopback by itself.
        # Anywhere else the content domain must be set; an empty one serves no page.
        origin = values.get("gallery_origin", DEFAULT_GALLERY_ORIGIN)
        host = urlsplit(origin).hostname or ""
        values["content_domain"] = (
            f"localhost:{_port_of(origin)}"
            if host == "localhost" or host.endswith(".localhost")
            else ""
        )
    return Settings(**values)


def theme_file() -> str:
    """`current().theme_file` without building every setting: the gallery asks on each
    render. The same precedence as `current()`: an override, else the environment."""
    if "theme_file" in _overrides:
        return _overrides["theme_file"]
    return _env("theme_file")


def defaulted() -> list[str]:
    """The variables a fresh install leaves to their defaults, by env name."""
    return [
        _ENV[name] for name in _REPORTED if name not in _overrides and not _env(name)
    ]


def is_set(name: str) -> bool:
    """True when the setting `name` has been given a value (environment or `override`), as
    against taking its default."""
    return name in _overrides or bool(_env(name))


# Settings the core no longer reads because a plug-in does (suffixes, under both prefixes).
# The GitGuardian relay's address and token: the house plug-in's `gitguardian` scanner reads
# them itself (step 9c). A deployment may still set them.
RETIRED_GGSHIELD = ("GGSHIELD_URL", "GGSHIELD_TOKEN")


def retired_ggshield_set() -> list[str]:
    """The names (both prefixes) of the retired ggshield variables the environment sets, by
    presence only: never a value, so it is safe to log. Empty when none is set."""
    return [n for suffix in RETIRED_GGSHIELD for n in envnames.set_names(suffix)]


# The mail sender's variables: the house plug-in's mail backend reads them itself (step 9b).
# A deployment may still set them.
RETIRED_MAIL = ("MAILGUN_KEY", "MAILGUN_API", "MAILGUN_DOMAIN", "MAIL_FROM")


def retired_mail_set() -> list[str]:
    """The names (both prefixes) of the retired mail variables the environment sets, by
    presence only: never a value, so it is safe to log. Empty when none is set."""
    return [n for suffix in RETIRED_MAIL for n in envnames.set_names(suffix)]


# The doorbell's variables: the house plug-in's `doorbell` sink reads them itself (step 9d).
# A deployment may still set them.
RETIRED_NUDGE = ("NUDGE_URL", "NUDGE_AGENT", "NUDGE_TOKEN", "NUDGE_TIMEOUT")


def retired_nudge_set() -> list[str]:
    """The names (both prefixes) of the retired doorbell variables the environment sets, by
    presence only: never a value, so it is safe to log. Empty when none is set."""
    return [n for suffix in RETIRED_NUDGE for n in envnames.set_names(suffix)]


# The renderer process (`ream.renderd`) takes only these settings (suffixes, under both
# prefixes). An allow-list, so a setting added to the app later is refused there too.
RENDERER_SETTINGS = ("BROWSER", "BIND_HOST")


def renderer_foreign_count(environ: Mapping[str, str] | None = None) -> int:
    """How many variables of the app's `environ` (default: this process's) carries that the
    renderer does not take: DATABASE_URL, and every `REAM_*`/`ARTIFACTS_*` variable other
    than those of RENDERER_SETTINGS. Presence counts, blank or not. A count only: no name or
    value leaves here, so the refusal that reports it prints neither."""
    env = os.environ if environ is None else environ
    allowed = {n for suffix in RENDERER_SETTINGS for n in envnames.names(suffix)}
    return sum(
        1
        for name in env
        if name == "DATABASE_URL"
        or (
            name.startswith((envnames.NEW_PREFIX, envnames.OLD_PREFIX))
            and name not in allowed
        )
    )


def is_loopback(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@contextlib.contextmanager
def override(**values: str) -> Iterator[Settings]:
    """Layer `values` over the environment until the block ends (tests). Process-wide,
    not per thread: a request handler on another thread sees it too."""
    unknown = set(values) - set(_ENV)
    if unknown:
        raise TypeError(f"unknown setting {sorted(unknown)}")
    with _lock:
        before = dict(_overrides)
        _overrides.update(values)
    try:
        yield current()
    finally:
        with _lock:
            _overrides.clear()
            _overrides.update(before)


def validate_for_serve() -> Settings:
    """Settings for start-up, or a `SystemExit` listing every problem at once."""
    s = current()
    found = s.problems()
    origin_set = "gallery_origin" in _overrides or _env("gallery_origin")
    if not origin_set and not is_loopback(s.bind_host):
        found.append(
            f"REAM_GALLERY_ORIGIN is not set but the server binds to {s.bind_host!r}:"
            " set it to the address people open (for example https://gallery.example),"
            " or set REAM_BIND_HOST=127.0.0.1 for a local try-out"
        )
    if found:
        raise SystemExit("settings: " + "; ".join(found))
    return s


def owner_id() -> str:
    return current().owner_id


def owner_name() -> str:
    return current().owner_name

# One Dockerfile, four stages. `build` resolves dependencies and builds this project with uv, on
# top of a full Debian base (uv needs a working compiler toolchain for psycopg's
# C extension isn't needed here -- psycopg[binary] ships wheels -- but the slim
# base is enough either way). The image a pod runs never contains uv or pip: it
# gets only the finished virtualenv, copied onto a fresh copy of the same base.
#
#   base  the slim Debian image, tini, the environment, the user, ENTRYPOINT and CMD.
#   app   base + the finished virtualenv and wheels. No browser and no fonts beyond
#         what base needs: renders run in a renderer (REAM_RENDERER_URL; runbook
#         docs/agent/runbooks/renderer-pod.md), never in this image.
#   full  base + the headless browser and fonts + the same virtualenv and wheels. The
#         LAST stage, so a plain `docker build .` (and `--target full`) is the image
#         that renders in its own process, as a fresh install expects.
#
# CI builds `--target app` and publishes it as the core image (`artifacts-core`, which the deployed
# service is built on, so it carries no browser), and builds `--target full` and publishes it as
# `artifacts` and as the renderer image (`artifacts-renderer`). The two digests differ. CI then runs
# the pushed core image and asserts it finds no browser (decisions.md, 22 Nov 2026).

FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS build

# The pinned uv release itself, copied from astral's own image rather than
# installed via pip/curl -- no interpreter needed to fetch it, and the pin
# means the exact uv version is a `FROM` line, not a moving `latest`.
COPY --from=ghcr.io/astral-sh/uv:0.12.9@sha256:8b940d3a9d65bed080436972241af2e21c84b5e8c9193f7014ed71479ee795ff /uv /uvx /bin/

WORKDIR /app
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_COMPILE_BYTECODE=1

# Dependencies first, from the lockfile alone: this layer only invalidates when
# pyproject.toml or uv.lock change, never on a plain source edit.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --no-install-project --extra server

# Now the project itself (README.md is `readme = "README.md"` in pyproject.toml --
# uv_build refuses to build without it).
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --extra server

# The agents' tool package, which the service hands out from an open address
# (homelab-ij8.68): an agent on another machine runs it with uvx. Built here so
# it is always exactly the code this image runs. It has no dependencies -- the
# server's are the `server` extra above -- so it installs anywhere Python does.
#
# A NEW VERSION EVERY BUILD, stamped into pyproject.toml just before this step
# (after the sync, so the lockfile is never consulted). Measured 23 Sep 2026:
# uv reused its cached copy of a package from the same URL despite no-cache,
# so agents kept running yesterday's tools. A version per build means a new
# filename, hence a new URL, on every deploy -- and agents.txt always prints
# whatever file is here.
#
# THE SAME CODE, BUILT TWICE (decisions.md, 10 Nov 2026). The install name is `ream-artifacts`
# (`ream_artifacts-*.whl`), but a tool installed before that has `ream` in its receipt, and the
# self-update it runs asks this index for `ream`. So the second build changes only the
# distribution name to `ream` (`ream-*.whl`, same version, same code) and the index offers
# both: an old tool's update succeeds, and the code it gets moves it to `ream-artifacts` the
# next time. The checks fail the build if either wheel is missing or either name is wrong.
RUN sed -i "0,/^version = \"\([0-9.]*\)\"/s//version = \"\1.post$(date -u +%Y%m%d%H%M%S)\"/" pyproject.toml \
 && grep -m1 '^version' pyproject.toml \
 && uv build --wheel --out-dir /app/dist \
 && sed -i '0,/^name = "ream-artifacts"$/s//name = "ream"/' pyproject.toml \
 && grep -qx 'name = "ream"' pyproject.toml \
 && uv build --wheel --out-dir /app/dist \
 && [ "$(ls /app/dist/ream_artifacts-*-py3-none-any.whl | wc -l)" = 1 ] \
 && [ "$(ls /app/dist/ream-*-py3-none-any.whl | wc -l)" = 1 ] \
 && ls /app/dist

FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS base

# tini is PID 1 in every image (see ENTRYPOINT below): it reaps the processes the service or a
# renderer starts, so they never pile up as zombies.
#
# IMAGE_REFRESH is the ISO week, passed by CI to every target: a new week changes the RUN line
# below, which rebuilds this layer, so tini's security updates arrive within a week (the
# base image's own packages move only with its pinned digest) and a cached layer never goes stale for longer (the same rule as CHROMIUM_REFRESH in
# `full`, which covers the browser layer). Unset, a plain build reuses its cached layer.
ARG IMAGE_REFRESH=unset
RUN echo "base layer for ${IMAGE_REFRESH}" && apt-get update \
 && apt-get install -y --no-install-recommends tini \
 && rm -rf /var/lib/apt/lists/*

# glibc gives each worker thread its own malloc arena and never returns that memory: the
# threads that scan large pages held 638 MB in 21 arenas of an idle process. Two arenas cap it.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2

USER 10001:10001
EXPOSE 8000

# The CMD below binds every interface. Tell the service so: a container that leaves
# REAM_GALLERY_ORIGIN unset then refuses to start instead of serving links to
# localhost (settings.validate_for_serve). Set REAM_BIND_HOST=127.0.0.1 for a local
# try-out that publishes the port on loopback only.
ENV REAM_BIND_HOST=0.0.0.0

# uvicorn reads FORWARDED_ALLOW_IPS from the environment itself when it is not
# passed on the command line (uvicorn 0.53.0, config.py: `self.forwarded_allow_ips
# = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1,::1")`) -- the deployment's
# ConfigMap sets it, so it does not need to appear on this command line too.
# --no-access-log is not a style choice: every content-page URL carries its
# read capability token in the path, and an access log would put it on disk.
# --timeout-graceful-shutdown is a BACKSTOP, not the mechanism: held /events
# requests end themselves the moment SIGTERM arrives (ream.serve), so
# uvicorn should find nothing to wait for. If something ever does hold on, each
# listener waits at most 15 seconds: the main one's wait comes first and the
# internal port's (REAM_INTERNAL_PORT, also 15) starts after it, so with both held
# on the process takes up to 30 seconds, the whole of Kubernetes' default grace
# period. A deployment that sets the internal port and wants margin raises
# terminationGracePeriodSeconds above 30.
# tini is PID 1 so orphaned processes (a browser's helpers, where an image has a browser) are
# reaped instead of piling up as zombies (homelab-o88p). -g forwards signals to the whole
# group, so SIGTERM still reaches uvicorn for its graceful shutdown.
ENTRYPOINT ["/usr/bin/tini", "-g", "--"]
CMD ["uvicorn", "ream.serve:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--timeout-graceful-shutdown", "15"]

# The service image with no browser: the finished virtualenv and the agents' tool wheels, and
# nothing else. Rendering needs a renderer (REAM_RENDERER_URL).
FROM base AS app
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/dist /app/dist

# The image that renders in its own process, and the renderer's image. Must stay the LAST stage:
# a plain `docker build .` builds it.
FROM base AS full

# The headless browser that draws a page's thumbnail for the gallery wall
# (homelab-ij8.22). By default the browser runs inside the service; a deployment
# may instead run it as its own process or pod from this same image
# (`python -m ream.renderd --end-all-after-render --port 8091`, named by
# REAM_RENDERER_URL; runbook
# docs/agent/runbooks/renderer-pod.md). `ream.rendercore` is where the
# constraints on the browser process live, in either mode.
#
# BEFORE the venv COPY on purpose. This layer changes only when the base image
# or this line does, so it is built once and pulled once: every ordinary deploy
# invalidates the small app layer below it and re-uses this one. The image goes
# from about 167 MB to roughly 500 MB, but the bytes moved per deploy barely
# change, which is the number that actually matters when CI deploys on every
# push.
#
# Debian's `chromium` rather than a downloaded bundle: apt resolves the
# twenty-odd system libraries it needs, and the package keeps getting security
# updates. `ream.thumbs` finds it on PATH, so nothing has to name the path.
#
# fonts-dejavu-core is not optional. The shipped pages ask for the reader's own
# sans, serif and mono (fonts from other sites are blocked; a page may embed its own as data:
# URLs), so a container with no fonts at all renders every thumbnail as boxes. DejaVu supplies all three.
# fonts-noto-color-emoji draws the emoji of a page's icon (icons.py); without it an icon falls
# back to the title's first letter.
# A thumbnail will therefore not be letter-for-letter what Jeremy sees in his
# own browser, which is inherent to rendering anywhere but on his machine.
# The chromium layer is the slowest step (~2 min) and the biggest push (~70 s),
# and it is identical from one build to the next, so CI reuses it from the
# previous build's cache image. CHROMIUM_REFRESH is the ISO week: a new week
# changes this line, which rebuilds the layer, so chromium's security updates
# arrive within a week and a cached layer never goes stale for longer.
# base ends as the unprivileged user; the install needs root, and the user is set again after it.
ARG CHROMIUM_REFRESH=unset
USER root
RUN echo "chromium layer for ${CHROMIUM_REFRESH}" && apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-dejavu-core fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/*
USER 10001:10001

COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/dist /app/dist

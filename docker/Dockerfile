# ETAPE tape server (the Linux side of ETAPE), as a container.
#
# Build from the repository root (the .dockerignore there lets in only what
# the server runs: python_server/*.py, the operator tools
# tools/etape_standalone.py, etape_users.py, etape_health.py,
# etape_diag.py, etape_storage.py, etape_cloud.py, etape_drain.py,
# etape_journals.py and etape_backup.py, the MCP server etape_mcp.py, VERSION and the
# built web, web/dist):
#
#   docker build -f docker/Dockerfile -t etape-server:0.1.10 .
#
# Run it with its data in a volume: the server's configuration file at
# /data/etape.json and, next to it, one folder per library (the server does
# not create them; tape_directory in the configuration is relative to it):
#
#   docker run -d --name etape-server --hostname "etape-$(hostname)" \
#     --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
#     -v etape-data:/data -p 3490:3490 etape-server:0.1.10
#
# --restart: without it Docker does not start the container again after a
# failure nor when the machine starts.  --stop-timeout: the server's orderly
# stop can take 105 s, and Docker gives 10 s if nothing is said.
# ETAPE_SUPERVISOR says to the server that Docker starts it again, a second
# after it ends: only with a --restart.  It is what a restart that fails no job
# needs (docker exec etape-server python /app/tools/etape_drain.py restart).
#
# How to put the configuration in the volume, and how to give the container a
# network folder (mounted on the machine, -v /mnt/tapes:/data/tapes): INSTALL.md,
# 5.2.  One that is mounted after the container started is not seen in it: the
# server serves the other libraries until the container is started again.
#
# The --hostname is the name of this installation, and no other one may have
# it: the copies in the cloud say which machine wrote them.  Keep it in each
# new container; without it each one is another machine.  A container started
# from a copy of this volume (a trial) needs another --hostname and, before it
# starts, another "prefix" in "cloud" (ETAPE_ADMIN_GUIDE.md, 4.3.3).
#
# The container is in UTC, and that is fine: RMM's scratch notices carry the
# time in UTC, whatever the zone of z/OS.  Its clock must be right ("date -u"
# in the container gives the UTC time that D T gives on z/OS).  A zone, for
# the times of the log: -e TZ='CET-1CEST,M3.5.0,M10.5.0/3' (Central Europe,
# in the POSIX form, which needs no time zone files in the image).  Keep it
# if the container already had one (INSTALL.md, 5.2).
#
# 3490 is ETP2 (ETAPECFG's SERVERIP:SERVERPORT).  The management API and web
# listen on the loopback inside the container; the server opens them on
# another address only with users and TLS.  Administer from inside with
#
#   docker exec etape-server python /app/tools/etape_standalone.py \
#     --token-file /data/<first library>/etape-state/.etape-api-token list LIB
#   docker exec -it etape-server python /app/tools/etape_users.py list
#
# Health: docker inspect --format '{{.State.Health.Status}}' etape-server
# (the HEALTHCHECK below); ready to serve tapes:
#   docker exec etape-server python /app/tools/etape_health.py --ready
# A diagnostic bundle for support (one zip, no tapes nor secrets):
#   docker exec -w /data etape-server python /app/tools/etape_diag.py
#   docker cp etape-server:/data/etape-diag-<time>.zip .
# The copies in the cloud, if the configuration has one:
#   docker exec etape-server python /app/tools/etape_cloud.py probe
# What needs the server stopped (rebuild) runs in a container of its own, with
# the same -v as the server's:
#   docker run --rm -v etape-data:/data --entrypoint python \
#     etape-server:0.1.10 /app/tools/etape_cloud.py rebuild LIB --into /data/lib
#
# The web and API from other machines (INSTALL.md, section 5.2):
#
#   1. The first user, with the server stopped or not yet started (the
#      users tool reads /data/etape.json through ETAPE_CONFIG):
#        docker run --rm -it -v etape-data:/data --entrypoint python \
#          etape-server:0.1.10 /app/tools/etape_users.py add admin \
#          --role admin-seguridad --own
#   2. A certificate and its key in a folder the container user (uid 1000)
#      can read, e.g. ./certs/api.pem and ./certs/api.key.
#   3. Run with the API on all addresses and TLS, replacing CMD:
#        docker run -d --name etape-server --hostname "etape-$(hostname)" \
#          --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
#          -v etape-data:/data \
#          -v "$PWD/certs:/certs:ro" -p 3490:3490 -p 3495:3495 \
#          etape-server:0.1.10 /data/etape.json --host 0.0.0.0 --port 3490 \
#          --api-host 0.0.0.0 --api-port 3495 \
#          --api-tls-cert /certs/api.pem --api-tls-key /certs/api.key
#      The web is then https://<host>:3495/ui/.
#
# The server uses only the Python standard library.  It runs as an
# unprivileged user; the tape images live in the volume (a local file
# system, ext4 or xfs, or a network folder; never tmpfs; see INSTALL.md).
FROM python:3.14.10-slim@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

LABEL org.opencontainers.image.title="ETAPE tape server" \
      org.opencontainers.image.description="Virtual tape library server for z/OS (Emuframe Tape Server)" \
      org.opencontainers.image.version="0.1.10"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ETAPE_CONFIG=/data/etape.json

RUN groupadd --system --gid 1000 etape \
 && useradd --system --uid 1000 --gid etape --home-dir /data --no-create-home etape \
 && mkdir -p /data \
 && chown etape:etape /data

WORKDIR /app
COPY VERSION /app/VERSION
COPY python_server/*.py /app/python_server/
COPY tools/etape_standalone.py tools/etape_users.py tools/etape_health.py tools/etape_diag.py \
     tools/etape_storage.py tools/etape_cloud.py tools/etape_drain.py \
     tools/etape_journals.py tools/etape_backup.py tools/etape_mcp.py \
     /app/tools/
COPY web/dist /app/web/dist

USER etape
VOLUME ["/data"]
EXPOSE 3490 3495

# Liveness: /api/v1/health, "the process answers" (no token).  The probe
# finds the API from the server's own command line in the container (its
# --api-port, --api-host, and https with --api-tls-cert, whose certificate
# it does not verify on the server's own address: a self-signed one is
# usual), so it follows a CMD given at docker run.  An HA standby node is
# healthy but not ready: an orchestrator sends traffic by /api/v1/ready
# (etape_health.py --ready), not by this.  The start reads every library
# first (minutes with many images): the start period lets it.
HEALTHCHECK --interval=30s --timeout=10s --start-period=300s --retries=3 \
  CMD ["python", "/app/tools/etape_health.py"]

ENTRYPOINT ["python", "-u", "/app/python_server/per_drive_server.py"]
CMD ["/data/etape.json", "--host", "0.0.0.0", "--port", "3490", "--api-port", "3495"]

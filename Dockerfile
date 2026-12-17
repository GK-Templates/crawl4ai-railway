FROM unclecode/crawl4ai:0.9.6@sha256:4603d7c4d69769673dfa1214fa9abbcac2a874d4d9af07d784782af528b65c68

# /app is read-only for the upstream non-root user. Root is required to
# render /etc/crawl4ai/config.yml and replace /app/config.yml with a symlink.
# Supervisord then starts as root so it can reopen /dev/stdout; gunicorn still
# runs as appuser via user=appuser in supervisord.conf (HOME=/home/appuser).
USER root

COPY render_config.py /usr/local/bin/render_config.py
COPY railway-start.sh /usr/local/bin/railway-start.sh

RUN chmod 0755 /usr/local/bin/render_config.py /usr/local/bin/railway-start.sh \
    && mkdir -p /etc/crawl4ai \
    && chmod 0755 /etc/crawl4ai

ENTRYPOINT ["/usr/local/bin/railway-start.sh"]

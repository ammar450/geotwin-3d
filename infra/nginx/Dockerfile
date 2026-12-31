FROM nginx:1.28-alpine
COPY default.conf.template /etc/nginx/templates/default.conf.template
COPY --chmod=755 10-hosts.envsh /docker-entrypoint.d/10-hosts.envsh

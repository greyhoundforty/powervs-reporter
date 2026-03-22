# PowerVS Explorer - Code Engine Application
# Lightweight nginx server serving static files from a COS-mounted volume
FROM nginx:1.27-alpine

# Remove default nginx content and config
RUN rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/default.conf

# Copy our nginx config
COPY nginx.conf /etc/nginx/conf.d/default.conf

# nginx runs as root to bind :8080; Code Engine handles external TLS
# The COS bucket is mounted at /data at runtime — nothing to COPY here

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO- http://localhost:8080/health || exit 1

CMD ["nginx", "-g", "daemon off;"]

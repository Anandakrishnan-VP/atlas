# ATLAS — Terminal Sandbox Dockerfile
# Phase: 4a
# Role: Minimal isolated container environment for executing allowlisted terminal commands
# Security: Non-root user, no host mounts, isolated filesystem

FROM alpine:3.19

# Install minimal toolchain for allowlisted binaries
RUN apk add --no-cache git nodejs npm python3

# Create unprivileged non-root user
RUN adduser -D -u 1000 -s /bin/sh sandboxuser

# Set working directory to isolated sandbox home
WORKDIR /home/sandboxuser
USER sandboxuser

# Non-root environment entrypoint
CMD ["/bin/sh"]

# Helper image for the fault injector: tc (netem) and ping.
# The etcd image is distroless (no shell, no tc), so tc runs from this image
# inside a member's network namespace or in the Docker VM's host namespace.
FROM alpine:3.25@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
RUN apk add --no-cache iproute2-tc
CMD ["sleep", "infinity"]

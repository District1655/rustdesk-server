# syntax=docker/dockerfile:1

# 构建 hbbs/hbbr：跟踪官方 rustdesk/rustdesk-server 源码，构建时自动打上我们的补丁
FROM rust:1-alpine AS hbbs-builder
ARG UPSTREAM_SHA
RUN apk add --no-cache \
    build-base musl-dev pkgconfig git perl linux-headers \
    sqlite-dev libsodium-dev dbus-dev openssl-dev openssl-libs-static
WORKDIR /src
RUN test -n "${UPSTREAM_SHA}" \
 && git clone https://github.com/rustdesk/rustdesk-server.git . \
 && git checkout "${UPSTREAM_SHA}" \
 && git submodule update --init --recursive
COPY patches/rustdesk-server-custom.patch /tmp/custom.patch
RUN git apply --verbose /tmp/custom.patch
ENV CARGO_PROFILE_RELEASE_LTO=false \
    CARGO_PROFILE_RELEASE_CODEGEN_UNITS=8 \
    CARGO_PROFILE_RELEASE_OPT_LEVEL=2 \
    CARGO_TERM_COLOR=never
RUN cargo build --release --locked --bin hbbs --bin hbbr

# 构建 API：来自我们自己的 District1655/rustdesk-api（永久登录 + 管理端加固）
FROM golang:1.23-alpine AS api-builder
RUN apk add --no-cache gcc musl-dev git
WORKDIR /src
COPY api-src/ ./
ENV CGO_ENABLED=1 \
    CGO_LDFLAGS="-static"
RUN go build -trimpath -ldflags "-s -w" -o /out/apimain ./cmd/apimain.go

# 运行时底座沿用 lejianwen/rustdesk-server-s6 的 s6-overlay 与 /app 资源目录，
# 其中的 hbbs/hbbr/apimain/config/s6 启动脚本全部由本仓库覆盖。
FROM lejianwen/rustdesk-server-s6:latest AS runtime
ARG UPSTREAM_SHA
ARG API_SHA=unknown
LABEL org.opencontainers.image.source="https://github.com/District1655/rustdesk-server" \
      org.opencontainers.image.title="RustDesk server (L-desk)" \
      org.opencontainers.image.description="RustDesk hbbs/hbbr from official source with IPv6 P2P fix and MUST_LOGIN/JWT; API with permanent login" \
      org.opencontainers.image.revision="${UPSTREAM_SHA}" \
      org.opencontainers.image.version="${UPSTREAM_SHA}"
COPY --from=hbbs-builder /src/target/release/hbbs /usr/bin/hbbs
COPY --from=hbbs-builder /src/target/release/hbbr /usr/bin/hbbr
COPY --from=api-builder /out/apimain /app/apimain
COPY conf/config.yaml /app/conf/config.yaml
COPY s6/hbbs-run /etc/s6-overlay/s6-rc.d/hbbs/run
COPY s6/hbbr-run /etc/s6-overlay/s6-rc.d/hbbr/run
RUN chmod 755 /usr/bin/hbbs /usr/bin/hbbr /app/apimain \
        /etc/s6-overlay/s6-rc.d/hbbs/run /etc/s6-overlay/s6-rc.d/hbbr/run \
 && chmod 644 /app/conf/config.yaml
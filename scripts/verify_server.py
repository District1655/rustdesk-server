#!/usr/bin/env python3
"""校验官方上游源码已正确应用我们的定制补丁，以及仓库内关键配置未被改坏。

用法:
    python3 scripts/verify_server.py [--source /tmp/upstream] [--repo .]
"""
import argparse
import pathlib
import sys


def fail(msg):
    print(f"[FAIL] {msg}")
    return False


def check(cond, msg):
    if cond:
        print(f"[ OK ] {msg}")
        return True
    return fail(msg)


def check_repo(repo: pathlib.Path):
    ok = True
    dockerfile = (repo / "Dockerfile").read_text(encoding="utf-8")
    ok &= check("rustdesk/rustdesk-server.git" in dockerfile, "Dockerfile 跟踪官方 rustdesk/rustdesk-server 源码")
    ok &= check("patches/rustdesk-server-custom.patch" in dockerfile, "Dockerfile 构建时应用我们的补丁")
    ok &= check("COPY --from=hbbs-builder /src/target/release/hbbs /usr/bin/hbbs" in dockerfile, "Dockerfile 覆盖 hbbs")
    ok &= check("COPY --from=hbbs-builder /src/target/release/hbbr /usr/bin/hbbr" in dockerfile, "Dockerfile 覆盖 hbbr")
    ok &= check("COPY --from=api-builder /out/apimain /app/apimain" in dockerfile, "Dockerfile 覆盖 apimain")
    ok &= check("COPY conf/config.yaml /app/conf/config.yaml" in dockerfile, "Dockerfile 写入我们的 config.yaml")
    ok &= check("COPY s6/hbbs-run /etc/s6-overlay/s6-rc.d/hbbs/run" in dockerfile, "Dockerfile 写入 hbbs s6 run")
    ok &= check("COPY s6/hbbr-run /etc/s6-overlay/s6-rc.d/hbbr/run" in dockerfile, "Dockerfile 写入 hbbr s6 run")

    hbbs_run = (repo / "s6/hbbs-run").read_text(encoding="utf-8")
    hbbr_run = (repo / "s6/hbbr-run").read_text(encoding="utf-8")
    ok &= check("--must-login Y" in hbbs_run, "hbbs-run 传递 --must-login Y")
    ok &= check("${HBBS_PORT:-21116}" in hbbs_run, "hbbs-run 支持 HBBS_PORT 自定义端口")
    ok &= check("${HBBR_PORT:-21117}" in hbbr_run, "hbbr-run 支持 HBBR_PORT 自定义端口")

    cfg = (repo / "conf/config.yaml").read_text(encoding="utf-8")
    ok &= check("token-expire: 0s" in cfg, "config.yaml token-expire 永不过期")
    ok &= check("expire-duration: 0s" in cfg, "config.yaml jwt expire-duration 永不过期")
    ok &= check("web-client: 0" in cfg, "config.yaml 禁用 web-client")
    ok &= check("restrict-private: true" in cfg, "config.yaml 管理端限制内网访问")

    upstream_sha = (repo / "UPSTREAM_SHA").read_text(encoding="utf-8").strip()
    ok &= check(len(upstream_sha) == 40 and all(c in "0123456789abcdef" for c in upstream_sha),
                f"UPSTREAM_SHA 格式合法: {upstream_sha}")
    return ok


def check_source(source: pathlib.Path, patch: pathlib.Path):
    ok = True
    rds = (source / "src/rendezvous_server.rs").read_text(encoding="utf-8")
    jwt = source / "src/jwt.rs"
    lib = (source / "src/lib.rs").read_text(encoding="utf-8")
    main_rs = (source / "src/main.rs").read_text(encoding="utf-8")
    cargo = (source / "Cargo.toml").read_text(encoding="utf-8")

    # IPv6 P2P：4 处转发 socket_addr_v6
    ok &= check(rds.count("socket_addr_v6: phs.socket_addr_v6.clone()") == 1, "handle_hole_sent 转发 IPv6 地址")
    ok &= check(rds.count("socket_addr_v6: la.socket_addr_v6.clone()") == 1, "handle_local_addr 转发 IPv6 地址")
    ok &= check(rds.count("socket_addr_v6: ph.socket_addr_v6.clone()") == 2, "handle_punch_hole_request 两处转发 IPv6 地址")

    # UDP NAT 测试：客户端通过 UDP 发 TestNatRequest，服务端必须在 handle_udp 回包
    udp_start = rds.find("async fn handle_udp(")
    udp_end = rds.find("async fn handle_tcp(", udp_start + 1) if udp_start >= 0 else -1
    udp_section = rds[udp_start:udp_end] if udp_start >= 0 and udp_end > udp_start else ""
    ok &= check("TestNatRequest(tar)" in udp_section
                and "set_test_nat_response(res)" in udp_section
                and "socket.send(&msg_out, addr).await?;" in udp_section,
                "handle_udp 响应 UDP TestNatRequest（IPv4/IPv6 UDP NAT 测试回包）")

    # MUST_LOGIN / JWT
    ok &= check(jwt.exists(), "存在 src/jwt.rs")
    if jwt.exists():
        jwt_src = jwt.read_text(encoding="utf-8")
        ok &= check("RUSTDESK_API_JWT_KEY" in jwt_src, "jwt.rs 读取 RUSTDESK_API_JWT_KEY")
        ok &= check("verify_token" in jwt_src, "jwt.rs 实现 verify_token")
        ok &= check("println!(\"secret:" not in jwt_src, "jwt.rs 不把密钥打印到日志")
    ok &= check("pub mod jwt;" in lib, "lib.rs 导出 jwt 模块")
    ok &= check("--must-login" in main_rs, "main.rs 注册 --must-login 参数")
    ok &= check("MUST_LOGIN" in rds and "Connection failed, please login!" in rds,
                "rendezvous_server.rs 校验登录状态")
    ok &= check("Token error, please log out and log back in!" in rds,
                "rendezvous_server.rs 校验 JWT 错误提示")
    ok &= check("} else if jwt::SECRET.is_empty()" in rds
                and "|| jwt::verify_token(ph.token.as_str()).is_err()" in rds,
                "MUST_LOGIN 在 JWT 密钥为空时拒绝连接（fail-closed）")

    # Secure TCP / KeyExchange（官方 PR #744）：已登录的 RustDesk 1.5 客户端需要
    ok &= check("tcp::{Encrypt, FramedStream}" in rds, "rendezvous_server.rs 引入 Encrypt（安全 TCP 握手）")
    ok &= check("msg_out.set_key_exchange(KeyExchange {" in rds, "hbbs 主动发送 KeyExchange 签名公钥")
    ok &= check("Encrypt::decode(&ex.keys[1], &ex.keys[0], &our_sk)" in rds, "hbbs 处理客户端 KeyExchange 应答")
    ok &= check("Encrypt::new(session_key)" in rds, "hbbs 启用会话加密")
    ok &= check("let bytes = match enc.as_mut()" in rds, "hbbs 发送路径按会话密钥加密")
    ok &= check("jsonwebtoken" in cargo, "Cargo.toml 包含 jsonwebtoken 依赖")
    ok &= check('name = "hbbr"' in cargo, "Cargo.toml 包含 hbbr 构建目标")
    ok &= check(patch.exists() and patch.stat().st_size > 0, "补丁文件存在且非空")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", help="已应用补丁的上游源码目录")
    ap.add_argument("--repo", default=".", help="本仓库目录")
    args = ap.parse_args()

    repo = pathlib.Path(args.repo).resolve()
    ok = check_repo(repo)
    if args.source:
        ok &= check_source(pathlib.Path(args.source).resolve(),
                           repo / "patches/rustdesk-server-custom.patch")
    if not ok:
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    main()
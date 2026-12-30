# L-desk RustDesk 服务端镜像

自用的 RustDesk 服务端公开仓库：**上游跟踪官方 [rustdesk/rustdesk-server](https://github.com/rustdesk/rustdesk-server) master**，通过自动补丁脚本改造后构建 Docker 镜像并发布到 GitHub Container Registry 与 GitHub Releases。

## 镜像地址

```text
ghcr.io/district1655/rustdesk-server:latest
```

- 架构：`linux/amd64`
- 标签：
  - `latest`：每次构建更新（含每周自动同步上游成功后的构建）
  - `sha-<短提交>`：按本仓库提交定位
  - `vYYYYMMDD-<上游短 SHA>`：上游同步/手动发布的版本标签，同时生成 GitHub Release（附 `hbbs`、`hbbr`、`apimain` 二进制与 `SHA256SUMS`、`image-info.txt`）

docker-compose 只需把 `image` 指向：

```yaml
services:
  rustdesk-server:
    image: ghcr.io/district1655/rustdesk-server:${VERSION}
```

`.env` 中设置 `VERSION=latest` 即可配合 Lucky 的 Docker 容器自动更新（拉取同一标签的新 digest）。完整示例见 [`docker-compose.example.yml`](docker-compose.example.yml)。

## 相对官方上游的定制

构建时拉取 `UPSTREAM_SHA` 固定的官方 `rustdesk/rustdesk-server` 提交，并自动应用 [`patches/rustdesk-server-custom.patch`](patches/rustdesk-server-custom.patch)：

1. **IPv6 P2P 直连修复**：转发 `PunchHoleRequest`、`PunchHole`、`PunchHoleResponse`、`FetchLocalAddr` 中的 `socket_addr_v6`，让双方都具备 IPv6 的客户端能直接打洞，而不是退回中继。
2. **MUST_LOGIN / JWT 校验**：新增 `--must-login` 开关（兼容 `MUST_LOGIN=1` 环境变量）和 `src/jwt.rs`，使用 `RUSTDESK_API_JWT_KEY` 校验登录 token，配合 `District1655/rustdesk-api` 实现必须登录才能连接；若开启 `MUST_LOGIN` 但 JWT 密钥为空，会拒绝所有带 token 的连接（fail-closed），不会误放行。
3. **Secure TCP / KeyExchange（关键）**：官方服务端 master 目前还没有实现 `KeyExchange` 安全握手，而 RustDesk 1.5+ 已登录客户端会先等待服务端下发签名临时公钥；缺失时会卡约 18 秒后报 `Failed to secure tcp: deadline has elapsed`，表现为全部设备连不上。本仓库合入了官方 PR [#744](https://github.com/rustdesk/rustdesk-server/pull/744) 的核心逻辑（原 TCP 连接上 `hbbs` 主动发送签名 `KeyExchange`，校验客户端应答后启用 `Encrypt` 会话加密，兼容不支持握手的旧客户端），保证已登录客户端可用。
4. **UDP NAT 测试回包修复**：官方 `handle_udp` 未处理 `TestNatRequest`，客户端 UDP NAT 测试包会被静默丢弃，导致 `port=0, success=false`，IPv4 UDP 打洞因拿不到公网映射端口而直接退回中继（IPv6 直连走独立的 `socket_addr_v6` 路径，所以不受影响）。补丁在 UDP 分支补上 `TestNatResponse` 回包，让 IPv4 UDP 直连能正常进入打洞流程。

运行时镜像底座沿用 `lejianwen/rustdesk-server-s6` 提供 s6-overlay 与 `/app` 资源目录，但 `hbbs`、`hbbr`、`apimain`、`conf/config.yaml`、s6 启动脚本全部由本仓库覆盖：

- `apimain`：构建时从 [`District1655/rustdesk-api`](https://github.com/District1655/rustdesk-api) `master` 编译（永久登录 token、管理端限制内网/关闭 web-client）。
- `conf/config.yaml`：`token-expire: 0s`、`jwt.expire-duration: 0s`、`web-client: 0`、`admin.restrict-private: true`。
- `s6/hbbs-run`、`s6/hbbr-run`：支持 `HBBS_PORT`/`HBBR_PORT` 自定义端口（本机线上使用 51116/51117），并传递 `--must-login Y`。

## 每周自动跟踪官方上游

[`.github/workflows/sync-upstream.yml`](.github/workflows/sync-upstream.yml) 每周一 03:37 UTC（北京时间 11:37）以及手动触发时执行：

1. 拉取官方 `rustdesk/rustdesk-server` 最新 master，对比仓库里的 `UPSTREAM_SHA`；相同则直接结束。
2. 有新提交时，在临时目录自动 `git apply` 我们的补丁，并用 `scripts/verify_server.py` 校验所有定制点（IPv6 4 处转发、UDP `TestNatRequest` 回包、`src/jwt.rs`、`--must-login`、JWT 校验、Secure TCP KeyExchange 握手、配置与启动脚本）。
3. 执行一次 Docker 构建 + 冒烟测试（`hbbs --help` 含 `--must-login`、`hbbr --help`、配置与二进制可执行检查）。
4. 全部通过：更新 `UPSTREAM_SHA` 提交并推送 master，创建 `vYYYYMMDD-<短SHA>` 标签，触发 `build.yml` 构建推送 `latest` 并创建 Release。
5. 任意一步失败（通常是上游改了 `rendezvous_server.rs` 导致补丁打不上，或新代码构建失败）：**不修改仓库、不更新镜像**，自动创建 GitHub Issue 并指派给仓库所有者（GitHub 会按账号通知设置发邮件）；同时如果配置了 SMTP secrets 会额外发送邮件提醒，需手动适配。

### 邮件通知配置（可选）

在仓库 `Settings → Secrets and variables → Actions` 添加以下 secrets 后，同步或构建失败会自动发邮件（不配置则只开 Issue）：

| Secret | 说明 |
| --- | --- |
| `SMTP_HOST` | SMTP 服务器，例如 `smtp.qq.com`、`smtp.163.com` |
| `SMTP_PORT` | 端口，默认 `465`（SSL） |
| `SMTP_USERNAME` | 发件邮箱账号 |
| `SMTP_PASSWORD` | 邮箱 SMTP 授权码（不是登录密码） |
| `NOTIFY_EMAIL` | 收件邮箱地址 |

### 手动适配上游

1. 本地拉取官方新代码，修改 `patches/rustdesk-server-custom.patch` 使其能干净应用（`git apply --check`）。
2. 运行校验：`python3 scripts/verify_server.py --source <已打补丁的上游目录> --repo .`
3. 更新 `UPSTREAM_SHA` 为新提交 SHA，提交后打 `v*` 标签推送，或运行 `Build and release server image` 工作流。

## 本地构建

```bash
git clone https://github.com/District1655/rustdesk-api.git api-src
docker build --pull \
  --build-arg UPSTREAM_SHA="$(cat UPSTREAM_SHA)" \
  --build-arg API_SHA="$(git -C api-src rev-parse HEAD)" \
  -t ghcr.io/district1655/rustdesk-server:local .
```

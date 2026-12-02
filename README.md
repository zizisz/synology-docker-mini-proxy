# Synology Docker Mini Proxy

群晖 Docker 迷你代理：恢复 Synology Container Manager 原生镜像仓库的搜索、分页、标签选择和下载。只读、流式转发 Docker Hub，不持久化镜像数据。

**群晖只需添加一个自定义 HTTPS 仓库，不需要配置 Docker/DSM 全局代理或安装额外 CA。** 服务端可部署在本地 Ubuntu，通过 Mihomo 出站；也可部署在海外 VPS，直接访问 Docker Hub。

当前版本 **0.1.5**，预构建镜像平台 `linux/amd64`。实测设备：Synology DS918+、DSM 7.4.1、Container Manager 24.0.2-1707。其他型号/版本尚需自行验证。

## 使用效果

以下操作图基于实机截图，经裁剪、隐私处理与图像处理后用于说明搜索和标签选择流程。未公开账号、内网地址、个人域名、浏览器地址栏或桌面小工具。真实验证范围见 [验证记录](docs/validation.md)。

### 1. 原生搜索

在「镜像仓库」输入关键词。结果及总页数来自 Docker Hub 实际搜索，不是假造的全量镜像目录。

![群晖原生镜像搜索](docs/images/search.jpg)

### 2. 选择真实标签

选中镜像后点击「下载」，在标签列表中选择版本，再提交下载。

![群晖镜像标签选择](docs/images/tags.jpg)

下载完成后可在「映像」中查看。验收中 `alpine:3.24.4` 已完成，大小约 8 MB；NAS 可能复用已有镜像层。

## 快速部署

本项目不提供公共加速节点。请部署自己的服务，并使用自己的域名和受信任 HTTPS 证书。

从 [Releases](https://github.com/zizisz/synology-docker-mini-proxy/releases) 下载镜像 tar 和校验文件，校验后导入：

```sh
sha256sum -c SHA256SUMS
docker load -i synology-docker-mini-proxy-0.1.5-linux-amd64.tar
cp .env.example .env
```

也可以从源码构建：

```sh
docker build --platform linux/amd64 --target test -t synology-docker-mini-proxy:test .
docker build --platform linux/amd64 --target runtime -t synology-docker-mini-proxy:0.1.5 .
```

按自己的地址修改 `.env`。下面均为示例地址：

```dotenv
BIND_IP=192.168.50.10
PORT=5080
ALLOWED_CLIENTS=192.168.50.20/32,127.0.0.1/32
UPSTREAM_HTTP_PROXY=http://192.168.50.10:7890
CATALOG_MODE=unsupported
```

海外直连时留空 `UPSTREAM_HTTP_PROXY`。这是服务端出站设置，群晖端不配置代理。不要将白名单设为所有来源；Docker NAT 后应核实真实 TCP 来源地址。

准备证书文件并设为容器用户可读（目录示例，不包含实际证书）：

```sh
sudo install -d -o root -g 65532 -m 750 tls tls/manual
sudo install -o root -g 65532 -m 644 /path/to/fullchain.pem tls/manual/fullchain.pem
sudo install -o root -g 65532 -m 640 /path/to/privkey.pem tls/manual/privkey.pem
sudo ln -s manual tls/current
docker compose -f compose.yaml -f compose.https.yaml config --quiet
docker compose -f compose.yaml -f compose.https.yaml up -d --no-build
```

群晖「镜像仓库 → 设置 → 新增」填写 `https://registry.example.com:5080`（替换成自己的域名）。使用受信任证书，保持“信任自签证书”关闭，然后选择此仓库使用。

本地部署可让域名仅 DNS 指向内网地址，通过 DNS-01 签发证书，无需公网 IP 或端口转发。详见 [HTTPS 与自动续期](docs/https.md)。VPS 公网部署请前置成熟 HTTPS 代理，并限制家庭出口 IP 访问；不要公开为通用代理。

## 功能与限制

- Docker Hub 当前匿名搜索仅允许前 200 条；每页 50 条时显示 4 页。`num_results`/`num_pages` 反映可访问窗口，`upstream_total` 保留真实总数，`search_limit`/`search_limited` 标识限制。旧的超出范围页返回空结果及正确边界，不请求被禁止的页。查找更多镜像请缩小关键词；下载账号尚未用于 Hub 搜索登录。
- GET/HEAD、manifest、多架构索引、blob、Range、tags 分页、上游认证和受限重定向。
- 按 64 KiB 块转发，不缓存镜像、令牌或完整镜像层；证书和日志是独立运维数据。
- 默认 `/v2/_catalog` 返回 404 UNSUPPORTED，使实测群晖转用 `/v1/search`。有限配置目录仅在 `CATALOG_MODE=configured` 时启用，不能冒充 Docker Hub 全量目录。
- `library/` 空搜索映射为 `official` 搜索词；不代表穷尽全部官方镜像。分页使用真实上游总数。
- 固定 Docker Hub 上游；只读；目标主机和认证 realm/service 校验；跨主机重定向剥离 Authorization；不转发客户端凭据到上游。
- 可选 `ACCESS_USERNAME`/`ACCESS_PASSWORD` 为网关提供独立入站认证；`DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` 为服务端上游账户。二者隔离，禁止把实际值提交到 Git。
- 公开 CA 域名下的群晖原生搜索、标签和下载已通过。NAS 原生入站密码认证尚未完成端到端复测，不能据此承诺所有 DSM 版本都支持相同认证行为。
- 上游 403/404/429 按协议保留。临时连接或 502/503/504 在响应开始前有限重试；开始传输后中断关闭连接，不追加错误 JSON。
- 当前上游网络仍有偶发 502/流中断。最新完整 smoke 的两轮 blob 校验未全部通过；摘要检查拒绝了不完整数据。详见 [验证范围](docs/validation.md)。

## 测试

```sh
python -m unittest discover -s tests -v
python tools/container_test.py
python tools/smoke.py
```

前两项不需要真实 Docker Hub。`container_test.py` 仅创建并清理自己的临时容器，检查非 root、只读、认证、健康与正常停止。最后一项访问真实上游，校验 manifest/config/layer 的 SHA256，不写入镜像。

运行中的 HTTPS 服务可在容器内执行 smoke，并用 `--port 5080 --tls --tls-server-name registry.example.com` 保持真实域名校验、连接回环地址。网关健康检查只验证进程存活及配置的 TLS，不表示上游可达。

## 许可证与来源

MIT。复用 HubProxy 的路径解析和仓库名规范化逻辑，保留原作者许可证及来源 commit，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [源码审查](docs/source-review.md)。CF Workers 项目仅用于兼容性研究；检出版本无许可证，未复制其中代码。

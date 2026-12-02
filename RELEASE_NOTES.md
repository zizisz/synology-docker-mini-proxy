# Synology Docker Mini Proxy v0.1.5

首个公开 MVP：恢复群晖 Container Manager 原生 Docker Hub 搜索、分页、标签选择与下载。

- 提供 `linux/amd64` 自有 Docker 镜像归档，可通过 `docker load` 导入；支持本地服务器经 Mihomo 出站或海外 VPS 直连。
- 群晖只添加自定义 HTTPS 仓库，无需 Docker/DSM 全局代理或额外 CA；域名和证书由部署者自行配置。
- 不缓存镜像、只读流式转发，支持上游认证、受限重定向、HEAD、manifest、blob、Range 与 tags。
- 真实局部截图和中文说明已加入 README；发布包不包含账号、实际内网地址、个人域名、凭据、证书或原始服务器记录。
- 保留 HubProxy MIT 许可证、署名与来源 commit；未复制无许可证的 CF Workers 代码。

验证：25 项应用测试与 Linux 镜像构建测试通过；容器权限、认证、健康及正常停止通过。目标 DS918+ / DSM 7.4.1 / Container Manager 24.0.2-1707 原生功能、公开证书域名下载与 DNS-01 续期演练通过。

限制：NAS 原生入站账号密码认证尚未端到端复测；原生下载可能复用已有镜像层。上游仍有偶发 502 和流中断，最新两轮完整 smoke 未全部通过 blob 校验；不宣称所有网络或 DSM 版本均稳定兼容。详见 `docs/validation.md`。

下载源码 ZIP、镜像 tar 和 `SHA256SUMS` 后，使用 `sha256sum -c SHA256SUMS` 校验。镜像名称为 `synology-docker-mini-proxy:0.1.5`；本次提供 Release 归档，不代表已发布 Docker Hub/GHCR 镜像标签。

0.1.5 修复：匿名搜索仅显示可访问的前 200 条及其分页，保留上游真实总数，旧的越界页不再变成连接失败。不是绕过 Docker Hub 登录限制。

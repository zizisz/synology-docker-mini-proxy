# HTTPS、Cloudflare DNS 与续期

以下为示例，`registry.example.com`、`192.168.50.10`、`192.168.50.20` 和 `/opt/synology-docker-mini-proxy` 均需替换为自己的值。

## 本地与海外部署

本地 DNS A 记录可指向内网服务器，Cloudflare 选择“仅 DNS”；DNS-01 验证域名控制权，不需要开放公网 80/443。若路由器过滤内网 DNS 结果，添加本地 DNS 精确记录，不关闭全局保护。

海外 VPS 可直连 Docker Hub，服务端代理留空。公网部署应限制家庭出口 IP，使用成熟 HTTPS 代理；注意反向代理后的真实 TCP 对端与白名单匹配，本项目忽略 X-Forwarded-For。

不要把 Cloudflare Origin CA 证书当作普通客户端受信任的公开证书。使用 Let’s Encrypt 等公开 CA 的完整链，保持群晖正常证书验证。

## Cloudflare 与 Certbot

Ubuntu 可安装官方软件源的 `certbot`、`python3-certbot-dns-cloudflare`。创建只限自己域名区域的 DNS 编辑 Token，不用全局 API Key。凭据写入项目 `secrets/cloudflare.ini`：

```ini
dns_cloudflare_api_token = YOUR_TOKEN
```

目录 root:root/700，文件 root:root/600，不进入镜像、Git 或日志。由域名所有者接受 CA 协议，使用自己的账户邮箱申请：

```sh
sudo certbot certonly --dns-cloudflare \
  --dns-cloudflare-credentials /opt/synology-docker-mini-proxy/secrets/cloudflare.ini \
  --dns-cloudflare-propagation-seconds 60 \
  --cert-name registry.example.com -d registry.example.com --email YOUR_EMAIL
```

若旧工具在代理网络下出现 TLS EOF，可选用 `deploy/certbot-system-tls.py` 的隔离进程入口；它不改安装包或全局代理，明确保留系统根、证书/域名校验及 TLS 1.2 下限。此入口依赖 Ubuntu 安装的 Certbot/urllib3，网关运行本身没有 pip 依赖。

## 可选自动续期模板

`deploy/` 提供签发入口、renew wrapper、deploy hook、service/timer 和独立 Compose 模板。使用前搜索并替换示例域名、服务器/群晖 IP、代理 URL、项目目录；模板未自动安装。

将三个执行脚本安装为 root 所有、755 的 `/usr/local/libexec/synology-registry-certbot`、`synology-registry-renew-certificate`、`synology-registry-deploy-certificate`，service/timer 安装到 `/etc/systemd/system/`，不要让 root 计时任务执行普通用户可写的脚本。

首次复制证书可用 `INSTALL_ONLY=1 RENEWED_LINEAGE=/etc/letsencrypt/live/registry.example.com` 调用 deploy hook。它从同名 Certbot 目录读取证书，检查有效期、系统链、域名和密钥匹配，创建 tls/issued-* 并原子切换 tls/current；容器以只读方式挂载整个 tls 目录。

首次使用时 current 必须不存在或为符号链接，不能是普通目录。正式续期 hook 仅重启独立网关，等待健康恢复。手动证书和历史代可以保留回退，不要把私钥上传到 GitHub。

timer 每天两次检查、随机延迟最多一小时；wrapper 关闭 Certbot 的重复随机等待，只处理一个域名和指定 deploy hook。若系统已有 Certbot 自动任务，先核实其他证书用途，不要直接关闭其他项目的续期。

演练使用 `renew --dry-run --cert-name registry.example.com --no-directory-hooks --no-random-sleep-on-renew`，不启用演练 deploy hook。代理环境只为证书进程设置，ACME 和 Cloudflare 是否走代理应按部署网络验证。

参考：[Cloudflare DNS 插件](https://certbot-dns-cloudflare.readthedocs.io/en/stable/)、[DNS-01](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge)。

# 源码、许可证与兼容性核对

检查日期：2026-12-01。通过 git 浅克隆读取真实文件，审查时记录 HEAD，未执行上游安装脚本。

## HubProxy

- 仓库：https://github.com/sky22333/hubproxy
- HEAD：`77ece220eed26a2be12b03cf5f46173156ac55fb`
- LICENSE：MIT，Copyright (c) 2025 sky22333。完整保留于本项目 LICENSE 与 licenses/hubproxy-MIT.txt。
- `src/handlers/docker.go`：`parseRegistryPath` 分离 manifests、blobs、tags；无命名空间补 library；go-containerregistry 管理上游认证；blob 使用 io.Copy 流式转发。
- manifest 有 HEAD 分支；blob handler 没有单独 HEAD 分支，亦未转发 Range。tags 使用 remote.List，未直接传递下游 n/last 分页。
- `src/handlers/search.go`：使用 Docker Hub v2 元数据接口，`/api/search` 与 `/api/tags` 面向自身网页；不能据此推断群晖 `/v1/search` 即开即用。
- `normalizeRepository` 提供官方镜像 library 命名空间规范化；本项目移植此逻辑与路径解析，增加完整匹配及路径输入限制。未移植其非 Docker 入口。
- `src/go.mod` 要求 Go 1.26，含 Gin、go-containerregistry 等依赖。当前机器未发现 Go，Python 可用；为本地可验证 MVP 选用零 pip 依赖的 Python，并非断言 Go 方案不适用。

## CF Workers 与 issue #10

- 仓库：https://github.com/cmliu/CF-Workers-docker.io
- HEAD：`059ff30b89e564ca07b56a2958821f02e6371391`
- 检出树无 LICENSE/COPYING 文件，不能把公开源码当作许可。未复制 `_worker.js` 或评论代码。
- `_worker.js` 的实际实现区分 v1 搜索与 Registry，处理 library 查询、token、流式 body 和重定向；`httpHandler` 会删除 Authorization。
- 该版本允许 `ns` 改变上游，且有通用代理、多服务路由和宽松 CORS，本项目不继承这些行为。
- issue：https://github.com/cmliu/CF-Workers-docker.io/issues/10
- 评论涉及移除搜索词前缀 library/、新建自定义仓库、index.docker.io 与 registry.hub.docker.com 区分；不同用户反馈不一致。它是问题线索，不是本机 DSM 7.4.1 兼容性证据。

## 本次适配依据

用户提供的实际请求为 `/v2/_catalog` 与 `/v1/search?q=library/&n=50&page=1`，并已验证 Hub v2 `query=official` 返回 200。本项目据此实现旧结构转换与分页，不向 Docker Hub 请求不存在的全站目录，不将一次搜索结果伪装为完整 catalog。

需要群晖原生界面后续确认的细节：空 catalog 后是否继续搜索、官方镜像显示名称、翻页字段消费方式、标签请求是否还有其他 v1 接口、下载是否使用相同自定义仓库和凭据。如抓包出现新路径，应先添加真实脱敏样本与回归测试，再扩展适配。

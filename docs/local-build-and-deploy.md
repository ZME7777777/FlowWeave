# 本地构建与部署

这是 FlowWeave 在 Windows 开发主机部署的兼容入口。日常更新统一遵循[部署与运维](deployment.md#标准开发部署流程)：开发电脑提交并推送，Windows 原生 Git 使用 `git pull --ff-only` 拉取已提交代码，WSL Docker 使用受保护的 Compose 配置重建受影响服务。不要传输源码压缩包、镜像或持久数据。本地首次启动见[本地启动](getting-started.md)，环境变量见[环境配置](environment-reference.md)。

## 最短命令

```bash
# 在 Windows 工作树的 WSL 挂载路径中执行。管道仅在内存中规范化
# Windows Git 的 CRLF，不会修改工作树。
tr -d '\r' < scripts/deploy-wsl-web.sh | \
  sudo FLOWWEAVE_REPO_ROOT="$PWD" bash -s -- \
    --config .local/windows-wsl-deploy.env
```

该命令仅更新 Web。受保护 Compose 目录与其中 `.env` 不在 Git 工作树中，不能用 `infra/compose.yaml` 或工作树 `.env` 替换。创建全新且没有待恢复数据的本地栈，才使用 `infra/compose.yaml`、`.env.example` 和 `make infra-up`。

验证：

```bash
docker compose --env-file <受保护环境文件> -f <受保护 Compose 文件> ps -a
curl -I http://<Windows 局域网地址>:<Web 端口>/
```

日常停止使用 `make infra-down`。不要使用 `docker compose down -v`，它会删除持久数据。

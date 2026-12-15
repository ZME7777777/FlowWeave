# 本地构建与部署

这是 FlowWeave 在 Windows 开发主机部署的兼容入口。日常更新统一遵循[部署与运维](deployment.md#标准开发部署流程)：开发电脑提交并推送，WSL Linux 文件系统中的独立 Git 工作树使用 `git pull --ff-only` 拉取已提交代码，WSL Docker 使用受保护的 Compose 配置重建受影响服务。不要传输源码压缩包、镜像或持久数据。本地首次启动见[本地启动](getting-started.md)，环境变量见[环境配置](environment-reference.md)。

若当前会话不在 Windows 主机，先按[从其他开发机或 Codex 会话发起](deployment.md#从其他开发机或-codex-会话发起)创建本机 `.local/windows-wsl-control.env`，并执行：

```bash
scripts/verify-windows-wsl-deploy.sh --config .local/windows-wsl-control.env
```

预检不通过时不要尝试在当前电脑运行 WSL 命令，也不要猜测目标主机或重置 Windows 工作树。

## 最短命令

```bash
# 在 WSL Linux 文件系统的独立工作树中执行。
sudo FLOWWEAVE_REPO_ROOT="$PWD" scripts/deploy-wsl-web.sh \
  --config .local/windows-wsl-deploy.env
```

该命令仅更新 Web。受保护 Compose 目录与其中 `.env` 不在 Git 工作树中，不能用 `infra/compose.yaml` 或工作树 `.env` 替换。创建全新且没有待恢复数据的本地栈，才使用 `infra/compose.yaml`、`.env.example` 和 `make infra-up`。

从其他开发机通过 SSH 发起时，进入 Windows WSL 应使用 `wsl.exe -u root -e bash`，再运行上面的脚本。无交互 SSH 会话中不要依赖 `sudo` 提示输入密码。若脚本提示受保护 Compose 配置不完整，请在 WSL 工作树的 Git 忽略文件 `.local/windows-wsl-deploy.env` 中检查 `FLOWWEAVE_WSL_CONFIG_DIR`：它必须是实际受保护目录的绝对路径，且目录中必须有 `docker-compose.yaml` 和 `.env`。不要在发起部署的开发机创建该文件，也不要打印或复制 `.env` 内容。

验证：

```bash
docker compose --env-file <受保护环境文件> -f <受保护 Compose 文件> ps -a
curl -I http://<Windows 局域网地址>:<Web 端口>/
```

日常停止使用 `make infra-down`。不要使用 `docker compose down -v`，它会删除持久数据。

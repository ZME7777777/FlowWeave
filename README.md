# Talos

Talos 是研发团队的 AI 协作与治理平台：汇聚知识、工具、模型服务与 Agent，支持交互任务、事件响应和流程编排。平台负责版本冻结、权限、策略、人工门禁、资源隔离和审计，将 Agent 执行交给 OpenHands Runtime。

从这里开始：

- [CLI 使用与维护](docs/talos-cli-maintenance.md)：npm 权限、发布、升级回退、平台命令及排错。
- [Talos 改名进度与迁移步骤](docs/talos-rename.md)：命名范围、CLI／Skills 安装、账户与仓库迁移。
- [平台概览](docs/platform-overview.md)：产品模型、系统边界和仓库结构。
- [本地启动](docs/getting-started.md)：开发环境和 Docker Compose 的最短可用路径。
- [环境配置](docs/environment-reference.md)：`.env` 变量、密钥和工作区说明。
- [部署与运维](docs/deployment.md)：Windows 开发主机上的重建、定向更新、局域网访问和验证。

## 快速启动

依赖：Docker、Node.js 22+、pnpm 10.33.4、Python 3.12+ 和 uv。

```bash
cp .env.example .env
# 编辑 .env：设置工作区绝对路径及两个不同的控制器密钥
make install
make infra-up
```

打开 <http://localhost:5173>。详情与生产前配置见[本地启动](docs/getting-started.md)和[环境配置](docs/environment-reference.md)。

## 维护说明

当前实现和迁移是运行事实源。`docs/flowrun-openhands-runtime-design.md` 与
`docs/flowrun-runtime-task-progress.md` 是保留的 Runtime 架构决策与实施记录；它们不替代上述日常使用文档。

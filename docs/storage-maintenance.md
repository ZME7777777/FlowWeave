# Windows 开发主机的容量维护

Linux `systemd` 定时维护和远端发布资产回收已随生产服务器下线，不再安装或运行
`deploy/systemd/*`、`scripts/install-storage-maintenance.py`、`scripts/maintain-remote-docker-retention.sh`
或 `scripts/remote-release.py`。

Windows 开发主机的容器、镜像和构建缓存按开发需要手动维护。清理前先确认当前容器和需要保留的
调试镜像；不得使用清理操作替代故障排查。

- PostgreSQL volume、Artifact volume、工作区、附件、会话、环境凭据和迁移备份属于持久数据，不得删除。
- 不使用 `docker compose down -v`、`docker system prune` 或批量删除 volume。
- 构建缓存或未被容器引用的历史镜像需要清理时，先执行只读盘点并获得本次明确授权，再只处理确认的对象。
- 清理后运行 `docker compose --env-file .env -f infra/compose.yaml ps -a`，并检查 API readiness 和 Web 页面。

当前的重建、回滚和验证步骤见[部署与运维](deployment.md)。

#!/usr/bin/env python3
"""Minimal, credential-ephemeral XXL-JOB admin CLI.

The legacy endpoints are the upstream admin-console contract commonly used by
2.x/3.x installations. They are intentionally isolated here because internal
forks may vary. No credential or Cookie is written to disk.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any


LEGACY_ENDPOINTS = {
    "login": "/login",
    "groups": "/jobgroup/pageList",
    "jobs": "/jobinfo/pageList",
    "logs": "/joblog/pageList",
    "add": "/jobinfo/add",
    "update": "/jobinfo/update",
    "start": "/jobinfo/start",
    "stop": "/jobinfo/stop",
    "trigger": "/jobinfo/trigger",
    "remove": "/jobinfo/remove",
}
API_ENDPOINTS = {
    "add": "/api/addJob", "update": "/api/updateJob", "remove": "/api/removeJob",
    "start": "/api/startJob", "stop": "/api/stopJob", "trigger": "/api/triggerJob",
}
ENVIRONMENT_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
CREATE_DEFAULTS: dict[str, Any] = {
    "scheduleType": "CRON",
    "misfireStrategy": "DO_NOTHING",
    "executorRouteStrategy": "FIRST",
    "executorParam": "",
    "executorBlockStrategy": "SERIAL_EXECUTION",
    "executorTimeout": 0,
    "executorFailRetryCount": 0,
    "alarmEmail": "",
    "childJobId": "",
    "glueType": "BEAN",
    "glueSource": "",
    "glueRemark": "",
}
CREATE_REQUIRED = ("jobGroup", "jobDesc", "author", "executorHandler")


class XxlJobError(RuntimeError):
    pass


def safe_base_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise argparse.ArgumentTypeError("--base-url 必须是 http(s) 管理台根地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise argparse.ArgumentTypeError("--base-url 不得包含凭据、查询参数或 fragment")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def compact(value: Any, limit: int = 500) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":")) if not isinstance(value, str) else value
    return text if len(text) <= limit else f"{text[:limit]}…"


class Client:
    def __init__(self, base_url: str, insecure: bool) -> None:
        self.base_url = base_url
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(CookieJar())]
        if insecure:
            import ssl
            handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, path: str, *, query: dict[str, Any] | None = None,
                form: dict[str, Any] | None = None, payload: dict[str, Any] | None = None,
                headers: dict[str, str] | None = None) -> Any:
        if sum(value is not None for value in (query, form, payload)) > 1:
            raise ValueError("query、form 与 payload 只能选择一种")
        if query is not None:
            encoded = urllib.parse.urlencode({key: value for key, value in query.items() if value is not None})
            path = f"{path}?{encoded}" if encoded else path
        body = None
        request_headers = {"Accept": "application/json, text/plain, */*"}
        if form is not None:
            body = urllib.parse.urlencode({k: v for k, v in form.items() if v is not None}).encode()
            request_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            request_headers["Content-Type"] = "application/json; charset=UTF-8"
        request_headers.update(headers or {})
        request = urllib.request.Request(self.base_url + path, data=body, headers=request_headers)
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            location = exc.headers.get("Location")
            suffix = f", Location={location}" if location else ""
            raise XxlJobError(f"HTTP {exc.code}{suffix}: {compact(raw)}") from exc
        except urllib.error.URLError as exc:
            raise XxlJobError(f"网络错误: {exc.reason}") from exc
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            snippet = compact(raw)
            hint = "（可能被 SSO/MFA 登录页拦截）" if "<html" in raw.lower() else ""
            raise XxlJobError(f"响应不是 JSON {hint}: {snippet}") from exc


def require_confirm(args: argparse.Namespace, destructive: bool = False) -> None:
    if not args.confirm:
        raise XxlJobError("这是写操作；请在核对目标后追加 --confirm")
    if destructive and not args.force:
        raise XxlJobError("删除任务还需要 --force")


def response_or_error(result: Any) -> Any:
    if not isinstance(result, dict):
        raise XxlJobError(f"意外响应: {compact(result)}")
    if result.get("code") != 200:
        raise XxlJobError(f"XXL-JOB 返回失败: {compact(result)}")
    return result


def page_response(result: Any) -> Any:
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise XxlJobError(f"分页接口响应格式异常: {compact(result)}")
    if "code" in result and result["code"] != 200:
        raise XxlJobError(f"XXL-JOB 返回失败: {compact(result)}")
    return result


def normalize_create_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply only confirmed Skill defaults; leave server-owned page defaults absent."""
    normalized = {**CREATE_DEFAULTS, **payload}
    if normalized.get("id") is not None:
        raise XxlJobError("新增任务的 JSON 不得包含 id")
    missing = [field for field in CREATE_REQUIRED if not str(normalized.get(field) or "").strip()]
    if not str(normalized.get("scheduleConf") or normalized.get("jobCron") or "").strip():
        missing.append("scheduleConf")
    if missing:
        raise XxlJobError(f"新增任务缺少必填字段: {', '.join(missing)}")
    # An omitted time zone deliberately lets the XXL-JOB page/server default apply.
    normalized.pop("timezone", None)
    return normalized


def legacy_job_form(payload: dict[str, Any]) -> dict[str, Any]:
    """Translate the canonical Cron field to the HQ legacy form's jobCron field."""
    form = dict(payload)
    schedule_conf = form.pop("scheduleConf", None)
    cron_expression = form.pop("cronExpression", None)
    job_cron = form.get("jobCron")
    supplied = [value for value in (schedule_conf, cron_expression, job_cron) if value not in (None, "")]
    if supplied and any(value != supplied[0] for value in supplied[1:]):
        raise XxlJobError("Cron 字段 scheduleConf、jobCron、cronExpression 的值冲突")
    if supplied:
        form["jobCron"] = supplied[0]
    if not str(form.get("jobCron") or "").strip():
        raise XxlJobError("缺少 Cron 配置；HQ legacy 管理台请求使用 jobCron 字段")
    return form


def environment_value(option: str, variable: str | None) -> str | None:
    if variable is None:
        return None
    if not ENVIRONMENT_VARIABLE.fullmatch(variable):
        raise XxlJobError(f"{option} 必须是有效的环境变量名")
    value = os.environ.get(variable)
    if not value:
        raise XxlJobError(f"{option} 指定的环境变量未设置")
    return value


def username(args: argparse.Namespace) -> str:
    value = args.username or environment_value("--username-env", args.username_env)
    if not value:
        raise XxlJobError("需要 --username 或 --username-env")
    return value


def password(args: argparse.Namespace) -> str:
    value = environment_value("--password-env", args.password_env)
    if value:
        return value
    if args.password_stdin:
        value = sys.stdin.readline().rstrip("\r\n")
        if value:
            return value
        raise XxlJobError("--password-stdin 未收到密码")
    return getpass.getpass("XXL-JOB 密码: ")


def access_token(args: argparse.Namespace) -> str:
    value = environment_value("--access-token-env", args.access_token_env)
    if value:
        return value
    value = sys.stdin.readline().rstrip("\r\n")
    if not value:
        raise XxlJobError("--access-token-stdin 未收到 AccessToken")
    return value


def legacy_login(client: Client, args: argparse.Namespace) -> None:
    response_or_error(client.request(LEGACY_ENDPOINTS["login"], form={
        "userName": username(args), "password": password(args), "ifRemember": "off",
    }))


def legacy_command(client: Client, args: argparse.Namespace) -> Any:
    if args.resource == "job":
        require_confirm(args, destructive=args.action == "remove")
    legacy_login(client, args)
    if args.resource == "groups":
        return page_response(client.request(LEGACY_ENDPOINTS["groups"], query={"start": args.start, "length": args.length}))
    if args.resource == "jobs":
        return page_response(client.request(LEGACY_ENDPOINTS["jobs"], query={
            "start": args.start, "length": args.length, "jobGroup": args.group_id,
            "triggerStatus": args.status, "jobDesc": args.query, "executorHandler": args.handler,
            "author": args.author,
        }))
    if args.resource == "logs":
        return page_response(client.request(LEGACY_ENDPOINTS["logs"], query={
            "start": args.start, "length": args.length, "jobGroup": args.group_id,
            "jobId": args.job_id, "filterTime": args.time_range, "logStatus": args.status,
        }))
    if args.action in {"add", "update"}:
        try:
            form = json.loads(Path(args.data_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise XxlJobError(f"无法读取有效 JSON 请求文件: {exc}") from exc
        if not isinstance(form, dict):
            raise XxlJobError("任务配置 JSON 必须是对象")
        if args.action == "add":
            form = normalize_create_payload(form)
        elif form.get("id") is None:
            raise XxlJobError("更新任务的 JSON 必须包含 id")
        return response_or_error(client.request(
            LEGACY_ENDPOINTS[args.action], form=legacy_job_form(form)
        ))
    form: dict[str, Any] = {"id": args.id}
    if args.action == "trigger":
        form.update({"executorParam": args.executor_param, "addressList": args.address_list})
    return response_or_error(client.request(LEGACY_ENDPOINTS[args.action], form=form))


def api_command(client: Client, args: argparse.Namespace) -> Any:
    require_confirm(args, destructive=args.action == "remove")
    token = access_token(args)
    payload: dict[str, Any]
    if args.action in {"add", "update"}:
        try:
            payload = json.loads(Path(args.data_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise XxlJobError(f"无法读取有效 JSON 请求文件: {exc}") from exc
        if not isinstance(payload, dict):
            raise XxlJobError("任务配置 JSON 必须是对象")
        if args.action == "add":
            payload = normalize_create_payload(payload)
        elif payload.get("id") is None:
            raise XxlJobError("更新任务的 JSON 必须包含 id")
    else:
        payload = {"id": args.id}
        if args.action == "trigger":
            payload.update({"executorParam": args.executor_param or "", "addressList": args.address_list or ""})
    return response_or_error(client.request(API_ENDPOINTS[args.action], payload=payload, headers={
        "XXL-JOB-ACCESS-TOKEN": token, "XXL-JOB-APPNAME": args.app_name,
    }))


def add_listing_options(parser: argparse.ArgumentParser, *, job: bool = False, log: bool = False) -> None:
    parser.add_argument("--start", type=int, default=0, help="分页起点，默认 0")
    parser.add_argument("--length", type=int, default=20, help="最多返回条数，默认 20")
    if job or log:
        parser.add_argument("--group-id", type=int, help="执行器组 ID")
        parser.add_argument("--status", help="调度状态过滤（通常 0/1）")
    if job:
        parser.add_argument("--query", help="任务描述关键字")
        parser.add_argument("--handler", help="Handler 名称")
        parser.add_argument("--author", help="负责人")
    if log:
        parser.add_argument("--job-id", type=int, help="任务 ID")
        parser.add_argument("--time-range", help="管理台格式的时间范围")


def add_action_options(parser: argparse.ArgumentParser, *, api: bool = False) -> None:
    actions = ["add", "update", "remove", "start", "stop", "trigger"]
    parser.add_argument("action", choices=actions)
    parser.add_argument("--id", type=int, help="任务 ID（add 除外时必填）")
    parser.add_argument("--executor-param", help="本次触发覆盖的任务参数")
    parser.add_argument("--address-list", help="本次触发限定的执行器地址列表")
    parser.add_argument("--data-file", help="add/update 的任务配置 JSON 文件")
    parser.add_argument("--confirm", action="store_true", help="确认执行写操作")
    parser.add_argument("--force", action="store_true", help="确认删除任务（仅 remove）")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="XXL-JOB 管理 CLI（不持久化凭据）")
    parser.add_argument("--base-url", type=safe_base_url, required=True, help="已获授权的管理台根地址")
    parser.add_argument("--mode", choices=["legacy-ui", "api"], default="legacy-ui")
    parser.add_argument("--insecure", action="store_true", help="忽略 TLS 证书校验（仅明确授权的测试环境）")
    username_source = parser.add_mutually_exclusive_group()
    username_source.add_argument("--username", help="legacy-ui 登录用户名")
    username_source.add_argument("--username-env", help="从指定环境变量读取 legacy-ui 用户名")
    password_source = parser.add_mutually_exclusive_group()
    password_source.add_argument("--password-stdin", action="store_true", help="从标准输入读取 legacy-ui 密码")
    password_source.add_argument("--password-env", help="从指定环境变量读取 legacy-ui 密码")
    parser.add_argument("--app-name", help="api 模式的执行器 AppName")
    token_source = parser.add_mutually_exclusive_group()
    token_source.add_argument("--access-token-stdin", action="store_true", help="从标准输入读取 api AccessToken")
    token_source.add_argument("--access-token-env", help="从指定环境变量读取 api AccessToken")
    root = parser.add_subparsers(dest="resource", required=True)
    groups = root.add_parser("groups", help="列出执行器组（legacy-ui）")
    groups_sub = groups.add_subparsers(dest="verb", required=True)
    add_listing_options(groups_sub.add_parser("list"))
    jobs = root.add_parser("jobs", help="列出任务（legacy-ui）")
    jobs_sub = jobs.add_subparsers(dest="verb", required=True)
    add_listing_options(jobs_sub.add_parser("list"), job=True)
    logs = root.add_parser("logs", help="列出调度日志元数据（legacy-ui）")
    logs_sub = logs.add_subparsers(dest="verb", required=True)
    add_listing_options(logs_sub.add_parser("list"), log=True)
    job = root.add_parser("job", help="操作单个任务")
    add_action_options(job, api=True)
    args = parser.parse_args()
    if args.mode == "legacy-ui":
        if not args.username and not args.username_env:
            parser.error("legacy-ui 模式需要 --username 或 --username-env")
        if args.resource == "job" and args.action in {"add", "update"} and not args.data_file:
            parser.error("legacy-ui add/update 需要 --data-file")
        if args.resource == "job" and args.action in {"start", "stop", "trigger", "remove"} and args.id is None:
            parser.error("该 legacy-ui 操作需要 --id")
        if args.resource in {"groups", "jobs", "logs"} and args.verb != "list":
            parser.error("仅支持 list")
    else:
        if args.resource != "job":
            parser.error("api 模式只支持 job 操作；任务/日志查询使用 legacy-ui")
        if not args.app_name or not (args.access_token_stdin or args.access_token_env):
            parser.error("api 模式需要 --app-name 与 --access-token-stdin 或 --access-token-env")
        if args.action in {"add", "update"} and not args.data_file:
            parser.error("api add/update 需要 --data-file")
        if args.action not in {"add", "update"} and args.id is None:
            parser.error("该 api 操作需要 --id")
    return args


def main() -> int:
    args = parse_args()
    if args.insecure:
        print("警告：TLS 证书校验已关闭。仅应在获授权的测试环境使用。", file=sys.stderr)
    client = Client(args.base_url, args.insecure)
    try:
        result = api_command(client, args) if args.mode == "api" else legacy_command(client, args)
    except XxlJobError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

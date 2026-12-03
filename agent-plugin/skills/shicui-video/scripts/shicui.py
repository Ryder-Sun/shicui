"""Call the user's local ShiCui service without reading credentials."""
import argparse
import json
from os import fstat
from pathlib import Path
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, metavar="PORT", default=8080)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("health", "platforms", "reports", "groups"):
        commands.add_parser(name)
    submit = commands.add_parser("submit")
    submit.add_argument("url")
    submit.add_argument("--goal", default="")
    upload = commands.add_parser("upload")
    upload.add_argument("file", type=Path)
    upload.add_argument("--goal", default="")
    for name in ("status", "report"):
        commands.add_parser(name).add_argument("id")
    group = commands.add_parser("group")
    group.add_argument("name")
    move = commands.add_parser("move")
    move.add_argument("group_id")
    move.add_argument("report_ids", nargs="+")
    export = commands.add_parser("export-skill")
    export.add_argument("group_id")
    export.add_argument("output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")
    base = f"http://127.0.0.1:{args.port}"
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(path, payload=None, *, post=False):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {} if data is None else {"Content-Type": "application/json"}
        req = Request(base + "/api/v1/" + path, data=data, headers=headers,
                      method="POST" if post or data is not None else "GET")
        with opener.open(req, timeout=60) as response:
            return response.read()

    try:
        health = json.loads(request("health"))
        if health.get("service") != "media-video-analyzer" or health.get("status") != "ok":
            raise ValueError("当前端口并未运行视萃服务")
        command = args.command
        if command in ("submit", "upload"):
            if health.get("report_billing") != "provider":
                raise ValueError("当前本机服务仍是旧版，请更新视萃源码并重启本机服务")
            if not health.get("worker"):
                raise ValueError("视萃任务 worker 未就绪")
        if command == "health":
            result = health
        elif command == "platforms":
            payload = json.loads(request("auth/platforms"))
            result = {"app_url": base + "/", "platforms": [
                {key: entry.get(key) for key in ("platform", "label", "state", "logged_in", "playwright_available")}
                for entry in payload["platforms"]
            ]}
        elif command in ("reports", "groups"):
            data = json.loads(request("reports"))
            result = data["groups" if command == "groups" else "reports"]
            if command == "reports":
                result = [{key: row.get(key) for key in ("id", "job_id", "title", "group_id", "source_url")} for row in result]
        elif command == "submit":
            result = json.loads(request("jobs", {"urls": [args.url], "analysis_goal": args.goal, "no_comments": True}))
        elif command == "upload":
            filename = args.file.name
            if any(char in filename for char in ('"', "\\", "\r", "\n")):
                raise ValueError("文件名含不支持的引号、反斜杠或换行")
            boundary = uuid4().hex
            start = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="analysis_goal"\r\n\r\n'
                f'{args.goal}\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode()
            end = f"\r\n--{boundary}--\r\n".encode()
            with args.file.open("rb") as file:
                size = fstat(file.fileno()).st_size
                if size > 2 * 1024 ** 3:
                    raise ValueError("文件超过 2 GB")
                def body():
                    yield start
                    yield from iter(lambda: file.read(1024 * 1024), b"")
                    yield end

                upload_request = Request(base + "/api/v1/uploads", data=body(), headers={
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Content-Length": str(len(start) + size + len(end)),
                })
                with opener.open(upload_request, timeout=120) as response:
                    result = json.load(response)
        elif command == "status":
            job = json.loads(request("jobs/" + quote(args.id, safe="")))["job"]
            result = {key: job.get(key) for key in ("id", "status", "phase", "progress", "error")}
        elif command == "report":
            path = "reports/" + quote(args.id, safe="")
            request(path)
            result = {"url": f"{base}/api/v1/{path}/view"}
        elif command == "group":
            result = json.loads(request("report-groups", {"name": args.name}))
        elif command == "move":
            result = json.loads(request("report-groups/move", {
                "group_id": args.group_id, "report_ids": args.report_ids
            }))
        else:
            if args.output.suffix.lower() != ".zip":
                raise ValueError("导出文件名必须以 .zip 结尾")
            data = request("report-groups/" + quote(args.group_id, safe="") + "/skill", post=True)
            with args.output.open("xb") as file:
                file.write(data)
            result = {"path": str(args.output.resolve())}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except HTTPError as exc:
        try:
            detail = json.load(exc).get("detail")
        except (ValueError, AttributeError):
            detail = None
        parser.exit(1, f"视萃请求失败（HTTP {exc.code}）{f'。{detail}' if detail else ''}\n")
    except (OSError, ValueError, KeyError, URLError) as exc:
        parser.exit(1, f"视萃操作失败。{exc}\n")


if __name__ == "__main__":
    main()

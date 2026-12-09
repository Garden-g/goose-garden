"""Loong调用入口：读取本项目专用发送凭证，发布短提示或查询板端显示回执。"""
from __future__ import annotations
import argparse
import json
import logging
from pathlib import Path
import re
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://racknerd-esp32-pet-garden.pages.dev"


def publish_token() -> str:
    """只读项目.env中的Loong专用Key，不回退系统环境或豆包Key；缺失/非法抛ValueError。"""
    for line in (ROOT / ".env").read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == "ESP32_PET_PUBLISH_TOKEN":
            value = value.strip().strip("\"'")
            if re.fullmatch(r"[0-9a-f]{64}", value): return value
    raise ValueError("Project Loong credential not configured")


def request(path: str, data: dict | None = None) -> dict:
    """向固定域名鉴权请求；data为空时GET，否则POST；返回JSON，HTTP/网络错误抛异常。"""
    raw = None if data is None else json.dumps(data, ensure_ascii=False).encode()
    req = urllib.request.Request(BASE + path, data=raw, headers={
        "Authorization": "Bearer " + publish_token(), "Content-Type": "application/json"})
    # 不继承 Mac 的应用层代理设置，便于排查桌宠的网络可达性。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=15) as response:
        return json.load(response)


def main() -> None:
    """解析命令；发布需title/text，可选id保持重试幂等；status只查回执，错误不打印凭证。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--title")
    parser.add_argument("--text")
    parser.add_argument("--ttl", type=int, default=3600)
    parser.add_argument("--id", help="重试必须复用同一id，避免重复发布")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs/loong-publish.log"), logging.StreamHandler()])
    try:
        if args.status:
            result = request("/api/loong/status")
        else:
            if not args.title or not args.text: parser.error("--title and --text are required")
            key = args.id or str(uuid.uuid4())
            # 网络失败后也保留id供调用者安全重试，日志不包含正文。
            logging.info("LOONG_PUBLISH_START id=%s", key)
            result = request("/api/loong/message", {"id": key, "title": args.title,
                             "text": args.text, "ttl_seconds": args.ttl})
            logging.info("LOONG_STORED sequence=%s duplicate=%s", result.get("sequence"), result.get("duplicate"))
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        logging.error("LOONG_REQUEST_FAILED type=%s", type(error).__name__)
        raise SystemExit("Loong请求失败；检查网络、字段限制及项目凭证，详见开发日志") from None


if __name__ == "__main__": main()

"""ESP32 Pet：HTTPS探针、鉴权短消息和设备显示回执；日志不记录凭证或正文。"""
from __future__ import annotations
import hmac
import json
import logging
import os
import sqlite3
import struct
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

STARTED = time.monotonic()
LOG = logging.getLogger("esp32-pet")
# 旧固件需要非零到期字段；用uint32最大值兼容，服务端语义为被下一条替换前一直保留。
WIRE_KEEP_UNTIL_REPLACED = 0xffffffff


class Store:
    """用SQLite原子保存最近256条短消息与显示回执；实例内只有HTTP主线程使用。"""

    def __init__(self, path: str):
        """path为数据库路径；初始化表结构，权限或磁盘失败抛sqlite/OSError。"""
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS messages (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL, body TEXT NOT NULL, ttl INTEGER NOT NULL,
            created INTEGER NOT NULL, expires INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS device (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            seen INTEGER NOT NULL DEFAULT 0, ack INTEGER NOT NULL DEFAULT 0);
          INSERT OR IGNORE INTO device(singleton) VALUES (1);
        """)
        self.db.commit()

    def publish(self, data: dict) -> dict:
        """保存id/title/text；ttl_seconds仅兼容旧调用和幂等校验，不再控制显示时长，冲突抛ValueError。"""
        key, title, body = data.get("id"), data.get("title"), data.get("text")
        ttl = data.get("ttl_seconds", 3600)
        if (not isinstance(key, str) or not 1 <= len(key) <= 64 or
            any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in key)):
            raise ValueError("id must be 1-64 ASCII letters/digits/-/_")
        for name, value, limit in (("title", title, 12), ("text", body, 56)):
            if (not isinstance(value, str) or not value.strip() or len(value) > limit or
                any(ord(c) < 32 or 127 <= ord(c) < 160 for c in value)):
                raise ValueError(f"{name} must contain 1-{limit} characters, no control characters")
            value.encode("utf-8", errors="strict")
        if type(ttl) is not int or not 60 <= ttl <= 86400:
            raise ValueError("ttl_seconds must be 60-86400")
        old = self.db.execute("SELECT * FROM messages WHERE id=?", (key,)).fetchone()
        if old:
            if (old["title"], old["body"], old["ttl"]) != (title, body, ttl):
                raise ValueError("id already used with different content")
            return {**dict(old), "duplicate": True}
        now = int(time.time())
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO messages(id,title,body,ttl,created,expires) VALUES(?,?,?,?,?,?)",
                (key, title, body, ttl, now, now + ttl))
            self.db.execute("DELETE FROM messages WHERE seq < ?", (max(0, cursor.lastrowid - 255),))
        LOG.info("message_stored seq=%d ttl=%d", cursor.lastrowid, ttl)
        return {"seq": cursor.lastrowid, "id": key, "expires": now + ttl, "duplicate": False}

    def latest(self):
        """返回最近发布行或None；始终保留最新行直到新消息替换，不按旧TTL清空。"""
        return self.db.execute("SELECT * FROM messages ORDER BY seq DESC LIMIT 1").fetchone()

    def device_poll(self, ack: int, version: int = 1) -> bytes:
        """ack为板子实际画过的序号；记录心跳及合法回执，按版本返回最多288字节固定二进制帧。"""
        now = int(time.time())
        with self.db:
            self.db.execute("UPDATE device SET seen=? WHERE singleton=1", (now,))
            if self.db.execute("SELECT 1 FROM messages WHERE seq=?", (ack,)).fetchone():
                previous = self.db.execute("SELECT ack FROM device WHERE singleton=1").fetchone()[0]
                self.db.execute("UPDATE device SET ack=MAX(ack,?) WHERE singleton=1", (ack,))
                if ack > previous: LOG.info("message_displayed seq=%d", ack)
        row = self.latest()
        if row is None:
            return struct.pack("<BIIIBH", 2, 0, 0, 0, 0, 0) if version == 2 else struct.pack("<BIIBH", 1, 0, 0, 0, 0)
        title, body = row["title"].encode(), row["body"].encode()
        if version == 2:
            return struct.pack("<BIIIBH", 2, row["seq"], row["created"], WIRE_KEEP_UNTIL_REPLACED, len(title), len(body)) + title + body
        return struct.pack("<BIIBH", 1, row["seq"], WIRE_KEEP_UNTIL_REPLACED, len(title), len(body)) + title + body

    def status(self) -> dict:
        """返回消息是否仍有效及板端显示回执；不返回凭证、SSID或历史正文。"""
        row = self.latest()
        state = self.db.execute("SELECT seen,ack FROM device WHERE singleton=1").fetchone()
        return {"ok": True, "message": None if row is None else {
            "id": row["id"], "sequence": row["seq"], "expires_at": None, "retention": "until_replaced",
            "active": True, "displayed": state["ack"] == row["seq"],
        }, "device_last_seen": state["seen"] or None}


class Handler(BaseHTTPRequestHandler):
    """固定路由；公网仅健康检查，其余操作分别校验发送和设备凭证。"""

    def setup(self) -> None:
        """初始化连接并限制读取等待5秒，慢请求不能无限占住探针进程；网络失败抛OSError。"""
        super().setup()
        self.connection.settimeout(5)

    def authorized(self, role: str) -> bool:
        """role为DEVICE/PUBLISH；凭证只从运行环境获取，缺失时拒绝，不接受URL查询凭证。"""
        secret = os.environ.get("ESP32_PET_" + role + "_TOKEN", "")
        return bool(secret) and hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), ("Bearer " + secret).encode())

    def send(self, status: int, data, kind: str = "application/json; charset=utf-8", head: bool = False) -> None:
        """发送JSON或原始字节；head时无正文，连接断开仅记类型，不输出请求头/正文。"""
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            if not head: self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            LOG.info("client_disconnected")

    def do_HEAD(self) -> None:
        """复用GET路由但不执行设备领取；无参数/返回值，错误按HTTP状态返回。"""
        self.route(head=True)

    def do_GET(self) -> None:
        """分发只读/设备轮询；无参数/返回值，不接受任意转发地址。"""
        self.route(head=False)

    def route(self, head: bool) -> None:
        """head控制正文；健康检查公开，消息/status鉴权失败返回401，未知路由404。"""
        url = urlsplit(self.path)
        if url.path in ("/healthz", "/api/health"):
            self.send(200, {"ok": True, "service": "ESP32 Pet", "version": "0.2.2",
                "message": "嘎，联网成功", "uptime_seconds": int(time.monotonic() - STARTED)}, head=head)
        elif url.path == "/":
            self.send(200, b"<!doctype html><meta charset=utf-8><title>ESP32 Pet</title><h1>ESP32 Pet</h1><p>Cloud message endpoint ready.</p>", "text/html; charset=utf-8", head)
        elif url.path == "/api/device/message":
            if not self.authorized("DEVICE"): self.send(401, {"error": "unauthorized"}, head=head); return
            value = parse_qs(url.query).get("ack", ["0"])[0]
            if not value.isascii() or not value.isdigit() or len(value) > 10 or int(value) > 0xffffffff:
                self.send(400, {"error": "invalid_ack"}, head=head); return
            if head: self.send(405, {"error": "method_not_allowed"}, head=True); return
            version = parse_qs(url.query).get("v", ["1"])[0]
            if version not in ("1", "2"): self.send(400, {"error": "invalid_version"}); return
            self.send(200, self.server.store.device_poll(int(value), int(version)), "application/octet-stream")
        elif url.path == "/api/loong/status":
            if not self.authorized("PUBLISH"): self.send(401, {"error": "unauthorized"}, head=head); return
            self.send(200, self.server.store.status(), head=head)
        else: self.send(404, {"error": "not_found"}, head=head)

    def do_POST(self) -> None:
        """接收Loong短消息；JSON不超过2048字节，保存成功仅说明云端收到，不冒充板端显示。"""
        if urlsplit(self.path).path != "/api/loong/message": self.send(404, {"error": "not_found"}); return
        if not self.authorized("PUBLISH"): self.send(401, {"error": "unauthorized"}); return
        size = self.headers.get("Content-Length", "")
        if not size.isdigit() or not 1 <= int(size) <= 2048:
            self.send(413, {"error": "body_too_large_or_missing_length"}); return
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            self.send(415, {"error": "json_required"}); return
        try:
            data = json.loads(self.rfile.read(int(size)))
            if not isinstance(data, dict): raise ValueError("JSON object required")
            result = self.server.store.publish(data)
        except (ValueError, UnicodeError):
            self.send(400, {"error": "invalid_message", "limits": {"title": 12, "text": 56, "ttl_seconds": [60,86400]}}); return
        self.send(200, {"ok": True, "stored": True, "sequence": result["seq"],
            "id": result["id"], "expires_at": None, "retention": "until_replaced", "duplicate": result["duplicate"]})

    def log_message(self, format: str, *args: object) -> None:
        """仅记录方法/HTTP状态，无参数返回；禁止日志泄露鉴权头、消息正文或查询字符串。"""
        LOG.info("request method=%s status=%s", self.command, args[1] if len(args)>1 else "unknown")


def main() -> None:
    """创建持久化存储和HTTP服务；配置/磁盘/端口失败抛异常由systemd重启，无正常返回值。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    path = os.environ.get("ESP32_PET_DB", "/var/lib/esp32-pet/messages.sqlite3")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    server = HTTPServer((os.environ.get("ESP32_PET_BIND", "127.0.0.1"), int(os.environ.get("ESP32_PET_PORT", "18832"))), Handler)
    server.store = Store(path)
    LOG.info("service_started version=0.2.2")
    try: server.serve_forever()
    finally:
        server.server_close(); server.store.db.close(); LOG.info("service_stopped")

if __name__ == "__main__": main()

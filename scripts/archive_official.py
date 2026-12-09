"""归档指定开发板的官方资料；只下载电脑文件，不连接或刷写设备。"""

from __future__ import annotations

import concurrent.futures
import hashlib
import html
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urljoin, urlparse, unquote

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "official-docs" / "ESP32-S3-RLCD-4.2"
DEST.mkdir(parents=True, exist_ok=True)
(ROOT / "logs").mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    handlers=[logging.FileHandler(ROOT / "logs/archive-official.log"), logging.StreamHandler()])
RECORDS: list[dict] = []


class Extractor(HTMLParser):
    """解析正文中的链接、图片和可搜索文字；输入 HTML，结果放入实例列表，无额外异常。"""

    def __init__(self) -> None:
        """初始化解析器；无参数、无返回值，使用标准 HTMLParser 容错行为。"""
        super().__init__()
        self.links: list[str] = []
        self.images: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """收集标签属性中的链接和图片；返回 None，不执行页面脚本。"""
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "img" and a.get("src"):
            self.images.append(a["src"])
        if tag in {"p", "li", "h1", "h2", "h3", "tr", "pre", "br"}:
            self.text.append("\n")

    def handle_data(self, data: str) -> None:
        """收集文本节点；参数为节点字符串，返回 None，不解释内容为指令。"""
        self.text.append(data)


def fetch(url: str, relative: str) -> dict:
    """下载 URL 到归档相对路径，返回来源/大小/SHA256；失败记录错误，不操作硬件。"""
    target = DEST / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    # 不共享临时文件，避免两次归档并发时互相覆盖尚未完成的下载。
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".partial", delete=False) as temp:
        partial = Path(temp.name)
    logging.info("START %s", url)
    try:
        subprocess.run(["curl", "-sSL", "--fail", "--retry", "2", "--connect-timeout", "15",
                        "--max-time", "180", "-A", "Mozilla/5.0", url, "-o", str(partial)],
                       check=True, capture_output=True)
        data = partial.read_bytes()
        if not data:
            raise ValueError("empty response")
        if target.suffix.lower() == ".pdf" and not data.startswith(b"%PDF"):
            raise ValueError("response is not PDF")
        if target.suffix.lower() == ".zip" and not data.startswith(b"PK"):
            raise ValueError("response is not ZIP")
        partial.replace(target)
        result = {"url": url, "path": relative, "bytes": len(data),
                  "sha256": hashlib.sha256(data).hexdigest(), "status": "ok"}
        logging.info("END %s (%s bytes)", relative, len(data))
    except Exception as exc:
        partial.unlink(missing_ok=True)
        result = {"url": url, "path": relative, "status": "failed", "error": str(exc)}
        logging.error("FAILED %s: %s", url, exc)
    return result


def batch(jobs: dict[str, str]) -> None:
    """并行下载互不依赖的 URL->相对路径映射；记录所有结果，异常由 fetch 收集。"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fetch, u, p) for u, p in jobs.items()]
        for future in concurrent.futures.as_completed(futures):
            RECORDS.append(future.result())


def offline_body(body: str, url: str, relative: str, successful: dict[str, str]) -> str:
    """只重写 HTML 链接属性，避免替换正文或相似 URL；返回离线正文，无网络操作。"""
    import os

    def replace_attribute(match: re.Match) -> str:
        """把单个 href/src 映射到已下载文件；保留未归档外链和锚点，返回属性文本。"""
        value = next(v for v in match.groups()[1:] if v is not None)
        resolved = urljoin(url, html.unescape(value))
        base, separator, fragment = resolved.partition("#")
        if base not in successful:
            return match.group(0)
        stored = successful[base]
        local = os.path.relpath(DEST / stored, (DEST / relative).parent)
        if stored.startswith("pages/"):
            local = local.replace(".html", ".offline.html")
        if separator:
            local += "#" + fragment
        return match.group(1) + '"' + html.escape(local, quote=True) + '"'

    body = re.sub(r'''(\b(?:href|src)=)(?:"([^"]*)"|'([^']*)'|([^\s>]+))''', replace_attribute, body)
    return re.sub(r"<script\b.*?</script>", "", body, flags=re.S)


def main() -> None:
    """归档中英文型号文档、图片、数据手册、源码和发布固件；磁盘写入错误可抛出。"""
    pages: list[tuple[str, str]] = []
    suffixes = ["", "/Resources-And-Documents", "/Arduino", "/ESP-IDF",
                "/ESP32-AI-Tutorials", "/XiaoZhi_AI", "/FAQ", "/Technical-Support"]
    for lang, domain in [("en", "docs.waveshare.com"), ("zh", "docs.waveshare.net")]:
        for suffix in suffixes:
            name = suffix.strip("/") or "Overview"
            pages.append((f"https://{domain}/ESP32-S3-RLCD-4.2{suffix}", f"pages/{lang}/{name}.html"))
    batch(dict(pages))
    downloads: dict[str, str] = {}
    bodies: list[tuple[str, str, str]] = []
    for url, relative in pages:
        file = DEST / relative
        if not file.exists():
            continue
        raw = file.read_text()
        m = re.search(r"<main\b[^>]*>(.*?)</main>", raw, re.S)
        body = m.group(1) if m else raw
        parser = Extractor()
        parser.feed(body)
        file.with_suffix(".txt").write_text("Source: " + url + "\n\n" + "".join(parser.text))
        bodies.append((url, relative, body))
        for link in parser.images + parser.links:
            full = urljoin(url, html.unescape(link)).split("#")[0]
            parsed = urlparse(full)
            if parsed.hostname in {"files.waveshare.com", "files.waveshare.net"} or (
                parsed.hostname == "www.waveshare.net" and parsed.path.startswith("/w/upload/")
            ) or (
                parsed.hostname in {"documentation.espressif.com", "www.espressif.com"}
                and parsed.path.lower().endswith(".pdf")
            ) or (link in parser.images and parsed.hostname in {"docs.waveshare.com", "docs.waveshare.net"}):
                basename = unquote(parsed.path.rsplit("/", 1)[-1])
                folder = "assets" if link in parser.images else "manuals"
                downloads[full] = f"{folder}/{hashlib.sha256(full.encode()).hexdigest()[:8]}-{basename}"
    batch(downloads)
    # 生成不含站点脚本的阅读副本；完整原始 HTML 另行保留。
    successful = {r["url"]: r["path"] for r in RECORDS if r["status"] == "ok"}
    for url, relative, body in bodies:
        body = offline_body(body, url, relative, successful)
        offline = '<!doctype html><meta charset="utf-8"><style>body{max-width:1100px;margin:30px auto;font:17px sans-serif;line-height:1.6}img{max-width:100%}pre{white-space:pre-wrap}table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:6px}</style>'
        (DEST / relative).with_suffix(".offline.html").write_text(offline + body)
    for label, endpoint in [("releases", "releases"), ("commit", "commits/main")]:
        RECORDS.append(fetch(f"https://api.github.com/repos/waveshareteam/ESP32-S3-RLCD-4.2/{endpoint}", f"metadata/{label}.json"))
    releases = json.loads((DEST / "metadata/releases.json").read_text())
    assets = {}
    for release in releases:
        for asset in release["assets"]:
            assets[asset["browser_download_url"]] = f"firmware/{release['tag_name']}/{asset['name']}"
    commit = json.loads((DEST / "metadata/commit.json").read_text())["sha"]
    assets[f"https://codeload.github.com/waveshareteam/ESP32-S3-RLCD-4.2/zip/{commit}"] = f"source/ESP32-S3-RLCD-4.2-{commit}.zip"
    batch(assets)
    manifest = {"board": "ESP32-S3-RLCD-4.2", "snapshot_date": "2026-10-20",
                "source_commit": commit, "device_accessed": False, "records": RECORDS}
    (DEST / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    logging.info("SUMMARY ok=%s failed=%s", sum(r["status"] == "ok" for r in RECORDS), sum(r["status"] != "ok" for r in RECORDS))


if __name__ == "__main__":
    main()

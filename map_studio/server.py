"""Serve the local Map Studio workspace."""

import argparse
import io
import json
import mimetypes
import secrets
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from .annotations import (
    MAX_BYTES,
    canonical_regions,
    parse_json,
    read_regions,
    save_regions,
)
from .maps import MapPackage, grid_files, package_file
from .pointcloud import load_pcd_xyz

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB = PROJECT_ROOT / "web"


class Workspace:
    def __init__(self, maps_root, map_dir, max_points):
        self.root = (map_dir or maps_root).expanduser().resolve()
        self.packages = {}
        if map_dir:
            if not grid_files(self.root):
                raise ValueError(f"地图包内没有 map_*.yaml：{self.root}")
            self.packages[self.root.name] = self.root
        elif self.root.is_dir():
            self.packages = {
                path.name: path
                for path in sorted(self.root.iterdir())
                if path.is_dir() and not path.is_symlink() and grid_files(path)
            }
            if grid_files(self.root):
                self.packages.setdefault(self.root.name, self.root)
        self.max_points = max_points
        self.save_lock = threading.Lock()

    def package(self, key):
        root = self.packages.get(key)
        if root is None:
            raise ValueError("地图包不存在")
        return root


class StudioServer(ThreadingHTTPServer):
    def __init__(self, workspace, port=0):
        self.workspace = workspace
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, value, mime="application/json; charset=utf-8"):
        data = value if isinstance(value, bytes) else json.dumps(
            value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def validate_host(self):
        if self.headers.get("Host") not in {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }:
            self.send(403, {"error": "请使用本机地址打开 Map Studio"})
            return False
        return True

    def do_GET(self):
        if not self.validate_host():
            return
        request = urlsplit(self.path)
        query = parse_qs(request.query)
        workspace = self.server.workspace
        try:
            if request.path == "/":
                page = (WEB / "index.html").read_text(encoding="utf-8").replace(
                    "__STUDIO_TOKEN__", self.server.token)
                self.send(200, page.encode(), "text/html; charset=utf-8")
            elif request.path.startswith("/static/"):
                path = package_file(WEB, request.path.removeprefix("/static/"))
                if path.is_file() and path.suffix in {".js", ".css", ".woff2"}:
                    mime = "text/javascript" if path.suffix == ".js" else mimetypes.guess_type(path)[
                        0]
                    self.send(200, path.read_bytes(),
                              mime or "application/octet-stream")
                else:
                    self.send(404, {"error": "资源不存在"})
            elif request.path == "/api/packages":
                self.send(200, {"packages": list(workspace.packages)})
            elif request.path in ("/api/scene", "/api/image", "/api/pointcloud"):
                root = workspace.package(query.get("package", [""])[0])
                if request.path == "/api/pointcloud":
                    path = package_file(root, "PGO.pcd")
                    if not path.is_file():
                        self.send(404, {"error": "此地图包无 PGO 点云"})
                        return
                    cloud = load_pcd_xyz(path, workspace.max_points)
                    self.send(200, cloud.astype(
                        "<f4", copy=False).tobytes(), "application/octet-stream")
                    return
                package = MapPackage(root)
                if request.path == "/api/image":
                    grid = package.grids.get(query.get("map", [""])[0])
                    if grid is None:
                        self.send(404, {"error": "子地图不存在或图像不可用"})
                        return
                    if grid.image.suffix.lower() == ".png":
                        self.send(200, grid.image.read_bytes(), "image/png")
                    else:
                        with Image.open(grid.image) as image:
                            output = io.BytesIO()
                            image.convert("L").save(output, format="PNG")
                        self.send(200, output.getvalue(), "image/png")
                    return
                scene = package.scene()
                try:
                    regions, etag = read_regions(root)
                    scene["regions"] = canonical_regions(
                        regions, package, for_save=False)
                    scene["etag"] = etag
                except (ValueError, OSError) as error:
                    scene["annotation_error"] = str(error)
                self.send(200, scene)
            else:
                self.send(404, {"error": "资源不存在"})
        except (ValueError, KeyError, OSError, struct.error, OverflowError) as error:
            self.send(400, {"error": str(error)})

    def do_POST(self):
        if not self.validate_host():
            return
        if self.path != "/api/regions":
            self.send(404, {"error": "资源不存在"})
            return
        expected_origin = f"http://{self.headers['Host']}"
        if self.headers.get("X-Studio-Token") != self.server.token or self.headers.get("Origin") != expected_origin:
            self.send(403, {"error": "请从 Map Studio 页面发起保存"})
            return
        workspace = self.server.workspace
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MAX_BYTES + 4096:
                raise ValueError("请求大小无效")
            body = parse_json(self.rfile.read(size))
            if not isinstance(body, dict) or not isinstance(body.get("package"), str) or "etag" not in body:
                raise ValueError("缺少地图包或文件摘要")
            root = workspace.package(body["package"])
            with workspace.save_lock:
                previous, etag = read_regions(root)
                if body["etag"] != etag:
                    self.send(
                        409, {"error": "标注文件已被其他操作更新。草稿已保留，请核对文件后重新打开地图包。"})
                    return
                package = MapPackage(root)
                canonical_regions(previous, package, for_save=False)
                regions, etag = save_regions(
                    root, body.get("regions"), package)
            self.send(200, {"regions": regions, "etag": etag})
        except (ValueError, OSError, OverflowError) as error:
            self.send(400, {"error": str(error)})


def main():
    parser = argparse.ArgumentParser(description="Map Studio 本地地图工作台")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--maps-root", type=Path, default=PROJECT_ROOT / "maps", help="地图包目录，默认读取项目下的 maps/"
    )
    group.add_argument("--map-dir", type=Path, help="仅打开指定地图包")
    parser.add_argument("--port", type=int, default=8765,
                        help="本机服务端口，默认 8765")
    parser.add_argument("--max-points", type=int,
                        default=150_000, help="点云显示点数上限，默认 150000")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port 须为 0～65535 的整数")
    if args.max_points < 1:
        parser.error("--max-points 必须大于零")
    try:
        workspace = Workspace(args.maps_root, args.map_dir, args.max_points)
        with StudioServer(workspace, args.port) as server:
            print(
                f"Map Studio  http://127.0.0.1:{server.server_port}", flush=True)
            print(f"地图目录  {workspace.root}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")

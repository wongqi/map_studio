import copy
import json
import math
import struct
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from PIL import Image

from map_studio.annotations import canonical_regions, read_regions
from map_studio.maps import MapPackage
from map_studio.pointcloud import load_pcd_xyz
from map_studio.server import StudioServer, Workspace


def fixture_map(root, name="map_000", origin=(0, 0, 0)):
    root.mkdir(exist_ok=True)
    Image.new("L", (100, 100), 255).save(root / f"{name}.png")
    (root / f"{name}.yaml").write_text(
        f"image: {name}.png\nresolution: 0.1\norigin: {list(origin)}\n")


def regions(grid):
    return {
        "maps": {"map_000": grid.metadata},
        "corridors": [
            {
                "id": "lane",
                "map_id": "map_000",
                "polygon": [[1, 1], [2, 1], [2, 3], [1, 3]],
                "ports": {"A": {"edge": 0}, "B": {"edge": 2}},
            }
        ],
        "sizes": [
            {"id": "compact", "map_id": "map_000", "polygon": [
                [1, 2], [3, 2], [3, 4]], "max_body_size": "small"}
        ],
        "stairs": [
            {"id": "stairs", "map_id": "map_000", "polygon": [
                [1, 2], [3, 2], [3, 4]], "transition_ids": ["tp"]}
        ],
    }


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "展厅"
    fixture_map(root)
    fixture_map(root, "map_001")
    fixture_map(tmp_path / "旋转地图", origin=(10, 2, math.pi / 2))
    (root / "map_relations.csv").write_text("from_map,to_map,dx,dy\nROOT,map_000,0,0\nmap_000,map_001,1,1\n")
    (root / "transition_points.csv").write_text(
        "transition_id,from_map,to_map,world_x,world_y,world_z,world_yaw_rad,bidirectional,type\n"
        "tp,map_000,map_001,2,2,1,0,true,stairs\n"
    )
    return root, Workspace(tmp_path, None, 150000)


@pytest.fixture
def http(workspace):
    root, ws = workspace
    with StudioServer(ws) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def request(path, payload=None, authorized=True):
            headers = {"Content-Type": "application/json"}
            if authorized:
                headers.update(
                    {"Origin": base, "X-Studio-Token": server.token})
            body = json.dumps(payload).encode(
            ) if payload is not None else None
            try:
                with urlopen(Request(base + path, body, headers), timeout=5) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        yield root, request
        server.shutdown()
        thread.join(timeout=3)


def test_open_package_loads_three_layers_and_view_makes_no_writes(http):
    root, request = http
    source = regions(MapPackage(root).grids["map_000"])
    (root / "map_regions.json").write_text(json.dumps(source))
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    assert set(json.loads(request("/api/packages")
               [1])["packages"]) == {"展厅", "旋转地图"}
    status, body = request("/api/scene?package=%E5%B1%95%E5%8E%85")
    assert status == 200
    value = json.loads(body)
    assert [len(value["regions"][k])
            for k in ("corridors", "sizes", "stairs")] == [1, 1, 1]
    assert value["transitions"][0]["local"]["map_001"] == [1, 1]
    assert value["pointcloud"] is False
    assert request(
        "/api/image?package=%E5%B1%95%E5%8E%85&map=map_000")[1].startswith(b"\x89PNG")
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before


@pytest.mark.parametrize("approach_distance", [0, 12.5])
def test_save_only_regions_and_detect_stale_windows(http, approach_distance):
    root, request = http
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    grid = MapPackage(root).grids["map_000"]
    config = regions(grid)
    config["corridors"][0]["approach_distance_m"] = approach_distance
    config["revision"] = 7
    config["corridors"][0]["ports"]["A"]["waiting"] = []
    payload = {"package": root.name, "etag": None, "regions": config}
    assert request("/api/regions", payload, authorized=False)[0] == 403
    status, body = request("/api/regions", payload)
    assert status == 200, body
    value = json.loads(body)
    assert "revision" not in value["regions"]
    assert value["regions"]["sizes"] == config["sizes"]
    assert value["regions"]["corridors"][0]["ports"] == {
        "A": {"edge": 0}, "B": {"edge": 2}}
    assert value["regions"]["corridors"][0]["approach_distance_m"] == approach_distance
    assert read_regions(root) == (value["regions"], value["etag"])
    assert request("/api/regions", payload)[0] == 409
    for field in ("size_limits", "clearances"):
        outdated = {**config, field: config["sizes"]}
        del outdated["sizes"]
        status, body = request(
            "/api/regions", {**payload, "etag": value["etag"], "regions": outdated})
        assert status == 400 and field in json.loads(body)["error"]
    bad = copy.deepcopy(config)
    bad["stairs"][0]["transition_ids"] = ["unknown"]
    status, body = request(
        "/api/regions", {**payload, "etag": value["etag"], "regions": bad})
    assert status == 400 and "map_000 · stairs" in json.loads(body)["error"]
    assert read_regions(root)[1] == value["etag"]
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.name !=
            "map_regions.json"} == before


def test_corrupt_annotations_allow_view_and_block_save(http):
    root, request = http
    path = root / "map_regions.json"
    path.write_text('{"corridors":[],"corridors":[]}')
    scene = json.loads(request("/api/scene?package=%E5%B1%95%E5%8E%85")[1])
    assert len(scene["maps"]) == 2
    assert "重复字段" in scene["annotation_error"]
    assert request(
        "/api/regions", {"package": root.name, "etag": None, "regions": {}})[0] == 400
    assert path.read_text() == '{"corridors":[],"corridors":[]}'


def test_rotated_grid_validation_and_single_map_workspace(workspace):
    _, ws = workspace
    root = ws.package("旋转地图")
    package = MapPackage(root)
    grid = package.grids["map_000"]
    assert grid.pixel((9, 3)) == pytest.approx((10, 90))
    assert Workspace(Path("/unused"), root, 150000).package(root.name) == root
    data = {
        "maps": {"map_000": grid.metadata},
        "sizes": [
            {"id": "rotated", "map_id": "map_000", "polygon": [
                [8, 3], [9, 3], [9, 4]], "max_body_size": "small"}
        ],
    }
    assert canonical_regions(data, package)[
        "sizes"] == data["sizes"]


@pytest.mark.parametrize("mode", ["ascii", "binary", "binary_compressed"])
def test_pcd_formats(tmp_path, mode):
    path = tmp_path / "PGO.pcd"
    header = f"FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 1\nPOINTS 1\nDATA {mode}\n".encode(
    )
    binary = struct.pack("<fff", 1, 2, 3)
    if mode == "binary_compressed":
        compressed = bytes([len(binary) - 1]) + binary
        binary = struct.pack("<II", len(compressed), len(binary)) + compressed
    path.write_bytes(header + (b"1 2 3\n" if mode == "ascii" else binary))
    assert load_pcd_xyz(path).tolist() == [[1, 2, 3]]

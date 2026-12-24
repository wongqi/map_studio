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
    value = {
        "maps": {"map_000": grid.metadata},
        "corridors": [
            {
                "id": "lane",
                "map_id": "map_000",
                "polygon": [[1, 1], [2, 1], [2, 3], [1, 3]],
                "entrances": [{"id": "entrances_1", "edge_index": 0}, {"id": "entrances_2", "edge_index": 2}],
                "parking": [
                    {"id": "parking_1", "position": [
                        1.2, 0.5, 0], "orientation": [0, 0, 0.0, 1.0]},
                    {"id": "parking_2", "position": [
                        1.8, 0.5, 0], "orientation": [0, 0, 0.0, 1.0]},
                    {
                        "id": "parking_3",
                        "position": [1.2, 3.5, 0],
                        "orientation": [0, 0, 0.9999996829318346, 0.0007963267107332633],
                    },
                    {
                        "id": "parking_4",
                        "position": [1.8, 3.5, 0],
                        "orientation": [0, 0, 0.9999996829318346, 0.0007963267107332633],
                    },
                ],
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

    for region in value["corridors"]:
        for point in region["parking"]:
            x, y, z, w = point["orientation"]
            point["yaw_deg"] = math.degrees(math.atan2(
                2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
    return value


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
    payload = {"package": root.name, "etag": None, "regions": config}
    assert request("/api/regions", payload, authorized=False)[0] == 403
    status, body = request("/api/regions", payload)
    assert status == 200, body
    value = json.loads(body)
    assert "revision" not in value["regions"]
    assert value["regions"]["sizes"] == config["sizes"]
    assert value["regions"]["corridors"][0]["entrances"] == config["corridors"][0]["entrances"]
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
    assert canonical_regions(data, package)["sizes"] == data["sizes"]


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


def test_incomplete_parking_can_be_opened_for_repair_but_not_saved(workspace):
    root, _ = workspace
    package = MapPackage(root)
    config = regions(package.grids["map_000"])
    config["corridors"][0]["parking"] = []
    opened = canonical_regions(config, package, for_save=False)
    assert opened["corridors"][0]["parking"] == []
    with pytest.raises(ValueError, match="至少"):
        canonical_regions(config, package)


@pytest.mark.parametrize(
    "orientation", [[0, 0, 0, 0], [0, 0, 0, 2], [0, 0, 1],
                    [False, 0, 0, 1], [0, 0, float("nan"), 1]]
)
def test_invalid_parking_quaternions_are_rejected(workspace, orientation):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    value["corridors"][0]["parking"][0]["orientation"] = orientation
    with pytest.raises(ValueError, match="四元数"):
        canonical_regions(value, package)


def test_parking_preserves_quaternion_and_rejects_unknown_fields(workspace):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    parking = value["corridors"][0]["parking"][0]
    parking["orientation"] = [0.5, -0.5, 0.5, -0.5]
    parking["yaw_deg"] = -90
    result = canonical_regions(value, package)
    assert result["corridors"][0]["parking"][0]["orientation"] == parking["orientation"]
    parking["yaw"] = 0
    with pytest.raises(ValueError):
        canonical_regions(value, package)


def test_unknown_corridor_fields_report_context_without_disk_write(workspace):
    root, _ = workspace
    package = MapPackage(root)
    config = regions(package.grids["map_000"])
    region = config["corridors"][0]
    region["ports"] = {"A": {"edge": 0, "waiting": []},
                       "B": {"edge": 2, "waiting": []}}
    del region["entrances"]
    del region["parking"]
    path = root / "map_regions.json"
    path.write_text(json.dumps(config))
    before = path.read_bytes()
    with pytest.raises(ValueError, match=r"窄路 · map_000 · lane：corridors\[0\]：无法识别字段 ports"):
        canonical_regions(config, package, for_save=False)
    assert path.read_bytes() == before


def test_parking_is_shared_and_entrance_array_order_preserves_identity(workspace):
    root, _ = workspace
    package = MapPackage(root)
    config = regions(package.grids["map_000"])
    region = config["corridors"][0]
    identities = [p["id"] for p in region["parking"]]
    region["id"] = "corridors_renamed"
    region["entrances"].reverse()
    region["parking"].reverse()
    restored = canonical_regions(config, package)["corridors"][0]
    assert [p["id"] for p in restored["parking"]] == identities[::-1]
    assert all(set(p) == {"id", "position", "orientation", "yaw_deg"}
               for p in restored["parking"])


@pytest.mark.parametrize(
    "field,value,diagnostic",
    [
        ("entrances", None, "entrances："),
        (
            "entrances",
            [{"id": "entrances_1", "edge_index": 99}, {
                "id": "entrances_2", "edge_index": 2}],
            "entrances[0].edge_index",
        ),
        (
            "parking",
            [{"id": "parking_1", "position": [1, 2], "orientation": [0, 0, 0, 1]}],
            "parking[0]（parking_1）.position",
        ),
        ("approach_distance_m", -0.01, "approach_distance_m："),
    ],
)
def test_annotation_errors_identify_region_and_field(workspace, field, value, diagnostic):
    root, _ = workspace
    package = MapPackage(root)
    config = regions(package.grids["map_000"])
    config["corridors"][0][field] = value
    with pytest.raises(ValueError) as error:
        canonical_regions(config, package, for_save=False)
    assert "窄路 · map_000 · lane" in str(error.value)
    assert diagnostic in str(error.value)
    assert "旧格式" not in str(error.value) and "新格式" not in str(error.value)


def test_json_syntax_error_reports_line_and_column(workspace):
    root, _ = workspace
    (root / "map_regions.json").write_text('{\n  "corridors": [}\n')
    with pytest.raises(ValueError, match="第 2 行、第 17 列：JSON 语法无效"):
        read_regions(root)


@pytest.mark.parametrize("count", [0, 1, 2, 3, 4, 64, 65])
def test_entrance_count_limits_allow_drafts_only(workspace, count):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    region = value["corridors"][0]
    if count > 4:
        # Collinear boundary vertices allow separate opening segments.
        region["polygon"] = [[1 + i / 70, 1]
                             for i in range(66)] + [[2, 3], [1, 3]]
    region["entrances"] = [{"id": f"entrances_{i + 3}",
                            "edge_index": i} for i in range(count)]
    if count > 64:
        with pytest.raises(ValueError, match="最多64个"):
            canonical_regions(value, package, for_save=False)
        return
    assert len(canonical_regions(value, package, for_save=False)
               ["corridors"][0]["entrances"]) == count
    if count >= 2:
        assert len(canonical_regions(value, package)[
                   "corridors"][0]["entrances"]) == count
    else:
        with pytest.raises(ValueError, match="至少2个通行口"):
            canonical_regions(value, package)


def test_nonconsecutive_item_ids_preserve_identity(workspace):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    corridor = value["corridors"][0]
    for entrance, identifier in zip(corridor["entrances"], ["entrances_3", "entrances_4"]):
        entrance["id"] = identifier
    for point, identifier in zip(corridor["parking"], ["parking_7", "parking_12", "parking_17", "parking_22"]):
        point["id"] = identifier
    assert canonical_regions(value, package)[
        "corridors"][0]["entrances"] == corridor["entrances"]
    assert canonical_regions(value, package)[
        "corridors"][0]["parking"] == corridor["parking"]


@pytest.mark.parametrize("mode", ["ascii", "binary", "binary_compressed"])
def test_pcd_multivalue_fields_and_organized_dimensions(tmp_path, mode):
    path = tmp_path / "PGO.pcd"
    header = (
        f"FIELDS normal x y z\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 3 1 1 1\nWIDTH 1\nHEIGHT 2\nDATA {mode}\n"
    ).encode()
    if mode == "ascii":
        payload = b"7 8 9 1 2 3\n-7 -8 -9 4 5 6\n"
    elif mode == "binary":
        payload = struct.pack("<12f", 7, 8, 9, 1, 2, 3, -7, -8, -9, 4, 5, 6)
    else:
        raw = struct.pack("<12f", 7, 8, 9, -7, -8, -9, 1, 4, 2, 5, 3, 6)
        compressed = b"".join(bytes(
            [len(raw[i: i + 32]) - 1]) + raw[i: i + 32] for i in range(0, len(raw), 32))
        payload = struct.pack("<II", len(compressed), len(raw)) + compressed
    path.write_bytes(header + payload)
    assert load_pcd_xyz(path).tolist() == [[1, 2, 3], [4, 5, 6]]
    assert load_pcd_xyz(path, max_points=1).tolist() == [[1, 2, 3]]


@pytest.mark.parametrize(
    "payload,message",
    [(b"1 2\n", "COUNT"), (b"1 2 x\n", "坐标须为数值"), (b"", "点数不符")],
)
def test_pcd_reports_invalid_ascii_data(tmp_path, payload, message):
    path = tmp_path / "PGO.pcd"
    path.write_bytes(
        b"FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nPOINTS 1\nDATA ascii\n" + payload)
    with pytest.raises(ValueError, match=message):
        load_pcd_xyz(path)


@pytest.mark.parametrize(
    "dimensions, diagnostic",
    [
        ("POINTS\n", "POINTS"),
        ("WIDTH\n", "WIDTH"),
        ("POINTS 1\nHEIGHT\n", "HEIGHT"),
        ("POINTS 1 2\n", "POINTS"),
        ("POINTS one\n", "POINTS"),
        ("WIDTH -1\nHEIGHT -1\n", "WIDTH"),
        ("POINTS 1\nWIDTH 2\nHEIGHT 1\n", "POINTS 与 WIDTH"),
        ("", "缺少 POINTS 或 WIDTH"),
    ],
)
def test_pcd_rejects_invalid_dimensions(tmp_path, dimensions, diagnostic):
    path = tmp_path / "PGO.pcd"
    path.write_text("FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\n" +
                    dimensions + "DATA ascii\n1 2 3\n")
    with pytest.raises(ValueError, match=diagnostic):
        load_pcd_xyz(path)


def test_invalid_pointcloud_returns_error_without_breaking_map_view(http):
    root, request = http
    cloud = root / "PGO.pcd"
    cloud.write_text(
        "FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nPOINTS\nDATA binary\n")
    status, body = request("/api/pointcloud?package=%E5%B1%95%E5%8E%85")
    assert status == 400
    assert "POINTS" in json.loads(body)["error"]
    assert request("/api/scene?package=%E5%B1%95%E5%8E%85")[0] == 200
    assert request(
        "/api/image?package=%E5%B1%95%E5%8E%85&map=map_000")[0] == 200


def test_annotations_reject_unknown_root_fields_and_default_to_zero_distance(workspace):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    assert canonical_regions(value, package)[
        "corridors"][0]["approach_distance_m"] == 0
    value["revision"] = 1
    with pytest.raises(ValueError, match="未知字段.*revision"):
        canonical_regions(value, package)


def test_names_are_optional_unicode_and_do_not_change_identity(workspace):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    for layer in ("corridors", "sizes", "stairs"):
        value[layer][0]["name"] = "中文别名 · " + layer
    region = value["corridors"][0]
    region["entrances"][0]["name"] = "东侧入口"
    region["parking"][0]["name"] = "一号车位"
    region["parking"][1]["name"] = ""
    clean = canonical_regions(value, package)
    assert clean["corridors"][0]["id"] == "lane"
    assert clean["corridors"][0]["name"] == "中文别名 · corridors"
    assert clean["corridors"][0]["entrances"][0]["name"] == "东侧入口"
    assert clean["corridors"][0]["parking"][0]["name"] == "一号车位"
    assert "name" not in clean["corridors"][0]["parking"][2]


@pytest.mark.parametrize("name", [None, 123, [], "a" * 129, "名称\n换行"])
@pytest.mark.parametrize("kind", ["region", "entrance", "parking"])
def test_invalid_display_names_report_field(workspace, name, kind):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    target = value["corridors"][0]
    if kind != "region":
        target = target["entrances" if kind == "entrance" else "parking"][0]
    target["name"] = name
    with pytest.raises(ValueError, match="name"):
        canonical_regions(value, package)


@pytest.mark.parametrize(
    "yaw,valid",
    [
        (None, False),
        (True, False),
        ("0", False),
        (float("inf"), False),
        (90, False),
        (0, True),
        (360, True),
        (-360, True),
        (0.005, True),
    ],
)
def test_optional_yaw_has_explicit_units_and_matches_quaternion(workspace, yaw, valid):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    value["corridors"][0]["parking"][0]["yaw_deg"] = yaw
    if valid:
        assert canonical_regions(value, package)[
            "corridors"][0]["parking"][0]["yaw_deg"] == yaw
    else:
        with pytest.raises(ValueError, match="yaw_deg"):
            canonical_regions(value, package)


def test_missing_optional_yaw_is_not_generated_on_read_or_save(workspace):
    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    for point in value["corridors"][0]["parking"]:
        point.pop("yaw_deg")
    for for_save in (False, True):
        clean = canonical_regions(value, package, for_save=for_save)
        assert all(
            "yaw_deg" not in p for p in clean["corridors"][0]["parking"])


def test_saved_name_immediately_follows_id_even_when_input_order_differs(workspace):
    from map_studio.annotations import save_regions

    root, _ = workspace
    package = MapPackage(root)
    value = regions(package.grids["map_000"])
    for layer in ("corridors", "sizes", "stairs"):
        value[layer][0]["name"] = "中文别名"
    corridor = value["corridors"][0]
    for item in corridor["entrances"] + corridor["parking"]:
        item["name"] = "中文名称"
    save_regions(root, value, package)
    saved = json.loads((root / "map_regions.json").read_text())
    for layer in ("corridors", "sizes", "stairs"):
        assert list(saved[layer][0])[:2] == ["id", "name"]
    for item in saved["corridors"][0]["entrances"] + saved["corridors"][0]["parking"]:
        assert list(item)[:2] == ["id", "name"]

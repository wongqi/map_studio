"""Validate and store the current map_regions.json format."""

import hashlib
import json
import re

from PIL import Image

from .geometry import edges, intersects, location, validate_polygon
from .maps import number, package_file
from .storage import write_json

FILENAME = "map_regions.json"
LAYERS = ("corridors", "sizes", "stairs")
LABELS = dict(zip(LAYERS, ("窄路", "体型", "楼梯")))
MAX_BYTES = 2_000_000


def parse_json(body):
    def object_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 包含重复字段")
        return result

    def invalid_constant(value):
        raise ValueError(f"JSON 含非有限数值 {value}")

    return json.loads(body, object_pairs_hook=object_pairs, parse_constant=invalid_constant)


def read_regions(root):
    path = root / FILENAME
    if path.is_symlink():
        raise ValueError("map_regions.json 必须是地图包中的普通文件")
    try:
        with package_file(root, FILENAME).open("rb") as stream:
            body = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {}, None
    if len(body) > MAX_BYTES:
        raise ValueError("标注文件超过 2 MB")
    value = parse_json(body)
    if not isinstance(value, dict):
        raise ValueError("标注文件根节点必须是对象")
    return value, hashlib.sha256(body).hexdigest()


def canonical_regions(value, package, *, check_ports=True):
    if not isinstance(value, dict) or not isinstance(value.get("maps", {}), dict):
        raise ValueError("标注及 maps 字段须为 JSON 对象")
    if unknown := value.keys() - {"maps", "revision", *LAYERS}:
        raise ValueError("标注包含未知字段：" + ", ".join(sorted(unknown)))
    bindings = value.get("maps", {})
    output = {"maps": {}}
    links = {t["id"]: t["local"] for t in package.transitions}
    rasters = {}
    for layer in LAYERS:
        regions = value.get(layer, [])
        if not isinstance(regions, list):
            raise ValueError(f"{LABELS[layer]}图层必须是数组")
        ids = set()
        clean = []
        for entry in regions:
            key = entry.get("id") if isinstance(entry, dict) else None
            map_id = entry.get("map_id") if isinstance(entry, dict) else None
            try:
                if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in ids:
                    raise ValueError("ID 须在同一图层内唯一，只能包含字母、数字、下划线和短横线")
                if not isinstance(map_id, str) or map_id not in package.grids:
                    raise ValueError("关联的子地图不存在")
                grid = package.grids[map_id]
                if bindings.get(map_id) != grid.metadata:
                    raise ValueError("标注与地图的坐标参数不一致")
                polygon = entry.get("polygon")
                try:
                    validate_polygon(polygon)
                except ValueError as error:
                    raise ValueError("多边形须至少有 3 个不同顶点，面积大于零且边不自交") from error
                if not all(grid.contains(point) for point in polygon):
                    raise ValueError("多边形超出地图范围")
                region = {"id": key, "map_id": map_id, "polygon": polygon}
                if layer == "sizes":
                    size = entry.get("max_body_size")
                    if size not in ("small", "medium", "large"):
                        raise ValueError("请选择最大体型")
                    region["max_body_size"] = size
                elif layer == "stairs":
                    selected = entry.get("transition_ids", [])
                    if (
                        not isinstance(selected, list)
                        or any(not isinstance(item, str) or map_id not in links.get(item, {}) for item in selected)
                        or len(set(selected)) != len(selected)
                    ):
                        raise ValueError("楼梯仅可关联当前子地图上的传送点，每个传送点限选一次")
                    region["transition_ids"] = selected
                else:
                    corridor_fields(region, entry, clean,
                                    grid, rasters, check_ports)
                output["maps"][map_id] = grid.metadata
                ids.add(key)
                clean.append(region)
            except (ValueError, OSError) as error:
                raise ValueError(
                    f"{LABELS[layer]} · {map_id or '?'} · {key or '?'}：{error}") from error
        output[layer] = clean
    return output


def corridor_fields(region, entry, existing, grid, rasters, check_ports):
    polygon = region["polygon"]
    ports = entry.get("ports")
    distance = entry.get("approach_distance_m", 2.0)
    if not number(distance) or not 0 <= distance <= 10:
        raise ValueError("提前暂停距离须为 0–10 米")
    if not isinstance(ports, dict) or set(ports) != {"A", "B"}:
        raise ValueError("须选择 A、B 两个通行口")
    sides = []
    for name in ("A", "B"):
        port = ports[name]
        index = port.get("edge") if isinstance(port, dict) else None
        if type(index) is not int or not 0 <= index < len(polygon):
            raise ValueError(f"请选择 {name} 口对应的边")
        sides.append(index)
    if (sides[0] - sides[1]) % len(polygon) in (0, 1, len(polygon) - 1):
        raise ValueError("A 口与 B 口须位于两条不相邻的边")
    for other in existing:
        if other["map_id"] == region["map_id"]:
            shape = other["polygon"]
            if (
                location(shape, polygon[0]) >= 0
                or location(polygon, shape[0]) >= 0
                or any(intersects(a, b, c, d) for a, b in edges(polygon) for c, d in edges(shape))
            ):
                raise ValueError(f"窄路与 {other['id']} 接触或重叠")
    if check_ports:
        if grid.image not in rasters:
            with Image.open(grid.image) as image:
                rasters[grid.image] = image.convert("L")
        for name, index in zip(("A", "B"), sides):
            a, b = edges(polygon)[index]
            if not grid.port_is_free([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], rasters[grid.image]):
                raise ValueError(f"{name} 口中心须位于地图的可通行栅格")
    region["approach_distance_m"] = distance
    region["ports"] = {name: {"edge": index}
                       for name, index in zip(("A", "B"), sides)}


def save_regions(root, value, package):
    clean = canonical_regions(value, package)
    if len((json.dumps(clean, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")) > MAX_BYTES:
        raise ValueError("保存后的标注超过 2 MB")
    write_json(root / FILENAME, clean)
    return read_regions(root)

"""Validate map annotations and report the offending field before saving."""

import hashlib
import json
import math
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


def check_fields(value, required, optional=(), *, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path}：须为对象")
    if unknown := value.keys() - set(required) - set(optional):
        raise ValueError(f"{path}：无法识别字段 {', '.join(sorted(unknown))}")
    if missing := set(required) - value.keys():
        raise ValueError(f"{path}：缺少字段 {', '.join(sorted(missing))}")


def optional_name(value, path):
    if "name" not in value:
        return {}
    name = value["name"]
    if not isinstance(name, str) or len(name) > 128 or any(ord(c) < 32 for c in name):
        raise ValueError(f"{path}.name：须为不超过128字符的单行文本")
    return {"name": name.strip()}


def validate_yaw(value, orientation, path):
    if not number(value):
        raise ValueError(f"{path}.yaw_deg：须为有限数值，单位为度")
    x, y, z, w = orientation
    degrees = math.degrees(math.atan2(
        2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
    if abs(math.remainder(value - degrees, 360)) > 0.01:
        raise ValueError(f"{path}.yaw_deg：与 orientation 的偏航角不一致")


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
    try:
        value = parse_json(body)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"map_regions.json 第 {error.lineno} 行、第 {error.colno} 列：JSON 语法无效") from error
    if not isinstance(value, dict):
        raise ValueError("标注文件根节点必须是对象")
    return value, hashlib.sha256(body).hexdigest()


def canonical_regions(value, package, *, for_save=True):
    if not isinstance(value, dict) or not isinstance(value.get("maps", {}), dict):
        raise ValueError("标注及 maps 字段须为 JSON 对象")
    if unknown := value.keys() - {"maps", *LAYERS}:
        raise ValueError("标注包含未知字段：" + ", ".join(sorted(unknown)))
    bindings = value.get("maps", {})
    output = {"maps": {}}
    links = {t["id"]: t["local"] for t in package.transitions}
    fields = {
        "corridors": ({"entrances", "parking"}, {"approach_distance_m"}),
        "sizes": ({"max_body_size"}, set()),
        "stairs": (set(), {"transition_ids"}),
    }
    rasters = {}
    for layer in LAYERS:
        regions = value.get(layer, [])
        if not isinstance(regions, list):
            raise ValueError(f"{LABELS[layer]}图层必须是数组")
        ids = set()
        clean = []
        for entry_index, entry in enumerate(regions):
            key = entry.get("id") if isinstance(entry, dict) else None
            map_id = entry.get("map_id") if isinstance(entry, dict) else None
            try:
                required, optional = fields[layer]
                check_fields(
                    entry, {"id", "map_id", "polygon"} | required, optional | {"name"}, path=f"{layer}[{entry_index}]"
                )
                if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in ids:
                    raise ValueError("id：须在同一图层内唯一，长度1～64，仅含字母、数字、下划线或短横线")
                if not isinstance(map_id, str) or map_id not in package.grids:
                    raise ValueError(f"map_id：找不到子地图 {map_id!r}")
                grid = package.grids[map_id]
                if bindings.get(map_id) != grid.metadata:
                    bound = bindings.get(map_id)
                    differences = sorted(
                        field
                        for field in grid.metadata.keys() | (bound.keys() if isinstance(bound, dict) else set())
                        if not isinstance(bound, dict) or bound.get(field) != grid.metadata.get(field)
                    )
                    raise ValueError(
                        f"maps.{map_id}：地图坐标参数不匹配（{', '.join(differences)}）")
                polygon = entry.get("polygon")
                try:
                    validate_polygon(polygon)
                except ValueError as error:
                    raise ValueError("polygon：" + str(error)) from error
                if not all(grid.contains(point) for point in polygon):
                    raise ValueError("polygon：顶点超出地图范围")
                region = {
                    "id": key, **optional_name(entry, layer), "map_id": map_id, "polygon": polygon}
                if layer == "sizes":
                    size = entry.get("max_body_size")
                    if size not in ("small", "medium", "large"):
                        raise ValueError(
                            "max_body_size：须为 small、medium 或 large")
                    region["max_body_size"] = size
                elif layer == "stairs":
                    selected = entry.get("transition_ids", [])
                    if (
                        not isinstance(selected, list)
                        or any(not isinstance(item, str) or map_id not in links.get(item, {}) for item in selected)
                        or len(set(selected)) != len(selected)
                    ):
                        raise ValueError(
                            "transition_ids：须为当前子地图中不重复的传送点 ID 数组")
                    region["transition_ids"] = selected
                else:
                    corridor_fields(region, entry, clean,
                                    grid, rasters, for_save)
                output["maps"][map_id] = grid.metadata
                ids.add(key)
                clean.append(region)
            except (ValueError, OSError) as error:
                raise ValueError(
                    f"{LABELS[layer]} · {map_id or '?'} · {key or '?'}：{error}") from error
        output[layer] = clean
    occupied = set()
    for region in output["corridors"]:
        for wait in region["parking"]:
            point = wait["position"][:2]
            key = (region["map_id"], *point)
            if key in occupied:
                raise ValueError(
                    f"窄路 · {region['map_id']} · {region['id']}：parking.{wait['id']}.position 与其他车位重合"
                )
            occupied.add(key)
            if any(
                other["map_id"] == region["map_id"] and location(
                    other["polygon"], point) >= 0
                for other in output["corridors"]
            ):
                raise ValueError(
                    f"窄路 · {region['map_id']} · {region['id']}：parking.{wait['id']}.position 落在窄路内或边界上"
                )
    return output


def corridor_fields(region, entry, existing, grid, rasters, for_save):
    polygon = region["polygon"]
    entrances = entry.get("entrances")
    distance = entry.get("approach_distance_m", 0.0)
    if not number(distance) or distance < 0:
        raise ValueError("approach_distance_m：须为有限非负数")
    if not isinstance(entrances, list) or len(entrances) > 64 or (for_save and len(entrances) < 2):
        raise ValueError("entrances：须为数组，保存时至少2个通行口，最多64个")
    sides, identifiers, clean_entrances = [], set(), []
    for index_in_array, entrance in enumerate(entrances):
        path = f"entrances[{index_in_array}]"
        check_fields(entrance, {"id", "edge_index"}, {"name"}, path=path)
        name = optional_name(entrance, path)
        if (
            not isinstance(entrance["id"], str)
            or not re.fullmatch(r"entrances_[1-9][0-9]*", entrance["id"])
            or entrance["id"] in identifiers
        ):
            raise ValueError(f"{path}.id：须为不重复的 entrances_序号")
        identifiers.add(entrance["id"])
        index = entrance["edge_index"]
        if type(index) is not int or not 0 <= index < len(polygon):
            raise ValueError(
                f"{path}.edge_index：须为0至{len(polygon) - 1}的整数，请选择通行口对应的边")
        sides.append(index)
        clean_entrances.append(
            {"id": entrance["id"], **name, "edge_index": index})
    if len(set(sides)) != len(sides):
        raise ValueError("entrances[].edge_index：通行口不得重复使用同一条边")
    for other in existing:
        if other["map_id"] == region["map_id"]:
            shape = other["polygon"]
            if (
                location(shape, polygon[0]) >= 0
                or location(polygon, shape[0]) >= 0
                or any(intersects(a, b, c, d) for a, b in edges(polygon) for c, d in edges(shape))
            ):
                raise ValueError(f"窄路与 {other['id']} 接触或重叠")
    if for_save:
        if grid.image not in rasters:
            with Image.open(grid.image) as image:
                rasters[grid.image] = image.convert("L")
        for name, index in zip((e["id"] for e in entrances), sides):
            a, b = edges(polygon)[index]
            if not grid.is_free([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], rasters[grid.image]):
                raise ValueError(f"entrances.{name}.edge_index：通行口中心不在可通行栅格")
    region["approach_distance_m"] = distance
    region["entrances"] = clean_entrances
    parking = entry.get("parking")
    if not isinstance(parking, list) or len(parking) > 64 or (for_save and len(parking) < 4):
        raise ValueError("parking：每条窄路至少需要四个共享车位，最多64个，须为数组")
    clean_parking, parking_ids = [], set()
    for index, point in enumerate(parking):
        path = f"parking[{index}]"
        check_fields(point, {"id", "position", "orientation"}, {
                     "name", "yaw_deg"}, path=path)
        if (
            not isinstance(point["id"], str)
            or not re.fullmatch(r"parking_[1-9][0-9]*", point["id"])
            or point["id"] in parking_ids
        ):
            raise ValueError(f"{path}.id：须为不重复的 parking_序号")
        parking_ids.add(point["id"])
        path += f"（{point['id']}）"
        position, orientation = point["position"], point["orientation"]
        if not isinstance(position, list) or len(position) != 3 or not all(number(v) for v in position):
            raise ValueError(f"{path}.position：须为包含三个有限数值的 [x, y, z]")
        if (
            not isinstance(orientation, list)
            or len(orientation) != 4
            or not all(number(v) for v in orientation)
            or not math.isclose(math.hypot(*orientation), 1.0, rel_tol=0, abs_tol=1e-5)
        ):
            raise ValueError(f"{path}.orientation：须为单位四元数 [qx, qy, qz, qw]")
        if "yaw_deg" in point:
            validate_yaw(point["yaw_deg"], orientation, path)
        if not grid.contains(position) or location(polygon, position) != -1:
            raise ValueError(f"{path}.position：须位于地图范围内、窄路区域外")
        if for_save and not grid.is_free(position, rasters[grid.image]):
            raise ValueError(f"{path}.position：不在可通行栅格")
        clean_parking.append(
            {
                "id": point["id"],
                **optional_name(point, path),
                "position": position,
                "orientation": orientation,
                **({"yaw_deg": point["yaw_deg"]} if "yaw_deg" in point else {}),
            }
        )
    region["parking"] = clean_parking


def save_regions(root, value, package):
    clean = canonical_regions(value, package)
    if len((json.dumps(clean, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")) > MAX_BYTES:
        raise ValueError("保存后的标注超过 2 MB")
    write_json(root / FILENAME, clean)
    return read_regions(root)

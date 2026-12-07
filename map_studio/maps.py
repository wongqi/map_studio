"""Read map package geometry and topology without writing to the package."""

import csv
import math
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import yaml
from PIL import Image

MAP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
RELATIONS = ["from_map", "to_map", "dx", "dy"]
TRANSITIONS = [
    "transition_id",
    "from_map",
    "to_map",
    "world_x",
    "world_y",
    "world_z",
    "world_yaw_rad",
    "bidirectional",
    "type",
]


def package_file(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"文件必须位于地图包内：{name}")
    return path


def number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass
class Grid:
    image: Path
    resolution: float
    origin: list
    width: int
    height: int
    free: float
    negate: int
    mode: str

    @classmethod
    def load(cls, source):
        root = source.parent
        data = yaml.safe_load(package_file(
            root, source.name).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("image"), str) or not data["image"]:
            raise ValueError("缺少地图图像")
        image = package_file(root, data["image"])
        resolution, origin = data.get("resolution"), data.get("origin")
        if not number(resolution) or resolution <= 0:
            raise ValueError("地图分辨率无效")
        if not isinstance(origin, list) or len(origin) != 3 or not all(map(number, origin)):
            raise ValueError("地图原点须包含有限的 x、y、yaw")
        free = data.get("free_thresh", 0.196)
        negate, mode = data.get("negate", 0), data.get("mode", "trinary")
        if not number(free) or not 0 <= free <= 1 or negate not in (0, 1) or mode not in ("trinary", "scale", "raw"):
            raise ValueError("地图栅格属性无效")
        with Image.open(image) as raster:
            width, height = raster.size
        return cls(image, resolution, origin, width, height, free, negate, mode)

    @property
    def metadata(self):
        return {"resolution": self.resolution, "origin": self.origin, "width": self.width, "height": self.height}

    def pixel(self, point):
        ox, oy, angle = self.origin
        dx, dy = point[0] - ox, point[1] - oy
        c, s = math.cos(angle), math.sin(angle)
        return (c * dx + s * dy) / self.resolution, self.height - (-s * dx + c * dy) / self.resolution

    def contains(self, point):
        x, y = self.pixel(point)
        return -1e-6 <= x <= self.width + 1e-6 and -1e-6 <= y <= self.height + 1e-6

    def port_is_free(self, point, raster):
        x, y = self.pixel(point)
        x, y = math.floor(x), math.floor(y)
        if not (0 <= x < self.width and 0 <= y < self.height):
            return False
        gray = raster.getpixel((x, y))
        probability = gray / \
            100 if self.mode == "raw" else (
                gray if self.negate else 255 - gray) / 255
        return probability <= self.free


def grid_files(root):
    return sorted(file for file in root.glob("map_*.yaml") if MAP_ID.fullmatch(file.stem))


def csv_rows(root, name, columns, warnings):
    try:
        path = package_file(root, name)
        if not path.exists():
            return []
        with path.open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != columns:
                raise ValueError("表头不匹配")
            return list(reader)
    except (OSError, ValueError, csv.Error) as error:
        warnings.append(f"{name}：{error}")
        return []


def read_relations(root, grids, warnings):
    graph = {key: [] for key in ["ROOT", *grids]}
    relations = []
    for row in csv_rows(root, "map_relations.csv", RELATIONS, warnings):
        start, end = row["from_map"], row["to_map"]
        try:
            dx, dy = float(row["dx"]), float(row["dy"])
            if start not in graph or end not in grids or not all(map(number, (dx, dy))):
                raise ValueError
        except (TypeError, ValueError):
            warnings.append(f"地图关系无效：{start} → {end}")
            continue
        graph[start].append((end, dx, dy))
        graph[end].append((start, -dx, -dy))
        relations.append({"from_map": start, "to_map": end})
    offsets = {"ROOT": (0, 0)}
    queue = deque(["ROOT"])
    while queue:
        start = queue.popleft()
        x, y = offsets[start]
        for end, dx, dy in graph[start]:
            offset = (x + dx, y + dy)
            if end not in offsets:
                offsets[end] = offset
                queue.append(end)
            elif math.dist(offset, offsets[end]) > 1e-6:
                message = f"地图关系冲突：{start} → {end}"
                if message not in warnings:
                    warnings.append(message)
    if relations:
        for key in grids.keys() - offsets.keys():
            warnings.append(f"{key} 缺少到 ROOT 的地图关系")
    return offsets, relations


def read_transitions(root, grids, offsets, warnings):
    transitions = []
    seen = set()
    for row in csv_rows(root, "transition_points.csv", TRANSITIONS, warnings):
        start, end, key = row["from_map"], row["to_map"], row["transition_id"]
        try:
            values = [float(row[name]) for name in TRANSITIONS[3:7]]
            if (
                not key
                or key in seen
                or start == end
                or start not in grids
                or end not in grids
                or not all(map(number, values))
            ):
                raise ValueError
        except (TypeError, ValueError):
            warnings.append(f"传送点无效或重复：{key}")
            continue
        x, y, z, yaw = values
        local = {m: [x - offsets.get(m, (0, 0))[0], y -
                     offsets.get(m, (0, 0))[1]] for m in (start, end)}
        in_range = all(grids[m].contains(point) for m, point in local.items())
        if not in_range:
            warnings.append(f"传送点 {key} 超出关联地图范围")
        transitions.append(
            {
                "id": key,
                "from_map": start,
                "to_map": end,
                "world": [x, y, z],
                "local": local,
                "yaw": yaw,
                "type": row["type"],
                "bidirectional": (row["bidirectional"] or "").lower() in ("1", "true"),
                "in_range": in_range,
            }
        )
        seen.add(key)
    return transitions


def map_heights(root, grids, transitions, relations, warnings):
    heights = {}
    try:
        path = package_file(root, "context/inspection_context.yaml")
        if path.is_file():
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            for key, meta in data.get("maps", {}).items():
                if key in grids and isinstance(meta, dict) and number(meta.get("z_p50")):
                    heights[key] = (meta["z_p50"], "地图统计")
    except (OSError, ValueError, AttributeError, yaml.YAMLError) as error:
        warnings.append(f"无法读取地图高度：{error}")
    for key in grids.keys() - heights.keys():
        samples = [t["world"][2] for t in transitions if key in t["local"]]
        if samples:
            heights[key] = (median(samples), "传送点估算")
    for _ in grids:
        previous = len(heights)
        for relation in relations:
            a, b = relation["from_map"], relation["to_map"]
            if a in heights and b not in heights:
                heights[b] = (heights[a][0], "相邻地图估算")
            elif b in heights and a in grids and a not in heights:
                heights[a] = (heights[b][0], "相邻地图估算")
        if len(heights) == previous:
            break
    return heights


class MapPackage:
    def __init__(self, root):
        self.root = root
        self.grids = {}
        self.warnings = []
        for path in grid_files(root):
            try:
                self.grids[path.stem] = Grid.load(path)
            except (OSError, ValueError, yaml.YAMLError, Image.DecompressionBombError) as error:
                self.warnings.append(f"{path.stem}：{error}")
        self.offsets, self.relations = read_relations(
            root, self.grids, self.warnings)
        self.transitions = read_transitions(
            root, self.grids, self.offsets, self.warnings)
        self.heights = map_heights(
            root, self.grids, self.transitions, self.relations, self.warnings)

    def scene(self):
        maps = []
        for key, grid in self.grids.items():
            z, source = self.heights.get(key, (0, "默认 0 m"))
            maps.append(
                {"id": key, **grid.metadata,
                    "offset": self.offsets.get(key, (0, 0)), "z": z, "z_source": source}
            )
        return {
            "maps": maps,
            "transitions": self.transitions,
            "relations": self.relations,
            "warnings": self.warnings,
            "pointcloud": package_file(self.root, "PGO.pcd").is_file(),
        }

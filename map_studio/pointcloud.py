"""Read GridMapper PCD files in the three PCL DATA formats."""

import struct
from pathlib import Path

import numpy as np


def _lzf_decompress(data: bytes, expected_size: int) -> bytes:
    output = bytearray()
    index = 0
    while index < len(data):
        control = data[index]
        index += 1
        if control < 32:
            length = control + 1
            if index + length > len(data):
                raise ValueError("LZF 数据不完整：缺少字面量")
            if len(output) + length > expected_size:
                raise ValueError("LZF 解压数据超过声明长度")
            output.extend(data[index: index + length])
            index += length
            continue
        length = control >> 5
        reference = (control & 0x1F) << 8
        if length == 7:
            if index >= len(data):
                raise ValueError("LZF 数据不完整：缺少长度")
            length += data[index]
            index += 1
        if index >= len(data):
            raise ValueError("LZF 数据不完整：缺少回溯引用")
        reference += data[index]
        index += 1
        length += 2
        if len(output) + length > expected_size:
            raise ValueError("LZF 解压数据超过声明长度")
        reference += 1
        if reference > len(output):
            raise ValueError("LZF 回溯引用无效")
        source_index = len(output) - reference
        for copy_index in range(length):
            output.append(output[source_index + copy_index])
    if len(output) != expected_size:
        raise ValueError(f"LZF 解压长度不符：预期 {expected_size}，实际 {len(output)}")
    return bytes(output)


_PCD_DTYPES = {
    ("F", 4): "<f4",
    ("F", 8): "<f8",
    ("I", 1): "<i1",
    ("I", 2): "<i2",
    ("I", 4): "<i4",
    ("I", 8): "<i8",
    ("U", 1): "<u1",
    ("U", 2): "<u2",
    ("U", 4): "<u4",
    ("U", 8): "<u8",
}


def _pcd_header(path: Path) -> tuple[dict[str, list[str]], int]:
    header: dict[str, list[str]] = {}
    with path.open("rb") as stream:
        while raw := stream.readline():
            try:
                line = raw.decode("ascii").strip()
            except UnicodeDecodeError as error:
                raise ValueError("PCD 文件头须使用 ASCII 编码") from error
            if not line or line.startswith("#"):
                continue
            key, *values = line.split()
            key = key.upper()
            if key in header:
                raise ValueError(f"PCD 文件头含重复字段：{key}")
            header[key] = values
            if key == "DATA":
                if len(values) != 1:
                    raise ValueError("PCD 的 DATA 字段须指定一个类型")
                return header, stream.tell()
    raise ValueError("PCD 文件头不完整")


def load_pcd_xyz(path: Path, max_points: int = 150_000) -> np.ndarray:
    """Load XYZ from ASCII, binary, or PCL binary_compressed PCD."""
    if type(max_points) is not int or max_points < 1:
        raise ValueError("点云显示点数上限须为正整数")
    header, offset = _pcd_header(path)
    mode = header["DATA"][0].lower()
    if mode not in {"ascii", "binary", "binary_compressed"}:
        raise ValueError(f"PCD 的 DATA 类型无效：{mode}")
    dimensions = {}
    for name in ("POINTS", "WIDTH", "HEIGHT"):
        if name not in header:
            continue
        values = header[name]
        if len(values) != 1:
            raise ValueError(f"PCD 的 {name} 字段须包含一个非负整数")
        try:
            dimensions[name] = int(values[0])
        except ValueError as error:
            raise ValueError(f"PCD 的 {name} 字段须包含一个非负整数") from error
        if dimensions[name] < 0:
            raise ValueError(f"PCD 的 {name} 字段须包含一个非负整数")
    if not {"POINTS", "WIDTH"} & dimensions.keys():
        raise ValueError("PCD 缺少 POINTS 或 WIDTH 字段")
    points = dimensions.get("POINTS", dimensions.get(
        "WIDTH", 0) * dimensions.get("HEIGHT", 1))
    if "POINTS" in dimensions and "WIDTH" in dimensions and points != dimensions["WIDTH"] * dimensions.get("HEIGHT", 1):
        raise ValueError("PCD 的 POINTS 与 WIDTH × HEIGHT 不符")
    fields = header.get("FIELDS", [])
    sizes = [int(value) for value in header.get("SIZE", [])]
    types = header.get("TYPE", [])
    counts = [int(value) for value in header.get("COUNT", ["1"] * len(fields))]
    if not fields or len(set(fields)) != len(fields) or not len(fields) == len(sizes) == len(types) == len(counts):
        raise ValueError("PCD 字段定义不完整或重复")
    if not {"x", "y", "z"}.issubset(fields):
        raise ValueError("PCD 缺少 x、y、z 字段")
    if any(size <= 0 or count <= 0 for size, count in zip(sizes, counts)):
        raise ValueError("PCD 字段长度或点数无效")
    if any(counts[fields.index(axis)] != 1 for axis in ("x", "y", "z")):
        raise ValueError("PCD 的 x、y、z 字段须各包含一个数值")
    codes = []
    for point_type, size in zip(types, sizes):
        code = _PCD_DTYPES.get((point_type.upper(), size))
        if code is None:
            raise ValueError(f"PCD 字段类型无效：{point_type}{size}")
        codes.append(code)
    if mode != "ascii":
        with path.open("rb") as stream:
            stream.seek(offset)
            payload = stream.read()
    xyz: np.ndarray
    if mode == "ascii":
        rows = []
        indices = [sum(counts[: fields.index(axis)])
                   for axis in ("x", "y", "z")]
        width = sum(counts)
        with path.open("r", encoding="ascii") as stream:
            stream.seek(offset)
            for line_number, line in enumerate(stream, 1):
                values = line.split()
                if not values or line.lstrip().startswith("#"):
                    continue
                if len(values) != width:
                    raise ValueError(f"PCD 数据第 {line_number} 行：字段数量与 COUNT 不符")
                try:
                    rows.append([float(values[index]) for index in indices])
                except ValueError as error:
                    raise ValueError(
                        f"PCD 数据第 {line_number} 行：坐标须为数值") from error
        if len(rows) != points:
            raise ValueError(f"PCD 点数不符：预期 {points}，实际 {len(rows)}")
        xyz = np.asarray(rows, dtype=np.float32).reshape(-1, 3)
    elif mode == "binary":
        dtype_fields = []
        for name, code, count in zip(fields, codes, counts):
            dtype_fields.append((name, code, (count,))
                                if count > 1 else (name, code))
        dtype = np.dtype(dtype_fields)
        if len(payload) < points * dtype.itemsize:
            raise ValueError("PCD 二进制数据短于声明长度")
        cloud = np.frombuffer(payload, dtype=dtype, count=points)
        xyz = np.column_stack((cloud["x"], cloud["y"], cloud["z"])).astype(
            np.float32, copy=False)
    elif mode == "binary_compressed":
        if len(payload) < 8:
            raise ValueError("PCD 压缩数据不完整")
        compressed_size, uncompressed_size = struct.unpack_from("<II", payload)
        if uncompressed_size != points * sum(size * count for size, count in zip(sizes, counts)):
            raise ValueError("PCD 压缩数据声明长度与字段定义不符")
        compressed = payload[8: 8 + compressed_size]
        if len(compressed) != compressed_size:
            raise ValueError("PCD 压缩数据被截断")
        raw = _lzf_decompress(compressed, uncompressed_size)
        cursor = 0
        arrays: dict[str, np.ndarray] = {}
        for name, size, code, count in zip(fields, sizes, codes, counts):
            byte_count = points * size * count
            block = raw[cursor: cursor + byte_count]
            if name in {"x", "y", "z"}:
                arrays[name] = np.frombuffer(
                    block, dtype=np.dtype(code), count=points)
            cursor += byte_count
        xyz = np.column_stack((arrays["x"], arrays["y"], arrays["z"])).astype(
            np.float32, copy=False)
    xyz = xyz[np.isfinite(xyz).all(axis=1)]
    if len(xyz) > max_points:
        xyz = xyz[np.linspace(0, len(xyz) - 1, max_points, dtype=np.int64)]
    return np.ascontiguousarray(xyz, dtype=np.float32)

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
                raise ValueError("truncated LZF literal run")
            if len(output) + length > expected_size:
                raise ValueError("LZF output exceeds declared size")
            output.extend(data[index: index + length])
            index += length
            continue
        length = control >> 5
        reference = (control & 0x1F) << 8
        if length == 7:
            if index >= len(data):
                raise ValueError("truncated LZF length")
            length += data[index]
            index += 1
        if index >= len(data):
            raise ValueError("truncated LZF back reference")
        reference += data[index]
        index += 1
        length += 2
        if len(output) + length > expected_size:
            raise ValueError("LZF output exceeds declared size")
        reference += 1
        if reference > len(output):
            raise ValueError("invalid LZF back reference")
        source_index = len(output) - reference
        for copy_index in range(length):
            output.append(output[source_index + copy_index])
    if len(output) != expected_size:
        raise ValueError(
            f"LZF size mismatch: expected {expected_size}, got {len(output)}")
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
    header_lines: list[str] = []
    with path.open("rb") as handle:
        while True:
            raw = handle.readline()
            if not raw:
                raise ValueError("PCD header is incomplete")
            line = raw.decode("ascii", errors="strict").strip()
            header_lines.append(line)
            if line.upper().startswith("DATA "):
                offset = handle.tell()
                break
    header: dict[str, list[str]] = {}
    for line in header_lines:
        parts = line.split()
        if len(parts) >= 2:
            header[parts[0].upper()] = parts[1:]
    return header, offset


def load_pcd_xyz(path: Path, max_points: int = 150_000) -> np.ndarray:
    """Load XYZ from ASCII, binary, or PCL binary_compressed PCD."""
    header, offset = _pcd_header(path)
    mode = header.get("DATA", [""])[0].lower()
    fields = header.get("FIELDS", [])
    sizes = [int(value) for value in header.get("SIZE", [])]
    types = header.get("TYPE", [])
    counts = [int(value) for value in header.get("COUNT", ["1"] * len(fields))]
    points = int(header.get("POINTS", header.get("WIDTH", ["0"]))[0])
    if not fields or len(fields) != len(sizes) or len(fields) != len(types) or len(fields) != len(counts):
        raise ValueError("PCD field metadata is invalid")
    if not {"x", "y", "z"}.issubset(fields):
        raise ValueError("PCD does not contain x/y/z fields")
    if points < 0 or any(size <= 0 or count <= 0 for size, count in zip(sizes, counts)):
        raise ValueError("invalid PCD field sizes or point count")
    if any(counts[fields.index(axis)] != 1 for axis in ("x", "y", "z")):
        raise ValueError("PCD XYZ fields must have one value per point")
    payload = path.read_bytes()[offset:]
    xyz: np.ndarray
    if mode == "ascii":
        rows = []
        indices = [fields.index(axis) for axis in ("x", "y", "z")]
        for line in payload.decode("ascii", errors="strict").splitlines():
            values = line.split()
            if len(values) > max(indices):
                rows.append([float(values[index]) for index in indices])
        xyz = np.asarray(rows, dtype=np.float32).reshape(-1, 3)
    elif mode == "binary":
        dtype_fields = []
        for name, size, point_type, count in zip(fields, sizes, types, counts):
            code = _PCD_DTYPES.get((point_type.upper(), size))
            if code is None:
                raise ValueError(
                    f"unsupported PCD field type: {point_type}{size}")
            dtype_fields.append((name, code, (count,))
                                if count > 1 else (name, code))
        dtype = np.dtype(dtype_fields)
        if len(payload) < points * dtype.itemsize:
            raise ValueError("PCD binary payload is shorter than declared")
        cloud = np.frombuffer(payload, dtype=dtype, count=points)
        xyz = np.column_stack((cloud["x"], cloud["y"], cloud["z"])).astype(
            np.float32, copy=False)
    elif mode == "binary_compressed":
        if len(payload) < 8:
            raise ValueError("compressed PCD payload is incomplete")
        compressed_size, uncompressed_size = struct.unpack_from("<II", payload)
        if uncompressed_size != points * sum(size * count for size, count in zip(sizes, counts)):
            raise ValueError(
                "compressed PCD declared size does not match its fields")
        compressed = payload[8: 8 + compressed_size]
        if len(compressed) != compressed_size:
            raise ValueError("compressed PCD payload is truncated")
        raw = _lzf_decompress(compressed, uncompressed_size)
        cursor = 0
        arrays: dict[str, np.ndarray] = {}
        for name, size, point_type, count in zip(fields, sizes, types, counts):
            code = _PCD_DTYPES.get((point_type.upper(), size))
            if code is None:
                raise ValueError(
                    f"unsupported PCD field type: {point_type}{size}")
            byte_count = points * size * count
            block = raw[cursor: cursor + byte_count]
            if len(block) != byte_count:
                raise ValueError("uncompressed PCD payload is truncated")
            if name in {"x", "y", "z"} and count == 1:
                arrays[name] = np.frombuffer(
                    block, dtype=np.dtype(code), count=points)
            cursor += byte_count
        xyz = np.column_stack((arrays["x"], arrays["y"], arrays["z"])).astype(
            np.float32, copy=False)
    else:
        raise ValueError(f"unsupported PCD DATA mode: {mode}")
    xyz = xyz[np.isfinite(xyz).all(axis=1)]
    if len(xyz) > max_points:
        xyz = xyz[np.linspace(0, len(xyz) - 1, max_points, dtype=np.int64)]
    return np.ascontiguousarray(xyz, dtype=np.float32)

export const layers = {
    corridors: { label: "窄路", swatch: "corridor", color: "#1768cd" },
    sizes: { label: "体型", swatch: "size", color: "#a65709" },
    stairs: { label: "楼梯", swatch: "stairs", color: "#7842bd" },
};

export function toPixel(map, [x, y]) {
    const [ox, oy, angle] = map.origin;
    const c = Math.cos(angle), s = Math.sin(angle);
    return [(c * (x - ox) + s * (y - oy)) / map.resolution,
    map.height - (-s * (x - ox) + c * (y - oy)) / map.resolution];
}

export function toLocal(map, [u, v]) {
    const [ox, oy, angle] = map.origin;
    const x = u * map.resolution, y = (map.height - v) * map.resolution;
    const c = Math.cos(angle), s = Math.sin(angle);
    return [ox + c * x - s * y, oy + s * x + c * y].map(n => Number(n.toFixed(9)));
}

export function distance(a, b) {
    return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

export function project(point, a, b) {
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const t = Math.max(0, Math.min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx * dx + dy * dy || 1)));
    return [a[0] + t * dx, a[1] + t * dy];
}

export function contains(polygon, [x, y]) {
    let inside = false;
    for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
        const [ax, ay] = polygon[j], [bx, by] = polygon[i];
        if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) inside = !inside;
    }
    return inside;
}

export function snapVertex(point, neighbors, tolerance) {
    return point.map((coordinate, axis) => {
        const otherAxis = 1 - axis;
        let closest = tolerance;
        let snapped = coordinate;
        for (const neighbor of neighbors) {
            const gap = Math.abs(coordinate - neighbor[axis]);
            // Align an edge without pulling its two endpoints together.
            if (gap <= closest && Math.abs(point[otherAxis] - neighbor[otherAxis]) > tolerance) {
                closest = gap;
                snapped = neighbor[axis];
            }
        }
        return snapped;
    });
}

export function polygonError(polygon, minimum = 3) {
    if (polygon.length < minimum || polygon.length > 512) {
        return "轮廓需要 " + minimum + "–512 个顶点。";
    }
    const epsilon = 1e-8;
    const cross = (a, b, p) => (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]);
    const onSegment = (a, b, p, side) => Math.abs(side) <= epsilon && p.every((v, axis) =>
        v >= Math.min(a[axis], b[axis]) - epsilon && v <= Math.max(a[axis], b[axis]) + epsilon);
    const edges = polygon.map((a, i) => [a, polygon[(i + 1) % polygon.length]]);
    if (new Set(polygon.map(point => point.join(","))).size !== polygon.length) return "轮廓存在重复顶点。";
    const area = edges.reduce((sum, [a, b]) => sum + cross(polygon[0], a, b), 0) / 2;
    if (Math.abs(area) <= epsilon) return "轮廓面积须大于零。";
    for (const [i, [a, b]] of edges.entries()) {
        const end = i === 0 ? edges.length - 1 : edges.length;
        for (let j = i + 2; j < end; j++) {
            const [c, d] = edges[j];
            const x = cross(a, b, c), y = cross(a, b, d), u = cross(c, d, a), v = cross(c, d, b);
            if ((x * y < 0 && u * v < 0) ||
                onSegment(a, b, c, x) || onSegment(a, b, d, y) ||
                onSegment(c, d, a, u) || onSegment(c, d, b, v)) {
                return "轮廓的边不能自交。";
            }
        }
    }
    return "";
}

export function orientationFromDegrees(degrees) {
    const half = (degrees % 360) * Math.PI / 360;
    return [0, 0, Math.sin(half), Math.cos(half)];
}

export function orientationDegrees([x, y, z, w]) {
    return Math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)) * 180 / Math.PI;
}

// Display symbol only: these dimensions do not define a robot collision model.
export function parkingShape(point) {
    const yaw = orientationDegrees(point.orientation) * Math.PI / 180;
    const c = Math.cos(yaw), s = Math.sin(yaw);
    const transform = ([x, y]) => [point.position[0] + c * x - s * y, point.position[1] + s * x + c * y];
    return {
        outline: [[-.5, -.31], [.5, -.31], [.5, .31], [-.5, .31]].map(transform),
        arrow: [[-.28, 0], [.30, 0]].map(transform),
        head: [[.12, .14], [.30, 0], [.12, -.14]].map(transform),
    };
}

export function displayName(item) {
    return item.name?.trim() || item.id;
}

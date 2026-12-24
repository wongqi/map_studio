import { displayName, contains, distance, layers, orientationFromDegrees, parkingShape, project, snapVertex, toLocal, toPixel } from "./geometry.js";

const VERTEX_SNAP_PX = 5;

export class MapCanvas {
    constructor(canvas, actions) {
        this.canvas = canvas;
        this.ctx = canvas.getContext("2d");
        this.actions = actions;
        this.views = new Map();
        canvas.addEventListener("pointerdown", event => this.down(event));
        canvas.addEventListener("pointermove", event => this.move(event));
        canvas.addEventListener("pointerup", event => this.up(event));
        canvas.addEventListener("lostpointercapture", event => {
            if (this.drag?.pointer === event.pointerId) this.cancel();
        });
        canvas.addEventListener("pointerleave", () => {
            if (!this.drag) this.canvas.style.cursor = "";
        });
        canvas.addEventListener("contextmenu", event => event.preventDefault());
        canvas.addEventListener("wheel", event => {
            event.preventDefault();
            this.zoom(event.deltaY < 0 ? 1.16 : 1 / 1.16, this.point(event));
        }, { passive: false });
        canvas.addEventListener("keydown", event => this.key(event));
        new ResizeObserver(() => this.resize()).observe(canvas);
    }

    setMap(map, key, url) {
        const image = new Image();
        this.map = map;
        this.image = image;
        this.view = this.views.get(key) || { zoom: 1, x: 0, y: 0, fitted: false };
        this.views.set(key, this.view);
        this.loaded = false;
        this.canvas.setAttribute("aria-label", "二维地图画布");
        this.actions.imageState("正在加载地图…");
        image.onload = () => {
            if (this.image !== image) return;
            this.loaded = true;
            this.canvas.setAttribute("aria-label", "二维地图 · " + map.id);
            this.actions.imageState("");
            this.resize();
        };
        image.onerror = () => {
            if (this.image === image) this.actions.imageState("地图图像加载失败");
        };
        image.src = url;
        this.draw();
    }

    clear() {
        this.map = null;
        this.image = null;
        this.loaded = false;
        this.draw();
    }

    resize() {
        const { width, height } = this.canvas.getBoundingClientRect();
        if (!width || !height) return;
        const oldWidth = this.width || width, oldHeight = this.height || height;
        this.width = width;
        this.height = height;
        const ratio = Math.min(window.devicePixelRatio || 1, 2);
        this.canvas.width = Math.round(width * ratio);
        this.canvas.height = Math.round(height * ratio);
        this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        if (this.loaded && !this.view.fitted) {
            this.fit();
            return;
        }
        if (this.loaded) {
            this.view.x += (width - oldWidth) / 2;
            this.view.y += (height - oldHeight) / 2;
        }
        this.draw();
    }

    fit() {
        if (!this.loaded || !this.width || this.drag) return;
        const zoom = Math.max(0.005, Math.min((this.width - 30) / this.map.width, (this.height - 30) / this.map.height));
        Object.assign(this.view, {
            zoom, fitted: true, x: (this.width - this.map.width * zoom) / 2,
            y: (this.height - this.map.height * zoom) / 2,
        });
        this.draw();
    }

    zoom(factor, point = [this.width / 2, this.height / 2]) {
        if (!this.loaded || this.drag) return;
        const [u, v] = this.pixel(point);
        const zoom = Math.min(40, Math.max(.003, this.view.zoom * factor));
        Object.assign(this.view, { zoom, x: point[0] - u * zoom, y: point[1] - v * zoom });
        this.draw();
    }

    focusRegion(polygon) {
        if (!this.loaded) return;
        const points = polygon.map(point => toPixel(this.map, point));
        const xs = points.map(point => point[0]), ys = points.map(point => point[1]);
        const left = Math.min(...xs), right = Math.max(...xs);
        const top = Math.min(...ys), bottom = Math.max(...ys);
        const zoom = Math.min(40, this.width * .65 / Math.max(1, right - left),
            this.height * .65 / Math.max(1, bottom - top));
        Object.assign(this.view, {
            zoom, x: this.width / 2 - (left + right) / 2 * zoom,
            y: this.height / 2 - (top + bottom) / 2 * zoom
        });
        this.draw();
    }

    screen([u, v]) {
        return [this.view.x + u * this.view.zoom, this.view.y + v * this.view.zoom];
    }

    pixel([x, y]) {
        return [(x - this.view.x) / this.view.zoom, (y - this.view.y) / this.view.zoom];
    }

    point(event) {
        const rect = this.canvas.getBoundingClientRect();
        return [event.clientX - rect.left, event.clientY - rect.top];
    }

    clamp([x, y]) {
        return [Math.min(this.map.width, Math.max(0, x)), Math.min(this.map.height, Math.max(0, y))];
    }

    rect(a, b) {
        const x = Math.min(a[0], b[0]), y = Math.min(a[1], b[1]);
        const right = Math.max(a[0], b[0]), bottom = Math.max(a[1], b[1]);
        return [[x, y], [right, y], [right, bottom], [x, bottom]];
    }

    cancel(redraw = true) {
        const drag = this.drag;
        this.drag = null;
        if (["outline", "parking"].includes(drag?.kind)) this.actions.cancelShape();
        if (drag && this.canvas.hasPointerCapture(drag.pointer)) this.canvas.releasePointerCapture(drag.pointer);
        this.canvas.style.cursor = "";
        if (redraw) this.draw();
    }

    nearestEdge(polygon, point) {
        let index = null;
        let closest = 13;
        polygon.forEach((a, i) => {
            const b = polygon[(i + 1) % polygon.length];
            const gap = distance(point, project(point, a, b));
            if (gap < closest) {
                index = i;
                closest = gap;
            }
        });
        return index;
    }

    linkPosition(link) {
        const point = link.local[this.map.id];
        return point && this.screen(toPixel(this.map, point));
    }

    outlineAt(polygon, screen) {
        let vertex = null;
        let closest = 9;
        for (const [index, point] of polygon.entries()) {
            const gap = distance(point, screen);
            if (gap < closest) {
                vertex = index;
                closest = gap;
            }
        }
        if (vertex !== null) return { kind: "vertex", index: vertex };
        const edge = this.nearestEdge(polygon, screen);
        if (edge !== null) return { kind: "edge", index: edge };
        return contains(polygon, screen) ? { kind: "region" } : null;
    }

    selectedPolygon({ items, selection }) {
        const item = items.find(item => item.layer === selection?.layer && item.index === selection?.index);
        return item?.region.polygon;
    }

    outlineCursor(part, polygon) {
        if (!part) return "";
        if (part.kind === "vertex") return "nwse-resize";
        if (part.kind === "region") return "move";
        const [ax, ay] = polygon[part.index];
        const [bx, by] = polygon[(part.index + 1) % polygon.length];
        const direction = Math.round(Math.atan2(bx - ax, ay - by) * 4 / Math.PI);
        return ["ew-resize", "nwse-resize", "ns-resize", "nesw-resize"][(direction + 4) % 4];
    }

    beginOutline(polygon, part, screen) {
        const pixels = polygon.map(point => toPixel(this.map, point));
        this.actions.selectPart(part.kind === "region" ? null : part);
        let normal;
        let indices = pixels.map((_, i) => i);
        if (part.kind === "vertex") {
            indices = [part.index];
        } else if (part.kind === "edge") {
            indices = [part.index, (part.index + 1) % pixels.length];
            const [a, b] = indices.map(index => pixels[index]);
            const length = distance(a, b);
            normal = [(a[1] - b[1]) / length, (b[0] - a[0]) / length];
        }
        this.actions.beginShape();
        this.drag = { kind: "outline", start: this.pixel(screen), polygon, pixels, indices, normal };
    }

    moveOutline(point, bypassSnap) {
        const { start, polygon, pixels, indices, normal } = this.drag;
        let delta = point.map((value, axis) => value - start[axis]);
        if (indices.length === 1) {
            const [index] = indices;
            const target = this.clamp(pixels[index].map((value, axis) => value + delta[axis]));
            const previous = pixels[(index + pixels.length - 1) % pixels.length];
            const next = pixels[(index + 1) % pixels.length];
            const aligned = bypassSnap ? target : snapVertex(target, [previous, next], VERTEX_SNAP_PX / this.view.zoom);
            const moved = polygon.slice();
            if (distance(aligned, pixels[index]) > 1e-9) moved[index] = toLocal(this.map, this.clamp(aligned));
            this.actions.moveRegion(moved);
            return;
        }
        if (normal) {
            const offset = delta[0] * normal[0] + delta[1] * normal[1];
            delta = normal.map(value => value * offset);
        }
        let fraction = 1;
        for (const index of indices) {
            const [x, y] = pixels[index];
            if (delta[0] > 0) fraction = Math.min(fraction, (this.map.width - x) / delta[0]);
            if (delta[0] < 0) fraction = Math.min(fraction, -x / delta[0]);
            if (delta[1] > 0) fraction = Math.min(fraction, (this.map.height - y) / delta[1]);
            if (delta[1] < 0) fraction = Math.min(fraction, -y / delta[1]);
        }
        const offset = delta.map(value => value * Math.max(0, fraction));
        const moved = polygon.slice();
        if (Math.hypot(...offset) > 1e-9) {
            for (const index of indices) {
                moved[index] = toLocal(this.map, pixels[index].map((value, axis) => value + offset[axis]));
            }
        }
        this.actions.moveRegion(moved);
    }

    down(event) {
        if (!this.loaded || this.drag || ![0, 1, 2].includes(event.button)) return;
        this.canvas.focus({ preventScroll: true });
        const screen = this.point(event);
        const point = this.clamp(this.pixel(screen));
        const state = this.actions.state();
        const { editing, tool, layer, items, links } = state;
        const primary = event.button === 0;
        const polygon = primary && editing ? this.selectedPolygon(state) : null;
        const outline = polygon?.map(p => this.screen(toPixel(this.map, p)));
        const part = outline && !tool ? this.outlineAt(outline, screen) : null;
        const port = outline && tool === "entrances" ? this.nearestEdge(outline, screen) : null;
        const selectedItem = items.find(item => item.layer === state.selection?.layer && item.index === state.selection?.index);
        const waiting = primary && editing && !tool && selectedItem && (selectedItem.region.parking || []).find(wait => this.parkingAt(wait, screen));
        if (primary && editing && layer && tool === "rectangle") {
            this.drag = { kind: "rect", start: point, end: point };
        } else if (primary && editing && tool === "parking") {
            this.drag = { kind: "new-parking", start: point, end: point, moved: false };
        } else if (waiting) {
            this.actions.selectParking({ id: waiting.id });
            this.actions.beginShape();
            this.drag = { kind: "parking", selection: { id: waiting.id } };
            this.canvas.style.cursor = "move";
        } else if (part) {
            this.beginOutline(polygon, part, screen);
            this.canvas.style.cursor = this.outlineCursor(part, outline);
        } else if (port !== null) {
            this.actions.pickEntrance(port);
        } else {
            this.drag = { kind: "pan", start: screen, x: this.view.x, y: this.view.y, select: primary && !tool, items, links };
            this.canvas.style.cursor = "grabbing";
        }
        if (this.drag) {
            this.drag.pointer = event.pointerId;
            this.canvas.setPointerCapture(event.pointerId);
        }
        this.draw();
    }

    move(event) {
        if (!this.loaded || (this.drag && this.drag.pointer !== event.pointerId)) return;
        const screen = this.point(event);
        const raw = this.pixel(screen);
        this.actions.coordinate(toLocal(this.map, raw));
        if (this.drag?.kind === "pan") {
            if (!this.drag.moved && distance(screen, this.drag.start) <= 5) return;
            this.drag.moved = true;
            this.view.x = this.drag.x + screen[0] - this.drag.start[0];
            this.view.y = this.drag.y + screen[1] - this.drag.start[1];
        } else if (this.drag?.kind === "outline") {
            if (!this.drag.moved && distance(screen, this.screen(this.drag.start)) <= 2) return;
            this.drag.moved = true;
            this.moveOutline(raw, event.shiftKey);
        } else if (this.drag?.kind === "new-parking") {
            this.drag.moved = distance(screen, this.screen(this.drag.start)) >= 5;
            this.drag.end = raw;
        } else if (this.drag?.kind === "parking") {
            this.actions.moveParking(this.drag.selection, toLocal(this.map, this.clamp(raw)));
        } else if (this.drag?.kind === "rect") {
            this.drag.end = this.clamp(raw);
        } else {
            this.updateCursor(screen);
            return;
        }
        this.draw();
    }

    up(event) {
        const drag = this.drag;
        if (!drag || drag.pointer !== event.pointerId) return;
        const screen = this.point(event);
        if (drag.kind === "outline" && drag.moved) this.moveOutline(this.pixel(screen), event.shiftKey);
        this.drag = null;
        if (drag.kind === "new-parking") {
            drag.end = this.pixel(screen);
            drag.moved = distance(screen, this.screen(drag.start)) >= 5;
            this.actions.pickParking(toLocal(this.map, drag.start), this.parkingOrientation(drag));
        }
        if (drag.kind === "parking") this.actions.moveParking(drag.selection, toLocal(this.map, this.clamp(this.pixel(screen))));
        if (["outline", "parking"].includes(drag.kind)) this.actions.endShape();
        if (drag.kind === "rect") {
            const end = this.clamp(this.pixel(screen));
            if (Math.abs(end[0] - drag.start[0]) > .005 && Math.abs(end[1] - drag.start[1]) > .005) {
                this.actions.create(this.rect(drag.start, end).map(p => toLocal(this.map, p)));
            }
        }
        if (drag.select && !drag.moved && distance(screen, drag.start) <= 5) {
            const link = drag.links.find(item => {
                const position = this.linkPosition(item);
                return position && distance(position, screen) < 8;
            });
            const item = this.regionAt(drag.items, screen);
            if (link) this.actions.selectLink(link);
            else this.actions.select(item ? { layer: item.layer, index: item.index } : null);
        }
        this.updateCursor(screen);
        this.draw();
    }

    parkingOrientation(drag) {
        const start = toLocal(this.map, drag.start), end = toLocal(this.map, drag.end);
        return orientationFromDegrees(drag.moved ? Math.atan2(end[1] - start[1], end[0] - start[0]) * 180 / Math.PI : 0);
    }

    parkingAt(point, screen) {
        const shape = parkingShape(point).outline.map(p => this.screen(toPixel(this.map, p)));
        return contains(shape, screen) || distance(screen, this.screen(toPixel(this.map, point.position))) <= 7;
    }

    regionAt(items, screen) {
        return items.slice().reverse().find(item => {
            const polygon = item.region.polygon.map(p => this.screen(toPixel(this.map, p)));
            return contains(polygon, screen) || this.nearestEdge(polygon, screen) !== null;
        });
    }

    updateCursor(screen) {
        const state = this.actions.state();
        this.canvas.style.cursor = "";
        if (state.tool) return;
        const selected = state.items.find(item => item.layer === state.selection?.layer && item.index === state.selection?.index);
        if (state.editing && selected?.region.parking?.some(point => this.parkingAt(point, screen))) {
            this.canvas.style.cursor = "move";
            return;
        }
        const outline = state.editing && this.selectedPolygon(state)?.map(p => this.screen(toPixel(this.map, p)));
        const part = outline && this.outlineAt(outline, screen);
        if (part) this.canvas.style.cursor = this.outlineCursor(part, outline);
        else if (this.regionAt(state.items, screen)) this.canvas.style.cursor = "pointer";
    }

    key(event) {
        const { editing, tool } = this.actions.state();
        if (event.key === "Delete" && editing && !tool) {
            this.actions.deleteVertex();
            event.preventDefault();
        } else if (event.key === "Escape") {
            this.actions.escape();
        } else if (this.loaded && !this.drag &&
            ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) {
            this.view.x += event.key === "ArrowLeft" ? 30 : event.key === "ArrowRight" ? -30 : 0;
            this.view.y += event.key === "ArrowUp" ? 30 : event.key === "ArrowDown" ? -30 : 0;
            this.draw(); event.preventDefault();
        }
    }

    trace(points, close) {
        if (!points.length) return;
        const ctx = this.ctx;
        ctx.beginPath();
        ctx.moveTo(...points[0]);
        for (const point of points.slice(1)) ctx.lineTo(...point);
        if (close) ctx.closePath();
    }

    label(text, x, y, color) {
        const ctx = this.ctx;
        ctx.font = "600 11px system-ui, sans-serif";
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#ffffff";
        ctx.strokeText(text, x, y);
        ctx.fillStyle = color;
        ctx.fillText(text, x, y);
    }

    drawLabels(labels) {
        const placed = [];
        this.ctx.font = "600 11px system-ui, sans-serif";
        labels.sort((a, b) => b.priority - a.priority);
        for (const { text, x, y, color } of labels) {
            const width = this.ctx.measureText(text).width + 6;
            const options = [[x, y], [x, y + 15], [x - width, y], [x, y - 15]];
            const anchor = options.find(([left, base]) => left >= 3 && base >= 15 &&
                left + width <= this.width - 3 && base <= this.height - 4 &&
                !placed.some(box => left < box.right && left + width > box.left && base - 13 < box.bottom && base > box.top));
            if (!anchor) continue;
            const [left, base] = anchor;
            this.label(text, left, base, color);
            placed.push({ left, right: left + width, top: base - 13, bottom: base });
        }
    }

    draw() {
        const ctx = this.ctx;
        ctx.clearRect(0, 0, this.width || 0, this.height || 0);
        if (!this.loaded || !this.width) return;
        const { items, selection, links, linkSelection, tool, editing, layer, part, parkingSelection } = this.actions.state();
        const { x, y, zoom } = this.view;
        const labelQueue = [];
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(this.image, x, y, this.map.width * zoom, this.map.height * zoom);
        ctx.strokeStyle = "#8295b1";
        ctx.lineWidth = 1;
        ctx.strokeRect(x, y, this.map.width * zoom, this.map.height * zoom);
        for (const item of items) {
            const active = item.layer === selection?.layer && item.index === selection?.index;
            const style = layers[item.layer], polygon = item.region.polygon.map(p => this.screen(toPixel(this.map, p)));
            ctx.globalAlpha = selection && !active ? .66 : 1;
            this.trace(polygon, true);
            ctx.fillStyle = style.color + (active ? "42" : "27");
            ctx.fill();
            ctx.strokeStyle = style.color;
            ctx.lineWidth = active ? 2.8 : 1.8;
            ctx.stroke();
            ctx.setLineDash([]);
            labelQueue.push({
                text: displayName(item.region), x: polygon[0][0] + 5, y: polygon[0][1] - 6,
                color: style.color, priority: active ? 3 : 0
            });
            const entrances = item.region.entrances || [];
            for (const [i, entrance] of entrances.entries()) {
                const { edge_index: edge } = entrance;
                const name = displayName(entrance);
                if (!Number.isInteger(edge) || !polygon[edge]) continue;
                const a = polygon[edge], b = polygon[(edge + 1) % polygon.length];
                this.trace([a, b], false);
                ctx.strokeStyle = i % 2 === 0 ? "#0a796e" : "#c34168";
                ctx.lineWidth = 4;
                ctx.stroke();
                labelQueue.push({
                    text: name, x: (a[0] + b[0]) / 2 + 4, y: (a[1] + b[1]) / 2 - 5,
                    color: ctx.strokeStyle, priority: active ? 4 : 1
                });
            }
            const parking = [...(item.region.parking || [])];
            if (active && this.drag?.kind === "new-parking") parking.push({
                id: "新车位", position: toLocal(this.map, this.drag.start), orientation: this.parkingOrientation(this.drag),
            });
            for (const waiting of parking) {
                const shape = parkingShape(waiting);
                const screenShape = points => points.map(p => this.screen(toPixel(this.map, p)));
                const selected = active && parkingSelection?.id === waiting.id;
                this.trace(screenShape(shape.outline), true);
                ctx.fillStyle = selected ? "#087f8c38" : "#087f8c18";
                ctx.fill();
                ctx.strokeStyle = "#087f8c";
                ctx.lineWidth = selected ? 2.8 : 1.8;
                ctx.stroke();
                ctx.lineWidth = 2;
                this.trace(screenShape(shape.arrow), false);
                ctx.stroke();
                this.trace(screenShape(shape.head), false);
                ctx.stroke();
                if (active) {
                    const [px, py] = screenShape(shape.outline)[2];
                    labelQueue.push({ text: displayName(waiting), x: px + 6, y: py - 4, color: "#087f8c", priority: 5 });
                }
            }
            if (active && editing && !tool) {
                if (part?.kind === "edge") {
                    this.trace([polygon[part.index], polygon[(part.index + 1) % polygon.length]], false);
                    ctx.strokeStyle = "#fff";
                    ctx.lineWidth = 8;
                    ctx.stroke();
                    ctx.strokeStyle = style.color;
                    ctx.lineWidth = 5;
                    ctx.stroke();
                }
                for (const [index, [px, py]] of polygon.entries()) {
                    const selected = part?.kind === "vertex" && part.index === index;
                    const radius = selected ? 5 : 3;
                    ctx.fillStyle = selected ? style.color : "#fff";
                    ctx.strokeStyle = selected ? "#fff" : style.color;
                    ctx.lineWidth = 1.5;
                    ctx.fillRect(px - radius, py - radius, 2 * radius, 2 * radius);
                    ctx.strokeRect(px - radius, py - radius, 2 * radius, 2 * radius);
                }
            }
        }
        ctx.globalAlpha = 1;
        for (const link of links) {
            const position = this.linkPosition(link);
            if (!position) continue;
            const [px, py] = position;
            const radius = link.id === linkSelection ? 7 : 5;
            this.trace([[px, py - radius], [px + radius, py], [px, py + radius], [px - radius, py]], true);
            ctx.fillStyle = "#087c70";
            ctx.fill();
            ctx.strokeStyle = "#fff";
            ctx.lineWidth = 1.5;
            ctx.stroke();
            labelQueue.push({ text: link.id, x: px + 9, y: py + 4, color: "#086a61", priority: 2 });
        }
        this.drawLabels(labelQueue);
        if (layer && this.drag?.kind === "rect") {
            const points = this.rect(this.drag.start, this.drag.end);
            this.trace(points.map(p => this.screen(p)), true);
            ctx.strokeStyle = layers[layer].color;
            ctx.lineWidth = 2;
            ctx.fillStyle = layers[layer].color + "35";
            ctx.fill();
            ctx.stroke();
        }
        this.actions.scale(this.map.resolution / zoom);
    }
}

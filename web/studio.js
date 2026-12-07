import { MapCanvas } from "./canvas.js";
import { layers, polygonError } from "./geometry.js";

const $ = id => document.getElementById(id);
const blank = () => ({ maps: {}, corridors: [], sizes: [], stairs: [] });
const labels = { small: "小型", medium: "中型", large: "大型" };
const state = {
    key: "", scene: null, map: "", regions: blank(), saved: blank(), etag: null,
    mode: "view", view: "2d", tool: null, selection: null, link: null,
    draftLayer: null, part: null, firstPort: null,
    visible: Object.fromEntries(Object.keys(layers).map(layer => [layer, true])),
    showTransitions: true, showCloud: true, showRelations: true,
    history: [], redo: [], loading: false, saving: false, generation: 0,
};
const token = document.querySelector('meta[name="studio-token"]').content;
let scene3d, shapeBefore, message = "", imageMessage = "";

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, action, className) {
    const node = element("button", text, className);
    node.addEventListener("click", action);
    return node;
}

const icons = {
    focus: "M12 3v4m0 10v4M3 12h4m10 0h4 M19 12a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z",
    rename: "m4 16-1 5 5-1L20.5 7.5a2.8 2.8 0 0 0-4-4L4 16Zm10.5-10.5 4 4",
    delete: "M3 6h18M5 6l1 15h12l1-15M9 6V3h6v3m-5 4v7m4-7v7",
};

function iconButton(icon, label, id, action) {
    const control = button(undefined, action, "region-action " + icon);
    control.title = label;
    control.setAttribute("aria-label", label + " " + id);
    const namespace = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(namespace, "svg");
    const path = document.createElementNS(namespace, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    path.setAttribute("d", icons[icon]);
    svg.append(path);
    control.append(svg);
    return control;
}

function asset(kind, map, key = state.key) {
    const query = new URLSearchParams({ package: key });
    if (map) query.set("map", map);
    return "/api/" + kind + "?" + query;
}

async function api(path, options) {
    const response = await fetch(path, options);
    const payload = await response.json();
    if (!response.ok) throw Error(payload.error || "请求失败");
    return payload;
}

function currentMap() {
    return state.scene?.maps.find(map => map.id === state.map);
}

function currentRegion() {
    return state.selection && state.regions[state.selection.layer][state.selection.index];
}

function items() {
    return Object.keys(layers).flatMap(layer => state.regions[layer].flatMap((region, index) =>
        region.map_id === state.map ? [{ layer, index, region }] : []));
}

function linkedTransitions() {
    return state.scene?.transitions.filter(link => state.map in link.local) || [];
}

function canvasState() {
    return {
        items: items().filter(item => state.visible[item.layer]),
        selection: state.selection,
        part: state.part,
        firstPort: state.firstPort,
        links: state.showTransitions ? linkedTransitions() : [],
        linkSelection: state.link?.id,
        editing: state.mode === "edit" && !state.saving && !state.loading,
        tool: state.tool,
        layer: state.draftLayer,
    };
}

const canvas = new MapCanvas($("map-canvas"), {
    state: canvasState,
    select: selectRegion,
    selectLink,
    create,
    selectPart,
    pickPort,
    deleteVertex,
    beginShape: () => { shapeBefore = snapshot(); },
    moveRegion: polygon => {
        if (currentRegion() && !state.saving) currentRegion().polygon = polygon;
    },
    endShape: () => {
        const region = currentRegion();
        if (shapeBefore && region && JSON.stringify(shapeBefore.regions) !== JSON.stringify(state.regions)) {
            const error = validateOutline(region, region.polygon);
            if (error) {
                state.regions = shapeBefore.regions;
                notice(error);
            } else {
                remember(shapeBefore);
            }
        }
        shapeBefore = null;
        render();
    },
    cancelShape: () => {
        if (shapeBefore) state.regions = shapeBefore.regions;
        shapeBefore = null;
    },
    coordinate: ([x, y]) => { $("cursor").textContent = "X " + x.toFixed(3) + " m　Y " + y.toFixed(3) + " m"; },
    scale: metersPerPixel => {
        const nominal = Math.pow(10, Math.floor(Math.log10(metersPerPixel * 80)));
        const width = [5, 2, 1].map(step => nominal * step).find(value => value / metersPerPixel <= 130) || nominal;
        $("scale").firstElementChild.textContent = Number(width.toPrecision(2)) + " m";
        $("scale").lastElementChild.style.width = width / metersPerPixel + "px";
    },
    imageState: showMapMessage,
    escape: clearInteraction,
});

function showMapMessage(text) {
    imageMessage = text;
    renderMapMessage();
}

function renderMapMessage() {
    $("map-empty").textContent = imageMessage;
    $("map-empty").hidden = !imageMessage || (state.view === "3d" && state.mode === "view");
}

function notice(text, success = false) {
    message = text;
    const warning = state.scene?.annotation_error;
    $("notice").hidden = !warning && !message;
    $("notice").classList.toggle("success", success && !warning);
    $("notice").textContent = warning ? "标注读取失败，无法编辑。 " + warning : message;
}

function dirty() {
    return JSON.stringify(state.regions) !== JSON.stringify(state.saved);
}

function snapshot() {
    return { regions: structuredClone(state.regions), selection: state.selection, map: state.map };
}

function remember(before) {
    state.history.push(before);
    if (state.history.length > 80) state.history.shift();
    state.redo = [];
    notice("");
}

function change(action) {
    if (state.mode !== "edit" || state.saving || state.loading) return;
    const previous = snapshot();
    action();
    if (JSON.stringify(previous.regions) !== JSON.stringify(state.regions)) remember(previous);
    render();
}

function resetDrawing() {
    canvas.cancel(false);
    state.draftLayer = null;
    state.part = null;
    state.firstPort = null;
    state.tool = null;
}

function history(from, to) {
    if (state.saving || !from.length) return;
    resetDrawing();
    to.push(snapshot());
    const entry = from.pop();
    state.regions = entry.regions;
    if (state.map !== entry.map) loadMap(entry.map);
    state.selection = entry.selection;
    state.link = null;
    notice("");
    render();
}

function selectRegion(selection) {
    state.part = null;
    state.selection = selection;
    state.link = null;
    if (selection) {
        state.visible[selection.layer] = true;
        document.querySelector('[data-layer="' + selection.layer + '"]').checked = true;
    }
    render();
}

function openRegion(item) {
    resetDrawing();
    selectRegion({ layer: item.layer, index: item.index });
}

function selectLink(link) {
    state.part = null;
    state.link = link;
    state.selection = null;
    render();
}

function setTool(tool, layer = null) {
    if (state.saving || state.loading) return;
    resetDrawing();
    state.tool = tool;
    state.draftLayer = layer;
    notice("");
    render();
}

function clearInteraction() {
    if (state.tool) {
        setTool(null);
    } else if (canvas.drag || state.part) {
        canvas.cancel(false);
        selectPart(null);
    } else {
        selectRegion(null);
    }
}

function create(polygon) {
    const layer = state.draftLayer;
    const map = currentMap();
    if (!map || !layer) return;
    const error = polygonError(polygon, 4);
    if (error) { notice(error); return; }
    change(() => {
        const { id, resolution, origin, width, height } = map;
        state.regions.maps[id] = { resolution, origin, width, height };
        const ids = new Set(state.regions[layer].map(item => item.id));
        let number = 1;
        while (ids.has(layer + "_" + number)) number++;
        const region = { id: layer + "_" + number, map_id: id, polygon };
        if (layer === "corridors") Object.assign(region, { approach_distance_m: 0, ports: { A: { edge: null }, B: { edge: null } } });
        if (layer === "sizes") region.max_body_size = "medium";
        if (layer === "stairs") region.transition_ids = [];
        state.selection = { layer, index: state.regions[layer].push(region) - 1 };
        state.link = null;
        state.visible[layer] = true;
        document.querySelector('[data-layer="' + layer + '"]').checked = true;
        state.draftLayer = null;
        state.tool = null;
    });
}

function focusRegion(item) {
    openRegion(item);
    const region = currentRegion();
    if (state.view === "3d" && state.mode === "view") scene3d?.focusRegion(region);
    else canvas.focusRegion(region.polygon);
}

function renameRegion({ layer, index, region }) {
    const dialog = $("region-rename");
    const input = $("region-id");
    input.value = region.id;
    input.setCustomValidity("");
    input.oninput = () => {
        const duplicate = state.regions[layer].some((other, i) => i !== index && other.id === input.value);
        input.setCustomValidity(duplicate ? "该区域 ID 已存在。" : "");
    };
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => {
        input.oninput = null;
        if (dialog.returnValue === "rename") change(() => { state.regions[layer][index].id = input.value; });
    }, { once: true });
    dialog.showModal();
    input.select();
}

function deleteRegion({ layer, index }) {
    resetDrawing();
    change(() => {
        state.regions[layer].splice(index, 1);
        if (state.selection?.layer === layer) {
            if (state.selection.index === index) state.selection = null;
            else if (state.selection.index > index) state.selection = { layer, index: state.selection.index - 1 };
        }
    });
}

function selectPart(part) {
    state.part = part;
    notice("");
    render();
}

function portsAreAdjacent(first, second, count) {
    if (first === null || second === null) return false;
    const gap = Math.abs(first - second);
    return gap <= 1 || gap === count - 1;
}

function validateOutline(region, polygon) {
    return polygonError(polygon, region.ports ? 4 : 3);
}

function pickPort(index) {
    const region = currentRegion();
    if (state.firstPort === null) {
        state.firstPort = index;
        notice("");
        render();
        return;
    }
    if (portsAreAdjacent(state.firstPort, index, region.polygon.length)) {
        notice("A 口与 B 口须位于两条不相邻的边。");
        return;
    }
    change(() => {
        region.ports.A.edge = state.firstPort;
        region.ports.B.edge = index;
        resetDrawing();
    });
}

function canInsertVertex() {
    return !state.tool && state.part?.kind === "edge" && currentRegion()?.polygon.length < 512;
}

function insertVertex() {
    if (!canInsertVertex() || canvas.drag) return;
    const region = currentRegion();
    const { index } = state.part;
    const a = region.polygon[index], b = region.polygon[(index + 1) % region.polygon.length];
    const midpoint = a.map((value, axis) => (value + b[axis]) / 2);
    const polygon = region.polygon.slice();
    polygon.splice(index + 1, 0, midpoint);
    const error = validateOutline(region, polygon);
    if (error) { notice(error); return; }
    let reselect = false;
    change(() => {
        region.polygon = polygon;
        for (const port of Object.values(region.ports || {})) {
            if (port.edge === index) { port.edge = null; reselect = true; }
            else if (port.edge !== null && port.edge > index) port.edge++;
        }
        state.part = { kind: "vertex", index: index + 1 };
    });
    $("map-canvas").focus({ preventScroll: true });
    if (reselect) notice("通行口所在边已拆分，请重选通行口。");
}

function canDeleteVertex() {
    const region = currentRegion();
    return !state.tool && state.part?.kind === "vertex" &&
        region && region.polygon.length > (region.ports ? 4 : 3);
}

function deleteVertex() {
    if (!canDeleteVertex() || canvas.drag) return;
    const region = currentRegion();
    const { index } = state.part;
    const previous = (index - 1 + region.polygon.length) % region.polygon.length;
    const polygon = region.polygon.slice();
    polygon.splice(index, 1);
    const error = validateOutline(region, polygon);
    if (error) { notice(error); return; }
    let reselect = false;
    change(() => {
        region.polygon = polygon;
        for (const port of Object.values(region.ports || {})) {
            if (port.edge === index || port.edge === previous) {
                port.edge = null;
                reselect = true;
            } else if (port.edge !== null && port.edge > index) {
                port.edge--;
            }
        }
        if (region.ports && portsAreAdjacent(region.ports.A.edge, region.ports.B.edge, region.polygon.length)) {
            region.ports.B.edge = null;
            reselect = true;
        }
        state.part = null;
    });
    if (reselect) notice("轮廓变更影响通行口，请重新选边。");
}

function field(label, input, changeValue) {
    const wrapper = element("label", label, "field");
    wrapper.append(input);
    input.addEventListener("change", () => change(() => changeValue(input)));
    return wrapper;
}

function summary(rows) {
    const list = element("dl");
    for (const [name, value] of rows) list.append(element("dt", name), element("dd", value));
    return list;
}

function swatch(layer) {
    return element("span", "", "swatch " + layers[layer].swatch);
}

function renderDetails() {
    const panel = $("details");
    panel.replaceChildren();
    const region = currentRegion();
    const map = currentMap();
    if (state.view === "3d" && state.mode === "view") {
        for (const [key, label] of [["showCloud", "PGO 点云"], ["showRelations", "地图关系"]]) {
            const row = element("label", "", "layer-row");
            const input = element("input");
            input.type = "checkbox";
            input.checked = state[key];
            input.disabled = key === "showCloud" && !state.scene?.pointcloud;
            input.addEventListener("change", () => { state[key] = input.checked; updateScene(); });
            row.append(element("span", label), input);
            panel.append(row);
        }
    }
    if (state.link) {
        const link = state.link;
        panel.append(element("p", link.id, "detail-title"), summary([
            ["类型", link.type], ["起止子图", link.from_map + " → " + link.to_map],
            ["世界坐标", link.world.map(n => n.toFixed(3)).join(", ") + " m"],
            ["朝向", link.yaw.toFixed(3) + " rad"], ["通行", link.bidirectional ? "双向" : "单向"],
        ]));
        return;
    }
    if (!region) {
        if (map) panel.append(summary([
            ["地图", map.id], ["图像尺寸", map.width + " × " + map.height + " px"],
            ["分辨率", map.resolution + " m/px"], ["高度", map.z.toFixed(3) + " m"],
            ["高度来源", map.z_source],
        ]));
        panel.append(element("p", state.mode === "edit" ? "选择区域编辑属性，或点击「新增区域」。" : "选择区域或传送点查看详情。", "hint"));
        return;
    }
    const layer = state.selection.layer;
    const heading = element("p", undefined, "detail-title");
    heading.append(swatch(layer), element("span", layers[layer].label + " · " + region.id));
    panel.append(heading);
    if (state.mode !== "edit") {
        const rows = [["顶点数", region.polygon.length], ["地图", region.map_id]];
        if (layer === "corridors") rows.push(["提前暂停距离", region.approach_distance_m + " m"]);
        if (layer === "sizes") rows.push(["最大体型", labels[region.max_body_size]]);
        if (layer === "stairs") rows.push(["关联传送点", region.transition_ids.join("、") || "未关联"]);
        panel.append(summary(rows));
        return;
    }
    if (layer === "corridors") {
        const approach = element("input");
        Object.assign(approach, { type: "number", value: region.approach_distance_m, min: 0, max: 10, step: "any", required: true });
        panel.append(field("提前暂停距离（m）", approach, input => {
            if (input.reportValidity()) region.approach_distance_m = input.valueAsNumber;
        }));
        const ports = element("div", undefined, "action-row");
        const configured = region.ports.A.edge !== null && region.ports.B.edge !== null;
        const control = button(configured ? "重选通行口" : "设置通行口", () => setTool("ports"));
        control.setAttribute("aria-pressed", state.tool === "ports");
        ports.append(control);
        panel.append(ports);
        if (configured) panel.append(summary(["A", "B"].map(port => [port + " 口", "第 " + (region.ports[port].edge + 1) + " 条边"])));
    }
    if (layer === "sizes") {
        const select = element("select");
        for (const [value, label] of Object.entries(labels)) select.add(new Option(label, value));
        select.value = region.max_body_size;
        panel.append(field("最大体型", select, input => { region.max_body_size = input.value; }));
    }
    if (layer === "stairs") {
        panel.append(element("p", "关联传送点", "field"));
        const list = element("div", undefined, "links");
        for (const link of linkedTransitions()) {
            const check = element("input");
            check.type = "checkbox";
            check.checked = region.transition_ids.includes(link.id);
            check.addEventListener("change", () => change(() => {
                region.transition_ids = check.checked ? [...region.transition_ids, link.id] : region.transition_ids.filter(id => id !== link.id);
            }));
            const row = element("label");
            row.append(check, element("span", link.id + " · " + link.from_map + " → " + link.to_map));
            list.append(row);
        }
        panel.append(list);
        if (!region.transition_ids.length) panel.append(element("p", "勾选传送点后，跨图通行也需要爬楼能力。", "hint"));
    }
    if (state.saving || state.loading) for (const control of panel.querySelectorAll("input, select, button")) control.disabled = true;
}

function render() {
    const editing = state.mode === "edit";
    const busy = state.saving || state.loading;
    const is3d = state.view === "3d" && !editing;
    const map = currentMap();
    const visibleItems = items();
    $("view-mode").setAttribute("aria-pressed", !editing);
    $("edit-mode").setAttribute("aria-pressed", editing);
    $("edit-mode").disabled = !map || state.loading || state.saving || !!state.scene?.annotation_error;
    $("view-mode").disabled = state.saving || state.loading;
    $("view-2d").setAttribute("aria-pressed", !is3d);
    $("view-3d").setAttribute("aria-pressed", is3d);
    $("view-switch").hidden = editing;
    $("editor").hidden = !editing;
    $("add-region").hidden = !editing;
    $("add-region").disabled = busy || !map || state.tool === "rectangle";
    $("save").disabled = !editing || busy || !dirty();
    $("save").textContent = state.saving ? "保存中…" : "保存标注";
    $("maps").disabled = !state.scene?.maps.length || state.loading || state.saving;
    $("packages").disabled = state.saving || !$("packages").options.length;
    $("undo").disabled = state.saving || !state.history.length;
    $("redo").disabled = state.saving || !state.redo.length;
    $("map-canvas").hidden = is3d;
    $("scene3d").hidden = !is3d;
    renderMapMessage();
    $("view-tools").hidden = !map;
    $("fit").disabled = !map || busy;
    $("zoom-in").disabled = $("zoom-out").disabled = $("fit").disabled;
    $("scale").hidden = !map || is3d;
    $("footer-tip").textContent = is3d ? "拖动旋转 · 右键平移 · 滚轮缩放" :
        editing ? "拖动空白或右键平移 · 滚轮缩放" : "拖动平移 · 滚轮缩放";
    $("region-count").textContent = visibleItems.length;
    $("region-list").replaceChildren(...visibleItems.map(item => {
        const { layer, index, region } = item;
        const row = element("div", undefined, "region-row");
        const select = button(undefined, () => openRegion(item), "region-name");
        select.classList.toggle("is-hidden-layer", !state.visible[layer]);
        select.setAttribute("aria-label", layers[layer].label + " " + region.id);
        select.title = region.id;
        select.setAttribute("aria-pressed", state.selection?.layer === layer && state.selection?.index === index);
        select.append(swatch(layer), element("span", region.id));
        row.append(select, iconButton("focus", "定位区域", region.id, () => focusRegion(item)));
        if (editing) row.append(
            iconButton("rename", "重命名区域", region.id, () => renameRegion(item)),
            iconButton("delete", "删除区域", region.id, () => deleteRegion(item)),
        );
        for (const control of row.children) control.disabled = busy;
        return row;
    }));
    if (!visibleItems.length) $("region-list").append(element("p", "当前子地图无标注", "empty"));
    let hint = "";
    if (editing && state.tool === "rectangle") hint = layers[state.draftLayer].label + " · 拖动绘制矩形 · Esc 取消";
    if (editing && state.tool === "ports") {
        hint = state.firstPort === null ? "点击边设置 A 口 · Esc 取消" : "点击不相邻的边设置 B 口 · Esc 取消";
    }
    if (editing && state.part) {
        const { kind, index } = state.part;
        hint = kind === "edge" ? "第 " + (index + 1) + " 条边 · 拖动可平移边" : "顶点 " + (index + 1) + " · 拖动可调整位置";
    }
    $("drawing-help").hidden = !hint;
    $("drawing-help").textContent = hint;
    $("map-canvas").classList.toggle("drawing", editing && !!state.tool);
    $("insert-vertex").disabled = !editing || busy || !canInsertVertex();
    $("delete-vertex").disabled = busy || !canDeleteVertex();
    renderDetails();
    canvas.redraw();
    if (is3d) updateScene();
}

function updateScene() {
    if (state.view !== "3d" || state.mode !== "view") return;
    scene3d?.update(state.regions, state.visible, state.selection, state.map, {
        transitions: state.showTransitions, relations: state.showRelations, cloud: state.showCloud,
    });
}

function loadMap(key) {
    resetDrawing();
    state.map = key;
    $("maps").value = key;
    state.selection = null;
    state.link = null;
    const map = currentMap();
    if (map) canvas.setMap(map, state.key + "/" + key, asset("image", key));
    else { canvas.clear(); showMapMessage("地图包内无可用子地图"); }
}

function diagnostics() {
    const warnings = state.scene?.warnings || [];
    $("diagnostics").hidden = !warnings.length;
    $("warning-list").replaceChildren(...warnings.map(warning => element("li", warning)));
}

async function openPackage(key) {
    const generation = ++state.generation;
    resetDrawing();
    state.loading = true;
    render();
    try {
        const scene = await api(asset("scene", undefined, key));
        if (generation !== state.generation) return;
        state.key = key;
        state.scene = scene;
        state.regions = scene.regions || blank();
        state.saved = structuredClone(state.regions);
        state.etag = scene.etag ?? null;
        state.history = [];
        state.redo = [];
        state.view = "2d";
        state.mode = "view";
        $("packages").value = key;
        $("maps").replaceChildren(...scene.maps.map(map => new Option(map.id, map.id)));
        loadMap(scene.maps[0]?.id || "");
        notice("");
        diagnostics();
    } catch (error) {
        if (generation === state.generation) { $("packages").value = state.key; notice(error.message); }
    } finally {
        if (generation === state.generation) { state.loading = false; render(); }
    }
}

async function save() {
    if (state.mode !== "edit" || state.saving || state.loading) return false;
    if (canvas.drag && canvas.drag.kind !== "pan") {
        notice("请先完成绘制或按 Esc 取消。");
        return false;
    }
    if (!dirty()) return true;
    state.saving = true;
    render();
    try {
        const result = await api("/api/regions", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Studio-Token": token },
            body: JSON.stringify({ package: state.key, etag: state.etag, regions: state.regions }),
        });
        state.regions = result.regions;
        state.saved = structuredClone(result.regions);
        state.etag = result.etag;
        notice("标注已保存", true);
        return true;
    } catch (error) {
        notice(error.message);
        return false;
    } finally {
        state.saving = false;
        render();
    }
}

function dialogChoice(dialog) {
    return new Promise(resolve => {
        const listeners = new AbortController();
        const finish = value => {
            listeners.abort();
            dialog.close();
            resolve(value);
        };
        dialog.addEventListener("submit", event => {
            event.preventDefault();
            finish(event.submitter.value);
        }, { signal: listeners.signal });
        dialog.addEventListener("cancel", event => {
            event.preventDefault();
            finish("stay");
        }, { signal: listeners.signal });
        dialog.showModal();
    });
}

async function leaveRectangle() {
    return state.tool !== "rectangle" || await dialogChoice($("unfinished")) === "discard";
}

async function leaveEdits() {
    if (!await leaveRectangle()) return false;
    if (!dirty()) return true;
    const value = await dialogChoice($("unsaved"));
    if (value === "save") return save();
    if (value !== "discard") return false;
    resetDrawing();
    state.regions = structuredClone(state.saved);
    state.history = [];
    state.redo = [];
    if (!currentRegion()) state.selection = null;
    notice("");
    return true;
}

let sceneRequest = 0;
async function show3d() {
    if (!state.scene?.maps.length) return;
    const request = ++sceneRequest;
    const generation = state.generation;
    $("view-3d").disabled = true;
    let setup = "加载 3D 模块";
    try {
        const { MapScene } = await import("./scene.js");
        if (request !== sceneRequest || generation !== state.generation || state.mode === "edit") return;
        setup = "初始化 WebGL";
        scene3d ??= new MapScene($("scene3d"), selectLink);
        setup = "加载 3D 地图";
        const key = state.key + ":" + generation;
        scene3d.open(state.scene, key, asset, text => {
            if (generation === state.generation) notice("点云加载失败。 " + text);
        });
        state.view = "3d";
        notice("");
        render();
        scene3d.resize();
    } catch (error) {
        state.view = "2d";
        notice(setup + "失败。 " + error.message);
        render();
    } finally {
        $("view-3d").disabled = false;
    }
}

$("packages").addEventListener("change", async event => {
    const key = event.target.value;
    event.target.value = state.key;
    if (await leaveEdits()) await openPackage(key);
});
$("maps").addEventListener("change", async event => {
    const key = event.target.value;
    event.target.value = state.map;
    if (!await leaveRectangle()) return;
    loadMap(key);
    if (state.view === "3d" && state.mode === "view") scene3d?.focus(state.map);
    render();
});
$("edit-mode").addEventListener("click", () => {
    state.mode = "edit";
    render();
});
$("view-mode").addEventListener("click", async () => {
    if (state.mode === "edit" && await leaveEdits()) {
        resetDrawing(); state.mode = "view"; render();
    }
});
$("view-2d").addEventListener("click", () => { sceneRequest++; state.view = "2d"; render(); });
$("view-3d").addEventListener("click", show3d);
$("fit").addEventListener("click", () => state.view === "3d" && state.mode === "view" ? scene3d?.fit() : canvas.fit());
for (const [id, factor] of [["zoom-in", 1.25], ["zoom-out", 0.8]]) {
    $(id).addEventListener("click", () => {
        if (state.view === "3d" && state.mode === "view") scene3d?.zoom(factor);
        else canvas.zoom(factor);
    });
}
$("save").addEventListener("click", save);
$("undo").addEventListener("click", () => history(state.history, state.redo));
$("redo").addEventListener("click", () => history(state.redo, state.history));
$("add-region").addEventListener("click", () => {
    const dialog = $("region-create");
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => {
        if (dialog.returnValue !== "draw") return;
        state.selection = null;
        state.link = null;
        setTool("rectangle", $("region-layer").value);
        $("map-canvas").focus({ preventScroll: true });
    }, { once: true });
    dialog.showModal();
});
$("delete-vertex").addEventListener("click", deleteVertex);
$("insert-vertex").addEventListener("click", insertVertex);
for (const control of document.querySelectorAll("[data-layer]")) control.addEventListener("change", () => {
    const { layer } = control.dataset;
    state.visible[layer] = control.checked;
    if (!control.checked && state.selection?.layer === layer) {
        resetDrawing();
        state.selection = null;
    }
    render();
});
$("show-transitions").addEventListener("change", event => { state.showTransitions = event.target.checked; canvas.redraw(); updateScene(); });
window.addEventListener("beforeunload", event => {
    if (dirty() || state.tool === "rectangle") event.preventDefault();
});
document.addEventListener("keydown", event => {
    if (state.mode !== "edit" || !(event.ctrlKey || event.metaKey) || event.altKey || document.querySelector("dialog[open]")) return;
    if (event.key.toLowerCase() === "s") { event.preventDefault(); save(); }
    if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
    if (event.key.toLowerCase() === "z") {
        event.preventDefault();
        if (event.shiftKey) history(state.redo, state.history);
        else history(state.history, state.redo);
    }
});

(async function start() {
    try {
        const listing = await api("/api/packages");
        $("packages").replaceChildren(...listing.packages.map(key => new Option(key, key)));
        if (listing.packages.length) await openPackage(listing.packages[0]);
        else { showMapMessage("未找到地图包。请将地图包放入地图目录，再重启 Map Studio。"); render(); }
    } catch (error) { notice(error.message); showMapMessage("地图目录加载失败"); }
})();

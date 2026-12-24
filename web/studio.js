import { button, dataTable, element, iconButton, numberControl, numberInput, propertySection, summary } from "./controls.js";
import { MapCanvas } from "./canvas.js";
import { displayName, layers, orientationDegrees, orientationFromDegrees, polygonError } from "./geometry.js";

const $ = id => document.getElementById(id);
const blank = () => ({ maps: {}, corridors: [], sizes: [], stairs: [] });
const labels = { small: "小型", medium: "中型", large: "大型" };
const state = {
    key: "", scene: null, map: "", regions: blank(), saved: blank(), etag: null,
    mode: "view", view: "2d", tool: null, selection: null, link: null,
    draftLayer: null, part: null, parkingSelection: null,
    visible: Object.fromEntries(Object.keys(layers).map(layer => [layer, true])),
    showTransitions: true, showCloud: true, showRelations: true,
    history: [], redo: [], loading: false, saving: false, generation: 0,
};
const token = document.querySelector('meta[name="studio-token"]').content;
let scene3d, shapeBefore, message = "", imageMessage = "";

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

function nextItemId(items, prefix) {
    const maximum = items.reduce((value, item) => {
        const suffix = BigInt(item.id.split("_").at(-1));
        return suffix > value ? suffix : value;
    }, 0n);
    return prefix + "_" + (maximum + 1n);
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
        parkingSelection: state.parkingSelection,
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
    selectParking: selection => { state.parkingSelection = selection; state.part = null; render(); },
    moveParking: (selection, point) => {
        const wait = currentRegion()?.parking?.find(wait => wait.id === selection.id);
        if (wait) wait.position = [point[0], point[1], wait.position[2]];
    },
    pickEntrance,
    pickParking: (point, orientation) => {
        const region = currentRegion();
        if (!region || region.parking.length >= 64) return;
        const parking = region.parking;
        const id = nextItemId(parking, "parking");
        change(() => {
            parking.push({ id, name: "", position: [point[0], point[1], currentMap().z], orientation, yaw_deg: orientationDegrees(orientation) });
            resetDrawing();
            state.parkingSelection = { id };
        });
    },
    deleteVertex,
    beginShape: () => { shapeBefore = snapshot(); },
    moveRegion: polygon => {
        if (currentRegion() && !state.saving) currentRegion().polygon = polygon;
    },
    endShape: () => {
        const region = currentRegion();
        if (shapeBefore && region && JSON.stringify(shapeBefore.regions) !== JSON.stringify(state.regions)) {
            const error = polygonError(region.polygon);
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
    coordinate: ([x, y]) => { $("cursor").textContent = "X " + x.toFixed(2) + " m　Y " + y.toFixed(2) + " m"; },
    scale: metersPerPixel => {
        const nominal = Math.pow(10, Math.floor(Math.log10(metersPerPixel * 80)));
        const width = [5, 2, 1].map(step => nominal * step).find(value => value / metersPerPixel <= 130) || nominal;
        $("scale").firstElementChild.textContent = width.toFixed(2) + " m";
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
    $("notice").textContent = warning ? "标注无效，无法编辑。 " + warning : message;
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

function change(action, preserveDetails = false) {
    if (state.mode !== "edit" || state.saving || state.loading) return;
    const previous = snapshot();
    action();
    if (JSON.stringify(previous.regions) !== JSON.stringify(state.regions)) remember(previous);
    render(preserveDetails);
}

function resetDrawing() {
    canvas.cancel(false);
    state.draftLayer = null;
    state.part = null;
    state.parkingSelection = null;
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
    state.parkingSelection = null;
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
        const region = { id: layer + "_" + number, name: "", map_id: id, polygon };
        if (layer === "corridors") Object.assign(region, { approach_distance_m: 0, entrances: [], parking: [] });
        if (layer === "sizes") region.max_body_size = "large";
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

function renameItem(item, kind) {
    const dialog = $("item-rename");
    const input = $("item-name");
    $("item-rename-title").textContent = "重命名" + kind;
    input.value = item.name || "";
    input.placeholder = item.id;
    input.setCustomValidity("");
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => {
        if (dialog.returnValue === "rename") change(() => { item.name = input.value.trim(); });
    }, { once: true });
    dialog.showModal();
    input.select();
}

function itemNameCell(item) {
    const cell = element("th");
    cell.scope = "row";
    cell.title = displayName(item) + " · ID：" + item.id;
    cell.append(element("span", displayName(item), "item-label"));
    return cell;
}

function itemActions(item, kind, remove) {
    const actions = element("div", undefined, "item-actions");
    actions.append(
        iconButton("rename", "重命名" + kind, displayName(item), () => renameItem(item, kind)),
        iconButton("delete", "删除" + kind, displayName(item), remove),
    );
    return actions;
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

function pickEntrance(index) {
    const region = currentRegion();
    if (!region || region.entrances.length >= 64 || region.entrances.length >= region.polygon.length) return;
    if (region.entrances.some(other => other.edge_index === index)) {
        notice("该边已配置通行口，请选择其他边。");
        return;
    }
    change(() => {
        region.entrances.push({ id: nextItemId(region.entrances, "entrances"), name: "", edge_index: index });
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
    const error = polygonError(polygon);
    if (error) { notice(error); return; }
    let reselect = false;
    change(() => {
        region.polygon = polygon;
        if (region.entrances) region.entrances = region.entrances.filter(entrance => {
            if (entrance.edge_index === index) { reselect = true; return false; }
            if (entrance.edge_index > index) entrance.edge_index++;
            return true;
        });
        state.part = { kind: "vertex", index: index + 1 };
    });
    $("map-canvas").focus({ preventScroll: true });
    if (reselect) notice("通行口所在边已拆分，请重新添加。");
}

function canDeleteVertex() {
    const region = currentRegion();
    return !state.tool && state.part?.kind === "vertex" &&
        region && region.polygon.length > 3;
}

function deleteVertex() {
    if (!canDeleteVertex() || canvas.drag) return;
    const region = currentRegion();
    const { index } = state.part;
    const previous = (index - 1 + region.polygon.length) % region.polygon.length;
    const polygon = region.polygon.slice();
    polygon.splice(index, 1);
    const error = polygonError(polygon);
    if (error) { notice(error); return; }
    let reselect = false;
    change(() => {
        region.polygon = polygon;
        if (region.entrances) {
            region.entrances = region.entrances.filter(entrance => {
                if ([index, previous].includes(entrance.edge_index)) { reselect = true; return false; }
                if (entrance.edge_index > index) entrance.edge_index--;
                return true;
            });
        }
        state.part = null;
    });
    if (reselect) notice("通行口所在边已改变，请重新添加。");
}

let fieldNumber = 0;
function field(label, input, changeValue) {
    const wrapper = element("div", undefined, "field");
    const caption = element("label", label);
    input.id = "property-" + ++fieldNumber;
    caption.htmlFor = input.id;
    wrapper.append(caption, input.type === "number" ? numberControl(input) : input);
    input.addEventListener("change", () => change(() => changeValue(input), true));
    return wrapper;
}

function swatch(layer) {
    return element("span", "", "swatch " + layers[layer].swatch);
}

function bindNumber(input, update) {
    input.addEventListener("change", () => {
        if (input.reportValidity()) change(() => update(input.valueAsNumber), true);
    });
    return input;
}

function renderEntrances(panel, region, editing) {
    const add = editing ? button("添加通行口", () => setTool("entrances")) : null;
    if (add) {
        add.disabled = region.entrances.length >= 64 || region.entrances.length >= region.polygon.length;
        add.setAttribute("aria-pressed", state.tool === "entrances");
        add.title = "点击地图上的一条边添加通行口";
    }
    const section = propertySection("通行口", add, region.entrances.length + " / 64");
    section.querySelector("h3").title = "2–64 个通行口，每条边最多一个";
    const { container, body } = dataTable("通行口管理", "entrance-table", [
        ["通行口", "item-id"], ["所在边"], ...(editing ? [["操作", "item-actions"]] : []),
    ]);
    for (const entrance of region.entrances) {
        const row = body.insertRow();
        row.dataset.entranceId = entrance.id;
        row.append(itemNameCell(entrance));
        row.insertCell().textContent = "第 " + (entrance.edge_index + 1) + " 条边";
        if (editing) row.insertCell().append(itemActions(entrance, "通行口", () => {
            resetDrawing();
            change(() => { region.entrances = region.entrances.filter(item => item.id !== entrance.id); });
        }));
    }
    section.append(container);
    if (!region.entrances.length) section.append(element("p", "暂无通行口", "empty"));
    panel.append(section);
}

function renderApproachDistance(panel, region, editing) {
    const distance = propertySection("暂停距离");
    distance.querySelector("h3").title = "仅在通行口提前暂停，其他边不扩展保护距离";
    if (editing) {
        const input = numberInput(region.approach_distance_m, "提前暂停距离（m）", { min: 0 });
        distance.append(field("距离（m）", input, value => {
            if (value.reportValidity()) region.approach_distance_m = value.valueAsNumber;
        }));
    } else distance.append(summary([["距离", region.approach_distance_m.toFixed(2) + " m"]]));
    panel.append(distance);
}

function renderParking(panel, region, editing) {
    const add = editing ? button("添加车位", () => setTool("parking")) : null;
    if (add) {
        add.setAttribute("aria-pressed", state.tool === "parking");
        add.title = "在地图上按下设置位置，拖动指定朝向";
    }
    const parking = propertySection("车位", add, region.parking.length + " / 64");
    parking.querySelector("h3").title = "4–64 个共享车位";
    if (add) add.disabled = region.parking.length >= 64;
    const { container, body } = dataTable("共享车位", "parking-table", [
        ["车位", "item-id"], ["X（m）", "coordinate"], ["Y（m）", "coordinate"], ["Yaw（°）", "yaw"], ...(editing ? [["操作", "item-actions"]] : []),
    ]);
    region.parking.forEach(point => {
        const row = body.insertRow();
        row.dataset.parkingId = point.id;
        row.append(itemNameCell(point));
        for (const [axis, label] of [[0, "X"], [1, "Y"]]) {
            const cell = row.insertCell();
            if (editing) cell.append(numberControl(bindNumber(numberInput(point.position[axis], displayName(point) + " " + label),
                value => { point.position[axis] = value; })));
            else cell.textContent = point.position[axis].toFixed(2);
        }
        const yawCell = row.insertCell();
        const degrees = orientationDegrees(point.orientation);
        if (editing) {
            yawCell.append(numberControl(bindNumber(numberInput(degrees, displayName(point) + " Yaw（°）", { angle: true }),
                value => { point.orientation = orientationFromDegrees(value); point.yaw_deg = value; })));
            row.insertCell().append(itemActions(point, "车位", () => change(() => {
                region.parking = region.parking.filter(item => item.id !== point.id);
                if (state.parkingSelection?.id === point.id) state.parkingSelection = null;
            })));
        } else yawCell.textContent = degrees.toFixed(2);
    });
    parking.append(container);
    if (!region.parking.length) parking.append(element("p", "暂无车位", "empty"));
    panel.append(parking);
}

function renderSizeProperties(panel, region, editing) {
    const section = propertySection("最大体型");
    section.querySelector("h3").title = "允许该体型及更小设备通行";
    if (editing) {
        const select = element("select");
        select.setAttribute("aria-label", "最大体型");
        for (const [value, label] of Object.entries(labels)) select.add(new Option(label, value));
        select.value = region.max_body_size;
        section.append(field("允许体型", select, input => { region.max_body_size = input.value; }));
    } else section.append(summary([["允许体型", labels[region.max_body_size]]]));
    panel.append(section);
}

function renderStairProperties(panel, region, editing) {
    const section = propertySection("传送点");
    section.querySelector("h3").title = "通过关联传送点须具备爬楼能力";
    if (editing) {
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
        section.append(list);
        if (!list.children.length) section.append(element("p", "暂无传送点", "empty"));
    } else section.append(summary([["已关联", region.transition_ids.join("、") || "无"]]));
    panel.append(section);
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
            ["类型", ({ stairs: "楼梯", passage: "通道" })[link.type] || link.type], ["起止地图", link.from_map + " → " + link.to_map],
            ["世界坐标", link.world.map(n => n.toFixed(2)).join(", ") + " m"],
            ["Yaw", (link.yaw * 180 / Math.PI).toFixed(2) + "°"], ["通行", link.bidirectional ? "双向" : "单向"],
        ]));
        return;
    }
    if (!region) {
        if (map) panel.append(summary([
            ["地图", map.id], ["图像尺寸", map.width + " × " + map.height + " px"],
            ["分辨率", map.resolution.toFixed(2) + " m/px"], ["高度", map.z.toFixed(2) + " m"],
            ["高度来源", map.z_source],
        ]));
        return;
    }
    const layer = state.selection.layer;
    const heading = element("p", undefined, "detail-title");
    heading.append(swatch(layer), element("span", layers[layer].label + " · " + displayName(region)));
    panel.append(heading);
    const editing = state.mode === "edit";
    if (layer === "corridors") {
        renderApproachDistance(panel, region, editing);
        renderEntrances(panel, region, editing);
        renderParking(panel, region, editing);
    }
    if (layer === "sizes") renderSizeProperties(panel, region, editing);
    if (layer === "stairs") renderStairProperties(panel, region, editing);
    if (state.saving || state.loading) for (const control of panel.querySelectorAll("input, select, button")) control.disabled = true;
}

function render(preserveDetails = false) {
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
        select.setAttribute("aria-label", layers[layer].label + " " + displayName(region));
        select.title = displayName(region) + " · ID：" + region.id;
        select.setAttribute("aria-pressed", state.selection?.layer === layer && state.selection?.index === index);
        select.append(swatch(layer), element("span", displayName(region)));
        row.append(select, iconButton("focus", "定位区域", displayName(region), () => focusRegion(item)));
        if (editing) row.append(
            iconButton("rename", "重命名区域", displayName(region), () => renameItem(region, "区域")),
            iconButton("delete", "删除区域", displayName(region), () => deleteRegion(item)),
        );
        for (const control of row.children) control.disabled = busy;
        return row;
    }));
    if (!visibleItems.length) $("region-list").append(element("p", "当前子地图暂无区域", "empty"));
    let hint = "";
    if (editing && state.tool === "rectangle") hint = layers[state.draftLayer].label + " · 拖动绘制矩形 · Esc 取消";
    if (editing && state.tool === "entrances") {
        hint = "点击边添加通行口 · Esc 取消";
    }
    if (editing && state.tool === "parking") hint = "按下定位 · 拖动定向 · 松开完成 · Esc 取消";
    if (editing && state.part) {
        const { kind, index } = state.part;
        hint = kind === "edge" ? "第 " + (index + 1) + " 条边 · 拖动可平移边" : "第 " + (index + 1) + " 个顶点 · 拖动可调整位置";
    }
    $("drawing-help").hidden = !hint;
    $("drawing-help").textContent = hint;
    $("map-canvas").classList.toggle("drawing", editing && !!state.tool);
    $("insert-vertex").disabled = !editing || busy || !canInsertVertex();
    $("delete-vertex").disabled = busy || !canDeleteVertex();
    if (preserveDetails !== true) renderDetails();
    canvas.draw();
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
    $("cursor").textContent = "X —　Y —";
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
    if ((canvas.drag && canvas.drag.kind !== "pan") || state.tool === "rectangle") {
        notice("请先完成绘制或按 Esc 取消。");
        return false;
    }
    for (const input of $("details").querySelectorAll("input, select")) {
        if (!input.reportValidity()) {
            notice("请修正属性值后再保存。");
            return false;
        }
    }
    if ($("details").contains(document.activeElement)) document.activeElement.blur();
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
    if (state.tool !== "rectangle") return true;
    if (await dialogChoice($("unfinished")) !== "discard") return false;
    resetDrawing();
    render();
    return true;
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
    let setup = "加载三维模块";
    try {
        const { MapScene } = await import("./scene.js");
        if (request !== sceneRequest || generation !== state.generation || state.mode === "edit") return;
        setup = "初始化 WebGL";
        scene3d ??= new MapScene($("scene3d"), selectLink);
        scene3d.setTheme();
        setup = "加载三维地图";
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
document.addEventListener("studio-theme-change", () => scene3d?.setTheme());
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
$("show-transitions").addEventListener("change", event => { state.showTransitions = event.target.checked; canvas.draw(); updateScene(); });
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

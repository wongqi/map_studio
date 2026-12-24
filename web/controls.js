export function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

export function button(text, action, className) {
    const node = element("button", text, className);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
}

const icons = {
    focus: "M12 3v4m0 10v4M3 12h4m10 0h4 M19 12a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z",
    rename: "m4 16-1 5 5-1L20.5 7.5a2.8 2.8 0 0 0-4-4L4 16Zm10.5-10.5 4 4",
    delete: "M3 6h18M5 6l1 15h12l1-15M9 6V3h6v3m-5 4v7m4-7v7",
};

export function iconButton(icon, label, id, action) {
    const control = button(undefined, action, "region-action " + icon);
    control.title = label + " " + id;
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

export function summary(rows) {
    const list = element("dl");
    for (const [name, value] of rows) list.append(element("dt", name), element("dd", value));
    return list;
}

export function propertySection(title, action = null, count = "") {
    const section = element("section", undefined, "property-section");
    const header = element("div", undefined, "property-header");
    const heading = element("h3", title);
    if (count) heading.append(element("span", count, "count"));
    header.append(heading);
    if (action) header.append(action);
    section.append(header);
    return section;
}

function stepNumber(input, direction) {
    if (input.disabled || !Number.isFinite(input.valueAsNumber)) return;
    const step = Number(input.dataset.step);
    const scaled = input.valueAsNumber / step;
    const rounded = Math.round(scaled);
    const current = Math.abs(scaled - rounded) < 1e-10 ? rounded : scaled;
    const next = (direction > 0 ? Math.floor(current) + 1 : Math.ceil(current) - 1) * step;
    input.value = Math.max(input.min === "" ? -Infinity : Number(input.min), next).toFixed(2);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
}

export function numberInput(value, label, { angle = false, min } = {}) {
    const input = element("input");
    Object.assign(input, { type: "number", required: true, step: "any", value: Number(value).toFixed(2) });
    input.dataset.step = angle ? "45" : "0.1";
    if (min !== undefined) input.min = min;
    input.setAttribute("aria-label", label);
    input.addEventListener("keydown", event => {
        if (!["ArrowUp", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        stepNumber(input, event.key === "ArrowUp" ? 1 : -1);
    });
    input.addEventListener("blur", () => {
        if (Number.isFinite(input.valueAsNumber)) input.value = input.valueAsNumber.toFixed(2);
    });
    return input;
}

export function numberControl(input) {
    const control = element("div", undefined, "number-control");
    control.addEventListener("wheel", event => {
        if (!event.deltaY || input.disabled) return;
        event.preventDefault();
        stepNumber(input, event.deltaY < 0 ? 1 : -1);
    }, { passive: false });
    const arrows = element("span", undefined, "number-arrows");
    for (const [direction, label, glyph] of [[1, "增大", "▴"], [-1, "减小", "▾"]]) {
        const arrow = button(glyph, () => stepNumber(input, direction));
        arrow.setAttribute("aria-label", label + " " + input.getAttribute("aria-label"));
        arrow.title = label;
        arrow.tabIndex = -1;
        arrows.append(arrow);
    }
    control.append(input, arrows);
    return control;
}

export function dataTable(label, className, columns) {
    const container = element("div", undefined, "table-scroll");
    const table = element("table", undefined, "property-table " + className);
    table.setAttribute("aria-label", label);
    const group = element("colgroup");
    const head = table.createTHead().insertRow();
    for (const [title, columnClass] of columns) {
        group.append(element("col", undefined, columnClass));
        const cell = element("th", title);
        cell.scope = "col";
        head.append(cell);
    }
    table.prepend(group);
    const body = table.createTBody();
    container.append(table);
    return { container, body };
}

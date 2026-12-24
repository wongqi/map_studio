import * as THREE from "./vendor/three.module.js";
import { OrbitControls } from "./vendor/OrbitControls.js";
import { layers, parkingShape } from "./geometry.js";

function dispose(group) {
    group.traverse(object => {
        object.geometry?.dispose();
        object.material?.map?.dispose();
        object.material?.dispose();
    });
    group.clear();
}

function line(points, color, dashed = false) {
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    const material = dashed
        ? new THREE.LineDashedMaterial({ color, dashSize: .22, gapSize: .13 })
        : new THREE.LineBasicMaterial({ color });
    const object = new THREE.Line(geometry, material);
    if (dashed) object.computeLineDistances();
    return object;
}

export class MapScene {
    constructor(host, selectLink) {
        this.host = host;
        this.renderer = new THREE.WebGLRenderer({ antialias: true });
        this.renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
        host.append(this.renderer.domElement);
        this.scene = new THREE.Scene();
        this.camera = new THREE.PerspectiveCamera(42, 1, .05, 10000);
        this.camera.up.set(0, 0, 1);
        this.controls = new OrbitControls(this.camera, this.renderer.domElement);
        this.controls.minDistance = this.camera.near * 2;
        this.controls.maxPolarAngle = Math.PI * .496;
        this.controls.addEventListener("change", () => this.render());
        this.surfaces = new THREE.Group();
        this.overlays = new THREE.Group();
        this.relationships = new THREE.Group();
        this.portals = new THREE.Group();
        this.cloud = new THREE.Group();
        this.scene.add(this.surfaces, this.overlays, this.relationships, this.portals, this.cloud);
        const ray = new THREE.Raycaster();
        let start;
        this.renderer.domElement.addEventListener("pointerdown", event => { start = [event.clientX, event.clientY]; });
        this.renderer.domElement.addEventListener("pointerup", event => {
            if (!start || Math.hypot(event.clientX - start[0], event.clientY - start[1]) > 5 || !this.portals.visible) return;
            const box = host.getBoundingClientRect();
            ray.setFromCamera(new THREE.Vector2(
                (event.clientX - box.left) / box.width * 2 - 1, 1 - (event.clientY - box.top) / box.height * 2,
            ), this.camera);
            const hit = ray.intersectObjects(this.portals.children, false)[0];
            if (hit) selectLink(hit.object.userData.link);
        });
        new ResizeObserver(() => this.resize()).observe(host);
        this.setTheme();
    }

    setTheme() {
        const style = getComputedStyle(document.documentElement);
        this.scene.background = new THREE.Color(style.getPropertyValue("--scene-background").trim());
        this.relationships.children.forEach(object => object.material.color.set(style.getPropertyValue("--scene-lines").trim()));
        this.cloud.children.forEach(object => object.material.color.set(style.getPropertyValue("--scene-cloud").trim()));
        this.render();
    }

    resize() {
        const { clientWidth: width, clientHeight: height } = this.host;
        if (!width || !height) return;
        this.camera.aspect = width / height;
        this.camera.updateProjectionMatrix();
        this.renderer.setSize(width, height);
        this.render();
    }

    render() {
        if (!this.host.hidden && this.host.clientWidth) this.renderer.render(this.scene, this.camera);
    }

    open(scene, key, asset, onCloudError) {
        if (this.key === key) return;
        this.key = key;
        for (const group of [this.surfaces, this.relationships, this.portals, this.cloud, this.overlays]) dispose(group);
        this.maps = new Map(scene.maps.map(map => [map.id, map]));
        const textures = new THREE.TextureLoader();
        for (const map of this.maps.values()) {
            const width = map.width * map.resolution, height = map.height * map.resolution;
            const texture = textures.load(asset("image", map.id), loaded => {
                if (this.key !== key) loaded.dispose();
                else this.render();
            });
            texture.colorSpace = THREE.SRGBColorSpace;
            texture.magFilter = THREE.NearestFilter;
            const [ox, oy, yaw] = map.origin;
            const c = Math.cos(yaw), s = Math.sin(yaw);
            const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, height),
                new THREE.MeshBasicMaterial({ map: texture, side: THREE.DoubleSide, alphaTest: .5, alphaToCoverage: true }));
            mesh.position.set(map.offset[0] + ox + (width * c - height * s) / 2,
                map.offset[1] + oy + (width * s + height * c) / 2, map.z);
            mesh.rotation.z = yaw;
            this.surfaces.add(mesh);
        }
        for (const { from_map: from, to_map: to } of scene.relations) {
            if (!this.maps.has(from) || !this.maps.has(to)) continue;
            const a = this.maps.get(from), b = this.maps.get(to);
            this.relationships.add(line([
                new THREE.Vector3(...a.offset, a.z + .12), new THREE.Vector3(...b.offset, b.z + .12),
            ], "#4b6797", true));
        }
        for (const link of scene.transitions) {
            const mark = new THREE.Mesh(new THREE.OctahedronGeometry(.24), new THREE.MeshBasicMaterial({ color: "#087c70" }));
            mark.position.set(...link.world);
            const from = this.maps.get(link.from_map), to = this.maps.get(link.to_map);
            mark.position.z = Math.max(mark.position.z, from.z, to.z) + .25;
            mark.userData.link = link;
            this.portals.add(mark);
        }
        this.setTheme();
        this.fit();
        if (scene.pointcloud) {
            fetch(asset("pointcloud")).then(async response => {
                if (!response.ok) throw Error((await response.json()).error);
                return response.arrayBuffer();
            }).then(buffer => {
                if (this.key !== key || !buffer.byteLength) return;
                const geometry = new THREE.BufferGeometry();
                geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(buffer), 3));
                this.cloud.add(new THREE.Points(geometry, new THREE.PointsMaterial({
                    color: "#526d8b", size: .045, transparent: true, opacity: .68,
                })));
                this.setTheme();
            }).catch(error => { if (this.key === key) onCloudError(error.message); });
        }
    }

    fit() {
        if (!this.surfaces.children.length) return;
        this.focusBox(new THREE.Box3().setFromObject(this.surfaces));
    }

    zoom(factor) {
        const offset = this.camera.position.clone().sub(this.controls.target);
        this.camera.position.copy(this.controls.target).addScaledVector(offset, 1 / factor);
        this.controls.update();
    }

    focus(mapId) {
        const mesh = this.surfaces.children[[...this.maps.keys()].indexOf(mapId)];
        if (mesh) this.focusBox(new THREE.Box3().setFromObject(mesh));
    }

    focusRegion(region) {
        const map = this.maps.get(region.map_id);
        if (!map) return;
        const points = region.polygon.map(([x, y]) => new THREE.Vector3(x + map.offset[0], y + map.offset[1], map.z));
        this.focusBox(new THREE.Box3().setFromPoints(points));
    }

    focusBox(box) {
        const center = box.getCenter(new THREE.Vector3());
        const size = box.getSize(new THREE.Vector3()).length() || 10;
        this.controls.target.copy(center);
        this.camera.position.copy(center).add(new THREE.Vector3(size * .4, -size * .55, size * .85));
        this.controls.update();
        this.render();
    }

    update(regions, visible, selection, currentMap, toggles) {
        dispose(this.overlays);
        this.portals.visible = toggles.transitions;
        this.relationships.visible = toggles.relations;
        this.cloud.visible = toggles.cloud;
        for (const [layer, style] of Object.entries(layers)) {
            if (!visible[layer]) continue;
            (regions[layer] || []).forEach((region, index) => {
                const map = this.maps.get(region.map_id);
                if (!map) return;
                const selected = selection?.layer === layer && selection.index === index && map.id === currentMap;
                const z = map.z + .018 + .012 * Object.keys(layers).indexOf(layer);
                const points = region.polygon.map(([x, y]) => new THREE.Vector2(x + map.offset[0], y + map.offset[1]));
                const shape = new THREE.Shape(points);
                const mesh = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({
                    color: style.color, side: THREE.DoubleSide, transparent: true, opacity: selected ? .45 : .22, depthWrite: false,
                }));
                mesh.position.z = z;
                this.overlays.add(mesh);
                const vertices = points.map(p => new THREE.Vector3(p.x, p.y, z + .005));
                this.overlays.add(line([...vertices, vertices[0]], style.color));
                for (const waiting of region.parking || []) {
                    const shape = parkingShape(waiting);
                    const points = shape.outline.map(([x, y]) => new THREE.Vector2(x + map.offset[0], y + map.offset[1]));
                    const mark = new THREE.Mesh(new THREE.ShapeGeometry(new THREE.Shape(points)),
                        new THREE.MeshBasicMaterial({ color: "#087f8c", side: THREE.DoubleSide, transparent: true, opacity: .12, depthWrite: false }));
                    mark.position.z = map.z + .06;
                    this.overlays.add(mark);
                    const path = points => points.map(([x, y]) => new THREE.Vector3(x + map.offset[0], y + map.offset[1], map.z + .065));
                    this.overlays.add(line(path([...shape.outline, shape.outline[0]]), "#087f8c"));
                    this.overlays.add(line(path(shape.arrow), "#087f8c"));
                    this.overlays.add(line(path(shape.head), "#087f8c"));
                }
                for (const [i, { edge_index: edge }] of (region.entrances || []).entries()) {
                    if (!vertices[edge]) continue;
                    this.overlays.add(line([vertices[edge], vertices[(edge + 1) % vertices.length]],
                        i % 2 === 0 ? "#087c70" : "#c34168"));
                }
            });
        }
        this.render();
    }
}

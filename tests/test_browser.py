"""Optional Chromium check. Set STUDIO_VCHMSIH to include the field map."""

import hashlib
import io
import json
import math
import os
import shutil
import threading

import pytest
from PIL import Image, ImageChops
from test_studio import fixture_map, regions

from map_studio.maps import MapPackage
from map_studio.server import StudioServer, Workspace

playwright = pytest.importorskip("playwright.sync_api")


def hashes(root):
    return {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in root.iterdir() if file.is_file()}


def wait_fit(page):
    page.wait_for_function('!document.getElementById("map-empty").textContent')
    page.wait_for_function(
        'document.querySelector("#scale span").textContent.endsWith(" m")')


def screen(page, u, v, width=100, height=100):
    box = page.locator("#map-canvas").bounding_box()
    scale = min((box["width"] - 30) / width, (box["height"] - 30) / height)
    return box["x"] + box["width"] / 2 + (u - width / 2) * scale, box["y"] + box["height"] / 2 + (
        v - height / 2
    ) * scale


def drag_box(page, a, b):
    page.mouse.move(*a)
    page.mouse.down()
    page.mouse.move(*b, steps=5)
    page.mouse.up()


def add_region(page, layer):
    page.get_by_role("button", name="新增区域", exact=True).click()
    page.locator("#region-layer").select_option(layer)
    page.locator("#region-create").get_by_role("button",
                                               name="确定", exact=True).click()
    playwright.expect(page.locator("#drawing-help")).to_contain_text("拖动绘制矩形")


def switch_maps(page, *map_ids):
    for map_id in map_ids:
        page.locator("#maps").select_option(map_id)
        playwright.expect(page.locator("#map-canvas")
                          ).to_have_attribute("aria-label", f"二维地图 · {map_id}")
        wait_fit(page)


def test_chromium_view_edit_and_reopen(tmp_path):
    root = tmp_path / "标注样例"
    fixture_map(root)
    fixture_map(root, "map_001")
    fixture_map(root, "map_002")
    (root / "map_relations.csv").write_text(
        "from_map,to_map,dx,dy\nROOT,map_000,0,0\nmap_000,map_001,1,1\nmap_000,map_002,25,0\n"
    )
    (root / "transition_points.csv").write_text(
        "transition_id,from_map,to_map,world_x,world_y,world_z,world_yaw_rad,bidirectional,type\n"
        "tp,map_000,map_001,2,2,1,0,true,stairs\n"
        "tp_extra,map_000,map_002,26,2,0,0,true,passage\n"
    )
    (root / "map_regions.json").write_text(
        json.dumps(regions(MapPackage(root).grids["map_000"])))
    field_map = os.environ.get("STUDIO_VCHMSIH")
    actual = tmp_path / "VchMSIH"
    if field_map:
        shutil.copytree(field_map, actual)
    before = hashes(root)
    errors = []
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None,
            args=["--enable-unsafe-swiftshader"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            page.goto(url)
            if field_map:
                page.locator("#packages").select_option("VchMSIH")
                playwright.expect(page.locator(
                    "#map-canvas")).to_have_attribute("aria-label", "二维地图 · map_000")
                wait_fit(page)
                annotations = actual / "map_regions.json"
                initial = json.loads(annotations.read_text()
                                     ) if annotations.is_file() else {}
                initial_sizes = len(initial.get("sizes", []))
                switch_maps(page, "map_001", "map_002")
                actual_before = hashes(actual)
                with page.expect_response(lambda response: "/api/pointcloud?" in response.url) as pointcloud:
                    page.get_by_role("button", name="三维场景").click()
                page.wait_for_function(
                    'document.querySelector("#scene3d canvas") && !document.getElementById("scene3d").hidden'
                )
                assert len(pointcloud.value.body()) > 0
                page.get_by_label("PGO 点云").uncheck()
                page.get_by_label("地图关系").uncheck()
                page.wait_for_load_state("networkidle")
                before_zoom = page.locator("#scene3d").screenshot()
                image = Image.open(io.BytesIO(before_zoom)).convert("RGB")
                r, g, b = image.split()
                black = sum(ImageChops.lighter(ImageChops.lighter(r, g), b).histogram()[:25]) / (
                    image.width * image.height
                )
                assert 0 < black < 0.12
                page.get_by_role("button", name="放大").click()
                assert page.locator("#scene3d").screenshot() != before_zoom
                page.get_by_role("button", name="缩小").click()
                page.get_by_role("button", name="适应视野").click()
                switch_maps(page, "map_000", "map_001", "map_002", "map_000")
                page.get_by_role("button", name="二维平面").click()
                assert hashes(actual) == actual_before
                page.get_by_role("button", name="编辑", exact=True).click()
                page.get_by_role("button", name="适应视野").click()
                add_region(page, "sizes")
                drag_box(page, screen(page, 210, 120, 388, 698),
                         screen(page, 245, 185, 388, 698))
                assert page.get_by_label(
                    "最大体型", exact=True).input_value() == "large"
                add_region(page, "sizes")
                drag_box(page, screen(page, 210, 210, 388, 698),
                         screen(page, 242, 250, 388, 698))
                add_region(page, "stairs")
                drag_box(page, screen(page, 258, 200, 388, 698),
                         screen(page, 280, 228, 388, 698))
                stair_name = page.locator(
                    "#region-list .region-name[aria-pressed=true]").get_attribute("aria-label")
                stair_id = stair_name.removeprefix("楼梯 ")
                link = page.get_by_label("tp_1", exact=False)
                if link.is_checked():
                    link.uncheck()
                else:
                    link.check()
                expected_link = link.is_checked()
                page.get_by_role("button", name="保存标注").click()
                page.get_by_text("标注已保存", exact=True).wait_for()
                file = json.loads((actual / "map_regions.json").read_text())
                assert len(file["sizes"]) == initial_sizes + 2
                assert (
                    "tp_1" in next(r for r in file["stairs"] if r["id"] == stair_id)[
                        "transition_ids"]
                ) == expected_link
                assert {k: v for k, v in hashes(actual).items() if k != "map_regions.json"} == {
                    k: v for k, v in actual_before.items() if k != "map_regions.json"
                }
                if screenshot := os.environ.get("STUDIO_SCREENSHOT"):
                    page.screenshot(path=screenshot)
                page.reload()
                page.get_by_role("button", name=stair_name, exact=True).click()
                assert page.get_by_role(
                    "heading", name="传送点", exact=True).is_visible()
                assert page.locator("#details dd").last.inner_text() == (
                    "tp_1" if expected_link else "无")
            page.locator("#packages").select_option(root.name)
            switch_maps(page, "map_001", "map_002", "map_001", "map_000")
            page.get_by_role("button", name="楼梯 stairs", exact=True).wait_for()
            wait_fit(page)
            assert page.locator(".region-name").count() == 3
            save = page.get_by_role("button", name="保存标注")
            assert save.is_visible() and save.is_disabled()
            assert page.locator(".statusbar").count() == 0
            assert page.locator(".map-toolbar").count() == 0
            playwright.expect(page.locator(
                "#view-tools button")).to_have_count(5)
            save_position = save.bounding_box()
            page.get_by_label("显示窄路").uncheck()
            assert "is-hidden-layer" in page.get_by_role(
                "button", name="窄路 lane", exact=True).get_attribute("class")
            page.get_by_label("显示窄路").check()
            assert hashes(root) == before
            page.get_by_role("button", name="三维场景").click()
            page.wait_for_function(
                'document.querySelector("#scene3d canvas") && !document.getElementById("scene3d").hidden'
            )
            page.get_by_role("button", name="二维平面").click()

            page.get_by_role("button", name="编辑", exact=True).click()
            assert save.bounding_box() == save_position
            insert_vertex = page.get_by_role("button", name="插入顶点", exact=True)
            remove_vertex = page.get_by_role("button", name="删除顶点", exact=True)
            assert insert_vertex.is_disabled() and remove_vertex.is_disabled()
            add_region(page, "sizes")
            page.locator("#maps").select_option("map_001")
            page.locator("#unfinished").get_by_role(
                "button", name="取消", exact=True).click()
            playwright.expect(page.locator("#unfinished")).to_be_hidden()
            playwright.expect(page.locator("#maps")).to_have_value("map_000")
            page.locator("#maps").select_option("map_001")
            page.locator("#unfinished").get_by_role(
                "button", name="确定", exact=True).click()
            playwright.expect(page.locator("#maps")).to_have_value("map_001")
            switch_maps(page, "map_000")
            assert insert_vertex.is_disabled() and remove_vertex.is_disabled()
            page.get_by_role("button", name="体型 compact", exact=True).click()
            page.mouse.move(*screen(page, 20, 70))
            playwright.expect(page.locator("#map-canvas")
                              ).to_have_css("cursor", "nwse-resize")
            page.get_by_role("button", name="定位区域 lane", exact=True).click()
            assert page.get_by_role("button", name="窄路 lane", exact=True).get_attribute(
                "aria-pressed") == "true"
            page.get_by_role("button", name="适应视野").click()
            marker = screen(page, 8, 58)
            page.mouse.move(*marker)
            cursor = page.locator("#cursor").inner_text()
            drag_box(page, marker, (marker[0] + 50, marker[1] + 30))
            page.mouse.move(*marker)
            assert page.locator("#cursor").inner_text() != cursor
            assert page.get_by_role("button", name="窄路 lane", exact=True).get_attribute(
                "aria-pressed") == "true"
            page.get_by_role("button", name="适应视野").click()
            add_region(page, "corridors")
            page.mouse.move(*marker)
            page.mouse.down(button="right")
            page.mouse.move(marker[0] + 60, marker[1] + 40)
            page.mouse.up(button="right")
            page.mouse.move(*marker)
            assert page.locator("#cursor").inner_text() != cursor
            page.mouse.wheel(0, -200)
            page.get_by_role("button", name="适应视野").click()
            drag_box(page, screen(page, 40, 42), screen(page, 61, 66))
            assert page.get_by_label(
                "提前暂停距离（m）", exact=True).input_value() == "0.00"

            def add_entrance(point):
                page.get_by_role("button", name="添加通行口", exact=True).click()
                page.mouse.click(*screen(page, *point))

            entrance_edges = page.locator(
                ".entrance-table tbody tr td:first-of-type")
            add_entrance((52, 42))
            add_entrance((52, 66))
            playwright.expect(entrance_edges).to_have_text(
                ["第 1 条边", "第 3 条边"])
            assert page.get_by_role(
                "button", name="添加通行口", exact=True).is_enabled()
            assert page.get_by_role(
                "button", name="重选", exact=True).count() == 0
            page.get_by_role(
                "button", name="删除通行口 entrances_1", exact=True).click()
            page.get_by_role("button", name="添加通行口", exact=True).click()
            page.mouse.click(*screen(page, 61, 54))
            playwright.expect(entrance_edges).to_have_text(
                ["第 3 条边", "第 2 条边"])
            page.get_by_role("button", name="添加通行口", exact=True).click()
            page.mouse.click(*screen(page, 61, 54))
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("已配置通行口")
            page.locator("#map-canvas").press("Escape")
            page.get_by_role(
                "button", name="删除通行口 entrances_3", exact=True).click()
            playwright.expect(entrance_edges).to_have_text(["第 3 条边"])
            page.get_by_role("button", name="添加通行口", exact=True).click()
            page.locator("#map-canvas").press("Escape")
            playwright.expect(page.locator("#drawing-help")).to_be_hidden()
            add_entrance((52, 42))
            playwright.expect(entrance_edges).to_have_text(
                ["第 3 条边", "第 1 条边"])
            assert page.locator(
                '[data-entrance-id="entrances_3"]').count() == 1
            page.get_by_role("button", name="撤销").click()
            playwright.expect(entrance_edges).to_have_text(["第 3 条边"])
            page.get_by_role("button", name="重做").click()
            playwright.expect(entrance_edges).to_have_text(
                ["第 3 条边", "第 1 条边"])
            canvas = page.locator("#map-canvas")
            for point, icon in [
                ((40, 42), "nwse-resize"),
                ((52, 42), "ns-resize"),
                ((61, 54), "ew-resize"),
                ((52, 54), "move"),
            ]:
                page.mouse.move(*screen(page, *point))
                playwright.expect(canvas).to_have_css("cursor", icon)
            page.mouse.click(*marker)
            assert insert_vertex.is_disabled()
            page.mouse.click(*screen(page, 52, 54))
            playwright.expect(page.get_by_role("button", name="窄路 corridors_1", exact=True)).to_have_attribute(
                "aria-pressed", "true"
            )
            page.mouse.click(*screen(page, 40, 42))
            assert remove_vertex.is_enabled() and insert_vertex.is_disabled()
            page.mouse.click(*screen(page, 52, 42))
            insert_vertex.click()
            assert page.get_by_role(
                "button", name="添加通行口", exact=True).is_enabled()
            assert page.locator(".entrance-table tbody tr").count() == 1
            save.click()
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("至少2个通行口")
            assert hashes(root) == before
            page.get_by_role("button", name="撤销").click()
            playwright.expect(entrance_edges).to_have_text(
                ["第 3 条边", "第 1 条边"])

            add_region(page, "stairs")
            drag_box(page, screen(page, 51, 20), screen(page, 71, 32))
            drag_box(page, screen(page, 61, 20), screen(page, 64, 18))
            playwright.expect(page.locator("#drawing-help")
                              ).to_contain_text("第 1 条边")
            drag_box(page, screen(page, 61, 25), screen(page, 64, 27))
            page.mouse.click(*screen(page, 68, 20))
            insert_vertex.click()
            assert remove_vertex.is_enabled()
            page.locator("#map-canvas").press("Delete")
            assert remove_vertex.is_disabled()
            page.mouse.click(*screen(page, 68, 20))
            insert_vertex.click()
            drag_box(page, screen(page, 64, 20), screen(page, 64, 23))
            drag_box(page, screen(page, 64, 23), screen(page, 64, 38))
            playwright.expect(page.locator("#notice")).to_contain_text("自交")
            drag_box(page, screen(page, 54, 20), screen(page, 54.5, 18))
            page.keyboard.down("Shift")
            drag_box(page, screen(page, 74, 34), screen(page, 74.5, 36))
            page.keyboard.up("Shift")
            page.get_by_role("button", name="重命名区域 stairs_1",
                             exact=True).click()
            page.get_by_label("名称", exact=True).fill("stairs_east")
            page.locator("#item-rename").get_by_role("button",
                                                     name="确定", exact=True).click()
            page.get_by_role("button", name="楼梯 stairs_east",
                             exact=True).wait_for()
            page.get_by_role("button", name="删除区域 stairs", exact=True).click()
            assert page.get_by_role(
                "button", name="楼梯 stairs", exact=True).count() == 0
            page.get_by_role("button", name="撤销").click()
            page.get_by_role("button", name="楼梯 stairs_east",
                             exact=True).click()
            page.get_by_label("tp · map_000 → map_001").check()
            page.get_by_role("button", name="撤销").click()
            assert not page.get_by_label("tp · map_000 → map_001").is_checked()
            page.get_by_role("button", name="重做").click()
            assert page.get_by_label("tp · map_000 → map_001").is_checked()
            page.get_by_role("button", name="窄路 corridors_1",
                             exact=True).click()
            page.get_by_role("button", name="适应视野").click()
            for port, positions in [("A", [(44, 72), (56, 72)]), ("B", [(44, 36), (56, 36)])]:
                for u, v in positions:
                    page.get_by_role("button", name="添加车位", exact=True).click()
                    page.mouse.click(*screen(page, u, v))
            page.get_by_label("parking_1 Yaw（°）", exact=True).fill("90")
            page.get_by_label("parking_1 Yaw（°）", exact=True).press("Tab")
            page.get_by_role("button", name="楼梯 stairs_east",
                             exact=True).click()
            page.get_by_role("button", name="查看", exact=True).click()
            page.locator("#unsaved").get_by_role(
                "button", name="取消", exact=True).click()
            assert page.get_by_role("button", name="保存标注").is_visible()
            page.get_by_role("button", name="保存标注").click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            file = json.loads((root / "map_regions.json").read_text())
            assert "revision" not in file
            region = file["corridors"][-1]
            assert [e["edge_index"] for e in region["entrances"]] == [2, 0]
            assert len(region["parking"]) == 4
            expected_z = next(item["z"] for item in MapPackage(
                root).scene()["maps"] if item["id"] == "map_000")
            assert region["parking"][0]["position"][2] == expected_z
            assert region["parking"][0]["orientation"] == pytest.approx(
                [0, 0, 2**-0.5, 2**-0.5])
            assert file["corridors"][-1]["approach_distance_m"] == 0
            assert file["stairs"][-1]["id"] == "stairs_1"
            assert file["stairs"][-1]["name"] == "stairs_east"
            assert file["stairs"][-1]["transition_ids"] == ["tp"]
            polygon = file["stairs"][-1]["polygon"]
            assert len(polygon) == 5
            assert min(x for x, _ in polygon) == pytest.approx(5.4, abs=0.03)
            assert polygon[0] == pytest.approx([5.4, 8.2], abs=0.03)
            assert polygon[0][0] == pytest.approx(polygon[-1][0], abs=1e-8)
            assert polygon[1] == pytest.approx([6.4, 7.7], abs=0.03)
            assert polygon[3][0] - \
                polygon[2][0] == pytest.approx(0.05, abs=0.01)
            for width, height in [(1280, 720), (1040, 800), (900, 800), (820, 900), (720, 900), (600, 800), (390, 820)]:
                page.set_viewport_size({"width": width, "height": height})
                assert page.evaluate(
                    "document.documentElement.scrollWidth === innerWidth")
                if width > 520:
                    panel = page.locator(".inspector").bounding_box()
                    map_panel = page.locator(".map-panel").bounding_box()
                    assert panel["y"] == pytest.approx(map_panel["y"], abs=1)
                    assert panel["height"] == pytest.approx(
                        map_panel["height"], abs=1)
                    assert panel["y"] + panel["height"] == pytest.approx(
                        height - (14 if width > 820 else 8), abs=1)
                if width == 720 and (target := os.environ.get("STUDIO_NARROW_SCREENSHOT")):
                    page.screenshot(path=target)
            other = browser.new_page()
            other.goto(url)
            other.locator("#packages").select_option(root.name)
            other.get_by_role("button", name="楼梯 stairs_east",
                              exact=True).wait_for()
            assert other.locator(".region-name").count() == 5
            assert {k: v for k, v in hashes(root).items() if k != "map_regions.json"} == {
                k: v for k, v in before.items() if k != "map_regions.json"
            }
            assert not errors
        finally:
            browser.close()
            server.shutdown()
            thread.join(timeout=3)


def test_parking_edit_drag_delete_and_reopen(tmp_path):
    root = tmp_path / "车位样例"
    fixture_map(root)
    annotations = regions(MapPackage(root).grids["map_000"])
    annotations["stairs"] = []
    annotations["corridors"][0]["approach_distance_m"] = 0.123456
    annotations["corridors"][0]["parking"][0]["position"][2] = 3.75
    untouched = annotations["corridors"][0]["parking"][3]
    untouched["position"] = [1.876543, 3.567891, 2.123456]
    untouched["orientation"] = [0.5, -0.5, 0.5, -0.5]
    untouched["yaw_deg"] = -90
    (root / "map_regions.json").write_text(json.dumps(annotations))
    before = hashes(root)
    errors = []
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            page.get_by_role("button", name="适应视野").click()
            box = page.locator("#map-canvas").bounding_box()
            drag_box(page, screen(page, 12, 95), screen(page, 12, 96))
            assert page.locator("#map-canvas").bounding_box() == box
            playwright.expect(page.locator(".property-header h3")
                              ).to_contain_text(["暂停距离", "通行口", "车位"])
            assert page.get_by_role(
                "button", name="parking_1", exact=True).count() == 0
            distance = page.get_by_label("提前暂停距离（m）", exact=True)
            assert distance.input_value() == "0.12"
            distance.focus()
            distance.press("Tab")
            assert not page.get_by_role("button", name="保存标注").is_disabled()
            assert page.get_by_label("parking_1 Z", exact=True).count() == 0
            yaw = page.get_by_label("parking_1 Yaw（°）", exact=True)
            yaw.fill("37.25")
            yaw.press("Tab")
            assert yaw.input_value() == "37.25"
            assert yaw.evaluate("input => input.validity.valid")
            yaw.press("ArrowUp")
            assert yaw.input_value() == "45.00"
            yaw.press("ArrowDown")
            assert yaw.input_value() == "0.00"
            yaw.fill("37.25")
            yaw.hover()
            page.get_by_role(
                "button", name="增大 parking_1 Yaw（°）", exact=True).click()
            assert yaw.input_value() == "45.00"
            yaw.hover()
            page.get_by_role(
                "button", name="增大 parking_1 Yaw（°）", exact=True).click()
            assert yaw.input_value() == "90.00"
            yaw.hover()
            page.get_by_role(
                "button", name="减小 parking_1 Yaw（°）", exact=True).click()
            assert yaw.input_value() == "45.00"
            yaw.fill("90")
            page.get_by_label("parking_1 Yaw（°）", exact=True).press("Tab")
            page.get_by_role("button", name="添加车位", exact=True).click()
            page.mouse.move(*screen(page, 25, 94))
            page.mouse.down()
            page.mouse.move(*screen(page, 25, 84), steps=5)
            assert page.locator(
                ".parking-table tbody tr").count() == 4  # preview only
            page.mouse.up()
            assert page.get_by_label(
                "parking_5 X", exact=True).input_value() == "2.50"
            assert page.get_by_label(
                "parking_5 Y", exact=True).input_value() == "0.60"
            assert page.get_by_label(
                "parking_5 Yaw（°）", exact=True).input_value() == "90.00"
            assert page.get_by_role("button", name="添加车位", exact=True).get_attribute(
                "aria-pressed") == "false"
            page.mouse.click(*screen(page, 15, 85))
            assert page.locator(".parking-table tbody tr").count() == 5
            page.get_by_role("button", name="撤销", exact=True).click()
            assert page.locator(".parking-table tbody tr").count() == 4
            page.get_by_role("button", name="重做", exact=True).click()
            assert page.locator(".parking-table tbody tr").count() == 5
            page.get_by_role("button", name="添加车位", exact=True).click()
            page.mouse.move(*screen(page, 35, 94))
            page.mouse.down()
            page.mouse.move(*screen(page, 45, 94), steps=5)
            page.locator("#map-canvas").press("Escape")
            page.mouse.up()
            assert page.locator(".parking-table tbody tr").count() == 5
            page.get_by_role("button", name="添加车位", exact=True).click()
            page.mouse.click(*screen(page, 35, 94))
            assert page.get_by_label(
                "parking_6 Yaw（°）", exact=True).input_value() == "0.00"
            page.get_by_role("button", name="删除车位 parking_6",
                             exact=True).click()
            page.get_by_role("button", name="删除车位 parking_5",
                             exact=True).click()
            assert page.locator(".parking-table tbody tr").count() == 4
            page.get_by_role("button", name="保存标注", exact=True).click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            file = json.loads((root / "map_regions.json").read_text())
            assert file["corridors"][0]["approach_distance_m"] == 0.123456
            assert file["corridors"][0]["parking"][3] == untouched
            parking = file["corridors"][0]["parking"][0]
            assert parking["position"] == pytest.approx(
                [1.2, 0.4, 3.75], abs=0.01)
            assert parking["orientation"] == pytest.approx(
                [0, 0, 2**-0.5, 2**-0.5])
            assert {key: value for key, value in hashes(root).items() if key != "map_regions.json"} == {
                key: value for key, value in before.items() if key != "map_regions.json"
            }
            if target := os.environ.get("STUDIO_PARKING_SCREENSHOT"):
                page.get_by_role("button", name="适应视野").click()
                page.screenshot(path=target)
            page.reload()
            wait_fit(page)
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            assert page.get_by_label("parking_1 Z", exact=True).count() == 0
            assert page.get_by_label(
                "parking_1 Yaw（°）", exact=True).input_value() == "90.00"
            assert page.locator(".parking-table tbody tr").count() == 4
            assert not errors
        finally:
            browser.close()
            server.shutdown()


def test_invalid_annotation_shows_field_error_and_keeps_map_viewable(tmp_path):
    root = tmp_path / "字段校验"
    fixture_map(root)
    value = regions(MapPackage(root).grids["map_000"])
    value["corridors"][0]["ports"] = {}
    (root / "map_regions.json").write_text(json.dumps(value))
    before = hashes(root)
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        try:
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            notice = page.locator("#notice")
            playwright.expect(notice).to_contain_text(
                "窄路 · map_000 · lane：corridors[0]：无法识别字段 ports")
            assert "旧格式" not in notice.inner_text() and "新格式" not in notice.inner_text()
            assert page.get_by_role(
                "button", name="编辑", exact=True).is_disabled()
            assert page.get_by_role(
                "button", name="保存标注", exact=True).is_disabled()
            assert page.locator("#map-canvas").is_visible()
            assert hashes(root) == before
        finally:
            browser.close()
            server.shutdown()


def test_numeric_steps_parking_symbol_and_size_default(tmp_path):
    root = tmp_path / "数值与图形"
    fixture_map(root)
    annotations = regions(MapPackage(root).grids["map_000"])
    annotations["stairs"] = []
    (root / "map_regions.json").write_text(json.dumps(annotations))
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            value = page.get_by_label("parking_1 X", exact=True)
            yaw = page.get_by_label("parking_1 Yaw（°）", exact=True)
            distance = page.get_by_label("提前暂停距离（m）", exact=True)

            def adjust(control, method, direction, expected):
                if method == "button":
                    control.hover()
                    label = "增大" if direction > 0 else "减小"
                    page.get_by_role(
                        "button", name=label + " " + control.get_attribute("aria-label"), exact=True
                    ).click()
                elif method == "keyboard":
                    control.press("ArrowUp" if direction > 0 else "ArrowDown")
                else:
                    control.hover()
                    page.mouse.wheel(0, -100 if direction > 0 else 100)
                playwright.expect(control).to_have_value(expected)

            for method in ["button", "keyboard", "wheel"]:
                for initial, larger, smaller in [
                    ("0.05", "0.10", "0.00"),
                    ("1.19", "1.20", "1.10"),
                    ("-0.05", "0.00", "-0.10"),
                    ("-1.11", "-1.10", "-1.20"),
                    ("0.30", "0.40", "0.20"),
                ]:
                    value.fill(initial)
                    adjust(value, method, 1, larger)
                    value.fill(initial)
                    adjust(value, method, -1, smaller)
                value.fill("0.05")
                adjust(value, method, 1, "0.10")
                adjust(value, method, 1, "0.20")
                for initial, larger, smaller in [
                    ("5", "45.00", "0.00"),
                    ("37.25", "45.00", "0.00"),
                    ("-5", "0.00", "-45.00"),
                    ("45", "90.00", "0.00"),
                    ("-45", "0.00", "-90.00"),
                ]:
                    yaw.fill(initial)
                    adjust(yaw, method, 1, larger)
                    yaw.fill(initial)
                    adjust(yaw, method, -1, smaller)
                yaw.fill("5")
                adjust(yaw, method, 1, "45.00")
                adjust(yaw, method, 1, "90.00")
                distance.fill("0.05")
                adjust(distance, method, -1, "0.00")
                adjust(distance, method, -1, "0.00")
                adjust(distance, method, 1, "0.10")
            value.fill("1.20")
            value.press("Tab")
            distance.fill("0")
            distance.press("Tab")
            geometry = page.evaluate("""async () => {
                const {parkingShape, orientationFromDegrees} = await import('/static/geometry.js');
                return [0, 90, 37].map(degrees => parkingShape({position: [2, 3, 0], orientation: orientationFromDegrees(degrees)}));
            }""")
            for shape in geometry:
                a, b, c, d = shape["outline"]
                assert math.dist(a, b) == pytest.approx(1)
                assert math.dist(b, c) == pytest.approx(0.62)
                assert [(a[0] + c[0]) / 2, (a[1] + c[1]) /
                        2] == pytest.approx([2, 3])
            add_region(page, "sizes")
            drag_box(page, screen(page, 50, 50), screen(page, 70, 70))
            assert page.get_by_label(
                "最大体型", exact=True).input_value() == "large"
            page.get_by_role("button", name="保存标注", exact=True).click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            assert json.loads((root / "map_regions.json").read_text()
                              )["sizes"][-1]["max_body_size"] == "large"
        finally:
            browser.close()
            server.shutdown()


def test_nonconsecutive_ids_and_entrance_manager_reopen(tmp_path):
    root = tmp_path / "通行口管理"
    fixture_map(root)
    annotations = regions(MapPackage(root).grids["map_000"])
    annotations["stairs"] = []
    corridor = annotations["corridors"][0]
    corridor["entrances"][0]["id"] = "entrances_3"
    corridor["entrances"][1]["id"] = "entrances_4"
    for i, point in enumerate(corridor["parking"]):
        point["id"] = f"parking_{7 + i * 5}"
    (root / "map_regions.json").write_text(json.dumps(annotations))
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        errors = []
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            page.get_by_role("button", name="适应视野", exact=True).click()
            assert page.get_by_role(
                "button", name="添加通行口", exact=True).is_enabled()
            playwright.expect(page.locator(".entrance-table tbody th")
                              ).to_have_text(["entrances_3", "entrances_4"])
            playwright.expect(page.locator(".parking-table thead th")).to_contain_text(
                ["车位", "X（m）", "Y（m）", "Yaw（°）", "操作"]
            )
            assert page.get_by_label(
                "parking_7 Yaw（°）", exact=True).is_visible()
            for width, height in [(1440, 900), (1040, 800), (900, 800), (820, 900), (720, 900), (600, 800), (390, 820)]:
                page.set_viewport_size({"width": width, "height": height})
                for selector in [".entrance-table", ".parking-table"]:
                    table = page.locator(selector)
                    assert table.evaluate(
                        "table => table.parentElement.scrollWidth <= table.parentElement.clientWidth + 1"
                    )
                    for control in table.get_by_role("button").all():
                        box = control.bounding_box()
                        bounds = table.bounding_box()
                        assert box["x"] >= bounds["x"]
                        assert box["x"] + box["width"] <= bounds["x"] + \
                            bounds["width"] + 1
                if width > 520:
                    assert page.locator(".inspector").bounding_box()[
                        "width"] <= 360
                if width == 720 and (target := os.environ.get("STUDIO_COMPACT_SCREENSHOT")):
                    page.screenshot(path=target)
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_role("button", name="适应视野", exact=True).click()
            for identifier in ["entrances_3", "entrances_4"]:
                page.get_by_role(
                    "button", name=f"删除通行口 {identifier}", exact=True).click()
            assert page.locator(".entrance-table tbody tr").count() == 0
            page.get_by_role("button", name="保存标注", exact=True).click()
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("至少2个通行口")
            page.get_by_role("button", name="撤销", exact=True).click()
            playwright.expect(page.locator(
                ".entrance-table tbody th")).to_have_text(["entrances_4"])
            page.get_by_role("button", name="添加通行口", exact=True).click()
            page.mouse.click(*screen(page, 15, 90))
            playwright.expect(page.locator(".entrance-table tbody th")
                              ).to_have_text(["entrances_4", "entrances_5"])
            assert page.get_by_role(
                "button", name="添加通行口", exact=True).is_enabled()
            assert page.get_by_role("button", name="添加通行口", exact=True).get_attribute(
                "aria-pressed") == "false"
            page.get_by_role("button", name="添加通行口", exact=True).click()
            page.mouse.click(*screen(page, 20, 75))
            playwright.expect(page.locator(".entrance-table tbody th")).to_have_text(
                ["entrances_4", "entrances_5", "entrances_6"]
            )
            page.get_by_role("button", name="保存标注", exact=True).click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            saved = json.loads(
                (root / "map_regions.json").read_text())["corridors"][0]
            assert [e["id"] for e in saved["entrances"]] == [
                "entrances_4", "entrances_5", "entrances_6"]
            assert [p["id"] for p in saved["parking"]] == [
                "parking_7", "parking_12", "parking_17", "parking_22"]
            page.reload()
            wait_fit(page)
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            playwright.expect(page.locator(".entrance-table tbody th")).to_have_text(
                ["entrances_4", "entrances_5", "entrances_6"]
            )
            assert not errors
        finally:
            browser.close()
            server.shutdown()


def test_save_validation_draft_switch_and_large_identifiers(tmp_path):
    root = tmp_path / "保存边界"
    fixture_map(root)
    value = regions(MapPackage(root).grids["map_000"])
    value["stairs"] = []
    value["corridors"][0]["parking"][-1]["id"] = "parking_9007199254740993"
    path = root / "map_regions.json"
    path.write_text(json.dumps(value))
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        errors, saves = [], []
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda request: saves.append(
                request) if request.method == "POST" else None)
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="窄路 lane", exact=True).click()
            page.get_by_role("button", name="添加车位", exact=True).click()
            page.mouse.click(*screen(page, 45, 95))
            assert page.get_by_label(
                "parking_9007199254740994 X", exact=True).is_visible()
            page.get_by_role(
                "button", name="删除车位 parking_9007199254740994", exact=True).click()
            yaw = page.get_by_label("parking_1 Yaw（°）", exact=True)
            yaw.fill("90")
            yaw.press("Tab")
            distance = page.get_by_label("提前暂停距离（m）", exact=True)
            distance.fill("")
            distance.press("Control+s")
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("请修正属性值")
            assert not saves
            assert json.loads(path.read_text()) == value
            distance.fill("0.35")
            distance.press("Control+s")
            page.get_by_text("标注已保存", exact=True).wait_for()
            assert json.loads(path.read_text())[
                "corridors"][0]["approach_distance_m"] == 0.35
            before = path.read_bytes()
            page.get_by_label("parking_1 Yaw（°）", exact=True).fill("180")
            page.get_by_label("parking_1 Yaw（°）", exact=True).press("Tab")
            add_region(page, "sizes")
            page.locator("#map-canvas").press("Control+s")
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("请先完成绘制")
            assert path.read_bytes() == before
            page.get_by_role("button", name="查看", exact=True).click()
            page.locator("#unfinished").get_by_role(
                "button", name="确定", exact=True).click()
            page.locator("#unsaved").get_by_role(
                "button", name="保存", exact=True).click()
            playwright.expect(page.get_by_role("button", name="查看", exact=True)).to_have_attribute(
                "aria-pressed", "true"
            )
            saved = json.loads(path.read_text())
            assert len(saved["sizes"]) == 1
            assert saved["corridors"][0]["parking"][0]["orientation"] == pytest.approx([
                                                                                       0, 0, 1, 0], abs=1e-9)
            assert saved["corridors"][0]["parking"][-1]["id"] == "parking_9007199254740993"
            assert not errors
        finally:
            browser.close()
            server.shutdown()


def test_chinese_names_optional_yaw_and_stable_ids(tmp_path):
    root = tmp_path / "名称样例"
    fixture_map(root)
    value = regions(MapPackage(root).grids["map_000"])
    value["stairs"] = []
    region = value["corridors"][0]
    region["name"] = "东侧窄路"
    region["entrances"][0]["name"] = "东侧入口"
    for point in region["parking"]:
        point.pop("yaw_deg")
    (root / "map_regions.json").write_text(json.dumps(value, ensure_ascii=False))
    errors = []
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None)
        page = browser.new_page(viewport={"width": 1100, "height": 800})
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(f"http://127.0.0.1:{server.server_port}")
            wait_fit(page)
            page.get_by_role("button", name="窄路 东侧窄路", exact=True).click()
            assert page.get_by_role(
                "button", name="窄路 lane", exact=True).count() == 0
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="重命名区域 东侧窄路", exact=True).click()
            page.get_by_label("名称", exact=True).fill("中文区域名称")
            page.locator("#item-rename").get_by_role("button",
                                                     name="确定", exact=True).click()
            page.get_by_role("button", name="重命名通行口 东侧入口", exact=True).click()
            page.get_by_label("名称", exact=True).fill("左侧入口")
            page.locator("#item-rename").get_by_role("button",
                                                     name="确定", exact=True).click()
            page.get_by_role("button", name="重命名车位 parking_1",
                             exact=True).click()
            page.get_by_label("名称", exact=True).fill("一号车位")
            page.locator("#item-rename").get_by_role("button",
                                                     name="确定", exact=True).click()
            yaw = page.get_by_label("一号车位 Yaw（°）", exact=True)
            yaw.fill("45")
            yaw.press("Tab")
            page.get_by_role("button", name="保存标注", exact=True).click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            saved = json.loads(
                (root / "map_regions.json").read_text())["corridors"][0]
            assert saved["id"] == "lane" and saved["name"] == "中文区域名称"
            assert saved["entrances"][0]["id"] == "entrances_1" and saved["entrances"][0]["name"] == "左侧入口"
            assert saved["parking"][0]["id"] == "parking_1" and saved["parking"][0]["name"] == "一号车位"
            assert saved["parking"][0]["yaw_deg"] == 45
            assert saved["parking"][0]["orientation"] == pytest.approx(
                [0, 0, math.sin(math.pi / 8), math.cos(math.pi / 8)]
            )
            assert "yaw_deg" not in saved["parking"][1]
            page.reload()
            wait_fit(page)
            page.get_by_role("button", name="窄路 中文区域名称", exact=True).click()
            page.get_by_role("button", name="编辑", exact=True).click()
            page.get_by_role("button", name="重命名车位 一号车位", exact=True).click()
            page.get_by_label("名称", exact=True).fill("")
            page.locator("#item-rename").get_by_role("button",
                                                     name="确定", exact=True).click()
            page.get_by_role("button", name="重命名车位 parking_1",
                             exact=True).wait_for()
            assert not errors
            page.screenshot(
                path=str(tmp_path / "names_editor.png"), full_page=True)
        finally:
            browser.close()
            server.shutdown()


def test_unified_actions_dialogs_and_themes(tmp_path):
    root = tmp_path / "主题与布局"
    fixture_map(root)
    value = regions(MapPackage(root).grids["map_000"])
    value["stairs"] = []
    value["sizes"][0]["name"] = "corridors_1"
    region = value["corridors"][0]
    region["name"] = "东侧窄路"
    region["entrances"][0]["name"] = "东侧入口"
    region["parking"][0]["name"] = "东侧一号车位"
    (root / "map_regions.json").write_text(json.dumps(value, ensure_ascii=False))
    before = hashes(root)
    errors = []
    with StudioServer(Workspace(tmp_path, None, 150_000)) as server, playwright.sync_playwright() as runner:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = runner.chromium.launch(
            executable_path=os.environ.get("STUDIO_CHROMIUM") or None,
            args=["--enable-unsafe-swiftshader"],
        )
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        url = f"http://127.0.0.1:{server.server_port}"

        def dialog_order(selector, labels):
            dialog = page.locator(selector)
            buttons = dialog.locator(".dialog-actions button")
            playwright.expect(buttons).to_have_text(labels)
            boxes = [button.bounding_box() for button in buttons.all()]
            assert all(left["x"] < right["x"]
                       for left, right in zip(boxes, boxes[1:]))
            assert len({round(box["y"]) for box in boxes}) == 1

        def scene_has_background(color):
            canvas = page.locator("#scene3d canvas")
            image = Image.open(io.BytesIO(canvas.screenshot())).convert("RGB")
            return (
                sum(
                    count
                    for count, rgb in image.getcolors(image.width * image.height)
                    if max(abs(a - b) for a, b in zip(rgb, color)) <= 2
                )
                > image.width * image.height * 0.01
            )

        try:
            page.goto(url)
            wait_fit(page)
            playwright.expect(page.locator("html")).to_have_attribute(
                "data-theme", "light")
            page.get_by_role("button", name="切换为深色", exact=True).click()
            playwright.expect(page.locator("html")).to_have_attribute(
                "data-theme", "dark")
            page.reload()
            wait_fit(page)
            playwright.expect(page.locator("html")).to_have_attribute(
                "data-theme", "dark")
            assert page.locator("body").evaluate(
                "node => getComputedStyle(node).color") == "rgb(226, 233, 243)"
            page.get_by_role("button", name="三维场景", exact=True).click()
            page.wait_for_function(
                'document.querySelector("#scene3d canvas") && !document.getElementById("scene3d").hidden'
            )
            assert scene_has_background((20, 30, 43))
            page.get_by_role("button", name="切换为浅色", exact=True).click()
            assert scene_has_background((232, 239, 248))
            page.get_by_role("button", name="二维平面", exact=True).click()
            assert hashes(root) == before

            page.get_by_role("button", name="窄路 东侧窄路", exact=True).click()
            assert page.locator(".property-table .rename").count() == 0
            page.get_by_role("button", name="编辑", exact=True).click()
            for selector, item in [(".entrance-table", "东侧入口"), (".parking-table", "东侧一号车位")]:
                table = page.locator(selector)
                row = table.locator("tbody tr").first
                row.locator("th").click()
                assert not page.locator("#item-rename").is_visible()
                for control in [row.locator("button.rename"), row.locator("button.delete")]:
                    assert control.locator("svg").count() == 1
                row.locator("button.rename").click()
                dialog_order("#item-rename", ["确定", "取消"])
                assert page.locator("#item-rename p").count() == 0
                assert page.get_by_label(
                    "名称", exact=True).input_value() == item
                page.get_by_label("名称", exact=True).fill("取消的名称")
                page.locator("#item-rename").get_by_role("button",
                                                         name="取消", exact=True).click()
                playwright.expect(row.locator("th")).to_have_text(item)

            for theme in ["light", "dark"]:
                if theme == "dark":
                    page.get_by_role("button", name="切换为深色",
                                     exact=True).click()
                for width, height in [
                    (1440, 900),
                    (1040, 800),
                    (900, 800),
                    (820, 900),
                    (720, 900),
                    (600, 800),
                    (390, 820),
                ]:
                    page.set_viewport_size({"width": width, "height": height})
                    page.wait_for_function(
                        "document.documentElement.scrollWidth === innerWidth")
                    assert page.get_by_role(
                        "button", name="保存标注", exact=True).is_visible()
                    for selector in [".entrance-table", ".parking-table"]:
                        table = page.locator(selector)
                        assert table.evaluate(
                            "node => node.parentElement.scrollWidth <= node.parentElement.clientWidth + 1"
                        )
                        for button in table.locator(".item-actions button").all():
                            box, bounds = button.bounding_box(), table.bounding_box()
                            assert bounds["x"] <= box["x"]
                            assert box["x"] + box["width"] <= bounds["x"] + \
                                bounds["width"] + 1
                    assert (
                        page.locator(".parking-table col.item-actions").evaluate(
                            "node => getComputedStyle(node).display"
                        )
                        == "table-column"
                    )
                    columns = page.locator(".parking-table thead th").all()
                    assert columns[-1].bounding_box()["width"] <= 52
                    assert columns[0].bounding_box()["width"] >= 62
                    region_label = page.get_by_role(
                        "button", name="体型 corridors_1", exact=True).locator("span").last
                    assert region_label.evaluate(
                        "node => node.scrollWidth <= node.clientWidth")
                    if width > 820:
                        assert page.locator(".sidebar").bounding_box()[
                            "width"] <= 208
                    if width > 520:
                        assert page.locator(".inspector").bounding_box()[
                            "width"] <= 300
                    # Resting inputs fit -100.00; visible arrows reuse text space without widening the column.
                    for control in page.locator(".parking-table tbody tr").first.locator("input").all():
                        page.locator("#details .detail-title").click()
                        metrics = control.evaluate("""node => {
                            const style = getComputedStyle(node);
                            const context = document.createElement('canvas').getContext('2d');
                            context.font = style.fontSize + ' ' + style.fontFamily;
                            return {
                                text: context.measureText('-100.00').width,
                                available: node.getBoundingClientRect().width
                                    - parseFloat(style.borderLeftWidth) - parseFloat(style.borderRightWidth)
                                    - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
                                padding: parseFloat(style.paddingRight),
                                width: node.getBoundingClientRect().width,
                                arrows: getComputedStyle(node.parentElement.querySelector('.number-arrows')).opacity,
                            };
                        }""")
                        assert metrics["arrows"] == "0"
                        assert metrics["padding"] <= 3
                        assert metrics["available"] >= metrics["text"], json.dumps(
                            metrics)
                        control.hover()
                        control.focus()
                        active = control.evaluate("""node => ({
                            width: node.getBoundingClientRect().width,
                            padding: parseFloat(getComputedStyle(node).paddingRight),
                            arrows: getComputedStyle(node.parentElement.querySelector('.number-arrows')).opacity,
                        })""")
                        assert active["arrows"] == "1" and active["padding"] == 15
                        assert active["width"] == metrics["width"]
                    page.locator("#details .detail-title").click()
                    if width in [1440, 720, 390]:
                        page.screenshot(
                            path=str(tmp_path / f"studio_{theme}_{width}.png"), full_page=True)
                page.set_viewport_size({"width": 1440, "height": 900})

            assert page.get_by_role(
                "button", name="保存标注", exact=True).is_disabled()
            page.get_by_role("button", name="重命名区域 东侧窄路", exact=True).click()
            dialog_order("#item-rename", ["确定", "取消"])
            page.get_by_label("名称", exact=True).fill("区域新名称")
            page.get_by_label("名称", exact=True).press("Enter")
            page.get_by_role("button", name="查看", exact=True).click()
            dialog_order("#unsaved", ["保存", "不保存", "取消"])
            page.locator("#unsaved").get_by_role(
                "button", name="取消", exact=True).click()
            page.get_by_role("button", name="新增区域", exact=True).click()
            dialog_order("#region-create", ["确定", "取消"])
            page.locator("#region-create").get_by_role("button",
                                                       name="确定", exact=True).click()
            page.get_by_role("button", name="查看", exact=True).click()
            dialog_order("#unfinished", ["确定", "取消"])
            page.locator("#unfinished").get_by_role(
                "button", name="确定", exact=True).click()
            page.locator("#unsaved").get_by_role(
                "button", name="不保存", exact=True).click()
            playwright.expect(page.get_by_role(
                "button", name="窄路 东侧窄路", exact=True)).to_be_visible()
            assert hashes(root) == before

            blocked = browser.new_context()
            blocked.add_init_script(
                'Object.defineProperty(window, "localStorage", {get() {throw new Error("disabled")}})'
            )
            other = blocked.new_page()
            other.on("pageerror", lambda error: errors.append(str(error)))
            other.goto(url)
            wait_fit(other)
            other.get_by_role("button", name="切换为深色", exact=True).click()
            playwright.expect(other.locator("html")).to_have_attribute(
                "data-theme", "dark")
            blocked.close()
            assert not errors
        finally:
            context.close()
            browser.close()
            server.shutdown()

"""Optional Chromium check. Set STUDIO_VCHMSIH to include the field map."""

import hashlib
import io
import json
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
    page.get_by_role("button", name="开始绘制").click()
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
                assert page.get_by_text("关联传送点", exact=True).is_visible()
                assert page.locator("#details dd").last.inner_text() == (
                    "tp_1" if expected_link else "未关联")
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

            page.get_by_role("button", name="编辑", exact=True).click()
            assert save.bounding_box() == save_position
            insert_vertex = page.get_by_role("button", name="插入顶点", exact=True)
            remove_vertex = page.get_by_role("button", name="删除顶点", exact=True)
            assert insert_vertex.is_disabled() and remove_vertex.is_disabled()
            add_region(page, "sizes")
            page.locator("#maps").select_option("map_001")
            page.get_by_role("button", name="继续绘制").click()
            playwright.expect(page.locator("#unfinished")).to_be_hidden()
            playwright.expect(page.locator("#maps")).to_have_value("map_000")
            page.locator("#maps").select_option("map_001")
            page.get_by_role("button", name="取消绘制并切换").click()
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
            assert page.get_by_label("提前暂停距离（m）").input_value() == "0"
            page.get_by_role("button", name="设置通行口", exact=True).click()
            page.mouse.click(*screen(page, 52, 42))
            page.mouse.click(*screen(page, 52, 66))
            reselect = page.get_by_role("button", name="重选通行口")
            reselect.click()
            page.mouse.click(*screen(page, 52, 66))
            page.mouse.click(*screen(page, 61, 54))
            playwright.expect(page.locator("#notice")).to_contain_text("不相邻")
            page.locator("#map-canvas").press("Escape")
            playwright.expect(page.locator("#details dd")
                              ).to_have_text(["第 1 条边", "第 3 条边"])
            reselect.click()
            page.mouse.click(*screen(page, 52, 66))
            page.mouse.click(*screen(page, 52, 42))
            playwright.expect(page.locator("#details dd")
                              ).to_have_text(["第 3 条边", "第 1 条边"])
            page.get_by_role("button", name="撤销").click()
            playwright.expect(page.locator("#details dd")
                              ).to_have_text(["第 1 条边", "第 3 条边"])
            page.get_by_role("button", name="重做").click()
            playwright.expect(page.locator("#details dd")
                              ).to_have_text(["第 3 条边", "第 1 条边"])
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
            assert remove_vertex.is_disabled() and insert_vertex.is_disabled()
            page.mouse.click(*screen(page, 52, 42))
            insert_vertex.click()
            page.get_by_role("button", name="设置通行口", exact=True).wait_for()
            save.click()
            playwright.expect(page.locator("#notice")
                              ).to_contain_text("请选择 B 口")
            assert hashes(root) == before
            page.get_by_role("button", name="撤销").click()
            playwright.expect(page.locator("#details dd")
                              ).to_have_text(["第 3 条边", "第 1 条边"])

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
            page.get_by_label("区域 ID", exact=True).fill("stairs")
            page.get_by_role("button", name="确认重命名", exact=True).click()
            assert page.locator("#region-rename").is_visible()
            page.get_by_label("区域 ID", exact=True).fill("stairs_east")
            page.get_by_role("button", name="确认重命名", exact=True).click()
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
            page.get_by_role("button", name="查看", exact=True).click()
            page.get_by_role("button", name="继续编辑", exact=True).click()
            assert page.get_by_role("button", name="保存标注").is_visible()
            page.get_by_role("button", name="保存标注").click()
            page.get_by_text("标注已保存", exact=True).wait_for()
            file = json.loads((root / "map_regions.json").read_text())
            assert "revision" not in file
            assert file["corridors"][-1]["ports"] == {
                "A": {"edge": 2}, "B": {"edge": 0}}
            assert file["corridors"][-1]["approach_distance_m"] == 0
            assert file["stairs"][-1]["id"] == "stairs_east"
            assert file["stairs"][-1]["transition_ids"] == ["tp"]
            polygon = file["stairs"][-1]["polygon"]
            assert len(polygon) == 5
            assert min(x for x, _ in polygon) == pytest.approx(5.4, abs=0.03)
            assert polygon[0] == pytest.approx([5.4, 8.2], abs=0.03)
            assert polygon[0][0] == pytest.approx(polygon[-1][0], abs=1e-8)
            assert polygon[1] == pytest.approx([6.4, 7.7], abs=0.03)
            assert polygon[3][0] - \
                polygon[2][0] == pytest.approx(0.05, abs=0.01)
            for width, height in [(1280, 720), (390, 820)]:
                page.set_viewport_size({"width": width, "height": height})
                assert page.evaluate(
                    "document.documentElement.scrollWidth === innerWidth")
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

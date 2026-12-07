# Map Studio

在浏览器中查看 GridMapper 地图包和 PGO 点云，标注多机协同使用的窄路、体型和楼梯。支持二维查看与编辑，以及三维查看。

## 启动

进入项目目录，使用 Python 3.10 或更新版本。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python studio.py
```

浏览器访问 <http://127.0.0.1:8765>。如需更换端口，使用 `--port 8766`。

默认扫描项目的 `maps/` 目录。将每个地图包放在独立子目录中，例如 `maps/VchMSIH/map_000.yaml`。可用 `--maps-root /path/to/maps` 指定地图包集合，或用 `--map-dir /path/to/VchMSIH` 打开一个地图包。

## 查看地图

地图包需要 `map_*.yaml` 及其引用的 PNG 或 PGM 图像。已有的 `map_relations.csv`、`transition_points.csv` 和 `PGO.pcd` 会随地图加载。

从顶部选择地图包和子地图。侧栏可分别显示窄路、体型、楼梯和传送点。点击地图对象或区域列表可查看详情。右下角提供视角切换、适应视野及缩放。三维视角需要 WebGL2，拖动可旋转，右键拖动可平移。点云默认显示至多 150,000 点，可用 `--max-points` 调整。

## 标注区域

1. 切换到「编辑」，点击侧栏的「新增区域」。选择窄路、体型或楼梯，在地图上拖出矩形。按 `Esc` 取消绘制。
2. 点击侧栏区域名称或地图上的区域即可选中。拖动顶点调整位置，拖动边沿垂直方向平移该边，拖动区域内部移动整个区域。拖动空白处或按住右键拖动可平移地图，滚轮可缩放。
3. 点击一条边，再点「插入顶点」，新顶点会出现在边的中点并自动选中。点选顶点后可点击「删除顶点」或按 `Delete`。窄路最少保留四个顶点，其他区域最少保留三个。
4. 在详情面板设置区域属性。区域列表提供定位、重命名和删除。用 `Ctrl+Z` 撤销，`Ctrl+Shift+Z` 重做，`Ctrl+S` 保存。

拖动顶点时，靠近相邻顶点的水平线或垂直线会自动对齐。按住 `Shift` 可暂时关闭吸附，便于微调斜边。

| 区域 | JSON 字段 | 设置 |
| --- | --- | --- |
| 窄路 | `corridors` | 依次为 A 口、B 口选择两条不相邻的边。「重选通行口」在两口都选定后更新。轮廓修改影响原有通行口时，保存前需重新选边。 |
| 体型 | `sizes` | `max_body_size` 指定允许通行的最大体型，可选 `small`、`medium`、`large`。 |
| 楼梯 | `stairs` | 可勾选关联的传送点，使对应的跨图通行也需要爬楼能力。 |

窄路的提前暂停距离默认为 0 米。设备侧的入口检测范围最低为 0.5 米。

## 保存和交付

「保存标注」校验轮廓、地图坐标、通行口和传送点关联，并写入地图包顶层的 `map_regions.json`。轮廓顶点使用各子地图的局部米制坐标。保存成功后，可将地图包交给使用相同标注格式的协同组件。

切换子地图时，已完成的修改会留在当前地图包的编辑会话中。切换地图包或返回查看模式时，可保存、放弃或继续编辑。若标注文件已被其他操作更新，页面保留当前草稿并提示核对磁盘版本。

## 开发

在项目根目录运行 `ruff check .` 和 `ruff format --check .`。后端测试使用 `python -m pytest tests/test_studio.py`。安装 Playwright 和 Chromium 后，运行 `python -m pytest tests` 可加入浏览器验证。设置 `STUDIO_VCHMSIH` 可使用现场地图副本测试。

Three.js 和 OrbitControls 随项目分发。 [许可证](web/vendor/LICENSE-three.txt)

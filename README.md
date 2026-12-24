# Map Studio

本地地图工作台，用于查看 GridMapper 地图包与 PGO 点云，编辑窄路、体型、楼梯三类区域。支持二维编辑、三维浏览及浅色／深色主题，无需 ROS 环境，网页资源随项目提供。

## 启动

需要 Python 3.10 及以上版本和现代浏览器；三维视图需要 WebGL2。

```bash
cd /path/to/map_studio
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python studio.py
```

浏览器打开 <http://127.0.0.1:8765>，终端按 `Ctrl+C` 停止服务。服务仅监听本机地址。

默认扫描项目 `maps/` 下的地图包，每个地图包一个子目录。新增地图包后需重启服务。

```text
maps/
└── 展厅/
    ├── map_000.yaml          # 子地图配置
    ├── map_000.png           # YAML 引用的栅格图像
    ├── map_001.yaml
    ├── map_001.png
    ├── map_relations.csv     # 可选：子地图关系
    ├── transition_points.csv # 可选：传送点
    ├── PGO.pcd               # 可选：点云
    └── map_regions.json      # 区域标注，首次保存时创建
```

地图 YAML 须包含 `image`、`resolution`、`origin`。栅格图像支持 PNG、PGM；PCD 支持 ASCII、binary、binary_compressed 编码。

| 参数 | 用途 | 默认值 |
| --- | --- | --- |
| `--maps-root /path/to/maps` | 扫描指定目录中的地图包 | 项目 `maps/` |
| `--map-dir /path/to/package` | 仅打开指定地图包，与 `--maps-root` 互斥 | 未指定 |
| `--port 8766` | 本机服务端口 | `8765` |
| `--max-points 150000` | 点云显示点数上限 | `150000` |

## 使用

**查看**：选择地图包、子地图，通过左侧开关显示图层，点击区域或传送点查看属性。右下角可切换二维／三维、适应视野、放大缩小。三维视图中拖动旋转，右键平移，滚轮缩放。

**编辑**：点击「编辑」进入二维编辑，点击「新增区域」，选择类型并拖动绘制矩形，再调整轮廓和属性。

| 操作 | 方法 |
| --- | --- |
| 选择区域 | 点击左侧区域名称或地图中的区域 |
| 调整轮廓 | 拖动顶点、边或区域内部 |
| 插入顶点 | 选中边，点击「插入顶点」 |
| 删除顶点 | 选中顶点，点击「删除顶点」或按 `Delete` |
| 正交吸附 | 拖动顶点时自动对齐相邻顶点，按住 `Shift` 暂时关闭 |
| 重命名 | 点击笔形图标，仅更改显示名称 |
| 平移／缩放 | 拖动空白处或按住右键平移，滚轮缩放 |

数值显示两位小数，手动输入可保留更高精度。距离按 **0.1 米**、Yaw 按 **45°** 向相邻刻度步进：`0.05 → 0.10 → 0.20`、`5° → 45° → 90°`。界面箭头、键盘上下键和悬停数值框时的滚轮遵循同一规则。

### 区域配置

| 区域 | 配置要求 |
| --- | --- |
| 窄路 | 提前暂停距离 ≥ 0 米，2～64 个通行口，4～64 个共享车位 |
| 体型 | 最大允许体型：小型、中型、大型；新建默认为大型 |
| 楼梯 | 选择需要爬楼能力的关联传送点 |

- **通行口**：点击「添加通行口」，再选择一条边；每条边最多一个。修改所在边时先删除再添加。插入或删除顶点导致通行口所在边改变时，需重新添加。
- **车位**：点击「添加车位」，在地图上按下确定位置、拖动指定朝向、松开完成，每次添加一个。可拖动车位，或在表格编辑 X、Y、Yaw。车位中心须位于可通行栅格、所有窄路之外，车位中心不得重合。
- **暂停距离**：默认 0 米，仅对通行口向外扩展，其他边不扩展。

车位图示长 1.00 米、宽 0.62 米，箭头表示朝向；尺寸仅供显示，不作为碰撞模型。Yaw 以子地图 +X 为 0°，逆时针为正。

### 保存与快捷键

「保存标注」仅写入地图包顶层的 `map_regions.json`，不修改地图图像、点云或连接文件。切换子地图保留草稿；退出编辑或切换地图包时提示保存。查看模式不写文件。

编辑期间可暂缺通行口和车位，保存时须满足完整配置。标注无效时会指出区域和字段，并禁止编辑；地图仍可查看。文件已被其他操作更新时，保存会被拒绝，当前草稿保留；请先保留所需修改，核对磁盘文件后重新打开地图包。

| 快捷键 | 功能 |
| --- | --- |
| `Ctrl+S` | 保存标注 |
| `Ctrl+Z` / `Ctrl+Shift+Z` | 撤销／重做 |
| `Esc` | 取消当前绘制或编辑选择 |
| `Delete` | 删除选中的顶点 |

## 标注格式

`map_regions.json` 包含 `maps`、`corridors`、`sizes`、`stairs`。`maps` 记录所引用子地图的分辨率、原点和图像尺寸，用于校验标注与地图是否匹配。

三类区域均包含 `id`、可选 `name`、`map_id`、`polygon`，另有以下字段：

| 图层 | 专有字段 |
| --- | --- |
| `corridors` | `approach_distance_m`、`entrances`、`parking` |
| `sizes` | `max_body_size`：`small`、`medium` 或 `large` |
| `stairs` | `transition_ids`：关联传送点 ID 数组 |

窄路的 `entrances` 与 `parking` 为并列数组，车位由整个区域共享。通行口包含 `id`、可选 `name` 和 `edge_index`；车位示例：

```json
{
  "id": "parking_1",
  "name": "东侧车位",
  "position": [1.2, 3.4, 0.0],
  "orientation": [0.0, 0.0, 0.7071067811865475, 0.7071067811865476],
  "yaw_deg": 90.0
}
```

- `id` 是唯一标识，页面自动生成。区域 ID 在同一图层内唯一；通行口、车位 ID 分别在所属窄路内唯一，使用 `entrances_正整数`、`parking_正整数`，允许不连续。
- `name` 是可选别名，支持中文，不要求唯一；未填写或为空时显示 `id`，不接受 `null`。保存时 `name` 紧跟 `id`。
- `polygon` 使用子地图局部米制 XY；`edge_index` 从 0 开始，表示该顶点至下一顶点的边，与 ID 序号无关。
- `position` 使用 XYZ，二维表格不修改 Z。`orientation` 是单位四元数 `[qx, qy, qz, qw]`，作为内部朝向依据。
- `yaw_deg` 是可选偏航角，单位为度；若提供，须与四元数一致，允许 0.01° 舍入误差。页面新建或修改朝向时同步写入两者；其余车位不自动补值。

## 开发与验证

`studio.py` 为启动入口，`map_studio/` 为地图读取、标注校验与 HTTP 服务，`web/` 为网页资源，`tests/` 为后端与浏览器回归测试。

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest tests
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

仅验证后端：`.venv/bin/python -m pytest tests/test_studio.py`。浏览器测试使用临时地图，不写入工作地图包。

第三方组件 Three.js 与 OrbitControls 的许可证见 [LICENSE-three.txt](web/vendor/LICENSE-three.txt)。

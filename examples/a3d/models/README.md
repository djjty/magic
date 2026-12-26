# Panda with Bamboo

![Panda preview](panda.preview.png)

一套完全由 a3d 内置图元构建的卡通大熊猫，由交付的 `a3d.exe` 编译并渲染。

| 文件 | 说明 |
|---|---|
| [`panda.recipe.json`](panda.recipe.json) | 可编辑源文件，a3d Scene Recipe v1 |
| [`panda.glb`](panda.glb) | 首选成品，glTF 2.0 二进制，1,474,548 字节 |
| [`panda.preview.png`](panda.preview.png) | 软件光栅器生成的 900×900 预览 |
| [`panda.report.json`](panda.report.json) | 构建报告：哈希、输出、几何统计 |

## 复现

在项目根目录（`examples\a3d`）执行：

```powershell
.\a3d.exe validate models\panda.recipe.json
.\a3d.exe build models\panda.recipe.json -o models\panda.glb --preview models\panda.preview.png --report models\panda.report.json
```

如果修改了参数，`python scripts\make_panda.py` 可以从 [`scripts/make_panda.py`](../scripts/make_panda.py) 重新生成配方（需要 Python，仅用于作者侧编辑；建模和导出由 `a3d.exe` 完成）。

## 造型构成

- **头组**（世界坐标 `[0, 1.66, 0.02]`）：白脸、黑耳朵与灰紫内耳、斜向黑眼斑、暖白眼球、深棕虹膜、双高光、粉色腮红、淡奶油色口鼻、黑鼻头、两条细胶囊嘴线。
- **身体**：白色身体、偏暖的大肚皮、黑色肩带、露在右侧的小尾巴。
- **四肢**：右臂上举挥手，黑色手掌带深灰掌垫与三颗趾豆；左臂弯起抱住竹竿；两只前伸坐姿脚均有肉垫与趾豆。
- **竹子**：一根略倾斜的绿色胶囊主杆、4 个深绿竹节、4 片叶色深浅不同的叶片。

## 数据

| 指标 | 数值 |
|---|---:|
| 节点 / 网格 | 54 / 52 |
| 顶点 / 三角形 | 41,533 / 73,512 |
| 使用材质 | 15 |
| 包围盒（米） | 1.720 × 2.203 × 1.236 |
| 最低点 Y | 0.007246（贴地） |
| GLB SHA-256 | `c7a2503fab38a6471890db1579e380d61c8264d76dd60a9ae4c299f75ad81516` |

相同配方 + 相同版本（`a3d 1.0.0`）可重复得到相同 SHA-256 的 GLB。

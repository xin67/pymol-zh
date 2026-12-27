# pymol-zh

PyMOL 运行时简体中文界面插件，适用于使用 Qt 界面（`pmg_qt`）的 PyMOL（开源版与激励版 / Incentive PyMOL）。

**不修改 PyMOL 本体任何文件**——通过 Plugin Manager 安装即可生效，支持运行中一键切换中/英文，卸载重启即完全恢复原版界面。

[![Release](https://img.shields.io/github/v/release/xin67/pymol-zh?label=Release)](https://github.com/xin67/pymol-zh/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## 特性

- **零侵入安装**：作为标准 PyMOL 插件打包为 `pymol_zh.zip`，不改写安装包或系统目录内的任何本体文件。
- **实时中英切换**：在 `Plugin` 菜单提供 **「中文界面开关 (Toggle Chinese UI)」**，菜单栏、主窗口控件、Dock 面板、弹窗及 Qt 标准按钮均可即时完整切换与还原。
- **中英对照友好**：菜单项在中文模式下通过 `toolTip` 保留英文原名，便于对照英文教程与命令行文档。
- **全面覆盖 Qt 界面**：
  - 顶部菜单栏与动态重建菜单（`Edit > Undo/Redo`、`Movie`、`Scenes`、`Open Recent...`、`Log File`）
  - 全部预编译内置对话框（`pmg_qt/forms`）、第三方 `.ui` 插件对话框与浮动 Dock 窗口
  - `Draw/Ray` 渲染弹出面板（`WidgetMenu`）、独立右键菜单与工具栏弹出面板
  - Qt 标准控件（`OK` / `Cancel` / `Apply` / `Reset` / 输入框右键菜单等）与控件悬停提示、输入框占位提示
  - 动态数值与操作名模式匹配（如 `0.3 Angstrom`、`5 Angstrom Sphere`、`Undo color [Ctrl-Z]`、`Took 0.04s to load`）
- **兼容性与安全保护**：
  - 针对 macOS 原生菜单栏做了专门规避（不调用子菜单 `QMenu.setTitle()`、不使用周期性轮询，锁定 `Quit`/`About`/`Preferences` 角色防止菜单漂移）
  - 严禁修改 `QComboBox` 选项值及 PyMOL 内部按文本索引的关键组件（如 `TIMELINE` 标签、编码器 `convert`、`ColorMode` 枚举、命令预览区），确保不影响任何原有功能
  - 基于 `QObject` 动态属性存储状态，支持 Plugin Manager 覆盖安装与热重载

## 安装方法

1. 前往 [Releases](https://github.com/xin67/pymol-zh/releases/latest) 下载最新的 **`pymol_zh.zip`**（直链：[pymol_zh.zip](https://github.com/xin67/pymol-zh/releases/latest/download/pymol_zh.zip)）。
2. 打开 PyMOL，进入菜单 **`Plugin` → `Plugin Manager`**。
3. 切换到 **`Install New Plugin`** 标签页，点击 **`Install from local file`** 中的 **`Choose file...`**，选择下载好的 `pymol_zh.zip`。
4. 安装完成后在 **`Installed Plugins`** 中确认 `pymol_zh` 已勾选 **`Load on startup`**。
5. 若此前已安装旧版本并执行覆盖安装，建议重启一次 PyMOL 以彻底清理旧版运行态。

## 使用与卸载

- **切换中/英文**：点击菜单 **`插件` → `中文界面开关 (Toggle Chinese UI)`**（或英文状态下 `Plugin` → `中文界面开关 (Toggle Chinese UI)`）。
- **调试日志**：如需排查环境兼容或翻译问题，可在启动 PyMOL 前设置环境变量 `PYMOL_ZH_DEBUG=1`。
- **彻底卸载**：在 `Plugin Manager` → `Installed Plugins` 中卸载 `pymol_zh` 并重启 PyMOL，界面即完全恢复原版英文。

## 兼容环境与已知边界

- **支持平台**：macOS、Windows、Linux（已实机验证 macOS PyMOL 3.1.9 Incentive / PyQt5 5.15，同时针对 PyQt6 与 PySide2/6 做了运行时回退自检与枚举兼容）。
- **无头模式**：`pymol -c` 等无 GUI 环境下会自动静默跳过。
- **已知边界**：
  - 非 Qt 渲染的传统 GLUT 内部面板、3D 视口内文字与命令行回显输出不在本插件翻译范围。
  - 未收录进词典的第三方插件或新版菜单项会自然保持英文原样，不会产生乱码或空白。

## 实现简述

- **双层翻译机制**：
  1. 原生 `QTranslator`（仅限定于 `QPlatformTheme` / `QDialogButtonBox` / `QMessageBox` / `QFileDialog` / `QLineEdit` / `QWidgetTextControl` 六个 Qt 标准上下文，并附带回退探针自检）零延迟处理标准控件；
  2. 运行时轻量补译层，结合表单加载钩子（`load_form` / `loadUi`）、动态菜单信号（`aboutToShow` / `widgetMenuShown`）与低开销 `Show` 事件过滤器处理主菜单与业务窗口。
- **状态管理**：使用 Qt C++ 对象动态属性保存原文与最近一次写入译文，自动检测 PyMOL 外部动态改写，规避 Python `id()` 复用串话与 `WeakKeyDictionary` 丢失问题。

## 本地构建与贡献词条

欢迎提交 Issue 或 Pull Request 补充漏译词条、修正专业术语或反馈不同系统/版本的兼容性问题。

1. 克隆仓库并编辑词典 [pymol_zh/translations.py](pymol_zh/translations.py)（词典按英文原文排序，统一使用去除单个 `&` 助记符后的纯英文作键）：
   ```bash
   git clone https://github.com/xin67/pymol-zh.git
   cd pymol-zh
   ```
2. 运行打包脚本生成规范的 `pymol_zh.zip`（自动统一文件权限为 `0644` 并剔除缓存与无关文件）：
   ```bash
   python3 scripts/build_zip.py
   ```
3. 在 PyMOL Plugin Manager 中加载生成的 `pymol_zh.zip` 测试即可。

## License

本项目基于 [MIT License](LICENSE) 开源。

# 游戏数据修改器（单机版）

一个独立的 Windows 桌面数值修改工具，面向**单机 / 离线游戏**。不依赖 Cheat Engine，核心流程：

> 框选游戏画面上的数字 → OCR 识别当前值 → 在目标进程内存中扫描定位地址 → 改值写回 → 游戏刷新后生效

项目根目录：`/workspace/game-memory-editor`

---

## 合规边界（请先阅读）

- 仅用于**单机 / 离线游戏**的本地数值调试与学习。
- **不包含**：绕过 / 对抗反作弊、远程线程注入（CreateRemoteThread）、驱动级读写、联网游戏修改、封包篡改。
- 使用本工具可能违反部分游戏的用户协议，请自行确认使用场景合法合规，后果由使用者承担。

---

## 功能一览（v1）

| 模块 | 能力 |
| --- | --- |
| 进程列表 | 按进程名过滤（不区分大小写）、显示 x86/x64、双击或按钮附加、脱离 |
| 框选取词 | 全局热键（默认 `Ctrl+Alt+O`）进入全屏框选，拖框截图 + OCR；支持千分位逗号与前后缀 |
| 内存扫描 | 首次精确扫描；再次扫描按「变大了 / 变小了 / 未变化 / 精确值」收窄；只扫描可读已提交区间；分块 + 多线程 + 进度 + 取消 |
| 结果 / 地址簿 | 结果列表（地址 / 类型 / 当前值）；加入地址簿并命名、实时刷新、写入新值、可选锁定（250ms 定时写回） |
| 数值类型 | int32 / uint32 / int64 / float / double |
| 手动入口 | 手动输入地址 / 多级偏移指针链，支持验算 |

---

## 环境要求

- Windows 10 / 11 x64（运行时）
- Python 3.11+（64 位）
- 建议以**管理员身份**运行，否则部分游戏进程 `OpenProcess` 会返回错误码 5
- OCR 依赖（三选一，优先级从高到低）：
  1. **Windows 原生 OCR**：`pip install winsdk`（Win10/11 自带 OCR，识别率最好）
  2. **Tesseract**：`pip install pytesseract` + 安装 [Tesseract-OCR](https://github.com/UB-Mannheim/tesseract/wiki)（默认路径会被自动探测，也可用环境变量 `TESSERACT_CMD` 指定 `tesseract.exe`）
  3. **内置数字模板**：不装任何 OCR 依赖时的兜底（实验性，适合清晰等宽数字）

---

## 安装与运行

```powershell
cd /workspace/game-memory-editor

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
# 可选但推荐：pip install winsdk

python main.py
```

在其他系统（如 Linux）只体验界面：

```bash
python main.py --mock          # 或设置环境变量 GAME_MODDER_BACKEND=mock
```

模拟后端会提供 `mockgame.exe`（x64）/ `mockgame32.exe`（x86）两个假进程。附加后可通过菜单
「工具 → 演示：注入示例数值」生成可扫描的数据（int32 `1234` 两个地址、float `99.5`、int64 `9876543210`）。

---

## 快速上手（真实游戏）

1. 启动游戏，保持窗口化或无边框窗口模式。
2. 打开本工具，在进程列表里过滤游戏进程名，选中并点「附加」。
3. 选择数值类型（金币一般是 int32，血量可能是 float）。
4. 点「框选识别（Alt+O）」或按全局热键，框住画面上的金币数字；确认 OCR 结果后填入首次值。
5. 点「首次扫描」，等待扫描完成。
6. 回游戏让数值变化（例如捡金币），切回工具点「变大了」/「变小了」；反复几次直到结果只剩 1~3 个地址。
7. 双击结果加入地址簿并命名（如「金币」），在「新值」里输入数值 →「写入选中」；勾选锁定可定时写回。

> 没有变化但想直接筛选？用「精确值」并填入新的当前值。

---

## 打包为 exe

### 方式一：本地 Windows 打包（推荐）

项目已提供 PyInstaller 配置 [game-memory-editor.spec](game-memory-editor.spec)，在项目根目录执行：

```powershell
.venv\Scripts\activate
pip install pyinstaller
pyinstaller --noconfirm --clean game-memory-editor.spec
```

产物：`dist\GameMemoryEditor.exe`（单文件、无控制台窗口）。

spec 已处理：PySide6 的 hidden imports、Qt 中文翻译（`qt_zh_CN.qm`）、可选 `winsdk` 收集、`console=False`、图标留空（`icon=None`，需要时改成 `.ico` 路径）。

说明与建议：

- `-F` / onefile 启动稍慢，想加快启动可把 spec 里的 `EXE(...)` 改为 onedir 形式。
- 打包机装了 `winsdk` 才会收集 Windows 原生 OCR；没装也能正常运行（退回 Tesseract / 内置模板）。
- 无法把 Tesseract 一起打包时，请在目标机器安装 Tesseract，并设置 `TESSERACT_CMD` 环境变量指向 `tesseract.exe`。
- 需要管理员权限：右键 exe →「以管理员身份运行」，或在打包时添加 manifest。
- 杀毒软件可能误报（内存读写类工具常见），请自行加白名单并确认分发合规。

### 方式二：GitHub Actions 云端打包

没有 Windows 机器也可以：把项目推到 GitHub，用仓库里的 workflow 在 `windows-latest` 上自动构建并下载 exe，详见下一节。

---

## 用 GitHub Actions 打包 exe

workflow 文件：[.github/workflows/build-windows.yml](.github/workflows/build-windows.yml)

- 触发方式：`workflow_dispatch`（手动）或推送 `v*` tag（如 `v1.0.0`）。
- 运行环境：`windows-latest` + Python 3.11。
- 流程：安装 `requirements.txt` 与 `pyinstaller` → 用 `game-memory-editor.spec` 构建 → 上传 artifact `game-memory-editor-windows` → 若为 tag 触发，再挂到 GitHub Release。

### 1. 建仓库并推送

在 GitHub 新建一个空仓库（public / private 均可），然后在本地执行：

```bash
cd /workspace/game-memory-editor
git init
git add .
git commit -m "init: game memory editor"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

> 注意：`.github/workflows/` 必须一起提交，Actions 才会识别到 workflow。

### 2. 手动触发构建

1. 打开仓库页面 → **Actions** 标签。
2. 左侧选择 **Build Windows EXE**。
3. 右上角 **Run workflow** → 分支选 `main` → 点击绿色 **Run workflow**。
4. 等待运行（通常 3~6 分钟），状态变成绿色对勾。

### 3. 下载 artifact

1. 点进这次运行记录，页面底部 **Artifacts** 区域。
2. 下载 **game-memory-editor-windows**（zip 包）。
3. 解压得到 `GameMemoryEditor.exe`，双击运行；改数值前建议右键「以管理员身份运行」。

### 4. 用 tag 触发并自动发 Release

```bash
git tag v1.0.0
git push origin v1.0.0
```

workflow 会自动构建，并把 `GameMemoryEditor.exe` 作为资产挂到对应的 GitHub Release（`softprops/action-gh-release` 会自动创建 Release）。之后在仓库 **Releases** 页面即可直接下载。

### 5. 可选：让 exe 带上 Windows 原生 OCR

workflow 默认只安装 `requirements.txt`。若希望构建机器收集 `winsdk`，把 workflow 的安装步骤改成：

```yaml
python -m pip install -r requirements.txt pyinstaller winsdk
```

spec 里的 `collect_submodules("winsdk")` 会在检测到 winsdk 时自动生效，然后重新 Run workflow 即可。

### 6. 注意事项

- **未签名 exe**：Windows SmartScreen 可能提示「未知发布者」，属于正常现象；正式分发请自行代码签名。
- **artifact 保留时间**：workflow 里设为 14 天（`retention-days: 14`），过期后可重新运行或改用 Release 资产。
- **Release 权限**：workflow 已声明 `permissions: contents: write`，否则 tag 触发时无法上传 Release 资产。
- **本环境验证范围**：开发沙盒是 Linux，已完成 YAML 语义检查（`actionlint` 0 错误）、
  PyInstaller 用同一份 spec 成功产出单文件程序并启动、核心测试通过；
  但**无法在这里运行 `windows-latest` runner**，Windows exe 的实际构建结果请以 Actions 日志和产物为准。

---

## 测试

```bash
pip install -r requirements-dev.txt
pytest
```

无 Windows 的 Linux 沙盒即可跑通：扫描、收窄、写入、锁定、指针链全部基于 `MockMemoryBackend`；
OCR 链路用 **Pillow 合成的游戏 HUD 截图** 走「预处理 → 识别 → 数值解析 → 扫描命中」。
本机未安装 Tesseract 时，对应用例会 `skipped` 而不是失败。

当前沙盒结果（Python 3.13 / Linux）：

```
# 安装了 PySide6 且可加载离屏平台
72 passed, 1 skipped in 0.69s
# 仅有核心依赖（没有 Qt / 缺少图形库）
71 passed, 2 skipped in 0.35s
# skipped: 本机未安装 tesseract / PySide6 不可用
```

界面冒烟测试需要 PySide6 + 离屏平台：`QT_QPA_PLATFORM=offscreen pytest tests/test_ui_smoke.py`。

---

## 设计说明

### 分层

```
game_modder/
├── core/            纯 Python，无平台依赖（可在 Linux 单测）
│   ├── value_types.py   数值类型编解码、范围校验、浮点容差比较
│   ├── scanner.py       首次扫描 / 再次扫描、分块线程池、进度、取消
│   ├── address_book.py  地址簿、读写封装、锁定定时写回
│   ├── numparse.py      OCR 文本 → 数值（千分位 / 前后缀 / 全角 / OCR 混淆字符）
│   ├── pointer.py       地址、偏移解析与多级指针链
│   └── errors.py
├── backend/         平台层（Windows 调用集中于此）
│   ├── base.py      MemoryBackend 抽象 + ProcessInfo / MemoryRegion
│   ├── win32.py     ctypes: OpenProcess / ReadProcessMemory / WriteProcessMemory / VirtualQueryEx
│   ├── mock.py      字节数组模拟内存（测试 / 演示）
│   └── hotkey.py    RegisterHotKey 全局热键
├── ocr/             OCR 链路
│   ├── preprocess.py    放大 / 灰度 / 反相 / 二值化
│   ├── engines.py       Windows OCR / Tesseract / Null 引擎
│   ├── glyph.py         内置数字模板（Pillow，实验性兜底）
│   └── pipeline.py      多轮预处理 + 识别 + 解析编排
└── ui/              PySide6 界面
    ├── main_window.py   主窗口与业务串联
    ├── selector.py      多显示器全屏框选
    ├── capture.py       截图拼接、QImage ↔ PIL 转换
    ├── workers.py       QThread：进程枚举 / 扫描 / OCR
    └── dialogs.py       OCR 确认、手动地址与偏移链
```

### 关键实现

- **扫描算法**：首次扫描把目标值编码为小端字节串，在按类型对齐的地址上做 `bytes.find`
  （C 层实现，快）；失败/读取异常的区间只记录不中断。再次扫描只回读候选地址，
  相邻地址合并成一次读取（单次最多 64KB / 512 项），大幅减少跨进程调用。
- **并发与取消**：区间级 `ThreadPoolExecutor`，每块 2MB（可配）；`threading.Event` 取消；
  进度只在百分比变化时回调，UI 通过 Qt 信号跨线程更新。
- **结果上限**：默认 10 万条，达到上限提前停止并提示，避免踢掉游戏或吃满内存。
- **对齐**：起始地址与块长都按元素大小对齐，既不会漏掉跨块元素，也不会产生错位命中。
- **锁定**：`LockManager.tick()` 由 QTimer 每 250ms 调用，写回锁定值；核心逻辑不依赖 Qt，可在测试里直接循环调用。
- **OCR**：先按区域截屏（多屏拼接、按 DPI 换算），再做放大/灰度/自动反相/二值化；
  识别失败时换一组预处理参数重试一次；解析层处理千分位、货币符号、前后缀、全角数字和常见 OCR 混淆字符。
- **指针链**：`[[base+off1]+off2]+...+末级偏移`，末级不回读；v1 需手动输入，验算时要求已附加进程。

### 线程模型

- UI 线程只做界面更新和短小的内存读写（地址簿刷新 / 锁定）。
- 扫描与 OCR 在 QThread 中执行，通过 Signal 回传；扫描进度由 `Scanner` 回调直接发射信号。
- 全局热键在独立线程里跑 `RegisterHotKey` + 消息轮询，经 `HotkeyBridge`（QueuedConnection）回到 UI 线程。

---

## 已知限制（v1 明确不处理）

1. **加密 / 混淆数值**：如金币经过异或或浮点缩放存储，本工具直接扫描会找不到；需要额外的算法还原，v1 不提供。
2. **指针链 / 多级偏移**：不自动搜索指针，只能手动输入基址与偏移（提供「手动地址 / 偏移链」入口与验算）。
3. **联网游戏 / 反作弊**：不支持也不提供任何绕过手段；带内核反作弊的游戏大概率无法附加。
4. **独占全屏（Fullscreen Exclusive）**：可能截不到画面或框选到黑屏，请改窗口化 / 无边框窗口。
5. **32 位进程**：可读取，但用 64 位 Python 时个别 32 位进程的地址空间行为受限；指针链请手动指定 4 字节。
6. **受保护进程**：系统进程、PPL 进程、其他用户会话的进程无法附加（错误码 5）。
7. **OCR 精度**：动画数字、描边字体、复杂背景会降低识别率；内置模板仅适合清晰数字，优先用 Windows OCR / Tesseract。
8. **多显示器 / 混合 DPI**：截图会按主屏 DPI 统一缩放，极端混合 DPI 场景可能有轻微模糊。
9. **热键冲突**：`Ctrl+Alt+O` 被占用时注册失败，可在界面里改（需包含 Ctrl/Alt/Shift/Win 与主键）。
10. **写回时机**：部分游戏每帧从服务器/存档覆盖数值，定时写回可能被覆盖；锁定只是「持续写」，不是内存钩子。
11. **地址簿不持久化**：v1 关闭程序后地址簿清空（避免地址失效导致误写），后续版本再考虑带校验的存档。
12. **只读页写入**：不调用 `VirtualProtectEx` 改页属性，写入只读页会失败并提示（游戏数据页通常是可读写页）。

---

## 常见问题

| 现象 | 处理 |
| --- | --- |
| 附加失败，错误码 5 | 以管理员身份运行；确认目标不是受保护进程 |
| 扫描结果为 0 | 换数值类型（int32/float/double 都试）、确认数值没有加密；数值较大时注意 int32 溢出 |
| 结果太多 | 用「变大了 / 变小了」多收窄几轮，或先改变数值再「精确值」 |
| OCR 识别为空 | 框选范围紧贴数字、避免动画；安装 winsdk 或 Tesseract；无依赖时会用内置模板 |
| 打包后 OCR 不可用 | 目标机缺少 tesseract 或 winsdk；设置 `TESSERACT_CMD` 或安装对应依赖 |
| 热键无反应 | 检查是否被其他程序占用；非 Windows 环境只支持窗口内 `Alt+O` |

---

## 目录速查

- 入口：`main.py`
- 依赖：`requirements.txt`、`requirements-dev.txt`
- 测试：`tests/`
- 核心代码：`game_modder/`
- 打包配置：`game-memory-editor.spec`
- 云端构建：`.github/workflows/build-windows.yml`
- 本 README：`README.md`

版本：v1.0 · 仅限单机 / 离线游戏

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
| 进程选择 | **CE 式窗口识别**：准星拖到游戏窗口上松手直接附加；进程列表默认只显示有可见顶层窗口的进程，同一 exe 多开自动分组，可按窗口标题 / 进程名 / 路径过滤，可切换「显示全部进程（含无窗口）」；显示窗口标题、进程名、exe 完整路径、PID、x86/x64 |
| 附加预检 | 附加前用 `OpenProcess(PROCESS_VM_READ\|PROCESS_VM_WRITE\|PROCESS_QUERY_INFORMATION)` 试开一次，失败按「权限不足 / 位数不匹配 / 受保护进程 / 进程不存在」给出具体原因 |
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

模拟后端会提供 `mockgame.exe`（x64，三个实例，其中两个有窗口、一个无窗口）/ `mockgame32.exe`（x86）与四个假窗口
（含一个隐藏窗口），用于体验窗口过滤、同名分组与准星拾取。附加后可通过菜单
「工具 → 演示：注入示例数值」生成可扫描的数据（int32 `1234` 两个地址、float `99.5`、int64 `9876543210`）。

---

## 选择目标进程（v1.1.0 新增：CE 式进程识别）

游戏多开时，进程名完全相同，只靠任务管理器很难分清哪一个才是当前画面上那个。

### 方式一（主要入口）：准星拖拽

1. 点住「1. 选择进程」里的**准星按钮**（按住不放）。
2. 主窗口会自动隐藏，屏幕变暗并显示准星，鼠标移到目标游戏窗口上。
3. 在窗口上**松开左键**：工具用 `WindowFromPoint` + `GetAncestor(GA_ROOT)` + `GetWindowThreadProcessId`
   解析该窗口所属 PID，做完可访问性预检后直接附加。
4. 想反悔：按 `Esc` 或点右键取消。

> 准星只认「可见窗口」，所以不会误选隐藏的后台进程；松手坐标来自鼠标释放事件，
> 并按所在屏幕的 DPI 换算成物理像素后再交给 `WindowFromPoint`，多显示器 / 高 DPI 下也能命中正确窗口。

### 方式二（备选）：分组列表

- 默认**只列出有可见顶层窗口的进程**（`EnumWindows` + `IsWindowVisible`），每行显示：
  窗口标题、进程名、架构（x86/x64）、PID、exe 完整路径。
- 同一个 exe 的多个进程折叠成一组（组名带数量，如 `game.exe（3）`），组内按窗口标题区分实例；
  双击任意窗口行或选中后点「附加」。
- 「显示全部进程（含无窗口）」默认关闭；打开后会补上没有任何可见窗口的进程（显示为「（无窗口）」），
  适合游戏还没弹主窗口、或先附加再启动画面的场景。
- 过滤框同时匹配窗口标题、进程名和 exe 路径，例如输入 `Steam` 或 `D:\Games\xxx`。

> 列表会跳过本工具自己的窗口，避免误附加到自己。

### 附加前的可访问性预检

点附加（或准星松手）时，工具先以 `PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION`
调一次 `OpenProcess`，失败时按原因弹窗：

| 提示 | 含义 | 处理 |
| --- | --- | --- |
| 权限不足 | 错误码 5，普通用户权限不够 | 右键「以管理员身份运行」；已是管理员则多半带反作弊保护 |
| 位数不匹配 | 32 位工具无法操作 64 位目标（错误码 299 也归此类） | 改用 64 位 Python / exe |
| 受保护进程 | 系统进程 / PPL（如 `lsass.exe`） | 换目标，管理员也无法读写 |
| 进程不存在 | PID 已退出（错误码 87 / 1168） | 点「刷新」重新枚举 |
| 未知错误 | 其他错误码 | 结合弹窗里的错误码与崩溃日志排查 |

预检通过后才会真正附加并清空旧地址簿，避免把旧地址写到新进程里。

---

## 快速上手（真实游戏）

1. 启动游戏，保持窗口化或无边框窗口模式。
2. 打开本工具，按住准星按钮拖到游戏窗口上松手（主入口）；或在列表里按窗口标题找到游戏并点「附加」。
   —— 多开时分不清实例，就看窗口标题；同 exe 的进程已经分组折叠。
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

**debug 构建（保留控制台）**：打包前设置环境变量即可让 exe 带控制台，直接看到 traceback：

```powershell
set GME_DEBUG_CONSOLE=1
pyinstaller --noconfirm --clean game-memory-editor.spec
```

产物仍是 `dist\GameMemoryEditor.exe`，只是多一个控制台窗口。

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
3. 右上角 **Run workflow** → 分支选 `main`；需要排查闪退时把 **debug_console** 设为 `true` → 点击绿色 **Run workflow**。
4. 等待运行（通常 3~6 分钟），状态变成绿色对勾。

> `debug_console=true` 时打包出带控制台的 exe，artifact 名称会变成 `game-memory-editor-windows-debug`。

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
94 passed, 1 skipped in 1.09s
# 仅有核心依赖（没有 Qt / 缺少图形库）
86 passed, 3 skipped in 0.34s
# skipped: 本机未安装 tesseract / PySide6 不可用
```

界面冒烟测试需要 PySide6 + 离屏平台：`QT_QPA_PLATFORM=offscreen pytest tests/test_ui_smoke.py`。
其中 `test_ocr_chain_uses_worker_then_main_thread_dialog` 会模拟「截图 → OCR → 确认框」整条链路，
断言确认框在主线程创建、工作线程只拿到 `PIL.Image`；`test_capture_rect_is_safe` 覆盖
`QPixmap → QImage` 的截图拼接回归。

v1.1.0 新增的进程选择用例：

- `tests/test_process_selection.py`（纯逻辑，无需 Qt）：隐藏窗口过滤、同一 exe 分组折叠、
  「显示全部」补充无窗口进程、按标题 / 名称 / 路径过滤、准星坐标命中（含隐藏窗口、最上层优先、
  缺省使用鼠标位置）、模拟后端预检分类，以及 `win32.classify_access_error` 对
  5 / 87 / 299 / 未知错误码和 32 位宿主的归类文案。
- `tests/test_process_selection_ui.py`（离屏 GUI）：分组树渲染与「显示全部」开关、
  准星拾取层 `picked` / `cancelled` 信号、
  `_resolve_crosshair_target()` 解析到 PID 4243 后真正附加、权限不足时弹窗说明且不附加、未命中窗口时提示。

> 真实 Windows 调用（`EnumWindows` / `WindowFromPoint` / `IsWow64Process2` / `OpenProcess`）
> 无法在 Linux 沙盒执行；这里验证的是同一套逻辑在模拟后端与纯函数层面的行为。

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
│   ├── base.py      MemoryBackend 抽象 + ProcessInfo / WindowInfo / MemoryRegion / AccessCheck
│   ├── win32.py     ctypes: OpenProcess / ReadProcessMemory / WriteProcessMemory / VirtualQueryEx
│   │                + EnumWindows / IsWindowVisible / WindowFromPoint / GetAncestor / IsWow64Process2
│   ├── mock.py      字节数组模拟内存 + 假窗口（测试 / 演示）
│   └── hotkey.py    RegisterHotKey 全局热键
├── ocr/             OCR 链路
│   ├── preprocess.py    放大 / 灰度 / 反相 / 二值化
│   ├── engines.py       Windows OCR / Tesseract / Null 引擎
│   ├── glyph.py         内置数字模板（Pillow，实验性兜底）
│   └── pipeline.py      多轮预处理 + 识别 + 解析编排
├── diagnostics.py   启动信息 / 崩溃日志 / 异常钩子 / faulthandler
└── ui/              PySide6 界面
    ├── main_window.py   主窗口与业务串联
    ├── process_model.py 进程列表纯逻辑：窗口过滤、同名 exe 分组、关键字匹配
    ├── crosshair.py     准星按钮 + 全屏拾取覆盖层
    ├── selector.py      多显示器全屏框选
    ├── capture.py       截图拼接、QImage ↔ PIL 转换
    ├── workers.py       QThread：窗口/进程枚举 / 扫描 / OCR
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
- **进程识别**：窗口枚举与命中测试集中在 `backend/win32.py`；抽象层新增 `list_windows()` / `window_at()` /
  `preflight()`，模拟后端用假窗口（含屏幕矩形、隐藏窗口、`cursor_pos`）实现同样的语义，
  所以「窗口过滤 / 同名 exe 分组 / 准星坐标命中 / 预检分类」都能在 Linux 单测里覆盖。
  分组键优先用 exe 完整路径（拿不到时退回进程名）；无窗口进程只在开关打开时补入。
  准星松手后先隐藏覆盖层，再把释放坐标交给 `window_at()`，避免命中到工具自己的窗口。

### 线程模型

- UI 线程只做界面更新和短小的内存读写（地址簿刷新 / 锁定）。
- 扫描与 OCR 在 QThread 中执行，通过 Signal 回传；扫描进度由 `Scanner` 回调直接发射信号。
- **线程亲和性**：截图、`QImage → PIL` 转换、确认对话框都在主线程；OCR 线程只接收 `PIL.Image` 并做纯计算，所有 worker 信号显式使用 `Qt.QueuedConnection`。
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
13. **多开且窗口标题相同**：列表里只能靠 PID / exe 路径区分；这种场景请用准星拖拽，命中哪个窗口就是哪个实例。
14. **本工具窗口不出现在列表**：枚举时跳过自身进程，避免把自己也列出来误附加。

---

## 崩溃日志与闪退排查（v1.0.1）

windowed 构建没有控制台，闪退时看不到任何信息。v1.0.1 起每次启动都会创建诊断日志：

```
%LOCALAPPDATA%\GameMemoryEditor\logs\crash_YYYYmmdd_HHMMSS.log
```

- 启动时写入版本、Python 版本、操作系统、frozen 标记、PySide6 / psutil / Pillow / pytesseract / winsdk / Tesseract 状态与日志路径；
- 捕获 `sys.excepthook`、`threading.excepthook`、Qt 消息处理器以及 `faulthandler` 的致命错误堆栈；
- 崩溃时尽量弹窗告知日志路径（主线程用 Qt 弹窗，子线程或 Qt 未就绪时用 Windows 原生消息框）；
- 正常退出时日志自动重命名为 `session_*.log`，崩溃则保留 `crash_*.log` 方便回传。

遇到问题请把最近的 `crash_*.log` 发给开发者。需要直接看 traceback 时用 debug 构建：

```powershell
# 本地
set GME_DEBUG_CONSOLE=1
pyinstaller --noconfirm --clean game-memory-editor.spec
```

或在 GitHub Actions 手动触发时把 `debug_console` 设为 `true`，下载 `game-memory-editor-windows-debug`。

> v1.0.1 修复的闪退根因：
> 1. 截图拼接时把 `QPixmap` 直接传给 `QPainter.drawImage`（只接受 `QImage`），在 Windows 上触发未捕获异常；
> 2. 框选覆盖层关闭时主窗口处于隐藏状态，Qt 判定「最后一个窗口已关闭」而自动退出事件循环。
> 另外把 QImage→PIL 转换移回主线程，OCR/截图线程不再触碰任何 Qt GUI 对象。

---

## 常见问题

| 现象 | 处理 |
| --- | --- |
| 附加失败，提示权限不足 / 错误码 5 | 右键「以管理员身份运行」；若已是管理员，多半是反作弊保护，本工具不支持 |
| 附加提示「受保护进程」 | 系统进程 / PPL（如 `lsass.exe`）无法读写，请换目标 |
| 附加提示「位数不匹配」 | 用 64 位 Python / exe 重新运行；32 位工具无法操作 64 位目标 |
| 准星松手提示「未命中窗口」 | 对准窗口内容区域（不要任务栏 / 桌面），或用下方列表；独占全屏请改窗口化 |
| 列表里找不到游戏 | 勾选「显示全部进程（含无窗口）」后刷新；游戏可能还没创建窗口 |
| 扫描结果为 0 | 换数值类型（int32/float/double 都试）、确认数值没有加密；数值较大时注意 int32 溢出 |
| 结果太多 | 用「变大了 / 变小了」多收窄几轮，或先改变数值再「精确值」 |
| OCR 识别为空 | 框选范围紧贴数字、避免动画；安装 winsdk 或 Tesseract；无依赖时会用内置模板 |
| 打包后 OCR 不可用 | 目标机缺少 tesseract 或 winsdk；设置 `TESSERACT_CMD` 或安装对应依赖 |
| 热键无反应 | 检查是否被其他程序占用；非 Windows 环境只支持窗口内 `Alt+O` |
| 框选后闪退 | 升级到最新版；仍复现时用 debug 构建查看控制台输出，并回传 `%LOCALAPPDATA%\GameMemoryEditor\logs\crash_*.log` |

---

## 目录速查

- 入口：`main.py`
- 依赖：`requirements.txt`、`requirements-dev.txt`
- 测试：`tests/`
- 核心代码：`game_modder/`
- 打包配置：`game-memory-editor.spec`
- 云端构建：`.github/workflows/build-windows.yml`
- 本 README：`README.md`

版本：v1.1.0 · 仅限单机 / 离线游戏

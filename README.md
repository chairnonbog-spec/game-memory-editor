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

## 功能一览（v2.0）

| 模块 | 能力 |
| --- | --- |
| 进程选择 | **CE 式窗口识别**：准星拖到游戏窗口上松手直接附加；进程列表默认只显示有可见顶层窗口的进程，同一 exe 多开自动分组，可按窗口标题 / 进程名 / 路径过滤，可切换「显示全部进程（含无窗口）」；显示窗口标题、进程名、exe 完整路径、PID、x86/x64 |
| 附加预检 | 附加前用 `OpenProcess(PROCESS_VM_READ\|PROCESS_VM_WRITE\|PROCESS_QUERY_INFORMATION)` 试开一次，失败按「权限不足 / 位数不匹配 / 受保护进程 / 进程不存在」给出具体原因 |
| 框选取词 | 全局热键（默认 `Ctrl+Alt+O`）进入全屏框选，拖框截图 + OCR；支持千分位逗号与前后缀 |
| 内存扫描 | 首次精确扫描；再次扫描按「变大了 / 变小了 / 未变化 / 精确值」收窄；只扫描可读已提交区间；分块 + 多线程 + 进度 + 取消 |
| 自动定位 | OCR 后按可配置顺序（默认 int32 → uint32 → int64 → float → double）依次精确扫描；某类型命中 0 个就继续下一种，命中 ≤ 上限（默认 200）即停止并进入评分；全程进度 + 取消 |
| 候选评分 | 可写数据页、短时间多次采样（是否被改写）、邻近同值、地址对齐打分；数组型 / 栈区 / 映射区 / 只读页 / 紧邻字符串的候选降权或过滤，并给出中文理由 |
| 变化监听（v2） | 首扫后只重读候选地址，按「变大了 / 变小了 / 没变 / 自动方向」过滤；支持不输入数值的「未知初始值」起步，避免全量重扫 |
| 稳定地址（v2） | 对候选设置 DR0–DR3 硬件写断点 + VEH，捕获写入指令与寄存器，反汇编出基址寄存器与偏移，再回溯有限深度指针链得到「模块 + 偏移」 |
| 游戏档案（v2） | 稳定地址可命名保存为本地档案，下次启动按模块偏移重算地址，不必重新扫描 |
| AI 辅助（可选） | OpenAI 兼容接口，返回排序建议 / 类型判断 / 下一步收窄策略；默认关闭，失败或超时自动退回规则排序 |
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
4. 点「框选识别（Alt+O）」或按全局热键，框住画面上的金币数字；在确认框里点「自动定位地址（推荐）」。
5. 等待多类型扫描 + 评分完成，在候选面板里确认 Top1（名称已按 OCR 文本自动生成，可改）→「写入地址簿」。
6. 首扫后会自动进入「变化监听」：回游戏花钱 / 加钱，点「变大了 / 变小了 / 没变」或「自动方向」，
   工具只重读候选地址；候选降到少量后自动评分。也可以点「未知初始值开始」跳过输入数值。
7. 选中结果后点「生成稳定地址…」，回游戏改变一次该数值：工具捕获写入断点、反解指令与指针链，
   产出「模块 + 偏移」；命名保存档案，下次用「工具 → 加载游戏档案…」直接命中。

> 没有变化但想直接筛选？用「精确值」并填入新的当前值。

---

## 自动定位与 AI 辅助（v1.2.0）

目标：OCR 认出数值后，尽量少点几下就得到一个可用地址——**规则优先，AI 只做可选增强**。

### 自动定位流水线

在 OCR 确认框里点「自动定位地址（推荐）」，或手动填好「首次值」后点「自动定位（多类型）」：

1. 按设置里的类型顺序逐个做**精确扫描**（默认 `int32 → uint32 → int64 → float → double`）；
2. 某个类型**命中 0 个**就继续下一种（浮点值会自动跳过整数类型的范围错误）；
3. 某个类型命中数 **≤ 上限（默认 200）** 就停止，进入候选评分；
4. 所有类型都超过上限时，取「命中最少」的类型继续排序，并提示用「继续收窄」。

扫描在后台线程执行，进度条和「取消」按钮对整个过程有效。

### 候选评分

| 因子 | 分值 | 说明 |
| --- | --- | --- |
| 可写数据页 | +35 | 页属性为读写（`PAGE_READWRITE` 等）且不是 `MEM_IMAGE`；只读 / 映像页更像常量或代码数据 |
| 短时间采样稳定 | +25 | 扫描后间隔约 10ms 再读一次，值不变才加分 |
| 邻近同值候选 | +10 ~ +20 | ±0x40 范围内存在同类型同值地址（数组 / 结构体常见） |
| 地址对齐 | +5 ~ +10 | 按类型对齐 +5，16 字节对齐再 +5 |

评分上限 100，候选面板会显示每条的中文理由并默认选中 Top1。排序只在本机完成，不依赖网络。

### 确认入库

候选面板展示：总数、地址、类型、当前值、评分理由，以及 LLM 建议（若启用）。

- 名称默认从 OCR 文本上下文提取，例如 `金币: 1,234` → `金币`，可直接修改；
- 备注自动记录 `OCR 原文`、`原始值`、`候选当前值` 和 `评分理由`；
- 唯一性校验沿用地址簿规则（同地址 + 同类型不能重复添加）。

### 继续收窄

候选较多时有两个入口：

- 在候选面板点「继续收窄」，或直接点主界面的「继续收窄（自动）」；
- 工具会重新读取所有候选的当前值，只保留**发生变化**的地址，再重新评分并弹出候选面板；
- 如果一个都没变，会提示「未检测到变化」——请确认游戏内数值真的变了（读不到变化通常说明选错了候选或数值被加密）。

### AI 辅助（默认关闭）

**配置步骤**：`工具 → 设置（自动扫描 / AI 辅助）… → AI 辅助`：

| 字段 | 说明 |
| --- | --- |
| Base URL | OpenAI 兼容地址，如 `https://api.openai.com/v1`、`https://api.deepseek.com/v1`、本地 `http://127.0.0.1:11434/v1`（会自动补 `/chat/completions`） |
| 模型 | 例如 `gpt-4o-mini`、`deepseek-chat`；本地模型按服务端实际名称填 |
| API Key | 本地服务可留空；**以明文保存在本地配置文件** |
| 超时 | 1~120 秒；超时按失败处理 |

配置文件位置（key 明文存储，设置页有红字提示）：

```
Windows: %LOCALAPPDATA%\GameMemoryEditor\config.json
其他系统: ~/.config/GameMemoryEditor/config.json
```

**调用时机与回退**：启用且 Base URL / 模型齐全时，自动定位在完成规则排序后调用一次；
模型返回的排序建议只用于「把已存在的地址提前」，类型判断和收窄策略显示在候选面板；
任何网络错误、超时、非 JSON 返回都会记录原因并**保留规则排序结果**，不阻塞入库。

**隐私边界**：只发送进程名、窗口标题、OCR 文本和候选摘要（地址 / 类型 / 值 / 分数，最多 20 条），
**绝不发送进程内存原文、截图或完整地址空间**。提示词里也明确禁止模型索取内存内容。

### 这一版的局限

1. **加密 / 缩放数值**：多类型扫描仍找不到，需要手动分析或指针链；
2. **指针链**：不会自动搜索基址，仍用「手动地址 / 偏移链」；
3. **候选评分是启发式**：可写页 + 稳定性只能提高命中概率，不保证 Top1 一定正确，最终要靠游戏内改值验证；
4. **排序池上限**：评分阶段最多处理按地址排序的前 2000 个候选（面板展示前 200 个），海量命中时请先「继续收窄」；
5. **AI 只是建议**：模型可能给出错误类型或策略，规则排序与人工确认始终是主路径。

---

## v2.0 精准定位：变化监听 + 写入断点反解

v1.2 的「首扫后按启发式选 Top1」只能提高概率，不能保证正确。v2.0 改成两条更可靠的路径：
**先按真实变化把候选收窄，再用写入断点把地址反解成「模块 + 偏移」**。

### 1. 变化监听（主路径）

首扫（或自动定位）完成后会自动进入监听模式。此后**只重读候选地址**，不重新扫描整个地址空间：

| 操作 | 行为 |
| --- | --- |
| 变大了 / 变小了 | 只保留数值按对应方向变化的候选 |
| 没变 | 只保留数值完全没变的候选（适合先排除无关地址） |
| 自动方向 | 统计变化方向，保留变化更多的方向；两个方向一样多时保留全部变化项并提示「方向不明确」 |

- 「未知初始值开始」：不输入具体数值，先采集可读内存中所有按类型对齐的值（默认上限 50000 个地址），
  再按游戏内变化逐步过滤。适合完全不知道初始值的场景，代价是起始候选多。
- 候选池最多 50000 个；过滤后 **只有剩余候选数量 ≤ max(50, 命中上限) 时才进入评分**，
  避免对海量候选做全量排序。面板每秒左右刷新一次「候选数量 / 最近变化」。
- 每次过滤都会记录 `旧值 → 新值`；如果一个都没变，会提示检查方向或数值是否被加密。

### 2. 写入断点反解稳定地址

在候选面板点「生成稳定地址…」，或选中结果后点变化监听面板里的同名按钮：

1. 工具对目标地址设置 **x64 硬件写断点**（DR0–DR3，DR7 设为本地启用 + 写 + 4 字节）；
2. 通过 `AddVectoredExceptionHandler` 捕获 `EXCEPTION_SINGLE_STEP`，读取 `CONTEXT` 的 Rip 与通用寄存器；
3. 由于异常里的 Rip 指向写入指令之后，工具会向前读取最多 15 字节并尝试解码，
   解析出内存操作数的基址寄存器与位移；
4. 以基址寄存器的值为起点，在可读内存中做**有限深度（默认 3 层）指针扫描**，
   找到落在模块地址范围内的静态槽，得到「模块 + 偏移」；
5. 展示写入指令、模块偏移、指针链层级和表达式，可改名保存为游戏档案。

内置解码器覆盖常见的 `mov / add / sub / or / xor` 内存写形式（含 ModRM、SIB、RIP 相对寻址），
不是完整反汇编器；遇到索引寄存器或未覆盖指令会明确提示反解失败，而不是给出错误地址。
如果后续需要更完整的指令支持，可安装 capstone 并在 `core/disasm.py` 替换实现（当前未打包 capstone）。

**当前实现的已知边界**：

- 硬件断点只对**启动监听时已存在的线程**生效，新创建的线程不会自动继承；
- CONTEXT / DR 逻辑按 **x64** 编写，x86（WOW64）目标暂不支持；
- 指针扫描只匹配**精确指针值**（层间偏移为 0），只额外加上写入指令的位移；
  带结构体偏移的多级链需要后续扩展；
- 指针扫描会受 `PointerScanConfig` 的区间大小 / 总字节上限约束；
- **本沙盒没有 Windows，DR/VEH 真实路径无法执行**。模拟后端用 `mov [rbx+0x18], eax`
  与静态 → 堆 → 基址寄存器的假指针链覆盖了「事件 → 解码 → 链条 → 档案」逻辑，
  真机仍需在 Windows 上复验断点命中、线程覆盖与 CONTEXT 布局。

### 3. 排序改进

- **数组型候选降权**：±0x100 内同值数量 ≥ 8，或出现 ≥4 个连续地址同值，扣 30 分并标注「疑似数组」；
- **栈区 / 映射区 / 只读页 / 字符串邻接**：
  - 变化收窄后的评分开启严格过滤，直接排除线程栈（best-effort TEB 读取）、`MEM_MAPPED`、
    只读 / 映像页、±0x40 内存在 ASCII / UTF-16 字符串常量的候选；
  - 普通自动定位默认只降权不硬排除，避免误伤合法数据；
- **短时多次采样**：连续采样 3 次，期间被实际改写的候选 +15 分（更像游戏正在使用的数据），
  完全稳定的 +10 分。

### 4. 游戏档案

保存位置：

```
Windows: %LOCALAPPDATA%\GameMemoryEditor\profiles\<名称>.json
其他系统: ~/.config/GameMemoryEditor/profiles/<名称>.json
```

档案记录模块名、模块偏移、指针层级、最终偏移和数值类型。下次启动：

1. 附加同一个游戏进程；
2. `工具 → 加载游戏档案…`，选择档案；
3. 工具按当前模块基址重算地址，读取当前值并加入地址簿；模块不存在或链条读取失败会明确提示。

> 模块 ASLR 变化不影响「模块 + 偏移」；但游戏更新导致结构体布局变化时，旧档案可能失效，
> 需要重新做一次写入断点反解。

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
149 passed, 1 skipped in 1.71s
# 仅有核心依赖（没有 Qt / 缺少图形库）
136 passed, 5 skipped in 0.67s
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

v1.2.0 新增的自动定位 / AI 用例：

- `tests/test_auto_scan.py`（纯逻辑）：首个命中区间即停止、命中 0 个继续下一种、全部超限时取最小集合、
  取消中断流水线、可写页优先、邻近同值 / 16 字节对齐加分、不稳定采样降分、缺区间信息兜底、
  继续收窄只保留变化地址、「OCR → 多类型扫描 → 评分 → 写入地址簿」整链、OCR 上下文命名。
- `tests/test_llm.py`：请求体只含进程名 / 窗口标题 / OCR 文本 / 候选摘要（断言无内存原文）、
  候选摘要最多 20 条、```json 包裹与十六进制地址解析、传输失败 / 超时 / 未启用时的兜底、
  LLM 排序建议生效与异常回退规则排序、配置文件读写（含明文 key 与损坏文件回退）。
- `tests/test_auto_scan_ui.py`（离屏 GUI）：自动定位结果经候选面板写入地址簿（名称 / 备注 / 数值）、
  「继续收窄」后只保留变化候选、无候选时提示并清理状态、设置对话框返回类型顺序 / 阈值 / LLM 配置。

v2.0 新增的精准定位用例：

- `tests/test_change_monitor.py`：变大 / 变小 / 没变过滤、自动方向多数派与平票、
  过滤只重读候选地址（断言不会全量扫描）、未知初始值采集、`peek` 不改变候选池。
- `tests/test_disasm.py`：`mov [reg+disp]`、64 位寄存器、立即数、SIB 索引缩放、RIP 相对寻址、
  从异常 RIP 向前定位写入指令。
- `tests/test_stable_address.py`：模拟写入事件 → 解码 →
  指针链回溯到模块静态槽 → 稳定地址表达式；深度限制、档案保存 / 重载 / 模块基址变化后重算。
  通过 `tests/test_v2_chain.py` 串起「首扫 → 变化过滤 → 少量候选 → 断点反解（模拟）→ 档案保存 → 重载命中」。
- `tests/test_rank_v2.py`：数组型候选降权、线程栈 / 映射区 / 只读页 / 字符串邻接过滤、
  短时多次采样中被改写的候选加分。
- `tests/test_v2_ui.py`（离屏 GUI）：变化监听面板在过滤后更新候选数并把少量候选写入结果表。

> 所有 LLM 用例都使用本地打桩 transport，不访问网络；未启用或失败时完全走规则排序。

---

## 设计说明

### 分层

```
game_modder/
├── core/            纯 Python，无平台依赖（可在 Linux 单测）
│   ├── value_types.py   数值类型编解码、范围校验、浮点容差比较
│   ├── scanner.py       首次扫描 / 再次扫描、分块线程池、进度、取消
│   ├── auto_scan.py     多类型自动扫描、候选评分、继续收窄、OCR 上下文命名
│   ├── change_monitor.py 变化监听：只重读候选、方向过滤、未知初始值采集
│   ├── disasm.py        x86/x64 写入指令最小解码器（基址寄存器 / 位移）
│   ├── pointer_scan.py  有限深度指针链扫描、模块静态地址、稳定地址表达式
│   ├── profile.py       游戏档案读写与按模块偏移重算地址
│   ├── llm.py           可选 OpenAI 兼容客户端、隐私摘要、建议解析与兜底
│   ├── user_config.py   本地配置文件（类型顺序 / 阈值 / LLM 参数）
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
    ├── main_window.py   主窗口与业务串联（含自动定位 / 继续收窄 / 设置入口）
    ├── process_model.py 进程列表纯逻辑：窗口过滤、同名 exe 分组、关键字匹配
    ├── crosshair.py     准星按钮 + 全屏拾取覆盖层
    ├── settings_dialog.py 设置：类型顺序 / 命中上限 / LLM 接口
    ├── selector.py      多显示器全屏框选
    ├── capture.py       截图拼接、QImage ↔ PIL 转换
    ├── workers.py       QThread：窗口/进程枚举 / 扫描 / 自动定位 / OCR
    └── dialogs.py       OCR 确认、候选面板、手动地址与偏移链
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
- **自动定位**：`AutoScanEngine` 复用 `Scanner.first_scan()` 逐类型扫描，命中区间与类型顺序都可配；
  评分只读候选地址（区间索引用二分查找），采样稳定性通过「扫描后间隔约 10ms 再读一次」判断。
  「继续收窄」重读候选当前值、只保留变化项后重新评分，逻辑完全在 `core/auto_scan.py`，无 Qt 依赖。
- **AI 辅助**：`core/llm.py` 用标准库 `urllib` 调 OpenAI 兼容接口；请求体由候选摘要构造，
  不含任何内存字节；解析结果只用于把已存在的地址提前，失败统一返回 `ok=False` 并保留规则排序。
  API Key 存放在 `core/user_config.py` 管理的本地 JSON（明文，权限尽量 600）。

### 线程模型

- UI 线程只做界面更新和短小的内存读写（地址簿刷新 / 锁定 / 收窄时重读 ≤200 个候选）。
- 扫描、自动定位与 OCR 在 QThread 中执行，通过 Signal 回传；扫描进度由 `Scanner` 回调直接发射信号。
- 自动定位线程内部还会串行执行评分与可选的 LLM 请求（受超时约束），不阻塞界面；用户可随时取消扫描阶段。
- **线程亲和性**：截图、`QImage → PIL` 转换、确认对话框 / 候选面板都在主线程；OCR 线程只接收 `PIL.Image` 并做纯计算，所有 worker 信号显式使用 `Qt.QueuedConnection`。
- 全局热键在独立线程里跑 `RegisterHotKey` + 消息轮询，经 `HotkeyBridge`（QueuedConnection）回到 UI 线程。

---

## 已知限制（v2 仍不处理 / 未验证）

1. **加密 / 混淆数值**：如金币经过异或或浮点缩放存储，本工具直接扫描会找不到；需要额外的算法还原。
2. **指针链**：v2 可在写入断点后自动回溯**精确指针值**（层间偏移为 0，最多 3 层）；
   带结构体偏移的复杂链仍可用「手动地址 / 偏移链」输入。
3. **联网游戏 / 反作弊**：不支持也不提供任何绕过手段；带内核反作弊的游戏大概率无法附加。
4. **独占全屏（Fullscreen Exclusive）**：可能截不到画面或框选到黑屏，请改窗口化 / 无边框窗口。
5. **32 位进程**：可读取；但硬件断点 / CONTEXT 目前按 x64 实现，WOW64 目标未覆盖，指针链请手动指定 4 字节。
6. **受保护进程**：系统进程、PPL 进程、其他用户会话的进程无法附加（错误码 5）。
7. **OCR 精度**：动画数字、描边字体、复杂背景会降低识别率；内置模板仅适合清晰数字，优先用 Windows OCR / Tesseract。
8. **多显示器 / 混合 DPI**：截图会按主屏 DPI 统一缩放，极端混合 DPI 场景可能有轻微模糊。
9. **热键冲突**：`Ctrl+Alt+O` 被占用时注册失败，可在界面里改（需包含 Ctrl/Alt/Shift/Win 与主键）。
10. **写回时机**：部分游戏每帧从服务器/存档覆盖数值，定时写回可能被覆盖；锁定只是「持续写」，不是内存钩子。
11. **地址簿不持久化**：关闭程序后地址簿清空（避免地址失效导致误写）；v2 的「游戏档案」保存的是稳定地址，
    下次附加后可手动加载，不会自动写回。
12. **只读页写入**：不调用 `VirtualProtectEx` 改页属性，写入只读页会失败并提示（游戏数据页通常是可读写页）。
13. **多开且窗口标题相同**：列表里只能靠 PID / exe 路径区分；这种场景请用准星拖拽，命中哪个窗口就是哪个实例。
14. **本工具窗口不出现在列表**：枚举时跳过自身进程，避免把自己也列出来误附加。
15. **硬件断点只覆盖既有线程**：监听启动后新创建的线程不会自动加断点；需要停止后重新生成。
16. **断点 / VEH 真机未验证**：本仓库开发环境没有 Windows，DR0–DR3、CONTEXT 布局与 VEH 回调只按 Windows 语义实现，
    CI 验证的是模拟事件 + 纯逻辑；真机需先小号验证再用于主存档。
17. **指令解码范围有限**：内置解码器只覆盖常见写指令；索引寄存器寻址、复杂前缀会提示反解失败。
18. **变化监听开销**：监听每秒重读全部候选；候选池很大（接近 50000）时真实 Windows 上会有可感知延迟，
    建议先用更精确的初始值缩小池子。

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
| 自动定位没有候选 | 确认 OCR 数字正确；数值可能被加密 / 缩放；在设置里换类型或调整顺序后再试 |
| 自动定位候选太多 | 回游戏改变数值后点「继续收窄（自动）」；也可用「变大了 / 变小了」手动收窄 |
| AI 建议不可用 | 检查 Base URL / 模型 / 网络与超时；失败不影响入库，会保留规则排序结果 |
| 不想保存 API Key | 保持 AI 关闭；本地服务可留空 key；配置文件（`%LOCALAPPDATA%\GameMemoryEditor\config.json`）可随时删除 |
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

版本：v2.0.0 · 仅限单机 / 离线游戏

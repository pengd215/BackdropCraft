# BackdropCraft · 幕匠

**v1.0.1** ｜ 让产品图换背景，简单、有序、不上云。

本地运行的商品图批量处理工具：AI 抠图、背景替换、Logo、图片水印与画布比例调整，全部在你自己的电脑上完成，图片不上传云端，不登录、不联网也能用。

Local-first product image processing — AI background removal, batch compositing, logos and watermarks, running entirely on your own machine.

> **许可提示**：源码公开，但采用 [PolyForm Noncommercial 1.0.0](LICENSE)，**仅限非商业使用**，不是 OSI 定义的开源许可。商用需另行取得书面授权，详见[代码与模型许可](#代码与模型许可)。

## 效果展示

同一张实拍商品图，处理前与 1.0.0 成品（纯色背景 `#FFFFFF`、u2net 权重、原图尺寸 800×800、本机单张约 3.7 秒）：

| 处理前 | 处理后 |
| --- | --- |
| ![处理前](images/product_before.png) | ![处理后](images/product_after.png) |

界面里的绝对路径已遮盖处理；未遮盖的原始截图保存在 `images/originals/`，不随仓库分发。抠图质量由权重与实拍条件决定，程序不会自评效果，请以你自己的商品图判断。

## 快速开始（Windows 双击即用）

1. 到 [Releases](https://github.com/pengd215/BackdropCraft/releases/latest) 下载 `BackdropCraft-<版本号>-windows-x64.zip`（文件名里的版本号与页面顶部的 tag 一致），**解压后保留整个 `BackdropCraft` 目录**，不能只拷 exe。
2. 准备好权重（安装包不打包也不自动下载模型，见[实验权重](#实验性单图处理)），放到 `%LOCALAPPDATA%\BackdropCraft\models\`，文件名必须是 `u2net.onnx` 或 `u2netp.onnx`。
3. 双击 `BackdropCraft.exe`。首次会问三件事：是否使用本机已校验的模型 → 选哪一档权重 → 确认实验限制；确认后写入本机记忆，**以后双击不再询问**。
4. 浏览器自动打开工作台。终端里显示的一次性启动链接 5 分钟内有效，不要分享给别人。
5. 在工作台选文件夹或拖入单图 → 设背景/Logo/水印/比例 → 检查配置 → 提交 → 任务进度页看结果并下载成品。
6. 关闭浏览器不会停止本机服务，请在原控制台按 `Ctrl+C` 退出。想重新选权重：`BackdropCraft.exe --choose-on-startup`；想忘掉本机选择：`--forget-startup-choice`。

没有权重也能双击：选择“不启用模型”后仍可打开工作台查看全部历史、统计与成品，只是不能提交新的处理任务——程序不会假装就绪。

拿的是源码而不是 Release 压缩包（`git clone` 或下载 zip 后解压）时，双击仓库根目录的 `start_local.bat` 走同一条启动流程，前提是本机已有 Python 3.12–3.14（首次构建前端还需 Node 22）；想省掉手动找权重的步骤，可在终端运行 `start_local.bat --install-model u2netp`，它先问 `y/N` 再下载并校验。细节见[一键启动](#一键启动start_localbat)与[命令行部署顺序](#命令行部署顺序给-agent-与自动化)。

## 界面导览

| 页面 | 截图 |
| --- | --- |
| 仪表盘：今日处理量、当前任务、今日创建的任务 | ![仪表盘](images/dashboard.png) |
| 工作台 · 文件夹批量：输入/输出目录、文件清单、素材配置 | ![文件夹批量](images/workbench_batch.png) |
| 工作台 · 单图处理：拖入一张商品图，右侧配置素材 | ![单图处理](images/workbench_single.png) |
| 工作台 · 素材配置：Logo 与水印未选择时的可操作提示 | ![素材配置](images/workbench_materials.png) |
| 任务进度：等待队列、按类型/状态/时间筛选全部任务 | ![任务进度](images/jobs_list.png) |
| 任务详情：成功/失败/跳过/中断计数、图片明细与轮次记录 | ![任务详情](images/job_detail.png) |

## 当前状态

**1.1.0（2026-12-23）是当前准出版本：源码可双击 `start_local.bat` 一键启动，新增 `--install-model` 显式安装实验权重（先问 `y/N` 再下载校验），修复删除成品后无法重跑（历史预留按证据释放，预检可见）与成品名叠加 `.png`；并纳入 v1.0.2 的 CI、PR 模板与设备号溢出修复（v1.0.2 未单独打 tag）。1.0.1 是文档与流程修订版，1.0.0 是第一个准出版本。仍未完成的是签名安装器、干净机与旧电脑验收、断电恢复验收，以及真实浏览器上的点击/拖拽/下载视觉验收。**

- 已实现：回环服务、一次性会话、Host/Origin/CSRF 检查、能力查询、单图/素材接收、素材路径导入、受控缩略图及 SQLite 持久幂等记录。
- 已实现 scan/plan API：有界后台准备、持久扫描清单、目录逐项继承、素材排除、内容指纹/画布/输出冲突预检、生效规则和问题分页查询；不创建输出目录或成品。
- 已实现单图处理链：固定来源/摘要的显式实验模型安装、CPU 推理与会话复用、原 Alpha 保留、纯色/图片背景、Logo/水印确认、原尺寸/4:3 合成、无覆盖 PNG 保存、持久提交意图与回执查询。
- 已实现任务接口与三页工作台：HTTP 计划确认提交、持久 FIFO、job/run/attempt、目录/状态分页、今日统计、受控成品预览与下载。显式启用实验模型后由独立进程真实推理；未启用时只允许查看历史。
- 已实现当前图片结束后取消、排队取消、全部/选中失败重试、未完成项恢复与独立轮次记录；保留精确范围和版本确认，不自动扩大范围。重启后先核对持久回执，只有身份/内容/配置/实际提交时间一致才补记成功。
- 状态查询按“文件身份 + 30 秒 TTL”复核权重摘要，避免大权重让每秒轮询反复全量哈希；每张图推理前仍完整校验字节，身份变化立即重算。
- 两个已核验实验权重（u2net、u2netp）本机安装后即可被自动发现，首次确认实验限制后记住选择；程序包与仓库都不含权重。源码启动可用 `start_local.bat --install-model u2netp` 显式安装（先问 `y/N`）。
- 删除成品后同名可以重跑：历史任务的成品预留只有在「已登记回执 + 任务已终态 + 卷可见且名字确实不在原位」时才随下次提交释放，预检以警告 `OUTPUT_RESERVATION_STALE` 提前呈现、活占用仍阻断；运行中任务、缺回执和掉线卷保持占用。成品名只替换最后一层 `.png`（`主图.PNG` → `主图.png`），历史 `.png.png` 任务保留原名仍可重试。
- 增量跳过仍关闭；缺少可靠回执的现存输出保持中断，不能覆盖或猜成功。物理断电、OS 级断网、普通用户安装和多平台验收未完成。
- 项目采用 PolyForm Noncommercial 1.0.0 非商业许可；不规划收费、账号、订阅或云端服务。旧工具源码不在本仓库。

## 后续版本计划

1.2.0 起按[开发规范](开发规范.md)的分支规则推进，当前候选内容：

- 增量跳过（只处理新增或变化的图片）。
- 更多画布比例与排版参数确认。
- BiRefNet / lite 等候选权重的真实商品图对比评估。
- 签名安装器、干净机与目标旧电脑验收。

取消、失败重试及具体排版参数的确认状态以需求方案为准。

## 资料导航

- [开发规范](开发规范.md)：命名、分支、提交、测试与发布规则，贡献前请先读。
- [变更日志](CHANGELOG.md)：各版本发布内容。
- [需求设计方案 V1.1](docs/需求设计方案-v1.md)：业务范围、处理规则、分步开发计划及前端方案。
- [API 接口设计 V1](docs/API接口设计-v1.md)：完整目标契约，不代表所有接口已经实现。
- [卡点与修复清单](docs/卡点与修复.md)：当前阻塞项、证据、修复方式与所需授权，持续更新。
- [1.0.1 文档存档](docs/1.0.1/)：本轮修订的[验证记录](docs/1.0.1/验证记录.md)与设计文档快照。
- [1.0.0 文档存档](docs/1.0.0/)：发布当时的需求方案、接口设计与[验证记录](docs/1.0.0/验证记录.md)。
- [旧版工具说明（原文归档）](docs/legacy-readme.md)：仅作历史参考，不是当前项目运行指南。

## 当前目录

```text
BackdropCraft/
├── README.md              # 本文件：效果展示、快速开始、运行与验收说明
├── 开发规范.md             # 命名、分支、提交、测试、发布规则
├── CHANGELOG.md           # 版本发布记录
├── LICENSE                # PolyForm Noncommercial 1.0.0
├── pyproject.toml
├── requirements-dev.lock
├── requirements-inference.lock
├── start_local.bat        # 一键准备环境并启动源码版的双击脚本
├── src/backdropcraft/     # 本机服务、扫描预检、任务队列与推理
├── frontend/              # Vue 三页工作台与前端请求层测试
├── tests/                 # 临时目录和合成图片测试，不包含私人样本
├── tools/                 # 原生预览包构建、Release zip 与 README 截图处理脚本
├── images/                # README 展示用截图（小写+下划线命名）
│   └── originals/         # 未打码的原始截图，Git 忽略，不分发
└── docs/
    ├── 需求设计方案-v1.md
    ├── API接口设计-v1.md
    ├── 卡点与修复.md        # 演进中的阻塞项登记，不随版本冻结
    ├── legacy-readme.md
    ├── 1.0.0/             # v1.0.0 发布时的文档与验证记录存档
    └── 1.0.1/             # v1.0.1 的验证记录与设计文档快照
```

`bundles/`、`models/`、`runtime/` 为构建与开发产物目录，均被 Git 忽略；权重、用户数据与私人样本不进入仓库。当前工作区即仓库根目录，不需要再嵌套克隆一份仓库。

## 开发运行（本机工作台与单图命令）

使用隔离的 Python 3.14 环境，不修改系统 Python；基础依赖与可选推理依赖分开安装。以下是开发命令，不是普通用户安装包说明。

### 一键启动（start_local.bat）

双击仓库根目录的 `start_local.bat`：脚本按 3.14 → 3.13 → 3.12 顺序找解释器，缺 `.venv` 就创建，再按 `requirements-inference.lock` 装依赖并以可编辑方式安装本体，缺 `frontend\dist` 时调用 `npm ci && npm run build`，最后执行 `python -m backdropcraft --desktop` 打开一次性启动链接。

- `start_local.bat --check` 只做诊断（解释器、依赖、前端产物、权重是否就位），不启动服务；其余参数原样转发给 `python -m backdropcraft`，例如 `start_local.bat --choose-on-startup`。
- `start_local.bat --install-model u2netp`（或 `u2net`）显式下载一个实验权重：脚本先打印来源、目标路径与实验/许可限制，输入 `y` 才调用 `backdropcraft.models install`，按固定 SHA-256 校验后放进 `%LOCALAPPDATA%\BackdropCraft\models`，随后直接用该模型启动；输入其他内容则什么都不下载。
- 依赖是否重装由 `.venv\.startup-stamp` 里记录的锁定清单 SHA-256 与 Python 版本决定，锁定清单没变就直接跳过安装。
- 脚本默认不下载权重、不改系统代理与全局配置，只写本仓库目录和 `%LOCALAPPDATA%\BackdropCraft`。权重缺失时仍能打开工作台，但不能提交任务。
- 批处理正文是英文 ASCII：cmd.exe 按字节定位脚本行，控制台代码页不是 UTF-8 时中文行会被从中间截断，因此中文提示交给程序自己输出。
- 首次运行需要联网装依赖；已有 `.venv` 且清单未变时不联网。不想装 Python 就用 [Releases](https://github.com/pengd215/BackdropCraft/releases/latest) 的打包版，解压后双击里面的 exe。

下面是等价的显式命令，便于排查与自动化。

Windows PowerShell，在仓库根目录执行：

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m backdropcraft --data-dir .\runtime --port 8765
```

- 不传 `--port` 时自动分配空闲端口；始终仅监听 `127.0.0.1`，不接受局域网访问，关闭代理头推断和访问日志。
- 不传 `--data-dir` 时使用当前用户的应用数据目录；开发示例使用被 Git 忽略的 `runtime/`。不自动删除暂存图片或用户成品。
- 启动时在本机终端显示一次性启动链接，5 分钟内有效，不能分享；网页立即移除 fragment，再交换 HttpOnly 会话。写接口仍需同源、CSRF 与 UUID 幂等 key。刷新页面不会重新提交处理任务。
- 基础路由：`GET /health`、`POST /session/exchange`、`GET /session`、`GET /capabilities`、`POST /uploads`、`POST /assets`、`POST /assets/import`、`GET /assets/{asset_id}`、`GET /media/{media_id}`，均带 `/api/v1` 前缀。
- 扫描路由：`POST /scans`、`GET /scans/{scan_id}`、`GET /scans/{scan_id}/directories`、`GET /scans/{scan_id}/items`。
- 计划路由：`POST /plans`、`GET /plans/{plan_id}`、`GET /plans/{plan_id}/directories`、`GET /plans/{plan_id}/issues`。请求结构和继承语义见 API 设计第 6–7 节。
- 扫描和预检共用 1 个后台线程，最多接受 8 项未完成操作（含运行中）；队列满返回 429，重发沿用原幂等 key。202 仅表示已持久接受，通过 Location 查询真实状态；重启后未完成的操作标为 interrupted 对应的 failed，不自动重跑。
- 清单游标绑定资源版本和筛选条件，跨重启有效；更换筛选或版本后需重新分页。计划冻结配置、素材哈希和输入指纹，有效计划保护引用的副本；不自动删除历史或暂存文件。
- 除 health 与会话交换外所有 API 需要会话；页面外壳和本地构建资源可公开读取，但仍校验 Host/Origin。开发文档端点关闭，不提供任意文件路径下载。任务支持 job、items、directories、runs、attempts 查询，以及 queue、stats/daily；`POST /jobs/{job_id}/cancel` 和 `/retry` 需要版本、CSRF 与持久幂等 key。
- 测试使用临时目录和程序生成的图片，不上传真实商品图。依赖安装需要联网；基础 API 运行不请求第三方服务。本地页面资源和真实模型 50 张批次已做 Python 出站阻断测试，不等于 OS 级断网验收。

### 托盘常驻（v1.2.0 开发中，Windows）

打包版双击、`--desktop`、`--tray` 或 `--autostart` 启动后隐藏控制台窗口，在系统托盘常驻：

- 右键托盘图标：**打开工作台**（每次重新签发 5 分钟有效的一次性链接并打开默认浏览器；双击托盘图标同效）、查看状态（模型或仅查看历史）、切换**开机自启**（仅打包版，写当前用户 `HKCU\...\Run`，默认关闭）、退出。
- 再次双击 `BackdropCraft.exe`：发现已在运行的托盘实例后请它打开工作台并自行退出，不再提示"已有服务运行"。
- 关闭浏览器不影响服务；退出用托盘菜单"退出 BackdropCraft"。
- `--no-tray` 关掉托盘按控制台模式运行（Ctrl+C 退出）；`--tray` 让源码方式 `python -m backdropcraft` 也显示托盘；非 Windows 自动退回控制台模式。
- 运行日志：`<数据目录>\logs\backdropcraft.log`（超过 2 MiB 轮转为 `.log.1`）。

### 命令行部署顺序（给 agent 与自动化）

从仓库链接到能提交任务，按下面顺序执行（Windows PowerShell，仓库根目录）。除第 4 步必须由人确认外，其余都可以无人值守完成。

前提（脚本遇到缺失会停下提示，不会替你安装）：Windows 64 位；Python 3.12–3.14（`py -3.14` 或 PATH 里已就绪的 `python`）；Node 22 与 npm，只在首次构建前端时需要；能访问 PyPI、npm registry 与 `api.github.com`。

| 步骤 | 做什么 | 命令或说明 |
| --- | --- | --- |
| 1 | 取代码 | `git clone https://github.com/pengd215/BackdropCraft.git; cd BackdropCraft`；仓库不含模型权重与 `frontend\dist` |
| 2 | 环境与依赖 | `start_local.bat --check` 只诊断；`start_local.bat` 会建 `.venv`、按 `requirements-inference.lock` 装依赖、可编辑安装本体并构建前端。等价显式命令见上一节 |
| 3 | 手工构建前端（跳过脚本时） | `cd frontend; npm ci --no-audit --no-fund; npm run build; cd ..`；缺产物时页面只显示「前端尚未构建」 |
| 4 | 安装实验权重（**需要人确认**） | `start_local.bat --install-model u2netp`（快，约 4.4 MB）或 `u2net`（质量优先，约 168 MB）：脚本打印来源、目标路径与实验/许可限制，输入 `y` 才下载校验并直接以该模型启动。等价命令：`... -m backdropcraft.models install --model u2netp --model-dir .\models --acknowledge-experimental` |
| 5 | 无人值守启动 | `start_local.bat --model u2netp --acknowledge-experimental`；或不弹选择页、不开浏览器的 `.\.venv\Scripts\python.exe -m backdropcraft --model u2netp --acknowledge-experimental --port 8765` |
| 6 | 拿到会话 | 从 stdout 读 `一次性启动凭据… http://127.0.0.1:<端口>/#bootstrap=<token>`（5 分钟有效）；先交换会话再调 `/api/v1/...`，`GET /api/v1/health` 不需要会话 |

给 agent 的硬约束：

- **模型权重不会自动安装**：`start_local.bat` 不带 `--install-model` 时只报告缺失，桌面选择页只列本机已通过 SHA-256 校验的权重，任何启动都不会下载。`--acknowledge-experimental`（或安装提示里输入 `y`）代表用户确认「实验性 ONNX 权重、仅本地实验、非商业」；agent 必须先让用户确认，不能替用户点头。
- 权重缺失时 `GET /api/v1/capabilities` 的 `blocking_reasons` 含 `MODEL_NOT_READY` 与 `WORKER_NOT_READY`：工作台能看历史，提交任务会被拒。这是预期状态，不是脚本坏了。
- 下载走 `api.github.com` 的发布资产接口（未登录 60 次/小时/IP）。如果网络只放行 `github.com`，`models install` 会报 `MODEL_DOWNLOAD_FAILED`，只能由用户手工把 `u2netp.onnx` / `u2net.onnx` 放进 `%LOCALAPPDATA%\BackdropCraft\models\`，程序按 SHA-256 认文件，不认来源。
- 许可为 PolyForm Noncommercial 1.0.0，仅限非商业使用；把链接转给他人同样受此约束。桌面端与 `--desktop` 使用一次性启动链接里的会话；直接打开根地址拿不到 API 会话。
- 干净机器上的首次安装（无 Python、无 Node、无 `.venv`、非中文代码页、代理受限网络）尚未实机验收；只有 Windows x64 有打包产物，Mac 未构建。

### 构建并启动三页工作台

在首次联网安装前端依赖后构建，运行页面不依赖 CDN、网络字体或云端图片服务：

```powershell
cd frontend
npm ci
npm test
npm run build
cd ..
.\.venv\Scripts\python.exe -m backdropcraft --data-dir .\runtime --port 8765
```

未显式启用模型时可以查看工作台与历史，不能提交推理。按下一节安装依赖与权重后，使用以下命令启用实验队列（`--model` 可选 `u2net` 或 `u2netp`）：

```powershell
.\.venv\Scripts\python.exe -m backdropcraft --data-dir .\runtime --model u2net --model-dir .\models --acknowledge-experimental
```

不加 `--model` 时，可加 `--desktop` 走与双击相同的原生选择页；`--choose-on-startup` 强制重新询问，`--forget-startup-choice` 清除本机记忆。记忆文件是数据目录下的 `startup-choice.json`，只记录模型选择，不含密钥；权重被替换、移动或删除后记忆自动失效并重新询问。

- 打开终端显示的启动链接；默认工作台，可切换仪表盘与任务进度。输出目录使用本机绝对路径，浏览器不伪装成系统目录选择器。
- 同一数据目录最多一个服务和一个独立 CPU worker；文件夹与单图共享 SQLite 持久 FIFO，不并行推理。不要用不同数据目录启动多个服务争抢同一输出目录。
- 预检冻结配置、素材和输入摘要；提交需要精确确认全部警告。素材或输出配置改变后重新预检，已入队任务不受工作台后续编辑影响。
- 预检还会检查历史任务的成品名预留：仍在使用（任务未结束或成品还在原位）的报冲突拦住提交；成品已被你删除、且能证明那个名字确实空出来的，只报警告，确认后提交时自动释放旧预留并重跑，历史回执与归属记录保持不变。掉线的移动盘或网络盘不会被当成"已删除"，宁可拦住也不猜。
- 重启时活动任务先标为 interrupted，再按完整提交证据对账；未开始队列保留顺序，需明确确认后放行。该确认只放行 queued，不自动重试 interrupted；任务恢复须在详情页另行确认。
- 取消只作用于当前轮次，当前图片完成后不再领取下一张；失败重试只选 failed，恢复选择 failed/interrupted/pending，均不处理成功、跳过或已取消项。新轮次排队尾，不增加原任务清单总数；全任务进度与单轮进度分别展示。
- 确认时冻结任务版本、选中编号和请求体；网络重发沿用同一幂等 key，版本冲突必须刷新后重新确认。切换任务不会把待确认请求绑定到新任务，未决写请求锁定其他写操作。
- 服务正常退出等待当前图片结束；异常退出后 worker 停止继续取任务，并在写入前检查父进程。仍持有 worker 锁时拒绝第二个服务，不以删除锁文件或强杀进程绕过。
- 媒体通过已登记 ID 提供，每次读取复核文件身份及摘要，文件变更/删除返回 410；完整成品可另存副本，缩略图不能冒充原尺寸下载。
- 对账使用持久化实际提交时间，不把昨天的成品计到重启日；发布后但回执尚未持久化的窗口仍保持中断。只归档目标明确不存在的完整旧意图，并与恢复入队在同一事务提交；清理失败的已知临时文件可在下次启动再次安全清理。预览/上传资源不批量清空。
- schema v4 升级到 v5 前保存 `backdropcraft.schema-v4-*.sqlite3` 一致性备份，保留任务、素材引用与幂等历史；更高版本数据拒绝降级。数据库备份不包含外部原图、素材副本或成品，用户仍需分别备份文件。

### 原生实验预览包（不是正式安装器）

使用与目标平台一致的 64 位 Python 环境构建；不能在 Windows 交叉构建 Mac。先安装项目的 `.[packaging]` 依赖、推理锁定依赖并构建前端，构建脚本本身不安装依赖、不下载模型：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[packaging]"
.\.venv\Scripts\python.exe tools/build_bundle.py --output .\bundles\preview-001 --check
.\.venv\Scripts\python.exe tools/build_bundle.py --output .\bundles\preview-001
.\bundles\preview-001\dist\BackdropCraft\BackdropCraft.exe --open-browser
.\.venv\Scripts\python.exe tools\zip_bundle.py --bundle .\bundles\preview-001
```

- `tools/zip_bundle.py` 把整个 `dist/BackdropCraft` 打成 `BackdropCraft-<版本号>-windows-x64.zip`，就是 Release 上要传的那个文件；它只读构建产物，遇到权重后缀直接拒绝打包。
- 输出目录必须新建或为空；重复构建换一个目录，不覆盖旧包或用户数据。清单记录源码、前端、依赖和文件摘要，并附项目许可及收集到的第三方许可文本。
- 必须保留完整 `BackdropCraft` 目录，不能只复制 exe。双击后若本机已有记住的选择，直接以该模型进入工作台；没有记忆时才询问，且只列出已通过 SHA-256 校验的权重。选择“不启用模型”也会被记住，之后按 `--choose-on-startup` 可重新询问、`--forget-startup-choice` 清除记忆。实验确认被拒绝时不写入记忆。
- 默认查找顺序是 `--model-dir`、`<数据目录>\models`、开发仓库 `models/`；不随包分发权重，任何启动都不会自动下载。
- 默认数据位于 `%LOCALAPPDATA%\BackdropCraft`（Windows）或 `~/Library/Application Support/BackdropCraft`（Mac）。升级前退出旧服务并备份数据，换用新程序目录、继续使用原数据目录，不删除原图/成品。
- 此入口是未签名 onedir 实验预览，不是安装器；Mac 签名公证、Windows 干净机运行库及旧电脑兼容性仍需实机验证。不承诺 Win7、32 位或尚未构建的平台可用。

### 实验性单图处理

仅显式支持已固定摘要的 U2Net 系列权重，不设默认生产模型。先阅读下方模型来源与许可限制，确认仅用于本地实验后安装：

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-inference.lock
.\.venv\Scripts\python.exe -m backdropcraft.models install --model u2net --model-dir .\models --acknowledge-experimental
.\.venv\Scripts\python.exe -m backdropcraft.models install --model u2netp --model-dir .\models --acknowledge-experimental
.\.venv\Scripts\python.exe -m backdropcraft.models check --model u2net --model-dir .\models
.\.venv\Scripts\python.exe -m backdropcraft.processing run --input "C:\图片\商品.png" --output-root .\outputs --model u2net --model-dir .\models --data-dir .\runtime --ratio "4:3" --background "#FFFFFF"
```

- 可将 `--background` 换成 `--background-image "C:\素材\背景.png"`，另支持 `--logo`、`--watermark`；无透明像素的 Logo/水印必须显式加 `--acknowledge-opaque-overlays`。当前布局仍是内部候选参数。
- 输入/素材先安全解码与校正，再执行真实 CPU 推理；模型每次使用前检查 SHA-256，ONNX Runtime 仅加载核验后的内存字节，不自动下载、不回退到其他模型。单个会话可复用，CPU 内外线程数均固定为 1。
- 成品命名为 `原文件名.png`，例如 `商品.jpg.png`；文件名本身已以 `.png` 结尾时只替换那一层后缀，例如 `主图.PNG` 得到 `主图.png`，不再叠加成 `主图.png.png`。历史任务保留当时写盘的文件名，重试不改名。同名文件或目录存在即拒绝，不覆盖原图或成品。比例仅支持 `original`、`4:3`，主体保持原尺寸，扩展画布而非裁剪主体。
- 同目录独占临时文件 → 写 PNG/fsync/校验 → SQLite 登记提交意图 → 无覆盖硬链接发布 → 校验成品并登记回执 → 清理自身临时文件。文件系统不支持硬链接时明确失败，不降级为可覆盖写入。
- 输出 JSON 包含操作编号、模型/参数快照、输入摘要、运行时与成品回执；错误时退出码为 1。用 `python -m backdropcraft.processing show --operation-id 操作编号 --data-dir .\runtime` 查询记录，进程重启后仍可读取。
- `requires_reconciliation: true` 表示需要核对提交证据，不能当作成功或直接重跑。写出后登记失败会保留成品和临时文件；回执代表登记时的事实，不保证用户以后未改动文件。本阶段只保留对账证据，不自动恢复、删除或覆盖；文件发布与 SQLite 不是跨系统原子事务，也未完成断电恢复验收。
- 此开发命令不消费 HTTP plan，也不是持久推理队列。批量与网页操作应使用上述工作台服务；不要同时启动多份命令或与网页服务争抢同一输出目录。

显式运行真实本地模型的断网冒烟测试（测试不下载权重、不使用私人图片）：

```powershell
$env:BACKDROPCRAFT_TEST_MODEL_DIR = (Resolve-Path .\models).Path
.\.venv\Scripts\python.exe -m pytest tests/test_inference.py -k real_cpu -s
```

不设置该变量时会跳过真实模型测试；未安装可选推理依赖时也会跳过依赖这些库的测试，不能把跳过当作推理验收通过。

## 验证与发布记录

1.0.0 的回归数量、真实模型耗时测量与打包验收按阶段记录在
[docs/1.0.0/验证记录.md](docs/1.0.0/验证记录.md)；1.0.1 的产物核对、流程可用性实测与文档一致性核对记录在
[docs/1.0.1/验证记录.md](docs/1.0.1/验证记录.md)；1.1.0 的版本同步、产物核对、全量回归与未通过项说明记录在
[docs/1.1.0/验证记录.md](docs/1.1.0/验证记录.md)。README 只保留下面这条摘要，数字以这三份文件为准。

**1.1.0：后端全量（真实权重 + 原生包环境变量）1185 项通过、1 项失败、11 项因 Windows 符号链接权限跳过、1 条上游警告（用时 757.12 秒）；失败项为 50 张真实 CPU 批处理在 180 秒预算内未跑完，单独重跑 110.06 秒通过，整轮全绿本轮未达成；两个原生打包 exe 用例单独运行通过（133.82 / 149.47 秒）。前端 26 项测试、类型检查与生产构建通过；真实 u2net 与 u2netp 权重在断网条件下完成合成商品图闭环；未签名原生预览包以不带参数双击启动完成推理。**

发布包（onedir 的 `BackdropCraft/` 目录）为 1734 个文件、353,965,044 字节，对应 Release zip 为 143,659,650 字节；构建清单里 `app_version: 1.1.0`、`packages.backdropcraft: 1.1.0`、`weights_included: false`，zip 内不含任何权重。`bundles/` 与 `runtime/` 不进入仓库，任何人可按[原生实验预览包](#原生实验预览包不是正式安装器)一节复现。

还没做完的事、需要人工授权的事，逐条登记在 [docs/卡点与修复.md](docs/卡点与修复.md)，包含证据与修复方式；这一份是演进中的清单，不随版本冻结。

## 技术方案

| 层次 | 候选方案 |
| --- | --- |
| 网页 | Vue 3 + TypeScript，构建为本地静态资源 |
| 本机服务 | Python + FastAPI + Uvicorn（基础路由已实现） |
| 图像处理 | rembg + ONNX Runtime CPU + Pillow |
| 任务执行 | 单 worker 进程、顺序队列、模型会话复用 |
| 记录 | SQLite 保存任务元信息，图片保存在文件夹 |

基础开发环境版本记录在 `requirements-dev.lock`，可选 CPU 推理依赖另列于 `requirements-inference.lock`；也可通过 `.[inference]` 安装固定的三个直接依赖，但完整复现应使用锁定清单。锁定清单仅记录当前 Windows/Python 3.14 环境，不代表跨平台可安装。Windows 10 x64 是优先目标；Windows 7、32 位系统及 macOS 尚未验收，不承诺通用安装包。

## 实施顺序

1. 确认目标设备、样本图片、输出样式及可接受耗时。
2. 核验候选权重许可，在真实设备上对比 U2Netp 与 BiRefNet lite 等候选的效果、耗时和峰值内存。
3. 打通单图抠图、素材合成、比例调整与安全保存。
4. 实现目录扫描、规则继承、持久队列、任务记录与错误隔离。
5. 实现仪表盘、工作台、任务进度页并进行浏览器验收。
6. 制作分平台安装包，验证离线运行和升级保留记录。

## 代码与模型许可

本项目原创代码和文档采用 [PolyForm Noncommercial License 1.0.0](LICENSE)，属于**源码公开、仅限非商业使用**的项目，不是 OSI 定义的开源许可。

- 允许符合许可证条款的非商业学习、研究、使用、修改与分发。
- 本许可证不授予商业使用权。商业用途需事先取得相关权利人的单独书面授权；当前不提供自动购买授权的入口。
- 为经营性店铺处理商品图、用于商业生产或提供商业图片处理服务，不能仅因软件免费或没有直接收取处理费用就视为非商业使用。
- 分发时必须附带许可证全文或其官方地址，并保留许可证要求传递的通知。
- 以上为说明摘要，不修改许可证；具体权利、非商业组织条款、条件及例外以 [LICENSE](LICENSE) 原文为准。

第三方代码、模型权重和用户素材分别适用各自的许可。本项目的非商业限制不改变第三方内容的原始许可，也不限制他人直接按原许可使用第三方内容；它们是否可以随本项目分发仍须独立核验。

- rembg 的 MIT 许可不替代模型权重许可。
- U2Netp 仅作为显式选择的本地实验模型；BiRefNet / lite 尚未接入。没有默认生产模型，也未完成真实商品图质量评估。
- 不默认引入需要额外商业授权的 BRIA 权重，也不在缺失模型时自动回退到它。
- 本仓库不分发模型权重，不作第三方权利无风险保证；推理依赖安装与实验权重下载不会改变本项目的非商业限制。

实验权重固定信息（2026-12-08）：

| 项目 | u2netp（快速） | u2net（推荐，质量优先） |
| --- | --- | --- |
| 本地模型 ID | `u2netp-rembg-v0.0.0` | `u2net-rembg-v0.0.0` |
| 文件来源 | [rembg 发布资产 u2netp.onnx](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx)，资产编号 `85857953` | [rembg 发布资产 u2net.onnx](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx)，资产编号 `85857932` |
| 文件大小 | 4,574,861 字节 | 175,997,641 字节 |
| 上游记录 MD5 | `8e83ca70e441ab06c318d82300c84806` | `60024c5c889badc19c04ad937298a77b`（rembg `2.0.89` 内置 pooch 校验值） |
| 固定 SHA-256 | `309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8` | `8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491` |
| SHA-256 来源 | 本地下载后匹配上游 MD5/大小并计算，不冒充发布者签名或上游提供的 SHA-256 | 同左（经 `api.github.com` 资产接口下载，`github.com` 直连在本机不可达） |
| 适配器 | rembg `2.0.89` 的 U2netSession 归一化与后处理（`input.1` 为 `[1,3,320,320]`、首输出 `[1,1,320,320]`，本项目额外检查 NaN/Inf、常量预测并保留原 Alpha） | 同左，两个权重的输入/输出形状与归一化参数一致，共用一个适配器 |
| 许可证据 | [U-2-Net 作者确认代码与已发布模型采用同一许可](https://github.com/xuebinqin/U-2-Net/issues/208#issuecomment-847883906)，[固定版本 Apache-2.0 原文](https://github.com/xuebinqin/U-2-Net/blob/ac7e1c817ecab7c7dff5ce6b1abba61cd213ff29/LICENSE) | 同左（同一作者、同一仓库发布的权重） |
| 未解决边界 | 原始 checkpoint → 转换工具/版本 → 当前 ONNX 的完整可复现链仍不充分；训练数据权利也不能由代码许可推导 | 同左 |

这些证据支持实验选型，不等于已证明转换资产全部权利或适合商业分发。安装命令需要明确确认实验性质；生产默认模型及权重打包仍须另行审查。

## 本地文件约定

- 模型权重、虚拟环境、依赖目录、数据库、日志和构建产物不提交到 Git。
- 本地私有样本及运行数据可放在被忽略的 `data/`，模型可放在被忽略的 `models/`。
- 不全局忽略图片，以便后续提交有权公开的界面资源和测试图片；真实商品图提交前需确认授权及敏感信息。
- 密钥和本机配置放在 `.env` 等被忽略文件中；示例配置不得包含真实凭证。
- `.gitignore` 只是辅助，提交前仍需检查文件内容。

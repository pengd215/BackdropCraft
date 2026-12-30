# BackdropCraft

**[下载 BackdropCraft v1.3.1 · Windows 10/11 x64](https://github.com/pengd215/BackdropCraft/releases/download/v1.3.1/BackdropCraft-Setup-1.3.1-x64.exe)** ｜ 让产品图换背景，简单、有序、默认本机处理。

本地运行的商品图批量处理工具：AI 抠图、背景替换、Logo、图片水印与画布比例调整，默认全部在你自己的电脑上完成，图片不上传云端，不登录、不联网也能用。只有你主动在「模型设置」选择外部 API 模型并填写自带 API Key 时，图片才会发送给你选择的厂商。

Local-first product image processing — AI background removal, batch compositing, logos and watermarks, running entirely on your own machine.

> **许可说明**　本版本的项目自有代码和文档采用 [GNU GPL 第 3 版](LICENSE)（`GPL-3.0-only`）。允许商业使用。分发受许可覆盖的程序时须遵守 GPL，分发二进制时须按许可提供对应源码。旧版本及第三方内容的许可见[代码与模型许可](#代码与模型许可)。

## 普通用户安装桌面版

在 [1.3.1 发布页](https://github.com/pengd215/BackdropCraft/releases/tag/v1.3.1) 可获取安装向导、校验文件、备用 ZIP 和对应源码。

**推荐使用 Windows 10/11 x64 安装向导**。下载一个文件 `BackdropCraft-Setup-1.3.1-x64.exe`，双击后按提示安装，保留默认的桌面快捷方式即可。无需解压、运行脚本或安装开发工具。本版安装包尚未签名，请从可信发布渠道获取并核对 SHA256。若系统策略阻止安装，请联系设备管理员。

**安装包约 52 MB**，不包含模型。首次体验建议先选快速模式（约 4.4 MB）或高清模式（约 168 MB）；需要更强的镂空与细边可选增强模式 BiRefNet（约 214 MB，CPU 较慢）。只想查看界面时，可以选择「仅查看历史」。

安装器会检查 .NET Framework 4.6.2 和 WebView2。若缺少 WebView2，确认后由微软引导程序联网安装。若系统缺少 .NET Framework，请先通过 Windows 更新补齐。首次打开 BackdropCraft 时，选择快速、高清或增强模式，确认模型说明后下载。已下载模型也可从本地目录加载。

升级时先退出 BackdropCraft，再双击新版安装包。向导安装在当前用户的 `%LOCALAPPDATA%\Programs\BackdropCraft\Desktop`。卸载请在 Windows 设置的“应用”中搜索“BackdropCraft”。卸载保留原图、成图、模型、设置及任务记录。此前手动解压或脚本安装的旧版目录也会保留。

### 检查更新

打开「系统设置 → 软件更新 → 检查更新」。可查看更新说明、选择比当前版本更高的稳定版或体验版。首次使用此功能需先取得带该入口的版本。开发分支提交不会触发更新提醒。**检查更新需要访问 GitHub，若提示失败请先开启系统代理后重试。**

默认手动检查。勾选启动时自动检查后，每 24 小时最多自动查询一次。检查只访问本项目的 GitHub 公开发布信息，版本记录和偏好保存在本机。新稳定版有安装包和校验文件时，系统设置旁会出现小蓝点。可跳过当前推荐，也可随时恢复提醒。

点击「应用内下载」会把安装包下载到 `%LOCALAPPDATA%\BackdropCraft\updates\`，显示进度并支持取消；下载完成后按发布页 `.sha256` 文件校验 SHA256。校验通过后点击「退出并安装」：程序会等任务队列空闲，自动退出窗口、托盘与本机服务，再启动已校验的安装程序；若仍有任务处理中、目录检查或模型设置未完成，会提示等待，不会强制中断任务。关闭更新弹窗后下载会继续。

若下载或校验失败、或系统受限无法自动启动安装程序，仍可用「浏览器下载安装包」手动安装：等所有任务完成，**先从托盘图标右键选择「退出」**（不能只关窗口），核对 SHA256 后双击安装。若旧程序仍在运行，安装向导会提示并可点击「重试」继续。**应用内一键更新从 v1.3.1 起提供；1.3.0 及更早版本需要手动安装一次 1.3.1。** 若网络受限，应用会提示需要开启代理，仍可继续出图。

### 外部 API 模型（自带密钥，可选）

顶部「模型设置」统一选择本机模型或外部 API 模型，支持 **腾讯云数据万象（商品抠图）**、**火山引擎 AI MediaKit（智能抠图）**、**fal.ai（BiRefNet v2）** 与 **Photoroom**：

- 选择外部模型后填写自己的凭据（不是 BackdropCraft 账号，不需要充值）：腾讯云需填写 SecretId、SecretKey、COS 存储桶（名称-APPID）与 Region；火山引擎填写 AI MediaKit 的控制台 API Key；fal.ai / Photoroom 填写 API Key。点击「测试连接」或「测试并启用」；测试会向厂商发送一张 256×256 测试图，可能产生少量费用。成功后凭据使用 **Windows DPAPI（绑定当前用户）** 加密保存在本机数据库，界面只显示脱敏摘要（如存储桶/地域/后 4 位）。
- 开关随时可清除：即使 Key 未保存、测试失败或界面处于错误状态，也可以点「清除密钥」清空输入并删除已保存 Key；若正在使用该外部模型会自动切回本机模型。任务处理中服务端会拒绝清除。
- 启用后图片会离开本机并发送给所选厂商，由用户自行承担厂商条款、费用与额度；API Key 不会上传到 BackdropCraft。模型设置里有同样的隐私说明。
- 当前模型为外部模型时，计划快照会冻结引擎与版本；厂商只返回透明结果，BackdropCraft 只取其 alpha 并缩放到原图尺寸，商品原始像素、本地排版/亮度/水印/导出流程不变。
- 腾讯云使用你自己的 COS 存储桶临时上传原图（`backdropcraft-temp/` 前缀），调用 `GoodsMatting` 后删除临时对象；需已开通 COS 与数据万象商品抠图权限。火山引擎通过 `mediakit://` 预签名上传后调用同步抠图接口；临时媒体按火山引擎规则清理。
- 检查更新或测试外部连接失败时，先确认网络；无法访问 GitHub 或厂商服务时请开启系统代理后重试。

### 备用 ZIP 安装方式

1. 在 Windows 10/11 x64 上，下载附件 `BackdropCraft-Desktop-Setup-<版本号>.zip`，将外层 ZIP 全部解压到本机普通目录。请保留里面的 ZIP 文件原样。
2. 双击 `Install-BackdropCraft.cmd`。若提示缺少 [Microsoft WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)，安装微软提供的 Evergreen Runtime 后再试。无需 Git、Python 或 Node.js。
3. 双击桌面「BackdropCraft」。首次使用时选择快速、高清或增强模式，阅读实验模型说明并确认下载。程序不会默认下载模型。若安装脚本受系统策略限制，可手动解压内层 `BackdropCraft-windows-x64.zip`，保留整个文件夹并打开其中的 `BackdropCraft.exe`。
4. 安装后应用存放在 `%LOCALAPPDATA%\Programs\BackdropCraft`，模型与历史保存在 `%LOCALAPPDATA%\BackdropCraft`。升级保留旧程序目录以供回退。首次使用需联网下载，已有本地模型可直接选择。

### Windows 版占用参考

下表来自一台约 16 GB 内存的 Windows 11 x64 电脑，使用 v1.2.0.dev1 独立窗口包分别冷启动两个模型，在隔离目录通过本机任务接口提交同一张 2000 × 2000 JPEG，输出 4∶3 白底 PNG。每约 0.2 秒采样一次，统计 BackdropCraft 主进程、模型进程、窗口和关联 WebView2 子进程的工作集之和。共享内存可能重复计数，采样也可能遗漏短时峰值。不同图片、预览和系统负载下会有波动。

| 模式 | 模型就绪后 8 秒中位数 | 处理单图峰值 | 保存后 6 秒中位数 | 模型磁盘空间 |
| --- | ---: | ---: | ---: | ---: |
| 快速 | 704 MiB | 1.24 GiB | 1.05 GiB | 4.4 MiB |
| 高清 | 704 MiB | 1.45 GiB | 1.36 GiB | 168 MiB |

高清模式在保存后短时达到 1.51 GiB。模型首次推理会再分配内存，加载阶段的占用不能代表完整工作负载。该开发包下载约 138 MiB，解压程序约 339 MiB。建议准备 8 GB 以上内存，常处理高分辨率照片建议 16 GB，安装及更新预留 2 GB 空间，另算原图、成图、历史备份、缓存和可能需要安装的 WebView2。以上为使用建议，尚未验证最低硬件要求。

## 让你的 Agent 安装 BackdropCraft

可以把这句话连同链接交给能在本机操作的 Agent。

> 请按 https://github.com/pengd215/BackdropCraft 中的 AGENTS.md，在我的 Windows 电脑上安装 BackdropCraft 独立窗口版，创建桌面图标并打开，保留原有任务和图片。需要我确认模型时告诉我。

桌面版支持 Windows 10/11 x64。安装脚本见 [Install-BackdropCraft.ps1](Install-BackdropCraft.ps1)，使用说明见 [AGENTS.md](AGENTS.md)。**本功能需要最新稳定 Release 提供独立窗口版 ZIP 和 SHA256 两份附件**。旧版附件不适用。首次启用模型需在工作台确认。安装只影响当前用户，无需自行安装 Python 或 Node.js。

独立窗口使用 [Microsoft WebView2](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) 显示现有工作台，本机服务仅监听回环地址。双击「BackdropCraft」可唤回窗口，点关闭后可以选择退出或保留后台任务。未加载桌面组件时会尝试打开默认浏览器。

## 效果展示

同一张实拍商品图，处理前与 1.0.0 成品（纯色背景 `#FFFFFF`、u2net 权重、原图尺寸 800×800、本机单张约 3.7 秒）：

| 处理前 | 处理后 |
| --- | --- |
| ![处理前](images/product_before.png) | ![处理后](images/product_after.png) |

界面里的绝对路径已遮盖处理；未遮盖的原始截图保存在 `images/originals/`，不随仓库分发。抠图质量由权重与实拍条件决定，程序不会自评效果，请以你自己的商品图判断。

## 快速开始（Windows 双击即用）

**v1.2.0** 可直接在工作台安装或切换模型。安装完成后双击桌面「BackdropCraft」即可打开独立窗口。

1. 源码用户双击 `start_local.bat`。使用 Windows 便携 ZIP 时，解压整个 `BackdropCraft` 文件夹，再双击里面的 `BackdropCraft.exe`。
2. 首次进入工作台，选择「高清模式」或「快速模式」。有可用的本机模型时优先显示已校验的选项，同一模型只列一次。已下载的文件也可在「本机模型目录」中选择文件夹或粘贴完整路径。
3. 勾选实验模型说明后，点击「启用模型」。缺少所选模型时按钮显示「下载并启用」。只有点击后才会联网下载所选权重，放入 `%LOCALAPPDATA%\BackdropCraft\models`。校验失败不会覆盖已有文件。下载时可取消，关闭设置窗口则继续在后台处理。
4. 在工作台选择原图。单图默认保存至系统桌面，可点「选择目录」指定其他路径，再点「恢复桌面」切回。自选路径在当前工作台会话内有效。批量独立输出模式需指定输出目录，右侧设置背景、Logo、水印与比例。点「常用方案」可保存并复用这四项，图片和目录保持当前选择。
   - 单图保存到桌面时会取名为 `商品-成图.png`，重名会续为 `商品-成图 (2).png`。若系统桌面不可用，请选择本机普通文件夹。单图可以拖入或点选，确认排版后点「检查并处理」。连续处理时可勾选「选图后自动处理」，配置齐全且检查通过就会开工。遇到警告仍需确认。
   - 批量可选择文件夹自动扫描，或粘贴路径后点「扫描」。按自然顺序列出产品。勾选需要处理的产品，点「检查并开始批量处理」。
   - 默认每个一级子文件夹代表一个产品，深层原图归到同一产品。总目录散图单列一组。首次编号从 1 开始，例为 `Shooting_1/产品成图/001-01.png`。原文件夹和原图名称保留。取消「保存到各产品的『产品成图』文件夹」即可改用独立输出目录。
   - 同一台电脑和数据目录会记住已提交批次中扫描到的编号。补拍自动续号，移动或改名会视为新路径。关闭自动编号时保留原文件名，非 PNG 追加 `.png`。
   - 再次检查时可跳过或二次确认覆盖本机已核验的成图。手动改过的成图和来源不明的目录会受保护。请保留成图目录中的管理标记和 `.bak` 历史文件，覆盖后旧版本会继续占用空间。
   - 在任务详情点「处理临时单图」，单独配置水印和保存目录。默认等当前图片结束后优先处理单图，随后继续批量。右上角「系统设置」可关闭单图优先、切换中文或英文。
   - 在任务详情展开「产品进度」查看异常产品。点「查看失败项」打开图片详情，按提示修好原图并放回原路径，再点「修复后重新扫描此图」。程序重新核对目录，只为该图创建新任务。
   - 整批图片用相同背景、Logo 和水印时，选「统一素材」。若鞋子要用白底、箱包要用蓝底，先把两类商品放进不同的子文件夹，扫描后选「按子目录配置」。在「全局默认」设白底，再选「箱包」，把背景改为「单独设置」并选蓝色。箱包下面的新品也会跟着用蓝色，其他素材仍跟随上级。画布比例对整批生效。
   - 切回「统一素材」会暂时停用子目录规则，当前草稿保留。同一产品目录重扫时保留仍存在的配置。更换输入目录或在独立输出模式重扫会清空目录规则。产品勾选决定提交范围，查看目录只改变预览。
   - 在「任务进度」按本机日期筛选，起止选同一天即可查看当天任务。点「清空日期」保留类型和状态筛选。
   - 成品自动写入输出目录。在任务详情拖动分隔线查看前后差异，扩展画布后默认并排显示。批量可逐张翻看。「另存副本」会再下载一份。
5. 可选「仅查看历史」跳过模型。下次启动沿用上次成功的选择。想切换模式或重新启用时，点工作台右上角「模型设置」即可。切换前请等待任务完成，切换后需重新检查未提交的配置。
6. 独立窗口点右上角关闭，选「是」退出，选「否」保留后台处理。双击桌面「BackdropCraft」可重新打开。浏览器版可右键托盘图标退出。控制台模式下用 `Ctrl+C` 退出。请勿分享启动链接。

拿的是源码而不是 Release 压缩包（`git clone` 或下载 zip 后解压）时，双击仓库根目录的 `start_local.bat` 走同一条启动流程，前提是本机已有 Python 3.12–3.14（首次构建前端还需 Node 22）；想省掉手动找权重的步骤，可在终端运行 `start_local.bat --install-model u2netp`，它先问 `y/N` 再下载并校验。细节见[一键启动](#一键启动start_localbat)与[命令行部署顺序](#命令行部署顺序给-agent-与自动化)。

## 界面导览

![1.2.0 工作台与侧栏 GitHub Star 入口](images/workbench_120.png)

| 页面 | 截图 |
| --- | --- |
| Windows 独立窗口首次启动 | ![BackdropCraft 窗口](images/desktop_first_run.png) |
| 首次启动与模型设置（v1.2.0 开发版） | ![选择抠图模式](images/model_setup.png) |
| 产品清单与编号预览（v1.2.0 开发版） | ![产品批处理](images/products.png) |
| 确认已有成图（v1.2.0 开发版） | ![跳过或确认覆盖](images/product_confirmation.png) |
| 产品进度与异常定位（v1.2.0 开发版） | ![查看各产品进度](images/product_progress.png) |
| 工作台与常用方案入口（v1.2.0 开发版） | ![工作台](images/workbench_v2.png) |
| 子目录素材来源（v1.2.0 开发版） | ![目录素材](images/directory_materials.png) |
| 按创建日期筛选任务（v1.2.0 开发版） | ![按日期筛选](images/job_date_filter.png) |
| 同尺寸原图与成品滑动对比（v1.2.0 开发版） | ![成品对比](images/compare_v2.png) |

以下为 v1.1.0 界面。

| 页面 | 截图 |
| --- | --- |
| 仪表盘：今日处理量、当前任务、今日创建的任务 | ![仪表盘](images/dashboard.png) |
| 工作台 · 文件夹批量：输入/输出目录、文件清单、素材配置 | ![文件夹批量](images/workbench_batch.png) |
| 工作台 · 单图处理：拖入一张商品图，右侧配置素材 | ![单图处理](images/workbench_single.png) |
| 工作台 · 素材配置：Logo 与水印未选择时的可操作提示 | ![素材配置](images/workbench_materials.png) |
| 任务进度：等待队列、按类型/状态/时间筛选全部任务 | ![任务进度](images/jobs_list.png) |
| 任务详情：成功/失败/跳过/中断计数、图片明细与轮次记录 | ![任务详情](images/job_detail.png) |

## 当前状态

**v1.3.1（2026-12-30）** 新增应用内一键更新：软件更新弹窗可下载安装包到 `%LOCALAPPDATA%\BackdropCraft\updates\`，按发布页 SHA256 校验后「退出并安装」；任务处理中、排队、目录检查或模型设置未完成时会提示等待，不强制中断；保留浏览器下载回退与代理提示。其余功能与 v1.3.0 相同（BiRefNet-lite、BYOK 外部模型、新手引导、排版与亮度流程）。安装程序尚未签名，模型需用户自行确认启用。

- 已实现：回环服务、一次性会话、Host/Origin/CSRF 检查、能力查询、单图/素材接收、素材路径导入、受控缩略图及 SQLite 持久幂等记录。
- 已实现 scan/plan API：有界后台准备、持久扫描清单、目录逐项继承、素材排除、内容指纹/画布/输出冲突预检、生效规则和问题分页查询；不创建输出目录或成品。
- 已实现单图处理链：固定来源/摘要的显式实验模型安装、CPU 推理与会话复用、原 Alpha 保留、纯色/图片背景、Logo/水印确认、原尺寸/1:1/4:3 合成、产品亮度 50%–200%、无覆盖 PNG 保存、持久提交意图与回执查询。
- 已实现任务接口与三页工作台：HTTP 计划确认提交、持久优先队列、job/run/attempt、目录/状态分页、今日统计、受控成品预览与下载。显式启用实验模型后由独立进程真实推理；未启用时只允许查看历史。
- 已实现当前图片结束后取消、排队取消、全部/选中失败重试、未完成项恢复与独立轮次记录；保留精确范围和版本确认，不自动扩大范围。重启后先核对持久回执，只有身份/内容/配置/实际提交时间一致才补记成功。
- 状态查询按“文件身份 + 30 秒 TTL”复核权重摘要，避免大权重让每秒轮询反复全量哈希；每张图推理前仍完整校验字节，身份变化立即重算。
- 三个已核验实验权重（u2net、birefnet-lite、u2netp）本机安装后即可被自动发现，首次确认实验/许可限制后记住选择；程序包与仓库都不含权重。源码启动可用 `start_local.bat --install-model u2netp` 显式安装（先问 `y/N`）。
- 删除成品后同名可以重跑：历史任务的成品预留只有在「已登记回执 + 任务已终态 + 卷可见且名字确实不在原位」时才随下次提交释放，预检以警告 `OUTPUT_RESERVATION_STALE` 提前呈现、活占用仍阻断；运行中任务、缺回执和掉线卷保持占用。成品名只替换最后一层 `.png`（`主图.PNG` → `主图.png`），历史 `.png.png` 任务保留原名仍可重试。
- 产品模式支持手动确认跳过。独立目录按原冲突规则处理。物理断电、OS 级断网、普通用户安装和多平台验收未完成。
- 本版本自有代码和文档采用 GPL-3.0-only。较早发布的副本按随附许可使用。

## 后续版本计划

后续按[开发规范](开发规范.md)的分支规则推进，当前候选内容：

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
├── LICENSE                # GPL-3.0-only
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

Windows 桌面版从 1.2.0.dev4 起使用图形子系统，主程序和模型进程均无需控制台。双击或使用 `--desktop`、`--tray`、`--autostart` 启动后在系统托盘常驻。

- 右键托盘图标：**打开工作台**（每次重新签发 5 分钟有效的一次性链接并打开默认浏览器；双击托盘图标同效）、查看状态（模型或仅查看历史）、切换**开机自启**（仅打包版，写当前用户 `HKCU\...\Run`，默认关闭）、退出。
- 再次双击 `BackdropCraft.exe`：发现已在运行的托盘实例后请它打开工作台并自行退出，不再提示"已有服务运行"。
- 关闭浏览器不影响服务；退出用托盘菜单"退出 BackdropCraft"。
- 源码启动时 `--no-tray` 关掉托盘按控制台模式运行（Ctrl+C 退出）；`--tray` 让源码方式 `python -m backdropcraft` 也显示托盘；非 Windows 自动退回控制台模式。
- 运行日志：`<数据目录>\logs\backdropcraft.log`（超过 2 MiB 轮转为 `.log.1`）。

### 源码开发环境部署（仅开发及调试）

普通用户使用文首的桌面安装流程。开发者需要运行源码时，按下面顺序执行（Windows PowerShell，仓库根目录）。除第 4 步必须由人确认外，其余都可以无人值守完成。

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

- **模型权重不会自动安装**：`start_local.bat` 不带 `--install-model` 时只报告缺失，工作台需要勾选说明并点击「下载并启用」才下载，任何启动都不会自动下载。`--acknowledge-experimental`（或安装提示里输入 `y`）代表用户确认「实验性 ONNX 权重的质量与来源限制」；agent 必须先让用户确认，不能替用户点头。
- 权重缺失时 `GET /api/v1/capabilities` 的 `blocking_reasons` 含 `MODEL_NOT_READY` 与 `WORKER_NOT_READY`：工作台能看历史，提交任务会被拒。这是预期状态，不是脚本坏了。
- 下载走 `api.github.com` 的发布资产接口（未登录 60 次/小时/IP）。如果网络只放行 `github.com`，`models install` 会报 `MODEL_DOWNLOAD_FAILED`，只能由用户手工把 `u2netp.onnx` / `u2net.onnx` 放进 `%LOCALAPPDATA%\BackdropCraft\models\`，程序按 SHA-256 认文件，不认来源。
- 项目自有代码和文档使用 GPL-3.0-only。模型和第三方组件另按各自许可处理。启动链接仅在本机使用，请勿对外分享。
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

不加 `--model` 时，可加 `--desktop` 使用与双击相同的工作台模型设置；`--choose-on-startup` 强制重新询问，`--forget-startup-choice` 清除本机记忆。记忆文件是数据目录下的 `startup-choice.json`，只记录模型选择，不含密钥；权重被替换、移动或删除后记忆自动失效并重新询问。

- 打开终端显示的启动链接；默认工作台，可切换仪表盘与任务进度。输出目录使用本机绝对路径，浏览器不伪装成系统目录选择器。
- 同一数据目录最多一个服务和一个独立 CPU worker；文件夹与单图共享 SQLite 持久队列，依次推理。单图优先默认开启，同类任务按提交顺序执行。连续提交单图会延迟批量任务。不要用不同数据目录启动多个服务争抢同一输出目录。
- 预检冻结配置、素材和输入摘要；提交需要精确确认全部警告。素材或输出配置改变后重新预检，已入队任务不受工作台后续编辑影响。
- 独立输出目录预检还会检查历史任务的成品名预留：仍在使用（任务未结束或成品还在原位）的报冲突拦住提交；成品已被你删除、且能证明那个名字确实空出来的，只报警告，确认后提交时自动释放旧预留并重跑，历史回执与归属记录保持不变。掉线的移动盘或网络盘不会被当成"已删除"，宁可拦住也不猜。
- 重启时活动任务先标为 interrupted，再按完整提交证据对账；未开始队列保留顺序，需明确确认后放行。该确认只放行 queued，不自动重试 interrupted；任务恢复须在详情页另行确认。
- 取消只作用于当前轮次，当前图片完成后不再领取下一张；失败重试只选 failed，恢复选择 failed/interrupted/pending，均不处理成功、跳过或已取消项。新轮次排队尾，不增加原任务清单总数；全任务进度与单轮进度分别展示。
- 确认时冻结任务版本、选中编号和请求体；网络重发沿用同一幂等 key，版本冲突必须刷新后重新确认。切换任务不会把待确认请求绑定到新任务，未决写请求锁定其他写操作。
- 服务正常退出等待当前图片结束；异常退出后 worker 停止继续取任务，并在写入前检查父进程。仍持有 worker 锁时拒绝第二个服务，不以删除锁文件或强杀进程绕过。
- 媒体通过已登记 ID 提供，每次读取复核文件身份及摘要，文件变更/删除返回 410；完整成品可另存副本，缩略图不能冒充原尺寸下载。
- 对账使用持久化实际提交时间，不把昨天的成品计到重启日；发布后但回执尚未持久化的窗口仍保持中断。只归档目标明确不存在的完整旧意图，并与恢复入队在同一事务提交；清理失败的已知临时文件可在下次启动再次安全清理。预览/上传资源不批量清空。
- schema v4 升级到 v5 前保存 `backdropcraft.schema-v4-*.sqlite3` 一致性备份，保留任务、素材引用与幂等历史；更高版本数据拒绝降级。数据库备份不包含外部原图、素材副本或成品，用户仍需分别备份文件。

### 图标维护

工作台使用 [品牌矢量图](frontend/public/assets/brand.svg)。更新时将同一图形同步到离线原型，并在已安装 Edge 和 playwright-core 的维护环境中执行 `node tools/render_icons.cjs`，生成网页图标和 Windows 多尺寸 ICO。普通安装和打包使用仓库中已生成的文件。窗口、托盘和程序沿用同一 ICO，桌面快捷方式从程序读取图标。

### 独立窗口版构建与发布

Windows 维护者使用 64 位 .NET Framework 编译器及已锁定的 [WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.2903.40)。完成打包依赖安装和前端构建后执行以下命令。SDK 文件校验由 `tools/build_window.ps1` 执行。

```powershell
Invoke-WebRequest -Uri https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg -OutFile sdk.zip
python tools/build_bundle.py --output bundles/desktop --target windows-x64 --webview2-sdk sdk.zip
python tools/zip_bundle.py --bundle bundles/desktop --desktop
python tools/build_installer.py --bundle bundles/desktop
```

如需含模型的本地测试安装包，另运行 `python tools/build_installer.py --bundle bundles/desktop --with-models models`。只包含匹配固定大小和 SHA-256 的 u2net.onnx、u2netp.onnx，外加来源说明和许可文本。安装器将模型放在当前用户的模型目录，升级及卸载保留，程序主体、源码包和普通 ZIP 不含模型。此构建不会自动发布。

安装向导使用 [Inno Setup](https://jrsoftware.org/isinfo.php) 6.7.4 构建。构建脚本在 `.cache/setup` 缓存便携编译器和简体中文翻译，校验固定的 SHA256，并检查微软 WebView2 引导程序的数字签名。构建需要联网取得缺少的输入。标准安装器包含引导程序，不含模型及完整 WebView2 运行时。

发布者需在同一正式 Release 上传以下六个文件，保留文件名，在下载页明确标出安装包和对应源码。CI 工件不会自动发布。校验和用于发现文件损坏，开发包尚未签名。

- `BackdropCraft-Setup-<版本号>-x64.exe` 和同名 `.exe.sha256` 校验文件，普通用户优先使用 EXE。
- `BackdropCraft-Desktop-Setup-<版本号>.zip` 作为备用安装包。
- `BackdropCraft-windows-x64.zip` 及 `BackdropCraft-windows-x64.zip.sha256` 供 Agent 自动安装。
- `BackdropCraft-<版本号>-source.zip` 提供与本次构建一起保存的项目源码及构建脚本。发布前核对依赖的对应源码、分发许可、署名及额外义务。为同一二进制提供下载期间，持续提供相应的源码下载。

### 原生实验预览包（不是正式安装器）

使用与目标平台一致的 64 位 Python 环境构建；不能在 Windows 交叉构建 Mac。先安装项目的 `.[packaging]` 依赖、推理锁定依赖并构建前端，构建脚本本身不安装依赖、不下载模型：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[packaging]"
.\.venv\Scripts\python.exe tools/build_bundle.py --output .\bundles\preview-001 --check
.\.venv\Scripts\python.exe tools/build_bundle.py --output .\bundles\preview-001
.\bundles\preview-001\dist\BackdropCraft\BackdropCraft.exe --open-browser
.\.venv\Scripts\python.exe tools\zip_bundle.py --bundle .\bundles\preview-001
```

- 发布 Windows 桌面版时，为上述构建命令指定 `--target windows-x64 --webview2-sdk <已核验的 SDK 路径>`。运行 `tools/zip_bundle.py --bundle <构建目录> --desktop` 生成一键安装 ZIP、校验文件、备用安装包与源码，再用 `tools/build_installer.py --bundle <构建目录>` 构建轻量安装向导及其校验文件。
- 输出目录必须新建或为空；重复构建换一个目录，不覆盖旧包或用户数据。清单记录源码、前端、依赖和文件摘要，并附项目许可及收集到的第三方许可文本。
- 必须保留完整 `BackdropCraft` 目录，不能只复制 exe。双击后若本机已有记住的选择，直接以该模型进入工作台；无有效记忆时在工作台选择模式。「仅查看历史」也会被记住，之后可从工作台重新设置，或用 `--choose-on-startup` 可重新询问、`--forget-startup-choice` 清除记忆。实验确认被拒绝时不写入记忆。
- 默认查找顺序是 `--model-dir`、`<数据目录>\models`、开发仓库 `models/`。轻量版不含模型，任何启动都不会自动下载。
- 默认数据位于 `%LOCALAPPDATA%\BackdropCraft`（Windows）或 `~/Library/Application Support/BackdropCraft`（Mac）。升级前退出旧服务并备份数据，换用新程序目录、继续使用原数据目录，不删除原图/成品。
- 此入口是未签名 onedir 实验预览，不是安装器；Mac 签名公证、Windows 干净机运行库及旧电脑兼容性仍需实机验证。不承诺 Win7、32 位或尚未构建的平台可用。

### 实验性单图处理

仅显式支持已固定摘要的 U2Net 系列与 BiRefNet-lite 权重，不设默认生产模型。先阅读下方模型来源与许可限制，确认仅用于本地实验后安装：

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-inference.lock
.\.venv\Scripts\python.exe -m backdropcraft.models install --model u2net --model-dir .\models --acknowledge-experimental
.\.venv\Scripts\python.exe -m backdropcraft.models install --model u2netp --model-dir .\models --acknowledge-experimental
.\.venv\Scripts\python.exe -m backdropcraft.models install --model birefnet-lite --model-dir .\models --acknowledge-experimental
.\.venv\Scripts\python.exe -m backdropcraft.models check --model u2net --model-dir .\models
.\.venv\Scripts\python.exe -m backdropcraft.processing run --input "C:\图片\商品.png" --output-root .\outputs --model u2net --model-dir .\models --data-dir .\runtime --ratio "4:3" --background "#FFFFFF"
```

- 可将 `--background` 换成 `--background-image "C:\素材\背景.png"`，另支持 `--logo`、`--watermark`；无透明像素的 Logo/水印必须显式加 `--acknowledge-opaque-overlays`。当前布局仍是内部候选参数。
- 输入/素材先安全解码与校正，再执行真实 CPU 推理；模型每次使用前检查 SHA-256，ONNX Runtime 仅加载核验后的内存字节，不自动下载、不回退到其他模型。单个会话可复用；u2net/u2netp 内外线程数均为 1，BiRefNet-lite 使用 4 个 intra-op 线程、1 个 inter-op 线程。
- 成品命名为 `原文件名.png`，例如 `商品.jpg.png`；文件名本身已以 `.png` 结尾时只替换那一层后缀，例如 `主图.PNG` 得到 `主图.png`，不再叠加成 `主图.png.png`。历史任务保留当时写盘的文件名，重试不改名。同名文件或目录存在即拒绝，不覆盖原图或成品。比例支持 `original`、`1:1`、`4:3`，主体保持原尺寸，扩展画布而非裁剪主体。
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
[docs/1.1.0/验证记录.md](docs/1.1.0/验证记录.md)。

**[1.2.0 验证记录](docs/1.2.0/验证记录.md)** 记录 Windows x64 构建、测试和已知限制。

Windows 桌面程序目录共 1,399 个文件，136,712,352 字节。安装向导共 52,086,287 字节。均不含模型。

还没做完的事、需要人工授权的事，逐条登记在 [docs/卡点与修复.md](docs/卡点与修复.md)，包含证据与修复方式；这一份是演进中的清单，不随版本冻结。

## 技术方案

| 层次 | 候选方案 |
| --- | --- |
| 网页 | Vue 3 + TypeScript，构建为本地静态资源 |
| 本机服务 | Python + FastAPI + Uvicorn（基础路由已实现） |
| 图像处理 | ONNX Runtime CPU + NumPy + Pillow，按 rembg 校验输入归一化 |
| 任务执行 | 单 worker 进程、顺序队列、模型会话复用 |
| 记录 | SQLite 保存任务元信息，图片保存在文件夹 |

基础开发环境版本记录在 `requirements-dev.lock`，可选 CPU 推理依赖另列于 `requirements-inference.lock`；也可通过 `.[inference]` 安装固定的三个直接依赖，但完整复现应使用锁定清单。锁定清单仅记录当前 Windows/Python 3.14 环境，不代表跨平台可安装。Windows 10 x64 是优先目标；Windows 7、32 位系统及 macOS 尚未验收，不承诺通用安装包。

## 实施顺序

1. 确认目标设备、样本图片、输出样式及可接受耗时。
2. 核验候选权重许可，在真实设备上对比 U2Netp 与 BiRefNet lite 等候选的效果、耗时和峰值内存（1.3.0 已接入 BiRefNet-lite，仍待真实样本人工验收）。
3. 打通单图抠图、素材合成、比例调整与安全保存。
4. 实现目录扫描、规则继承、持久队列、任务记录与错误隔离。
5. 实现仪表盘、工作台、任务进度页并进行浏览器验收。
6. 制作分平台安装包，验证离线运行和升级保留记录。

## 代码与模型许可

Copyright © 2026 BackdropCraft contributors.

本版本自有代码与文档采用 [GNU General Public License version 3 only](LICENSE)（`GPL-3.0-only`），不提供担保。允许将软件用于商业工作、修改和收费分发。仅在内部使用的修改通常无需对外提供。分发受 GPL 覆盖的程序或其修改版时，须保留适用的版权、许可与免责信息，标明修改及日期，并按 GPL 对受覆盖的整合作品授权。提供二进制下载时，应在同一下载位置向接收者免费提供对应源码，包括构建和安装所需的脚本。详见 GPL 第 0、1、2、4、5、6 条。

软件许可本身不会要求用户公开自己的产品照片或普通成图。仅通过网络提供服务且没有向他人交付程序副本时，GPLv3 通常不要求公开服务端修改。通过接口组合的独立程序是否受覆盖，需结合具体实现判断。

v1.0.0 至 v1.1.0 已发布副本仍适用随附的 PolyForm Noncommercial 1.0.0。早期以 Apache-2.0 提供的开发快照继续适用其原有授权。本次变更不追溯撤销已授予的许可。

第三方代码、模型权重和用户素材各自适用原有许可。发布前还需核对随包依赖、源代码提供方式与第三方声明。

- rembg 的 MIT 许可不替代模型权重许可。
- U2Net/U2Netp 仅作为显式选择的模型（权重许可证证据记录为 U-2-Net Apache-2.0）；BiRefNet-lite 记录为 MIT 许可（作者在仓库说明发布权重可商用，见 `license_evidence`）。没有默认生产模型，也未完成真实商品图质量评估。
- 不默认引入需要额外商业授权的 BRIA 权重，也不在缺失模型时自动回退到它。
- 源码仓库和常规构建不含模型权重。可单独制作含模型的本地测试安装包。推理依赖安装与权重下载不改变第三方许可，也不改变下表的转换链与训练数据边界。

实验权重固定信息（2026-12-08）：

| 项目 | u2netp（快速） | u2net（推荐，质量优先） |
| --- | --- | --- |
| 本地模型 ID | `u2netp-rembg-v0.0.0` | `u2net-rembg-v0.0.0` |
| 文件来源 | [rembg 发布资产 u2netp.onnx](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx)，资产编号 `85857953` | [rembg 发布资产 u2net.onnx](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx)，资产编号 `85857932` |
| 文件大小 | 4,574,861 字节 | 175,997,641 字节 |
| 上游记录 MD5 | `8e83ca70e441ab06c318d82300c84806` | `60024c5c889badc19c04ad937298a77b`（rembg `2.0.89` 内置 pooch 校验值） |
| 固定 SHA-256 | `309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8` | `8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491` |
| SHA-256 来源 | 本地下载后匹配上游 MD5/大小并计算，不冒充发布者签名或上游提供的 SHA-256 | 同左（经 `api.github.com` 资产接口下载，`github.com` 直连在本机不可达） |
| 适配器 | 本地实现，与 rembg `2.0.89` 的输入归一化对照验证（`input.1` 为 `[1,3,320,320]`、首输出 `[1,1,320,320]`，本项目额外检查 NaN/Inf、常量预测并保留原 Alpha） | 同左，两个权重的输入/输出形状与归一化参数一致，共用一个适配器 |
| 许可证据 | [U-2-Net 作者确认代码与已发布模型采用同一许可](https://github.com/xuebinqin/U-2-Net/issues/208#issuecomment-847883906)，[固定版本 Apache-2.0 原文](https://github.com/xuebinqin/U-2-Net/blob/ac7e1c817ecab7c7dff5ce6b1abba61cd213ff29/LICENSE) | 同左（同一作者、同一仓库发布的权重） |
| 未解决边界 | 原始 checkpoint → 转换工具/版本 → 当前 ONNX 的完整可复现链仍不充分；训练数据权利也不能由代码许可推导 | 同左 |


BiRefNet-lite（1.3.0 新增，实验权重固定信息）：

| 项目 | birefnet-lite（增强，质量优先） |
| --- | --- |
| 本地模型 ID | `birefnet-lite-rembg-v0.0.0` |
| 文件来源 | [rembg 发布资产](https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx)，资产编号 `188373238` |
| 文件大小 | 224,005,088 字节 |
| 上游记录 MD5 | `4fab47adc4ff364be1713e97b7e66334`（rembg `2.0.89` 内置 pooch 校验值） |
| 固定 SHA-256 | `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333` |
| 输入/输出 | `[1,3,1024,1024]` → `[1,1,1024,1024]`（先 sigmoid 再归一化） |
| 许可证据 | 上游 [BiRefNet](https://github.com/ZhengPeng7/BiRefNet) 为 MIT，作者说明发布权重可商用；来源为 rembg 发布的 ONNX 转换文件 |

这些证据支持实验选型，不等于已证明转换资产全部权利；商用前建议独立核验转换链与训练数据权利。安装命令需要明确确认模型的质量与来源限制；正式对外分发含权重的安装包前应复核相应授权。

## 本地文件约定

- 模型权重、虚拟环境、依赖目录、数据库、日志和构建产物不提交到 Git。
- 本地私有样本及运行数据可放在被忽略的 `data/`，模型可放在被忽略的 `models/`。
- 不全局忽略图片，以便后续提交有权公开的界面资源和测试图片；真实商品图提交前需确认授权及敏感信息。
- 密钥和本机配置放在 `.env` 等被忽略文件中；示例配置不得包含真实凭证。
- `.gitignore` 只是辅助，提交前仍需检查文件内容。

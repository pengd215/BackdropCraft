# BackdropCraft：FastAPI 接口设计 V1

## v1.3.1 一键更新补充（已实现）

以下接口在 v1.3.1 起提供，沿用本机会话、Host/Origin、CSRF 与 `Idempotency-Key` 写请求约定。安装包状态保存在服务进程内存；进程重启后重新下载，启动时清理 `updates/` 下遗留的 `.part` 文件。

- `GET /api/v1/updates/download`：返回当前下载状态：
  `{phase, tag, name, received, total, sha256, message, code}`。
  `phase` 取值 `idle`、`downloading`、`verifying`、`cancelling`、`ready`、`failed`、`cancelled`、`installing`。
- `POST /api/v1/updates/download`，请求体 `{"tag": "v1.3.1"}`，返回 202 和当前状态。`tag` 必须匹配发布版本格式；服务端只接受当前更新缓存中、版本高于当前程序、名称精确匹配 `BackdropCraft-Setup-<version>-x64(-Full)?.exe` 且同时存在 `.sha256` 资产的安装包。下载地址固定为 `https://github.com/pengd215/BackdropCraft/releases/download/<tag>/<name>`，校验文件为同地址追加 `.sha256`。下载到 `%LOCALAPPDATA%\BackdropCraft\updates\<name>`（先写 `.part`），校验文件只接受 64 位十六进制 SHA-256；响应大小、累计字节与发布大小一致且 SHA-256 匹配后才原子改名为最终文件。相同版本重复请求返回当前状态；另有版本下载中返回 409 `UPDATE_BUSY`；缓存无可用目标返回 409 `UPDATE_UNAVAILABLE`。网络/代理/写入失败返回状态 `failed` 与 `code`（`UPDATE_DOWNLOAD_FAILED` 或 `DISK_FULL`），校验失败为 `UPDATE_CHECKSUM_MISMATCH`；均保留浏览器下载作为回退。
- `POST /api/v1/updates/download/cancel`：请求取消正在下载或校验的安装包，状态先变为 `cancelling`，线程停止并删除 `.part` 后变为 `cancelled`；无下载时幂等返回当前状态。
- `POST /api/v1/updates/install`，请求体 `{"tag": "v1.3.1"}`。要求：安装包状态为 `ready` 且 tag 一致，重新核对文件大小与 SHA-256；队列无活动任务与排队任务（否则 409 `UPDATE_QUEUE_BUSY`）；目录准备与模型设置空闲（否则 409 `UPDATE_SETUP_BUSY`）；运行在打包桌面版并存在退出回调（否则 409 `UPDATE_INSTALL_UNAVAILABLE`）。成功后状态变为 `installing`，在响应发送完成后由后台回调设置服务优雅退出；启动器在服务退出、窗口/托盘/控制通道停止后，通过隐藏 PowerShell 辅助进程等待旧进程退出再启动已校验安装包。失败返回 409 `UPDATE_NOT_READY` 或 `UPDATE_DOWNLOAD_INVALID`。
- 下载客户端仅允许 `https` 且主机属于 `github.com`、`objects.githubusercontent.com`、`release-assets.githubusercontent.com`（校验重定向目标），拒绝带用户名密码或非 443 端口；校验文件读取超时为 30 秒，正文读取按超时与固定块大小流式写入并检查取消事件。

## v1.2.0 开发版产品处理补充

以下行为优先于下文旧版的整批先进先出、输入输出分离及禁止覆盖规则。产品模式按一级子目录分组，根目录散图单列。自动编号仅影响成图，首次提交时按扫描结果保存产品和图片编号，补拍续号。默认保存至各产品的「产品成图」，已有独立输出模式保留。受保护目标只可跳过，覆盖需要二次确认。单图和批量各保留一份素材草稿，默认在图片之间优先调度单图。系统设置统一管理语言和单图优先。

- `GET /api/v1/capabilities` 的 `desktop_directory` 提供已检查的本机桌面路径。不可用时返回 `null`，单图需另选目录。
- `GET /api/v1/preferences` 返回 `language`（`zh-CN` 或 `en`）和 `single_priority`（默认开启），`POST` 用相同字段保存，沿用写请求幂等约定。
- `POST /api/v1/scans` 新增 `product_mode`（接口默认关闭，工作台批量默认开启）、`auto_number` 和 `start_number`。结果中 `unowned_folders` 与 `inaccessible_paths` 列出排除路径，图片项带 `product_path`、`product_number`、`image_number`、`output_relative_path` 和 `existing`。
- `POST /api/v1/plans` 产品模式要求 `product_mode=true`、`output_root` 等于输入根及非空 `products` 产品相对路径数组。`repair_path` 可限定到一张原图。计划汇总包含 `existing_count` 和 `protected_count`。
- `POST /api/v1/jobs` 遇到已验证成图须传 `existing_action` 为 `skip` 或 `replace`，核验变更须重新检查。任务详情 `product_groups` 汇总产品进度，轮次 `queue_position` 反映实际领取顺序。
- `GET /api/v1/jobs/{job_id}/items/{item_id}/repair` 为已结束的产品任务失败项返回 `scan`、`plan` 和原成图路径。重新扫描后用新扫描 ID 生成单项计划，另行提交，不修改原任务历史。


- 日期：2026-12-07
- 状态：接口设计草案；本文件不代表服务、路由或数据库已经实现。
- 已确认技术决策：本机 Web 服务采用 **FastAPI**，替代原方案中的 Flask；部署建议采用 Uvicorn，具体版本与目标系统兼容性另行验证。
- 需求依据：[需求设计方案 V1.1](需求设计方案-v1.md)。原方案及 README 中的 Flask / Waitress 描述尚未同步，本次只新增接口文档。
- 阅读对象：后端开发、Vue 前端开发、测试。
- 示例中的 ID、时间、文件路径、模型标识和资源限制均为说明数据，不表示本机已有对应资源。

## 1. 范围、假设与分层

### 1.1 本版覆盖

仪表盘、文件夹批量处理、单图拖拽处理、目录素材继承、任务进度、成品预览与本地保存。单图和批量共用任务队列、图像流水线和统计口径。

以下按建议方案设计，但不把它们当作已经获得最终业务确认：SQLite、单 worker、扩展画布构图、PNG 输出、取消/失败重试、增量跳过。安装包、Win7 支持、默认模型与具体素材排版仍需验证或确认。

本版不增加账号系统、云上传、收费、模板库、素材编辑器、任意暂停/插队、目录监听、AI 自动选素材、外部图片 URL 抓取或生成式背景。

### 1.2 运行结构

```text
Vue 静态页面（与 API 同源）
    │ HTTP JSON / multipart，轮询进度
    ▼
FastAPI：会话、安全校验、请求/响应模型、应用用例
    ├─ 有界输入准备执行器：扫描、指纹、规则解析、计划预检
    ├─ SQLite：任务事实、执行轮次、尝试、幂等记录与目标预留
    ├─ 文件管理：暂存、不可变素材、受控预览、成品提交
    └─ 持久队列 → 单个独立推理 worker
                        └─ 图片规范化 → rembg/ONNX → Pillow → 安全保存
```

- FastAPI 的异步处理不等于并行抠图。目录遍历、哈希、图片解码不能阻塞事件循环；耗时准备工作交给有界执行器，推理只在独立 worker 运行。
- 不用 FastAPI `BackgroundTasks` 或进程内列表承担需要跨重启保留的任务队列。
- 一期建议一个 API 进程、一个推理 worker；禁止每个请求创建模型会话，禁止因多个 Uvicorn worker 重复启动调度器。
- 只有任务应用服务定义合法状态转换；路由、图像函数与 UI 不能直接修改任意任务状态。
- 页面不维护权威任务计数，不访问 SQLite，不使用原始本机路径作为图片下载地址。

### 1.3 核心资源

| 资源 | 含义与所有者 |
| --- | --- |
| upload | 单图输入的已校验暂存副本，由输入模块管理 |
| asset | 背景、Logo、水印的不可变内容副本，由素材模块管理 |
| scan | 目录与候选图片的扫描快照，由输入模块管理 |
| plan | 已解析素材、输入指纹、输出目标和处理版本的冻结计划，由计划模块管理 |
| job | 用户的一次明确提交；重试不新建 job |
| run | job 的一次队列执行轮次；首次与每次重试各有一个 run |
| job_item | 原任务清单中的一张图片；重试不改变其 ID 或清单总数 |
| attempt | 一张图片的一次实际处理尝试；跳过不创建推理 attempt |
| media | 可读取的特定媒体变体，由文件访问模块映射到受控文件 |

scan、plan 是提交前资源，不计入仪表盘的处理量。需求方案中的“扫描中/待确认配置”在 API 中分别由 scan/plan 与页面草稿表达，job 从 queued 开始；这是有意拆分，不是遗漏业务阶段。

## 2. 通用协议

### 2.1 地址与版本

- 仅监听 `127.0.0.1`，基地址为 `http://127.0.0.1:{运行端口}/api/v1`；不承诺固定 5000 端口。
- 下文接口表中的路径均相对此基地址。
- JSON 使用 UTF-8；时间为带 `Z` 的 UTC RFC 3339 字符串；耗时单位为毫秒，大小为字节。
- ID 是服务端生成的不透明字符串。示例使用 `job_demo_01` 等简写，客户端不得解析 ID、由 ID 推导路径或直接使用数据库自增主键。
- 相对路径统一 `/` 分隔；根目录写作 `.`。禁止绝对路径、盘符、空片段、`.` 中间段及 `..`。Windows 按文件系统大小写语义比较，不只做字符串前缀比较。
- 只有明确命名的 `input_root`、`output_root`、`path` 字段接受本机绝对路径；禁止把它们拼成 shell 命令。
- 所有输入模型拒绝未知字段，明确区分缺省与 null；整数/布尔字段不接受字符串代替；枚举使用小写英文稳定值。

### 2.2 成功、错误与分页

成功响应直接返回资源，不套 `code: 200` 或 `success: true`。响应头统一包含服务端生成的 `X-Request-ID`。JSON 状态响应和错误响应使用 `Cache-Control: no-store`。

列表统一格式：

```json
{
  "items": [],
  "next_cursor": null,
  "total": 0,
  "revision": 1
}
```

- `limit` 默认 50，范围 1–200；`cursor` 为服务端生成的不透明游标。
- `total` 是当前筛选条件下的记录数；`revision` 标识本次查询读取的资源版本。
- 默认使用稳定键排序，游标绑定过滤条件与排序；修改筛选必须丢弃原游标。
- scan 完成后和 plan 就绪后的清单稳定。任务列表及图片状态列表是实时读模型，跨页不承诺同一时刻快照；单次响应的列表、total 与计数必须来自同一读事务。筛选动态状态时客户端应按 ID 去重并允许刷新。

统一错误：

```json
{
  "error": {
    "code": "OUTPUT_CONFLICT",
    "message": "输出位置已存在不属于本任务的文件，请更换输出目录。",
    "request_id": "req_demo_01",
    "retryable": false,
    "details": [
      {
        "field": "/output_root",
        "reason": "target_exists",
        "relative_path": "女装/1.jpg.png"
      }
    ]
  }
}
```

`details` 是结构化条目数组，公共字段为 `field: string|null`、`reason: string`；可带 `relative_path`、`item_id`、`expected_revision`、`actual_revision`。不回传堆栈、数据库语句、令牌或内部存储绝对路径。`retryable` 只表示原操作在临时条件恢复后是否可能成功，不授权客户端自动重建任务。

| HTTP 状态 | 用途 |
| --- | --- |
| 200 | 查询成功；明确标注的同步命令完成 |
| 201 | upload/asset 已创建，或者 job 已持久化入队；不表示图片已处理 |
| 202 | scan/plan 或异步任务命令已接受，需要查询后续状态 |
| 400 | 无法解析的 JSON/multipart、损坏游标等协议错误 |
| 401 / 403 | 无有效会话 / 来源、CSRF 或资源访问不允许 |
| 404 | 资源不存在或不属于当前应用数据空间 |
| 409 | 状态/版本/幂等冲突、源文件变化、输出冲突 |
| 410 | 暂存资源或未消费 plan 已过期，不能继续引用 |
| 413 / 415 | 上传过大 / 不支持的媒体格式 |
| 422 | 字段或业务参数无效 |
| 429 | 超出速率或准备任务并发限制，携带 `Retry-After` |
| 500 / 503 | 未预期内部错误 / 运行依赖或服务暂不可用 |

FastAPI 参数校验异常、HTTP 异常、业务异常统一转换为此错误结构；不得把默认的另一套 `detail` 格式直接暴露给前端。

### 2.3 幂等与并发

除会话交换外，所有 POST 必须携带：

```text
Idempotency-Key: 客户端生成的 UUID
X-CSRF-Token: 当前会话 CSRF 令牌
```

- 用户开始一次明确操作时生成 key；网络超时重发沿用 key。用户明确另做一次才生成新 key。
- 作用域为当前安装数据空间 + HTTP 方法 + 路径 + key；会话刷新不改变作用域。
- JSON 请求按字段结构规范化计算指纹；multipart 按字段、文件角色、原始字节哈希及影响行为的文件名计算，不使用随机 multipart boundary。
- 同 key、同指纹：返回原 HTTP 成功状态与原业务结果，设置 `Idempotency-Replayed: true`；新的 `X-Request-ID` 标识此次传输。
- 同 key、不同指纹：409 `IDEMPOTENCY_KEY_REUSED`。同 key 原请求仍在接受阶段：409 `REQUEST_IN_PROGRESS`，携带重试等待提示；客户端只重发原 key。
- 同步校验拒绝且未创建资源的请求不消费 key；接受成功的操作及其幂等记录必须具备同一事务或可恢复的提交协议。
- 已接受记录一期不自动清理，与关联资源一起持久保存。资源已失效时重放返回原创建结果，后续 GET 反映过期，不悄悄创建替代资源。
- 重复消费同一 plan：即使换 key 也返回 409 `PLAN_ALREADY_CONSUMED`，并在错误中给出关联 job_id；界面转到已有任务。
- job 命令携带 `expected_revision`，与当前 job 不一致返回 409 `REVISION_CONFLICT`。幂等重放检查优先于版本检查，防止首次成功后重发被误判为冲突。

### 2.4 资源有效期

设计默认：未绑定 upload、未引用 asset 保留至少 24 小时；ready plan 可提交窗口 30 分钟；scan 可用于生成新计划的窗口 24 小时。实际数值由 capabilities 返回。

有效期表示“还能否新引用”，不等于到点删除文件。plan 创建后固定引用，job 消费后持续保护其输入副本、素材和记录。当前不实现自动清理仍被任务或有效计划引用的文件，不提供删除历史/成品接口。废弃准备资源未来按引用关系清理。

## 3. 本地会话与安全边界

### 3.1 建立会话

1. 启动器创建短期、单次使用的高熵 bootstrap token，在本地打开含 URL fragment 的页面，例如 `/#bootstrap=...`；不放 query，不记日志。
2. 前端读取 fragment，调用 `POST /session/exchange`，随后立即从地址栏移除 fragment。
3. 服务校验 token、精确 Origin/Host 后设置会话 Cookie，并返回 CSRF token。
4. Cookie 使用 HttpOnly、SameSite=Strict、Path=/，不设置 Domain；本地 HTTP 不依赖 Secure Cookie，若未来采用 HTTPS 则开启 Secure。
5. 刷新页面通过 `GET /session` 重新获得 CSRF token；服务重启使会话失效，通过启动器重新进入。浏览器关闭或会话失效不取消后台任务。

`POST /session/exchange` 请求：

```json
{
  "bootstrap_token": "example-only-not-a-real-token"
}
```

200 响应；`GET /session` 返回同结构：

```json
{
  "csrf_token": "example-only-not-a-real-csrf-token",
  "expires_at": "2026-12-08T12:00:00Z"
}
```

bootstrap 交换不要求已有 CSRF/幂等 key；token 过期或已用返回 401 `BOOTSTRAP_INVALID`。交换响应丢失时先尝试 GET session；仍未建立会话则从启动器生成新链接，不复用一次性 token。

### 3.2 通用安全要求

- 只有 `GET /health` 和 bootstrap 交换不要求已有会话；health 不泄露路径、模型细节或任务内容。
- 所有其他 API、媒体、开发接口文档均要求有效会话。POST 必须检查 CSRF 和精确 Origin；缺少 Origin 的浏览器写请求拒绝。
- 生产页面和 API 同源；Host 仅接受实际绑定的回环地址与端口，不接受通配 Host。默认不开跨源 CORS；开发模式也只允许显式列出的开发 origin，禁止凭据配合 `*`。
- 不提供 `GET /file?path=...`、任意本机文件读取、远程 URL 下载、执行系统命令接口。
- 绝对路径代表用户授权的一次输入/输出范围；服务需规范化并校验访问权限，不跟随符号链接、junction 或其他重解析跳转。执行与最终写入时再次校验，不能仅在扫描时检查一次。
- 上传限制以字节、真实格式、像素、画布和解码资源综合执行，不能只信 MIME 或扩展名；拒绝 SVG、动画、多页文件及非候选格式。
- 媒体 ID 必须关联服务登记的应用资源。对于输入目录内图片，预览也要核对文件身份，不能让替换成链接后的路径逃逸。
- 本机同一用户下恶意进程不属于此 HTTP 会话机制可完全隔离的范围，不宣称回环服务能防御所有本机攻击。

## 4. 接口总览

| 方法 | 路径 | 成功码 | 职责 |
| --- | --- | --- | --- |
| GET | `/health` | 200 | 服务存活 |
| POST | `/session/exchange` | 200 | 单次启动凭据交换会话 |
| GET | `/session` | 200 | 恢复当前会话信息 |
| GET | `/capabilities` | 200 | 支持项、限制、固定排版与运行就绪状态 |
| POST | `/uploads` | 201 | 单图输入暂存 |
| POST | `/assets` | 201 | 上传素材并保存不可变副本 |
| POST | `/assets/import` | 201 | 按本机路径导入素材副本 |
| GET | `/assets/{asset_id}` | 200 | 素材元数据 |
| POST | `/scans` | 202 | 异步扫描输入目录 |
| GET | `/scans/{scan_id}` | 200 | 扫描进度与摘要 |
| GET | `/scans/{scan_id}/directories` | 200 | 完成后的目录清单 |
| GET | `/scans/{scan_id}/items` | 200 | 完成后的候选图片清单 |
| POST | `/plans` | 202 | 异步预检、继承解析、生成冻结计划 |
| GET | `/plans/{plan_id}` | 200 | 计划状态与摘要 |
| GET | `/plans/{plan_id}/directories` | 200 | 目录实际生效规则 |
| GET | `/plans/{plan_id}/issues` | 200 | 分页预检问题与素材排除说明 |
| GET | `/plans/{plan_id}/brightness-preview?brightness=` | 200 | 按首张可处理图片生成亮度预览 PNG（只读） |
| POST | `/models/active` | 200 | 切换当前模型（本机或已配置的外部 API） |
| GET | `/cloud-credentials` | 200 | 外部模型配置状态与当前模型（只返回是否配置与尾号，不返回 Key） |
| POST | `/cloud-credentials/test` | 200 | 测试外部 API Key，成功后用 Windows DPAPI 加密保存 |
| POST | `/cloud-credentials/clear` | 200 | 清除指定厂商的 API Key（随时可清除；任务处理中拒绝；若为当前模型则切回本机） |
| POST | `/jobs` | 201 | 消费计划并持久化入队 |
| GET | `/jobs` | 200 | 任务列表 |
| GET | `/jobs/{job_id}` | 200 | 任务详情和当前进度 |
| GET | `/jobs/{job_id}/items` | 200 | 图片明细列表 |
| GET | `/jobs/{job_id}/directories` | 200 | 按目录汇总的进度与规则 |
| GET | `/jobs/{job_id}/items/{item_id}` | 200 | 单图详情及最新结果 |
| GET | `/jobs/{job_id}/items/{item_id}/attempts` | 200 | 单图执行历史 |
| GET | `/jobs/{job_id}/runs` | 200 | 首次及重试轮次历史 |
| POST | `/jobs/{job_id}/cancel` | 200 / 202 | 取消排队或运行任务 |
| POST | `/jobs/{job_id}/retry` | 202 | 失败重试或中断恢复执行 |
| GET | `/queue` | 200 | 当前执行者、队列与恢复门禁 |
| POST | `/queue/confirm-recovery` | 200 | 重启后确认放行未开始队列 |
| GET | `/stats/daily` | 200 | 按本机日期查询统计 |
| GET | `/media/{media_id}` | 200 / 304 | 已授权媒体内容 |

第五阶段已启用取消与重试，增量跳过仍通过 capabilities 明确返回 false，不能静默降级或假报支持。页面同时检查服务能力和任务 can_cancel/can_retry/can_recover；中断后禁止未经用户确认自动重跑，可靠成品对账不等同于重新执行。

## 5. 服务能力与输入资源

### 5.1 GET /health

200：`{"status":"ok","api_version":"v1"}`。仅判断 HTTP 服务存活，不代表模型已加载或可开始任务。

### 5.2 GET /capabilities

200 示例：

```json
{
  "api_version": "v1",
  "capabilities_revision": 1,
  "timezone": "Asia/Shanghai",
  "input_formats": ["jpeg", "png", "bmp", "webp"],
  "output_formats": ["png"],
  "ratios": ["original", "1:1", "4:3"],
  "composition_policy": "expand_canvas",
  "layout_profile": {
    "id": "layout-product-v2",
    "product": {
      "max_width_fraction": 0.62,
      "max_height_fraction": 0.58,
      "center_x_fraction": 0.50,
      "center_y_fraction": 0.57
    },
    "logo": {
      "anchor": "top_left",
      "width_fraction": 0.24,
      "margin_x_fraction": 0.06,
      "margin_y_fraction": 0.035,
      "opacity": 1.0
    },
    "watermark": {
      "anchor": "center",
      "width_fraction": 0.41,
      "center_x_fraction": 0.50,
      "center_y_fraction": 0.482,
      "opacity": 0.12,
      "faint_alpha_max": 64,
      "below_product": false
    }
  },
  "limits": {
    "upload_bytes": 26214400,
    "input_pixels": 24000000,
    "output_pixels": 48000000,
    "scan_candidates": 2000,
    "page_size_max": 200
  },
  "expiry_seconds": {"unbound_input": 86400, "scan": 86400, "ready_plan": 1800},
  "features": {"cancel": true, "retry": true, "incremental_skip": false},
  "runtime": {
    "model_ready": false,
    "worker_ready": true,
    "model_id": null,
    "model_digest": null,
    "pipeline_version": "pipeline-design-v1",
    "blocking_reasons": ["MODEL_NOT_READY"]
  }
}
```

- 以上限制和排版数值是接口示例/候选值，不是已经验收的配置。实现必须返回当前真实生效值；前端据此校验，不复制硬编码常量。
- `model_ready` 表示已安装且完整性/兼容预检通过，不代表权重已经载入内存。未知模型标识返回 null，不用示例标识冒充安装事实。
- 输出比例目前在 capabilities 中提供 original、1:1、4:3；3:4、16:9、9:16 尚未启用。1:1 取原图宽高较大者作为正方形边长，主体按 fit 规则缩放。
- 普通用户不能通过此接口设置端口、模型、线程或数据库路径。固定排版 profile 与模型/流水线版本在 plan 中快照。

#### 工作台模型设置（v1.2.0 开发中）

以下接口都需要本机会话，写入操作还需要同源请求、CSRF 与 UUID 幂等编号。设置与浏览操作每次只受理一项，在本次服务进程内按编号去重。返回 202 仅表示已受理，操作结果从 `GET /capabilities` 的 `model_setup` 读取。

- `GET /models` 返回 `installed`（模型名对应已校验目录）、`destination` 和 `can_browse`。可传 `directory` 校验另一个本机目录。只检查两个固定文件，不下载。
- `POST /models/browse` 在 Windows 打开目录选择窗口，不修改设置。完成后 `phase=browsed`，取消时 `directory` 为空。
- `POST /models/choice` 使用 `selection` 指定 `u2net`、`u2netp` 或 null。null 表示仅查看历史。启用模型必须传 `acknowledge_experimental=true`，另传已有 `directory` 或 `download=true` 二选一。下载仅写入数据目录下的 models，不接受 URL 或自选下载目标。
- `POST /models/{operation}/cancel` 仅取消对应编号的下载。进入校验或启动阶段后无法取消。
- `model_setup` 包含 `prompt`、`operation`、`phase` 及对应阶段的选择、目录、字节计数或提示。状态包括 idle、browsing、browsed、downloading、cancelling、cancelled、verifying、starting、done、failed。仅下载阶段显示 received / total。成功切换后按新模型重新预检，旧任务快照保持不变。

#### 工作台目录选择与常用方案（v1.2.0 开发版）

- capabilities 的 folder_picker 为 true 时，可使用 POST /folders/{purpose}/browse。purpose 取 input 或 output。202 返回 operation，通过 model_setup 的 operation 和 purpose 区分本次操作。用户取消时保留旧路径。目录选择和模型设置共用单个操作通道。
- GET /presets 返回按保存时间倒序排列的本机方案。POST /presets 接收 name、globals、ratio，返回含 id 的方案。name 去除首尾空白后不能为空，输入最多 40 字符，忽略大小写重名返回 409 PRESET_EXISTS。globals 沿用计划的全局素材结构，ratio 取 original 或 4:3。保存时核对素材角色与有效期。
- POST /presets/{preset_id}/remove 返回该 id，重复删除结果相同。方案增删使用持久幂等记录。方案保存在 SQLite 的 application_metadata 表中，键为 material_presets。方案引用的素材持续有效，删除方案后按剩余引用与原有效期判断。删除不影响任务和成品。

### 5.3 POST /uploads

`multipart/form-data`，只接受一个 `file` 字段，无其他文件。用途仅为单图商品输入，不接受文件夹、多文件或原始路径声明。

201 `Upload`：

```json
{
  "upload_id": "upl_demo_01",
  "original_name": "商品.jpg",
  "format": "jpeg",
  "bytes": 456789,
  "width": 900,
  "height": 1200,
  "content_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "thumbnail_media_id": "med_input_thumb_01",
  "expires_at": "2026-12-08T12:00:00Z"
}
```

尺寸按 EXIF 校正后的方向表示；内容哈希针对保存的原始字节。内部存储名称由服务生成，`original_name` 只是清洗后的显示名及输出命名来源，不包含目录。响应只有在暂存副本落盘并通过校验后返回。典型错误：413 `UPLOAD_TOO_LARGE`、415 `UNSUPPORTED_IMAGE_FORMAT`、422 `INVALID_IMAGE` / `PIXEL_LIMIT_EXCEEDED`。

没有 GET upload 接口；创建结果足够用于工作台草稿，刷新后的已提交任务通过 job 恢复。未提交的浏览器草稿持久化不属于本版承诺。

### 5.4 POST /assets、POST /assets/import、GET /assets/{asset_id}

`POST /assets` 使用 multipart：`file` 恰好一个，`role` 为 `background|logo|watermark`。纯色背景不创建 asset。

`POST /assets/import` 使用 JSON：

```json
{
  "role": "logo",
  "path": "E:\\素材\\品牌标识.png"
}
```

两种创建方式均复制到应用素材目录，不持续依赖外部文件；响应 201，GET 返回同一 `Asset` 结构：

```json
{
  "asset_id": "ast_logo_01",
  "role": "logo",
  "original_name": "品牌标识.png",
  "format": "png",
  "bytes": 54321,
  "width": 800,
  "height": 300,
  "has_alpha": true,
  "content_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "thumbnail_media_id": "med_logo_thumb_01",
  "created_at": "2026-12-07T12:00:00Z",
  "expires_at": "2026-12-08T12:00:00Z"
}
```

- asset 不可 PATCH；换素材创建新 ID。角色必须匹配使用位置，避免把商品输入 ID 或水印 ID 当背景。
- 上传素材缺乏可信原始路径，不能猜其在输入树中的位置。生成 plan 时按素材原始内容 SHA-256 排除输入树中相同字节文件；本机导入还记录来源文件身份用于排除。排除项在计划 issues 中明示，同字节文件会被视为同一素材，不隐式忽略。
- 不透明 Logo/水印可接受，但计划返回 `OPAQUE_OVERLAY` 警告；不自动为其抠图。
- 返回的 expires_at 仅针对当前未引用资源；被计划/任务保护后为 null。拒绝不安全路径、链接、非图片和资源超限。

## 6. 文件夹扫描

### 6.1 POST /scans

请求：

```json
{
  "input_root": "E:\\商品原图"
}
```

输入必须为可读本机目录；一期建议只支持本地磁盘，不保证 UNC/网络盘。创建成功 202，`Location` 指向 `/api/v1/scans/{scan_id}`：

```json
{
  "scan_id": "scn_demo_01",
  "status": "queued",
  "input_root": "E:\\商品原图",
  "discovered_images": 0,
  "total_images": null,
  "revision": 1,
  "created_at": "2026-12-07T12:00:00Z",
  "expires_at": null,
  "error": null
}
```

### 6.2 GET /scans/{scan_id}

返回 `Scan`，除上述字段外含 `current_directory: string|null`、`directory_count: int`、`ignored_non_images: int`、`manifest_digest: string|null`、`completed_at: timestamp|null`。状态为 `queued|scanning|completed|failed`。

- 扫描中 total_images 为 null，只展示 discovered_images 和当前目录，不提供虚假百分比。
- 完成后 total_images 固定，manifest_digest 标识目录结构、候选路径与可用文件元信息；真正用于执行的完整内容指纹在 plan 阶段确定。
- 当前目录图片自然排序，随后对子目录自然排序并深度优先；自然排序相同时用规范化相对路径作稳定次键。
- 不跟随链接；目录不可读或扫描上限超出令 scan failed，error 为标准错误主体，不生成“完整可用”清单。候选格式的损坏图片留在清单，后续记单图失败，不当作不存在。
- `failed` 原因可含 `SCAN_INCOMPLETE`、`SCAN_LIMIT_EXCEEDED`、`SCAN_INTERRUPTED`。服务重启时进行中的扫描标为 failed，由用户新建，不假装完成。
- 到期后不能新生成 plan，但已绑定任务不受影响；GET 仍可查询元信息，后续引用返回 410。

### 6.3 GET /scans/{scan_id}/directories

仅 completed 可用，否则 409 `SCAN_NOT_READY`。分页参数为 limit、cursor；可选 `parent_path` 精确筛选直接子目录，不传则列出所有目录。按确定性树遍历顺序返回。

每个 `ScanDirectory`：`relative_path`、`parent_path: string|null`、`depth`、`direct_image_count`、`subtree_image_count`；根记录的 relative_path 为 `.`、parent_path 为 null。计数此时仍包含尚未排除的素材。

### 6.4 GET /scans/{scan_id}/items

仅 completed 可用。分页；可选 `directory` 精确目录、`include_descendants`（默认 false，要求同时传 directory）。顺序按 scan manifest，不按 UI 排序重新编号。

每个 `ScanItem`：`scan_item_id`、`relative_path`、`sequence`（从 1 开始）、`bytes`、`modified_at`。此接口不解码全部图片、不生成全量大图预览；真正任务图片的受控预览由 job_item 提供。

## 7. 配置模型与冻结计划

### 7.1 通用配置类型

`Background` 二选一，使用 kind 判别：

```json
{
  "kind": "solid",
  "color": "#FFFFFF"
}
```

```json
{
  "kind": "image",
  "asset_id": "ast_background_01"
}
```

纯色为不透明 `#RRGGBB`，不接受 null。全局 `logo`、`watermark` 为 `{"asset_id":"..."}` 或 null；null 表示全局不添加。

目录覆盖字段使用显式状态：

```json
{
  "relative_path": "女装/活动款",
  "background": {"mode": "set", "value": {"kind": "solid", "color": "#CCE8FF"}},
  "logo": {"mode": "inherit"},
  "watermark": {"mode": "none"}
}
```

- 背景只支持 inherit/set；Logo、水印支持 inherit/set/none。set 必须有对应 value；inherit/none 不允许带 value。
- 目录覆盖中省略某项等价 inherit，显式 null 非法。默认配置中的 null 与覆盖项的 inherit 不混用。
- 覆盖只能针对 completed scan 内存在的子目录；根目录 `.` 不可单独覆盖，直接修改 globals。重复目录或大小写归一后重名返回 422。
- 每项独立应用“最近祖先覆盖 → 全局默认”；当前目录设置同时作用于后代。禁止按目录名称模糊匹配。
- 每个任务只有一个 ratio、brightness（50–200，默认 100）与 engine（`local|fal|photoroom`，默认 `local`）。Logo/水印的位置、尺寸、透明度由 capabilities 的 layout_profile 固定，本版不开放编辑；水印会自动按覆盖区域明暗切换对比色。

### 7.2 POST /plans

计划生成可能计算哈希、检查目录、解析规则与成品指纹，因此异步返回 202，不在路由里阻塞执行整批处理。

批量请求：

```json
{
  "source": {"kind": "folder", "scan_id": "scn_demo_01"},
  "output_root": "E:\\商品成品",
  "material_mode": "per_directory",
  "globals": {
    "background": {"kind": "solid", "color": "#FFFFFF"},
    "logo": {"asset_id": "ast_logo_01"},
    "watermark": null
  },
  "overrides": [
    {
      "relative_path": "女装",
      "background": {"mode": "set", "value": {"kind": "solid", "color": "#FFE4E8"}},
      "logo": {"mode": "inherit"},
      "watermark": {"mode": "inherit"}
    },
    {
      "relative_path": "女装/活动款",
      "background": {"mode": "set", "value": {"kind": "solid", "color": "#CCE8FF"}},
      "watermark": {"mode": "none"}
    }
  ],
  "ratio": "4:3",
  "brightness": 100,
  "engine": "local",
  "output_format": "png",
  "skip_policy": "never",
  "expected_capabilities_revision": 1
}
```

单图请求：

```json
{
  "source": {"kind": "single", "upload_id": "upl_demo_01"},
  "output_root": "E:\\商品成品",
  "material_mode": "uniform",
  "globals": {
    "background": {"kind": "solid", "color": "#FFFFFF"},
    "logo": null,
    "watermark": null
  },
  "overrides": [],
  "ratio": "original",
  "brightness": 100,
  "engine": "local",
  "output_format": "png",
  "skip_policy": "never",
  "expected_capabilities_revision": 1
}
```

所有顶层字段均必填（`engine` 可省略，默认 `local`），overrides 可为空数组。source 使用 kind 判别，禁止同时提交 scan_id 与 upload_id。uniform 必须无 overrides，single 只能 uniform。ratio/output_format 必须属于 capabilities。skip_policy 为 `never|verified_match`，后者仅在功能启用时可用。`engine` 取 `local|tencent|volcengine|fal|photoroom`；选择外部引擎时，预检要求对应 API Key 已配置（否则问题码 `API_KEY_MISSING`），并在快照写入 `engine`、`model_id`、`model_digest`；提交、重试与 Worker 校验快照与当前引擎；清除 Key 后返回 `MODEL_VERSION_UNAVAILABLE`。

202 返回 `Plan` 初始资源，Location 指向查询地址。其字段定义如下：

| 字段 | 类型/含义 |
| --- | --- |
| plan_id、revision | ID、资源版本 |
| status | queued / preparing / ready / invalid / failed / expired / consumed |
| source、output_root、material_mode | 已规范化来源与目标、素材模式 |
| created_at、ready_at、expires_at | UTC 时间；后两者准备中为 null |
| summary | 准备中可为 null；完成后见下方示例 |
| snapshot | 模型、流水线、排版、比例等快照；准备中可为 null |
| issue_counts | blocking、warning、info 的数量 |
| error | 系统性生成失败的标准错误主体或 null |
| job_id | 消费后的任务 ID，未消费为 null |

### 7.3 计划生成与复核规则

1. 检查 capabilities 版本、已安装模型元信息、来源权限与输入/输出关系。批量输入输出不得相同或互为父子，不支持以强制参数绕过。
2. 复核 scan 目录/文件元信息；预览后发现结构变化返回阻断问题 `SCAN_STALE`，要求重新扫描确认，不自动加图。
3. 解析素材继承，固定 asset 内容、layout_profile、模型哈希和流水线版本。
4. 按素材来源身份及原始字节哈希排除素材，生成最终 job_item 清单；清单为空返回阻断问题 `NO_PROCESSABLE_IMAGES`。
5. 为可读候选保存输入内容指纹；损坏/不可读的单张候选记录逐图问题，仍保留为任务图片，执行时形成可追踪失败。目录扫描不完整、整体资源不可用则阻断。
6. 校正 EXIF 后计算目标画布，original 使用原尺寸；a:b 使用 k = ceil(max(width/a, height/b))。超限不降低分辨率；作为该图片的明确失败原因预先提示。
7. 计算输出目标：批量保留相对层级，单图仅使用清洗后的显示文件名；PNG 建议保留原扩展名再追加 `.png`，例如 `女装/1.jpg.png`。
8. 校验输出目录或最近存在父目录权限与现有目标。计划检查不预占输出位置、不创建成品；创建目录与排他预留在 job 提交阶段执行。
9. verified_match 只在输入、素材、模型、比例/尺寸、排版及流水线指纹一致且已有成品验证通过时允许跳过；文件存在、mtime 较新均不足以跳过。无法证明来源的同名文件必须阻断。
10. ready 只说明当前观察到的输入和规则可提交，不等于外部文件已被永久锁住，也不等于未来推理保证成功。

### 7.4 GET /plans/{plan_id}

ready 示例：

```json
{
  "plan_id": "pln_demo_01",
  "revision": 2,
  "status": "ready",
  "source": {"kind": "folder", "scan_id": "scn_demo_01"},
  "output_root": "E:\\商品成品",
  "material_mode": "per_directory",
  "created_at": "2026-12-07T12:00:00Z",
  "ready_at": "2026-12-07T12:00:05Z",
  "expires_at": "2026-12-07T12:30:05Z",
  "summary": {
    "candidate_count": 52,
    "excluded_asset_count": 2,
    "total_items": 50,
    "will_process": 50,
    "will_skip": 0,
    "preflight_failed_items": 0,
    "directory_count": 4
  },
  "snapshot": {
    "ratio": "4:3",
    "brightness": 100,
    "output_format": "png",
    "composition_policy": "expand_canvas",
    "layout_profile_id": "layout-product-v2",
    "model_id": "example-installed-model",
    "model_digest": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    "pipeline_version": "pipeline-design-v1",
    "manifest_digest": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
  },
  "issue_counts": {"blocking": 0, "warning": 0, "info": 2},
  "error": null,
  "job_id": null
}
```

summary 满足 candidate_count = excluded_asset_count + total_items，total_items = will_process + will_skip；预检已知会失败的图片包含于 will_process，preflight_failed_items 为其子集。非图片数量在 scan 报告，不计候选图片。

invalid 表示存在业务阻断项，failed 表示计划准备发生系统性失败；二者不能消费，也不会自动修改为 ready，修正后创建新计划。重启中的 queued/preparing 计划标为 failed / `PLAN_INTERRUPTED`。ready 到期进入 expired；consumed 不再因到期变成 expired。

### 7.5 GET /plans/{plan_id}/directories

分页返回 `ResolvedDirectory`，可用于工作台生效预览：

```json
{
  "items": [
    {
      "relative_path": "女装/活动款",
      "direct_item_count": 5,
      "subtree_item_count": 5,
      "effective": {
        "background": {"kind": "solid", "color": "#CCE8FF"},
        "logo": {"asset_id": "ast_logo_01"},
        "watermark": null
      },
      "inherited_from": {
        "background": "女装/活动款",
        "logo": "global",
        "watermark": "女装/活动款"
      }
    }
  ],
  "next_cursor": null,
  "total": 1,
  "revision": 2
}
```

查询参数与 scan directories 相同。ready/consumed/expired 可查看已生成规则；invalid 也可查看已经成功解析的部分，未解析目录不伪造 effective；preparing 返回 409 `PLAN_NOT_READY`。

### 7.6 GET /plans/{plan_id}/issues

分页；可选 severity=`blocking|warning|info`。条目为 `issue_id`、`severity`、`scope`（plan/directory/item）、`code`、`message`、`relative_path: string|null`、`field: string|null`。

素材排除为 info `ASSET_EXCLUDED`，不透明叠加素材为 warning `OPAQUE_OVERLAY`，单图预知失败为 warning 并保留图片；目录不完整、源清单失效、目标冲突、缺背景、模型缺失为 blocking。准备阶段也可查询当前已发现 issues，但直到终态不能据其数量推断可提交。

### 7.7 GET /plans/{plan_id}/brightness-preview

按计划中第一张可处理图片（跳过 preflight 失败与已验证/受保护的成品）生成亮度预览，仅返回 `image/png`，不创建成品、不占用输出预留、不写数据库。`brightness` 为 50–200 的整数百分比；同一计划复用抠图与素材缓存，滑杆变化只重新合成。计划必须处于 `ready`；未启用模型返回 503 `MODEL_NOT_READY`，原图/素材已变动返回 409 `PREVIEW_UNAVAILABLE`。提交任务成功后服务端释放预览缓存与临时模型会话。

### 7.8 外部抠图 API 凭据（BYOK）

- `GET /cloud-credentials` 返回 `providers`：`id`（`tencent|volcengine|fal|photoroom`）、`label`、`vendor`、`estimate`、`terms_url`、`privacy_url`、`configured`、`last4`、`saved_at`、`tested_at`，以及 `active_engine`（`local|tencent|volcengine|fal|photoroom`）。响应永不含明文 Key。
- `POST /models/active` 请求 `{"engine":"local|tencent|volcengine|fal|photoroom"}`：外部模型必须先已保存 Key（否则 422 `API_KEY_MISSING`）；切回 `local` 要求本机模型当前可用（否则 409 `MODEL_NOT_READY`）；成功后刷新 capabilities 的 `runtime.active_engine` 并释放预览缓存。
- `POST /cloud-credentials/test` 请求 `{"provider":"tencent|volcengine|fal|photoroom","fields":{...}}`（旧单 Key 仍兼容 `api_key`）；`fields` 为 `null` 时测试已保存凭据。腾讯云字段：`secret_id`、`secret_key`、`bucket`、`region`；其他厂商字段：`api_key`。服务端向厂商发送 256×256 测试图（可能产生少量厂商费用），成功后用 Windows DPAPI 加密保存并返回 `ok`、`provider`、`latency_ms`、`credentials`。错误码：`API_KEY_INVALID`、`API_KEY_QUOTA`、`PROVIDER_RATE_LIMITED`、`PROVIDER_REQUEST_REJECTED`、`PROVIDER_RESPONSE_INVALID`、`PROVIDER_UNAVAILABLE`；错误消息不包含 Key。
- `POST /cloud-credentials/clear` 请求 `{"provider":"tencent|volcengine|fal|photoroom"}`；未配置也可调用（幂等清除）；有活动或排队任务时返回 409 `QUEUE_BUSY`；成功后若 `active_engine` 是 `provider` 则切回 `local`，释放预览缓存并返回 `cleared` 与最新 `credentials`。
- 相关写接口均受本机会话、CSRF 与幂等键保护。`runtime.engines` 报告本机与外部引擎的 `ready`、`model_id`、`model_digest` 与阻塞原因；`runtime.active_engine` 为当前模型设置（未配置的外部模型会解析回 `local`）。
- 亮度预览按计划 `engine` 调用本机模型或外部 API；外部 API 仅返回透明结果，服务端只取 alpha 并缩放到原图尺寸，再走本地合成与亮度逻辑。

## 8. 创建任务、状态与进度

### 8.1 POST /jobs

请求：

```json
{
  "plan_id": "pln_demo_01",
  "expected_plan_revision": 2,
  "acknowledge_warning_ids": []
}
```

- 只接受 ready、未过期、未消费且版本匹配的 plan；acknowledge_warning_ids 必须恰好包含用户已确认的全部 warning ID。info 无须确认，blocking 不能确认后绕过。
- 单图默认点击「检查并处理」后发起预检。也可勾选「选图后自动处理」让配置齐全时选入的新图直接预检。计划就绪且无 warning 时提交，有 warning 时暂停并提示用户确认。
- 提交复核目录结构/文件元信息、当前能力版本与输出占用；文件检查离开事件循环执行。变化返回 409 `SCAN_STALE` / `PLAN_STALE` / `OUTPUT_CONFLICT`，不得沿旧计划静默处理新内容。
- 文件系统不能与提交事务完全原子锁定；入队后逐张执行仍要校验输入指纹和目标安全性。入队后新增文件留到下一次扫描，不扩展本任务。
- 创建输出目录、规范化目标并在数据库中排他预留；唯一性按实际文件系统路径身份比较，而非原始字符串。目录创建失败不产生可执行任务；事务失败最多留下空目录，不删除用户文件。
- 一个事务完成 job、job_item、initial run、队列顺序、plan 消费、输出预留和幂等业务结果的记录。
- 响应 201 `Job`，Location 指向 job 查询地址；初始 status=queued、所有图片 pending、run.kind=initial。
- 无可用 worker 时返回 503 `WORKER_UNAVAILABLE`，不假装成功入队；已有 worker 临时中断后的任务按恢复协议处理。

### 8.2 Job 与 Run 状态

job.status：`queued|preparing_model|running|cancelling|completed|partial_failed|failed|cancelled|interrupted`。

run.status 使用同一组值。每个 job 同时最多一个非终态 run。重试让同一 job 回到 queued，但历史 run 不改写。

```text
queued → preparing_model → running → completed / partial_failed / failed
   │            │             │
   └→ cancelled └→ cancelling ←┘ → cancelled

preparing_model / running / cancelling --异常退出→ interrupted
终态 job --合法 retry→ queued（创建新 run）
```

上述流程首先描述当前 run；job 的活动状态跟随当前 run，终态必须另按整个清单聚合，不能直接复制本轮 run 的终态。

- run 全部为成功或验证跳过：completed；正常执行完且同时存在失败与成功/跳过：partial_failed；全失败或系统性错误提前终止：failed。
- 系统性失败保存已经完成的结果，本轮未领取图片保持 pending；当前已实际开始处理的图片记录 failed attempt。run 为 failed，不把所有未做图片都记失败。
- 接受取消后，不领取新图片；当前图片正常结束并记录真实结果，再将**本轮选中**的剩余 pending 标为 cancelled，不触及其他轮次遗留且本轮未选择的图片。取消与正常完成竞争由事务判定；若已先完成，返回不可取消，而不是覆写 completed。
- 模型准备阶段取消不保证立即打断模型加载，但加载返回后不得开始处理图片。
- 初始 run 全部验证跳过时可直接 queued → completed，无需加载模型。一般情况下模型仅在第一张真正需要推理的图片前加载。

job_item.status：`pending|processing|succeeded|failed|skipped|cancelled|interrupted`。处理阶段 stage 为 `reading|removing_background|compositing|saving`，非 processing 时为 null。

服务异常退出：实际 processing 项标 interrupted，对应 attempt 结束为 interrupted；本轮未领取项保持 pending。不根据“文件存在”直接改成成功，先执行第 11 节对账。

**job 终态聚合按下表从上到下首次匹配，前提是已经没有非终态 run：**

| 优先级 | 整个任务的条件 | job.status |
| --- | --- | --- |
| 1 | 仍有 pending/interrupted；其中至少一项因进程异常中断而遗留 | interrupted |
| 2 | 仍有 pending，但全部由系统性失败遗留 | failed |
| 3 | 没有上述遗留项，但最后一轮因系统性错误终止 | failed |
| 4 | 仍有 cancelled，或最后一轮接受取消后以 cancelled 结束 | cancelled |
| 5 | 仍有 failed，同时至少有一项 succeeded/skipped | partial_failed |
| 6 | 全部为 failed | failed |
| 7 | 全部为 succeeded/skipped | completed |

未开始图片的遗留原因（系统性失败或进程异常）必须随 run-item 关联持久化；本轮未选择的图片保留原原因。非活动任务不允许残留 processing，需先按异常退出规则对账。存在 pending 却没有可追溯遗留原因视为恢复异常，不猜 completed。

例如 A=failed、B=interrupted、C=pending，仅重试 A 成功后：run=completed，job 仍 interrupted，B/C 仍可通过 unfinished 恢复。取消任务只重试其 failed 图片后，如仍有 cancelled 项，则 job 仍 cancelled，不宣称全量完成。对某个恢复子集取消时，如任务还有未选中的历史中断项，run 可 cancelled，而 job 根据优先级仍 interrupted。

### 8.3 GET /jobs/{job_id}

200 运行中示例；创建接口返回同样的 Job 模型：

```json
{
  "job_id": "job_demo_01",
  "type": "folder",
  "status": "running",
  "revision": 18,
  "plan_id": "pln_demo_01",
  "created_at": "2026-12-07T12:00:10Z",
  "updated_at": "2026-12-07T12:05:10Z",
  "input_root": "E:\\商品原图",
  "output_root": "E:\\商品成品",
  "counts": {
    "total": 50,
    "pending": 39,
    "processing": 1,
    "succeeded": 8,
    "failed": 2,
    "skipped": 0,
    "cancelled": 0,
    "interrupted": 0
  },
  "progress": {"settled": 10, "total": 50, "fraction": 0.2},
  "current_run": {
    "run_id": "run_demo_01",
    "kind": "initial",
    "status": "running",
    "queue_sequence": 1,
    "queue_position": null,
    "target_count": 50,
    "settled_count": 10,
    "started_at": "2026-12-07T12:00:12Z",
    "finished_at": null,
    "active_elapsed_ms": 298000
  },
  "current_item": {
    "item_id": "itm_demo_11",
    "relative_path": "女装/11.jpg",
    "stage": "removing_background",
    "stage_elapsed_ms": 9000
  },
  "can_cancel": true,
  "can_retry": false,
  "can_recover": false,
  "retryable_failed_count": 0,
  "recoverable_unfinished_count": 0,
  "error": null
}
```

- Job 详情及创建响应另提供只读 `snapshot`，内容来自已消费计划的冻结快照（模型、摘要、比例、格式、流水线、排版与素材摘要），不能使用当前工作台草稿替代；JobSummary 列表不内嵌 snapshot。
- single 的 input_root 为 null。counts 的七种状态数量之和等于 total，total 在重试后不变。
- settled = succeeded + failed + skipped；fraction = settled/total。取消/中断不把剩余项填成 100%。合法 job 的 total 至少为 1。
- 重试入队时，被选项重置为 pending，任务整体 fraction 可能回退；界面明确使用 current_run 的 settled_count/target_count 展示“本次重试 m/n”，不能把两个进度当成一个。
- active_elapsed_ms 是该 run 累计活跃处理时间，不包含排队、服务离线和可检测的系统挂起时间；展示预计耗时时必须标为估算，不返回虚构推理百分比。
- queue_position 仅 queued 时为 1 起的等待位置，运行/终态为 null。queue_sequence 是全局提交顺序，不是永远固定的当前位置。
- can_cancel 根据功能开关和当前 run 是否可取消判定；can_retry 仅表示是否可用 failed/items 重试失败图，条件为功能启用、无活动 run、存在 failed 项。retryable_failed_count 为该条件下的 failed 数量，否则为 0。
- can_recover 表示是否可用 unfinished 恢复，条件为功能启用、无活动 run、job 为 failed/interrupted，且 failed + interrupted + pending 大于 0。recoverable_unfinished_count 为该选择集合的大小，否则为 0。can_retry 与 can_recover 可同时为 true；前端提供不同范围的操作，不把两个数量相加。
- 以上标志表示状态上的命令资格；输入指纹、输出冲突、依赖完整性仍在命令执行时校验。前端不自行推断按钮，也不能只因没有 failed 图片就隐藏中断恢复。
- 当前 run 终结后 current_run 保留最后一轮摘要。error 为当前整体故障原因或 null；当 job 因未选中的遗留项仍 failed/interrupted 时，保留可追溯的原故障，不能被成功的重试 run 清空。单图失败从 item 读取。

### 8.4 GET /jobs

v1.2.0 开发版的任务摘要增加 display_name（文件名或输入文件夹名）和 thumbnail_media_id（首个可用成品缩略图，暂无时为 null）。

分页，排序固定 `created_at DESC, job_id DESC`。可选参数：type=`single|folder`、status（可重复）、created_from（包含）、created_before（不包含）。时间均 UTC；客户端显示“今日任务”时将本地日界转换后查询，不与今日完成量混为一谈。

每条返回 `JobSummary`：job_id、type、status、revision、created_at、updated_at、counts、progress、current_run、can_cancel、can_retry、can_recover、retryable_failed_count、recoverable_unfinished_count。列表不内嵌所有图片、规则与大图。

### 8.5 GET /jobs/{job_id}/items 与单项详情

v1.2.0 开发版为新单图任务增加可选的 input.preview_media_id，指向最长边 1280 像素以内的原图预览。媒体接口只允许预览，不支持 download=true。批量和旧记录回退到 input.thumbnail_media_id。

列表分页，参数 status（可重复）、directory、include_descendants；目录筛选规则同 scan items。排序固定 manifest sequence 升序。详情路径为 `/jobs/{job_id}/items/{item_id}`，校验 item 确属此 job。

两者使用 `JobItem`：

```json
{
  "item_id": "itm_demo_01",
  "sequence": 1,
  "relative_path": "女装/1.jpg",
  "status": "succeeded",
  "stage": null,
  "attempt_count": 1,
  "last_finished_result": "succeeded",
  "input": {"width": 900, "height": 1200, "thumbnail_media_id": "med_original_01"},
  "output": {
    "width": 1600,
    "height": 1200,
    "format": "png",
    "relative_path": "女装/1.jpg.png",
    "thumbnail_media_id": "med_result_thumb_01",
    "preview_media_id": "med_result_preview_01",
    "content_media_id": "med_result_full_01"
  },
  "effective_materials": {
    "background": {"kind": "solid", "color": "#FFE4E8"},
    "logo": {"asset_id": "ast_logo_01"},
    "watermark": null
  },
  "elapsed_ms": 18000,
  "error": null
}
```

读取失败或未开始时 input 的尺寸/媒体 ID 可为 null；尚无验证成品时 output=null。error 为最近已结束的失败/中断错误主体或 null；last_finished_result 为 succeeded/failed/interrupted/null，重试排队/运行中仍保留上一次已结束结果。

elapsed_ms 为最近一次已结束 attempt 的处理耗时，无 attempt 时为 null。skipped 不伪造耗时和 succeeded attempt。媒体不存在或被用户移除时，记录不随意删改，媒体查询返回明确错误。

single 的 relative_path 是清洗后的单个文件名，不虚构父目录。任务详情中的 output_root 与 output.relative_path 可组合用于显示保存位置，不能组合成可任意访问的 HTTP 下载路径。

### 8.6 GET /jobs/{job_id}/directories

分页及 parent_path 筛选同 scan directories。每条包含 relative_path、parent_path、direct_counts、subtree_counts、effective、inherited_from；counts 结构同 Job.counts，明确区分本目录与整棵子树，禁止把所有 subtree_counts 相加当任务总量。single 返回一条根目录 `.`，不代表原始文件的实际父目录。

### 8.7 GET attempts 与 GET runs

`GET /jobs/{job_id}/items/{item_id}/attempts`：分页，按 attempt_number 升序。条目字段为 attempt_id、run_id、attempt_number、status（processing/succeeded/failed/interrupted）、stage、started_at、finished_at、elapsed_ms、error。实际开始读取才创建 attempt；准备模型失败不为所有图片虚构 attempt。

`GET /jobs/{job_id}/runs`：分页，按创建顺序。条目与 current_run 同结构，增加 created_at 和 error。kind 为 initial/retry/recovery；run 汇总只针对本轮选择的图片，job 汇总针对原始完整清单。run=completed 不蕴含 job=completed；整个 job 按第 8.2 节聚合，未选中的失败、中断、待恢复或已取消项均不得遗漏。

## 9. 取消、重试与恢复门禁

### 9.1 POST /jobs/{job_id}/cancel

请求：`{"expected_revision":18}`。

- queued：事务取消排队 run，把本轮选中的待处理项标 cancelled，按第 8.2 节重新聚合 job，返回 200 Job；若有本轮未选中的历史中断项，job 可以仍 interrupted，而不是强制 cancelled。
- preparing_model/running：写入取消请求，返回 202 Job，status=cancelling；当前图片不强行杀死，run 结束后按第 8.2 节聚合。
- cancelling：版本匹配时返回 202 当前 Job；cancelled：版本匹配时返回 200 当前 Job。
- completed/partial_failed/failed/interrupted：409 `JOB_NOT_CANCELLABLE`。
- 取消不删除原图、素材、成品或历史，不以成功状态覆盖已经存在的失败事实。

### 9.2 POST /jobs/{job_id}/retry

默认重试全部失败图片：

```json
{
  "expected_revision": 40,
  "selection": {"kind": "failed"}
}
```

选择部分失败图片：

```json
{
  "expected_revision": 40,
  "selection": {"kind": "items", "item_ids": ["itm_demo_02", "itm_demo_09"]}
}
```

恢复异常终止中尚未完成的图片：

```json
{
  "expected_revision": 40,
  "selection": {"kind": "unfinished"}
}
```

规则：

- 只能对无非终态 run 的 job 创建重试。failed 选择当前 failed 项；items 必须为非空、不重复、属于该任务且全部当前 failed 的 ID。
- unfinished 仅供 job=failed/interrupted 且 can_recover=true，选择 failed、interrupted、pending，创建 kind=recovery 的 run。第 8.2 节保证部分重试后仍有遗留未完成项的 job 保留这一恢复资格；即使当前 failed 数量为 0，也能恢复 interrupted/pending。不是任意暂停/继续功能。
- 不选择 succeeded/skipped；cancelled 项不提供自动恢复。取消后的任务可重试已有 failed 项，但若需要处理已取消项，应明确新建任务并重新检查输出冲突。
- 所有模式均保留 job_id、item_id、total、输入指纹、模型版本及规则快照。修改背景、比例、输入内容或换模型不是重试，必须创建新 plan/job。
- 新 run 在当前队尾排队，不能插入正在运行的任务中间。202 返回 Job；被选项设 pending，已有 attempt 与 last_finished_result 保留。
- 每张图执行前重验原始输入内容；已变化记 `INPUT_CHANGED`，不得悄悄使用新文件。模型版本不再可用则拒绝恢复，提示新建任务。
- 重试重新检查并预留输出目标；确认属于本项同配置的有效成品先走对账，不覆盖未知文件。无可选项返回 409 `NOTHING_TO_RETRY`。
- 上述中断恢复和部分重试是对建议功能的接口细化，需在实施前确认，不代表新增任意断点控制能力。

### 9.3 GET /queue

200：

```json
{
  "revision": 5,
  "dispatch_state": "recovery_required",
  "recovery_generation": "rec_demo_01",
  "active_job_id": null,
  "active_run_id": null,
  "queued_count": 2,
  "interrupted_job_ids": ["job_demo_01"]
}
```

dispatch_state 为 open/recovery_required；generation 在无需确认时为 null。queued_count 只统计未开始 run；具体任务使用 GET jobs?status=queued 分页，按 current_run.queue_sequence 在 UI 展示队列顺序。interrupted_job_ids 为本次启动检测到的异常活动任务，不是完整历史清单。

重启时先对账，将上次活动 job 标记 interrupted；未开始 run 保留 queued 与原 queue_sequence。若有待确认的恢复队列，调度门禁进入 recovery_required；新提交也排在持久队列尾部，不能绕过门禁。

### 9.4 POST /queue/confirm-recovery

请求：

```json
{
  "expected_revision": 5,
  "recovery_generation": "rec_demo_01"
}
```

用户明确确认后放行仍为 queued 的任务，按原顺序执行，返回 200 Queue。用户可先逐个取消不想继续的排队任务，再确认剩余队列；版本冲突时刷新，不擅自扩大确认范围。

此接口不自动重试 interrupted job；后者需单独调用 retry。没有恢复门禁或 generation 已变返回 409 `RECOVERY_STATE_CHANGED`。不提供普通暂停接口。

## 10. 今日统计与媒体

### 10.1 GET /stats/daily

查询参数 `date=YYYY-MM-DD` 可省略，省略表示服务所在机器的今天；不允许客户端随意传 timezone 改变默认口径。使用当前本机时区的午夜到次日午夜转换成 UTC 区间，正确处理非 24 小时的夏令时日期。

200：

```json
{
  "date": "2026-12-07",
  "timezone": "Asia/Shanghai",
  "range_start_utc": "2026-12-06T16:00:00Z",
  "range_end_utc": "2026-12-07T16:00:00Z",
  "processed": 25,
  "succeeded": 23,
  "failed": 2,
  "generated_at": "2026-12-07T12:30:00Z"
}
```

仅考虑 finished_at 落在半开区间内且 status=succeeded/failed 的 attempt；按 job_item_id 取该日最后一个结束结果，时间相同用 attempt_number 作确定性次键。

- processed = succeeded + failed，不是扫描总数或 attempt 总次数。
- 同日失败后重试成功：总数不变，失败减一、成功加一；重试还在运行时沿用当日最后一个已结束结果。
- 跨日重试不改写前一日已结束 attempt；同图明确新建 job 形成新 item，另计。
- skipped、cancelled、interrupted、pending 不进入三项指标；取消过程中当前图片若真实成功/失败，仍按该结果计入。
- 如果用户修改系统时区，按当前时区重新分桶，响应必须体现 timezone，前端不可把旧时区缓存当成同一统计结果。

### 10.2 GET /media/{media_id}

- media_id 在 upload、asset、job_item 响应中获得，分别绑定缩略图、预览图或完整成品；客户端不能传任意尺寸、变体或路径绕过登记。
- 缩略图/预览图最长边由应用配置控制，不是把全分辨率原图伪装为缩略图。
- 默认返回真实 MIME 图片，Content-Disposition:inline；仅完整成品 ID 支持 `download=true`，返回清洗且安全编码的文件名与 attachment。此下载为浏览器复制成品，不改变服务已经保存的 output_root。
- 必须会话鉴权，Cookie 支持同源 img 标签，不把会话 token 放到图片 URL。
- 采用 `Cache-Control: private, no-cache`，允许 ETag 条件请求但每次先鉴权并检查资源，匹配时 304；不承诺 Range 分片。
- `X-Content-Type-Options: nosniff`，不得作为 HTML/SVG 活动内容提供。
- 未知 ID 返回 404 `MEDIA_NOT_FOUND`；登记文件已移除/身份变化返回 410 `MEDIA_UNAVAILABLE`；受控缩略图暂未就绪返回 503 `MEDIA_NOT_READY` 和 Retry-After，不返回空白成功图片。

## 11. 文件提交、错误隔离与持久化一致性

### 11.1 成功的定义

只有完成“写临时文件 → 解码校验/输出哈希 → 不覆盖未知目标地提交成品 → 记录成功事实”才能标记成功。任务成功不意味着人工抠图质量已经验收。

- 临时文件在同一目标文件系统内，名字绑定 job_item/attempt；记录提交意图、目标归属、配置指纹及预期哈希。
- 最终提交要求原子且不覆盖未知文件；不能用会覆盖已有目标的 rename/replace 直接替代安全协议。平台实现需分别验证。
- 在落盘前后和数据库更新之间异常退出，启动器先进行对账再放行队列。
- 只有登记的提交意图、文件归属、完整性与指纹一致时才可补记成功；缺文件、未知文件或无法证明归属保持中断/冲突，不扫描目录后猜成功。
- 对账补记使用持久化的实际成品提交时间，而不是启动对账时间，以免跨日统计错记。无法恢复可靠结束时间时不凭空补成功。
- 不删除或覆盖来源不明的同名文件。终态释放未使用的输出预留，但已有成品归属记录保留；重试时重新取得必要预留。
- 归属记录不再永久锁名：预留只有在「已登记回执 + 所属任务已终态 + 卷可见且该成品确实不在原位」三条同时成立时才算过期，提交在排他写事务里删除过期行后重新登记；任务仍活跃、缺回执、或卷不可见（掉线的移动盘/网络盘）时保持占用。预检阶段以警告呈现过期预留、以阻断呈现活占用，不让用户到提交才发现。

第五阶段的队列实现使用 `output_commits` 保存按 attempt 绑定的冻结配置指纹、提交意图、实际发布回执和媒体信息。成品发布并校验后，先独立持久化回执，再记录成功；启动对账复核完整祖先目录身份、成品 inode/设备号、PNG 内容、尺寸及哈希。只有可靠回执才能补记原 attempt 成功，不新增尝试，也不把提交时间改成重启时间。发布后、回执持久化前的异常窗口仍可能无法恢复可靠时间，此时保持中断，不能猜测成功。

仅有完整意图且目标明确不存在时，用户发起恢复会将旧意图归档、重新预留目标、新轮次及幂等响应在同一事务提交；已有回执或无法核验的现存目标返回 `OUTPUT_RECONCILIATION_REQUIRED`。只清理由登记意图证明身份的本次临时文件，清理失败或清理前退出可按持久证据再次尝试，不扫描删除未知暂存文件或用户成品。此对账针对队列 job，不自动修复独立单图开发命令的 `image_operations`。

SQLite schema v4 升级到 v5 前使用一致性备份保留原数据库，数据文件与程序分离；备份不包含外部原图、输入副本或成品。遇到高于当前支持版本的数据明确拒绝启动，不降级改写。文件系统和 SQLite 仍不是跨系统原子事务，进程退出注入测试不能替代真实断电与文件系统持久性验收。

### 11.2 错误隔离

| 类别 | 例子 | 行为 |
| --- | --- | --- |
| 单图错误 | 图片损坏、输入变更、单图像素超限、单图处理失败 | 记录 failed attempt，继续下一张 |
| 任务级错误 | 模型不能加载、输出盘满、输出根整体不可写 | 当前任务失败，保留未开始项；不为它们创建失败 attempt |
| 队列级不可用 | worker 退出、数据库不可用 | 停止领取任务并显式报错，恢复后对账与确认；不整批报成功 |
| 用户取消 | 取消请求 | 当前图片完成后停止，不回滚已保存结果 |

典型机器错误码：

| 错误码 | 常见 HTTP / 呈现位置 |
| --- | --- |
| VALIDATION_ERROR | 422；字段错误 |
| SESSION_REQUIRED / BOOTSTRAP_INVALID | 401 |
| ORIGIN_FORBIDDEN / CSRF_INVALID / PATH_FORBIDDEN | 403 |
| PATH_NOT_FOUND / RESOURCE_NOT_FOUND | 404 |
| INVALID_PATH / INPUT_OUTPUT_OVERLAP | 422 |
| UPLOAD_TOO_LARGE / UNSUPPORTED_IMAGE_FORMAT | 413 / 415 |
| INVALID_IMAGE / PIXEL_LIMIT_EXCEEDED | 输入上传时 422；任务中为 item error |
| RESOURCE_EXPIRED | 410；不得新引用过期资源 |
| SCAN_NOT_READY / SCAN_STALE / PLAN_NOT_READY / PLAN_STALE | 409；计划准备中也可作为阻断问题 |
| PLAN_EXPIRED / PLAN_ALREADY_CONSUMED | 410 / 409 |
| WARNINGS_NOT_ACKNOWLEDGED / OUTPUT_CONFLICT | 409 |
| IDEMPOTENCY_KEY_REUSED / REQUEST_IN_PROGRESS / REVISION_CONFLICT | 409 |
| INPUT_CHANGED / IMAGE_PROCESSING_FAILED | item/attempt error |
| MODEL_NOT_READY / MODEL_VERSION_UNAVAILABLE | 新请求 503 / 409；计划中为阻断问题 |
| MODEL_LOAD_FAILED / OUTPUT_UNWRITABLE / DISK_FULL | job/attempt error；输出预检也可为阻断问题 |
| JOB_NOT_CANCELLABLE / JOB_NOT_RETRYABLE / NOTHING_TO_RETRY | 409 |
| RECOVERY_STATE_CHANGED / FEATURE_DISABLED / OUTPUT_RECONCILIATION_REQUIRED | 409 |
| DATABASE_VERSION_UNSUPPORTED | 409；拒绝降级改写新版数据库 |
| WORKER_UNAVAILABLE / DATABASE_UNAVAILABLE | 503 |
| INTERNAL_ERROR | 500；不泄露堆栈 |

异步资源执行失败后，GET 仍返回 200 和该资源的 failed 状态/error；不能把每次“查询一个已失败任务”都当作 HTTP 500。业务 warning/issue 与错误 code 共用稳定命名，但严重性由所在资源明确表示。

## 12. 前端调用流程

### 12.1 文件夹批量

```text
建立会话 → capabilities
    → 上传/导入素材
    → POST scans → 轮询 scan 至 completed
    → GET scan directories/items → 用户配置继承规则
    → POST plans → 轮询 plan
    → GET plan directories/issues → 展示生效规则和警告
    → 用户点击开始（确认警告）→ POST jobs
    → 轮询 job / 分页 items / directories
    → GET media 预览，GET stats/daily 刷新今日统计
```

用户修改输入、输出、素材、比例或目录规则时创建新 plan，不 PATCH 已就绪计划或已提交 job；避免工作台变化影响排队任务。

### 12.2 单图拖拽

```text
配置完整 → 拖入一张 → POST uploads
    → POST plans → ready 且无警告 → 前端自动 POST jobs
    → 有警告则确认后提交 → 轮询 job → 展示成品
```

配置缺失时暂存上传结果并提示缺项；补齐后由用户点击开始，不在用户尚未确认时自动使用默认值。一次拖入多张或目录必须前端阻止，后端仍校验 multipart 文件数量。

### 12.3 刷新与轮询

- 活动任务建议每 1 秒轮询摘要，隐藏页面可退到 3–5 秒；这是 UI 策略不是精确进度承诺。统计/任务列表按需刷新，不每张图同时启动大量轮询。
- 网络失败保持已知状态并显示“连接中断”，不将任务本身标 failed；恢复后重新 GET。
- 前端提交超时使用同 Idempotency-Key 重发，不立刻创建新任务。
- 刷新后先 GET session、queue、jobs 恢复已持久化状态；不重新发起上一次自动单图提交。
- 一期不要求 WebSocket/SSE，后续可在稳定资源与 revision 之上增加，不改变现有命令语义。

## 13. FastAPI 实现映射与验收

### 13.1 后续实现建议（本轮不创建源码）

| 模块 | 建议责任 | 不应承担 |
| --- | --- | --- |
| API routers | 按 session/system/inputs/assets/plans/jobs/stats/media 分组，依赖注入 | 目录遍历、推理、任意 SQL、进程全局任务字典 |
| Pydantic schemas | 判别联合、请求约束、响应模型、稳定错误结构 | 文件系统权限判断、模型调用 |
| 应用服务 | 提交、取消、重试、幂等、事务与合法状态转换 | UI 组件状态、像素合成细节 |
| 规则/图像核心 | 继承解析、画布计算、合成、处理指纹 | 导入 FastAPI Request 或直接更新任务库 |
| 存储适配层 | SQLite 事务、文件快照、媒体映射、安全提交 | 决定业务状态机 |
| worker / 启动器 | 顺序领取、模型会话、进程存活、恢复门禁 | 隐式创建多个调度器 |

正式实现后由 FastAPI response_model/request schema 生成 OpenAPI；`/openapi.json`、`/docs` 不属于 `/api/v1` 业务路径，需本机会话保护。交互文档静态资源随包，不使用外部 CDN；写请求注入 CSRF 头。文档与实际模型做契约测试，不能把“自动生成文档”当成业务正确性验证。

### 13.2 首批契约测试清单

1. 输入模型拒绝未知字段、错误类型、非法比例、目录穿越、跨角色 asset 与无效继承状态。
2. 相同提交 key 重发只产生一个资源；换参数重用 key 返回 409；重启后幂等仍有效；重复消费 plan 不重复建任务。
3. 根/父/子目录逐项继承正确；none 不等于 inherit；素材内容快照不受外部文件修改影响。
4. 素材位于输入树时被明确排除；目录变化须重新确认；入队后新增文件不进入原清单；输入变化不能沿旧指纹静默执行。
5. single 与 folder 共用队列，单图不插队；刷新、关闭浏览器不停止任务；扫描/模型加载不伪造百分比。
6. 输入输出相同或嵌套、同名目标、Windows 大小写别名、链接/junction、不同任务预留目标冲突均被阻止。
7. 文件写入各阶段注入崩溃，对账不覆盖未知文件、不假报成功、不把昨天成品补记到今天；数据库失效时不删除成品。
8. 取消只影响本轮选择项并保留当前图片真实结果；重试不改变 job_item 总数；部分重试 run 状态与 job 整体状态可正确区分。至少覆盖：失败项重试成功但仍有 interrupted/pending 时继续可恢复；系统失败遗留 pending 经部分重试后仍可恢复；取消后重试失败项不使残留 cancelled 被算作全量完成；恢复子集取消不误取消未选中的历史中断项。
9. 同日失败后成功、重试进行中、跨午夜、不同本机时区、跳过/取消/中断统计全部符合第 10 节。
10. 原图尺寸、EXIF 旋转、900×1200 转 4:3 得 1600×1200；输出超限不缩小；背景铺满但商品前景不裁剪。
11. 服务重启后未开始队列等待明确确认，异常活动任务单独恢复；无会话、恶意 Origin/Host、CSRF 缺失、猜测 media ID 的访问均被拒绝。
12. PNG/静态 WebP 等真实解码、上传超限、坏图、盘满、模型缺失均返回可区分原因；HTTP 查询失败与任务业务失败不混淆。

## 14. 仍需确认的业务参数

不影响先搭接口结构，但对应功能正式验收前必须确认：

- 取消、部分失败重试、中断恢复、增量跳过是否全部纳入一期。
- 是否接受“扩展画布保留完整前景”；是否仅 PNG；除 original/1:1/4:3 外是否继续开放比例。
- Logo/水印默认位置、宽度、透明度、边距；确认后锁定 layout_profile 版本。
- 单图/画布/扫描数量上限与可接受处理耗时，应由真实机器与样本验证，不采用示例数值直接宣称性能。
- 默认模型、具体权重版本与分发许可，以及 Windows/macOS/Win7 的实际支持矩阵。

本文件只完成 API 设计，没有启动服务、安装依赖、生成实际 OpenAPI、运行模型或执行接口测试。上述验收清单是后续实施要求，不是已通过的测试结果。

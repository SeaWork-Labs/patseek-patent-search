# PatSeek API 接口参考

> 本文档供第三方开发者调用 PatSeek API 时参考，包含完整的接口规范、参数说明、返回字段和错误码。2026-10-04更新了快速语义、IPC及详情正文契约；其余历史样本需结合当前响应核对，不代表所有账户政策。

## 基本信息

| 项目 | 值 |
|---|---|
| 基础 URL | `https://patseek.cn` |
| 协议 | HTTPS |
| 认证方式 | Bearer Token（`Authorization` 请求头） |
| 内容类型 | `application/json` |

## 认证

API Key为不透明凭证，使用控制台生成的完整值；不按长度或十六进制格式拒绝新旧Key。

```
Authorization: Bearer ps_<你的API_KEY>
```

### 如何获取 API Key

1. 访问 [https://patseek.cn](https://patseek.cn) 注册/登录
2. 进入「个人中心 → API Key 管理」
3. 点击「创建新 Key」，复制保存（只显示一次）

## 调用计量

以响应中的 `credits_charged` 为准。0 结果也扣费。

| 接口 | 消耗 |
|---|---|
| Bool 检索 `POST /v1/search` | 1 积分 |
| 专利详情 `GET /v1/patent/{id}` | 增强沿用1分估算；合法公开号基础详情满足免额时0，检查entitlement与实际计费 |
| 快速语义 `POST /v1/semantic/fast` | 默认1积分，成功空结果也扣费 |
| 语义检索（异步） | 5 积分 |
| key-info `GET /v1/key-info` | 0 积分 |
| 任务查询/列表/取消 | 0 积分 |

## 频率与客户端等待

Bool旧记录出现过10次/分钟；本次部署真实阈值未独立确认，客户端保留6.5秒串行保护。fast独立6.5秒初始保护，不套用深度任务轮询/批量提交。详情按实际响应头及账户额度执行，不把旧60次/分钟或50–100次/日当全账户保证。深度任务保留20秒轮询，批量提交原60秒默认；各接口不得混用速率。

样本Bool约0.10–0.20秒，fast约0.51–0.70秒，仅为本次HTTP耗时。无需按旧固定分钟数等待，报告仍需构式、筛选和全文核验。

---

## 接口详情

### 1. Bool 关键词检索

**POST** `/v1/search`

请求体:

```json
{ "query": "低空空域 AND 无人机", "page": 1, "page_size": 20, "market": "cn" }
```

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | 是 | 检索表达式，语法见 `query_syntax.md` |
| `page` | int | 否 | 页码，默认 1 |
| `page_size` | int | 否 | 每页条数 1-50，默认 20（实测 51 起返回 422） |
| `market` | string | 否 | `cn`（默认）或 `world`。两库表面语法相同但字段行为不同，详见 `world_search_reference.md` |

**响应顶层字段：**

```
credits_charged, credits_remaining, total, total_pages, current_page,
page_size, has_next, has_prev, patent_list
```

- `total`：命中总数。10000 为显示上限，不代表精确数量。
- `total_pages`：总页数（total 达上限时也显示 10000）。

**patent_list 字段：**

始终返回的字段（所有查询类型）：

```
pid, appnum, title, ipcs, appdate, pubdate, applicant, abstract, claims
```

条件返回的字段（取决于**命中数量**和专利数据填充情况；规则 cn/world 两库一致）：

| 字段 | 命中 ≥10 | 命中 <10（含 PID 精确查） |
|---|:---:|:---:|
| `description` | ❌ 不返回 | ✅ 返回（个别专利仍缺/空，见下） |
| `figures` | ⚠️ 因专利而异 | ⚠️ 因专利而异 |
| `cited_cnt` | ⚠️ 因专利而异（world 恒返回，cn 不返回） | ⚠️ 因专利而异（world 恒返回，cn 不返回） |

> **注意**：API 不返回值为 null/empty 的字段键。`figures` 和 `cited_cnt` 是否出现取决于该专利在数据库中是否有对应数据。客户端必须用 `dict.get(key)` 或 `in` 检查字段是否存在，不能用固定索引访问。`figures` 字段为字符串（分号分隔的文件名列表），不是数组。
>
> **`description` 返回规则（2026-08-09 后台更新后实测）**：Bool 检索命中 <10 条（含 PID 精确查）返回 `description`；≥10 条不返回。**即使命中 <10，个别国际专利仍缺 `description`**（键缺失，或键在但空串，如 GB `D0` 检索报告类实测 `GB202010345D0` 空串）——客户端须兼容三态：键缺失 / 键在但空串 / 有内容。国际专利单篇全文的获取路径详见 §2「world 库获取 `description`」。

**query 语法要点：**

- `A B` 或 `A AND B` — 所有词都必须出现
- `A OR B` — 任一出现即命中
- `(A OR B) C` — 括号控制优先级
- 字段前缀：`AP=` 申请人、`IPC=` 分类、`PID=` 公开号、`AN=` 申请号（world 库无数据）、`AD`/`PD` 日期、`NOT=` 排除、`CC=` 国家（**仅 world；可单独使用；74 个代码的实测覆盖清单见 `world_search_reference.md` 第 3 节**）
- `market` 仅 `cn` / `world` 两个取值，其他值 HTTP 422

完整语法见 `query_syntax.md`，world 库差异见 `world_search_reference.md`。

### 2. 专利详情

**GET** `/v1/patent/{identifier}?market=cn|world&include_enrichment=true|false`

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `identifier` | string | 是 | 公开号或申请号（路径参数） |
| `market` | string | 否 | API默认auto；Skill CLI为兼容默认cn，国际明确world |
| `billing_mode` | string | 否 | auto默认，免费优先后付费；free_only禁止扣分，不合资格409、额度耗尽429 |
| `include_enrichment` | bool | 否 | API默认false；Skill CLI为兼容默认true，可--no-enrichment关闭；两者均返回主源说明书 |

返回SearchResponse。完整公开号基础路径精确查同一公开阶段；申请号或增强聚合路径核对返回PID。费用与免额取决于标识符、账户政策和余量；不要假定所有详情都免费或都收费。

> **market 必须匹配**：查 CN 专利不带 `market=world`，查国际专利必须带 `market=world`。默认 `cn` 库查不到 US/EP 等专利。
>
> 🚫 **中国专利不要用 world 参数、更不要 `CC=(CN)`**：`market=world` 是**国际/外文专利库，不含中国专利**。
> 用它查 CN 会返回 **HTTP 200 + 空列表**（非报错），极易误判"没数据"；`CC=(CN)` 与 `PID=(CN…)` 在 world 库恒为 0。
> **查中国专利不加 `market` 参数即可**（默认即 `cn`；显式写 `--market cn` 等价，但推荐省略），国别由库本身限定。

**patent_list[0] 字段（cn 库）：**

基本字段：`pid, appnum, title, ipcs, appdate, pubdate, applicant, abstract, claims`；`description, figures, cited_cnt, aggregation, enrichment`按源数据/调用路径可选，兼容缺失/null/空串。单篇详情请求主源说明书，两种增强开关均不关闭正文。

条件返回：

| 字段 | enrichment=true (complete) | enrichment=false | identity_mismatch |
|---|:---:|:---:|:---:|
| `enrichment` | ✅ | ❌ | ❌（安全丢弃） |

> `aggregation.status` 若返回则反映增强状态；基础路径的 sources 可为 opensearch_detail。字段是否返回以当前数据为准。

**patent_list[0] 字段（world 库）：**

基本结构同CN，cited_cnt等字段按实际文献可选。

#### world 库获取 `description`（国际专利全文）

**当前建议路径：**

1. 已知核心候选先 `patent <PID> --market world --no-enrichment --json` 获取主源完整正文；默认增强详情也应返回正文，需法律状态/优先权时保留默认增强。
2. 已有Bool或语义响应含正文就复用，不追加请求。基础详情缺失必要字段、身份不符或标识符识别不足时，按需要用 `bool "PID=(<PID>)" --market world --json` 核对，列入Bool预算。
3. 已确认免额下基础公开号路径本次CN/World样本为0分：CN117378070A说明书2689字符，TW202400847A为45233字符。不要把历史增强详情DE/KR覆盖子集结论套用到新基础路径，更不能推出该国家无记录。
4. TWI授权公开号在当前线上详情路由有识别缺口；新版Skill仅对合法TWI编号直接单次PID Bool，返回基础全文并提示无增强；按Bool响应计费。国际仍显式market；不是对每条候选自动双份读取。服务端修复后设置PATSEEK_TWI_NATIVE_DETAIL=1可恢复原详情及增强路径，缓存分开。无正文只说明本次响应未提供，必要时核对官源。
5. `--json` 保留完整源响应并增加 local_cache_hit，默认文本说明书前2000字符。缓存命中本次 credits_charged=0，原费用为 cached_response_credits_charged；缺失费用为 null，本次费用按账本核算，旧缺正文详情缓存已用schema=v3隔离。

**aggregation.status 含义：**

| status | 说明 |
|---|---|
| `complete` | 双源聚合成功，enrichment 字段可用 |
| `primary_only` | 增强源暂不可用，已返回主源详情 |
| `identity_mismatch` | 双源公开号不一致，enhancement 安全丢弃 |
| `disabled` | 请求关闭了增强（include_enrichment=false） |

**enrichment 字段（仅 status=complete 时存在）：**

| 字段 | 类型 | 说明 |
|---|---|---|
| `inventors` | array | 发明人列表 |
| `priority_date` | string | 最早优先权日 |
| `prior_art_date` | string | 现有技术日 |
| `legal_status` | string | 法律状态（如 Pending、Granted） |
| `latest_legal_event` | object | 最新法律事件 `{date, code, title}` |
| `legal_event_count` | int | 法律事件总数 |
| `family_count` | int | 同族数量 |
| `citation_count` | int | 引证数 |
| `cited_by_count` | int | 被引数 |
| `similar_count` | int | 相似专利数 |
| `keywords` | array | 关键词列表 |
| `pdf_url` | string | PDF 链接（Google Patents） |
| `canonical_url` | string | 来源页（Google Patents） |
| `relationships` | object | **引证 / 被引 / 同族关系（2026-09-06 新增）**，见下节 |

> ⚠️ 专利对象**顶层**的 `citation_count` / `cited_by_count` / `family_count` 实测恒为 `null`。引证规模一律以 `enrichment.relationships` 内的 `returned_count` 为准。

#### `enrichment.relationships`（引证关系详情）

仅在 `include_enrichment=true` 时存在；**不额外计费**（`enrichment=true` 本身 1 积分）。

```json
"relationships": {
  "source": "patent_enrichment",
  "citations":      {"items": [...], "returned_count": 10, "coverage": "unknown"},
  "cited_by":       {"items": [...], "returned_count": 3,  "coverage": "unknown",
                     "reported_family_cited_count": 3},
  "family_members": {"items": [...], "returned_count": 1,  "coverage": "unknown"}
}
```

| 块 | items 元素字段 | 补充字段 |
|---|---|---|
| `citations` | `source_identifier` / `publication_date` / `title` | — |
| `cited_by` | `source_identifier` / `publication_date` / `title` | `reported_family_cited_count` |
| `family_members` | `document_id` / `country_code` / `application_number` / `filing_date` / `legal_status` / `legal_status_category` / `is_current_application` | — |

**明确缺失**：无 IPC/CPC、无申请人、无权利要求或摘要全文、**无 X/Y/A 引证类别**。判证据等级须走 `register.epo.org/smartSearch` 或 CN 授权公告 PDF (56) 栏。

**四条使用约束（实测，违反会致错误结论）：**

1. **`publication_date` 不是公开日**——9/9 样本等于申请日或优先权日，0 个等于公开日。只能用于排序粗筛；判日期适格性前必须逐篇取详情用 `pubdate`/`appdate`。
2. **截断自判只对 `cited_by` 有效**——`coverage=="partial"` ⟺ `returned_count < reported_family_cited_count`（13/13）。`citations` 块无 `reported_family_cited_count`，`coverage` 恒 `unknown`，禁止表述为已穷尽。
3. **三种「空」要区分**——`relationships` 键缺失 / `relationships == {}` / `items == []`。前两种是接口无数据，≠ 该文献没有引证。
4. **`document_id` 是 Google Patents 路径格式**（`patent/CN108733178B/en`），需降级重试：原号 → 去种类码 → CN 号强制换 `A`。`application_number` 不可直接查。

**国别可跟进率（实测 34/38 = 89%）**：CN/WO/KR/EP/DE 100%；JP/TW历史样本曾有缺口；当前须按实际响应判断，不按前缀判不可查；**US A1 60%（sporadic，无号段规律）**。失败均为 **HTTP 200 + 空列表的静默失败**，必须记入未跟进清单。

配套脚本：`scripts/citation_drill.py`（两层下钻 + 去重 + 国别标注 + 截断标注 + 同族 ID 降级）。

> enhancement 字段均为可选，客户端必须兼容字段不存在或 `aggregation.status` 非 complete 的情况，不应因此重复调用。
>
> **PDF 兜底原则（2026-08-09 实测）**：`pdf_url` 为空/缺失时，可对**已知公开号**尝试外源 PDF 兜底——如 freepatentsonline 两步取：①`GET https://www.freepatentsonline.com/{pid}.pdf` 返回 HTML 详情页（非直链），解析页内 `<iframe>` 的 `s3.amazonaws.com/pdf.sumobrain.com/...` 签名 URL（有效期约 2 天，须现抓现用）；②下载该 S3 URL 即得真 PDF。**覆盖（实测）**：**EP/WO 稳定可用**；**US 部分覆盖**（存在单件缺口，如部分 US 申请公开号、新近授权件）；**CN/JP/FR/DE/GB 不可用**（抽样均返回无 iframe 的通用落地页）。**未覆盖判据**：页面标题为 "FPO IP Research & Communities" 且无 iframe——直接判不可用，不要误读为成功。**注意**：①PDF 为**扫描件、无文本层**，仅供阅读/展示，不可程序提取文本；②公开号会被规范化（如 `US20260231843` → iframe 实为 `US20260231843P1.pdf`），一律以 iframe URL 为准。外源仅用于 **PDF 文件获取**，**不得替代 PatSeek 检索**；报告须标注 PDF 来源与获取日期。
>
> **CN 专利 pdf_url 专项（2026-08-09 实测 10 条）**：有值时即 Google Patents 存储直链（`patentimages.storage.googleapis.com/{hash}/{pid}.pdf`），**可直接下载、5/5 有效**（353KB–1MB）；**空值率约 50%**（`identity_mismatch`/`primary_only` 时 enrichment 被丢弃而为空，个别 `complete` 也空）。CN 空值时 **freepatentsonline 不覆盖、无自动化 PDF 兜底**——可经 Google Patents 页面（`https://patents.google.com/patent/{pid}/zh`，WebFetch 可达、可读全文）或 CNIPA 人工获取，报告中标注"PDF 需人工获取"。

### 3. Key 信息查询

**GET** `/v1/key-info`

返回当前 API Key 的状态信息，不扣积分。

```json
{
  "key_type": "personal",
  "billing_mode": "web_wallet",
  "active": true,
  "expires_at": "2026-10-27T15:59:59Z",
  "credits": null,
  "allowed_routes": ["search", "detail", "semantic"],
  "blocked_routes": [],
  "free_routes": []
}
```

| 字段 | 说明 |
|---|---|
| `key_type` | Key 类型（personal） |
| `billing_mode` | 计费模式（web_wallet） |
| `active` | Key 是否有效 |
| `expires_at` | 过期时间（ISO 8601 带时区） |
| `credits` | 余额（web_wallet 模式下为 null，以每次调用 `credits_remaining` 为准） |
| `allowed_routes` | 允许的路由 |
| `blocked_routes` | 被阻止的路由 |
| `free_routes` | 免费路由 |

### 4. 语义检索（异步任务）

**POST** `/v1/semantic/async`

请求体: `{ "query": "技术描述" }`

> 语义检索查询须用**中文技术描述**（传入 `market=world` 不会报错但返回空结果）。**实测结果含国际公开号（US/WO/JP/EP/KR，约占 20-25%）**——"仅支持 CN 库"指查询语言而非结果来源；结果集的 IPC 分布可用于分类方向确认，但**新兴领域排序可能失真（top-1 可为噪声），一律以整体结果集与 IPC 分布为准**。
>
> **语义先行用法**：完整深度且用户已给详细方案时，Bool 前先做 1 次语义检索，用于 IPC 分布确认 + 关键词扩展 + 新候选人发现（语义与 Bool 召回互补，不可互相替代；详见 SKILL.md"检索模式选择→语义先行"）。

**提交响应字段：**

| 字段 | 类型 | 说明 |
|---|---|---|
| `task_id` | string | 任务 ID |
| `status` | string | 初始为 `pending` |
| `type` | string | 固定 `semantic` |
| `cache_hit` | bool | 是否命中缓存 |
| `credits_charged` | int | 本次消耗积分（5） |
| `credits_remaining` | int | 剩余积分 |
| `created_at` | string | 创建时间（ISO 8601） |
| `expires_at` | string | 过期时间（7 天后） |
| `estimated_wait_seconds` | int | 预计等待秒数 |
| `queue_position` | int | 队列位置 |

### 5. 查询任务状态/结果

**GET** `/v1/tasks/{task_id}?include_partial=true|false`

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_id` | string | 是 | 任务 ID（路径参数） |
| `include_partial` | bool | 否 | `true` 时在 `running` 状态下返回已接收的部分结果 |

**任务状态流转：** `pending → running → succeeded | failed | cancelled`

**响应字段：**

| 字段 | 类型 | 说明 |
|---|---|---|
| `task_id` | string | 任务 ID |
| `type` | string | 任务类型（semantic） |
| `status` | string | 当前状态 |
| `cache_hit` | bool | 是否命中缓存 |
| `progress` | object | 进度 `{received: N}`（已接收结果数） |
| `queue` | object/null | 队列信息 `{position, estimated_wait_seconds}`，running 后为 null |
| `result` | array/null | **列表**（非 dict）：succeeded 时为 patent 对象数组，pending/running 时为 null |
| `partial_results` | array/null | include_partial=true 且 running 时的部分结果，结构与 result 相同 |
| `credits_charged` | int | 消耗积分 |
| `refunded` | bool | 是否已退款 |
| `error` | string/null | 错误信息 |
| `created_at` | string | 创建时间 |
| `started_at` | string/null | 开始执行时间 |
| `finished_at` | string/null | 完成时间 |
| `expires_at` | string | 过期时间 |

**result/partial_results 中 patent 对象字段：**

| 字段 | 说明 |
|---|---|
| pid, title, ipcs, appdate, pubdate, applicant, abstract, claims | 基础字段 |
| similarity | 语义相似度分数（0-100，越高越相似） |
| cited_cnt | 引证数 |
| figures | 附图文件名列表（字符串） |

> 语义结果**不返回** `description` 和 `appnum`。`claims` 可能被截断，需用详情接口补全。

**轮询建议：** 每 20 秒查询一次。`progress.received` 可用于显示进度。`include_partial=true` 可在 running 时获取已到部分结果，适合流式处理。

### 6. 取消任务

**DELETE** `/v1/tasks/{task_id}`

响应: `{ "task_id": "...", "status": "cancelling" }`

取消不存在或已终止的任务返回 404 `TASK_NOT_FOUND`。

### 7. 列出任务历史

**GET** `/v1/tasks?limit=20`

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `limit` | int | 否 | 返回条数 1-100，默认 20（实测 101 起返回 422） |

**响应字段：**

```json
{ "items": [...], "limit": 20 }
```

> 响应键为 `items`（非 `tasks` 或 `task_list`）。

**items 中每个任务字段：**

`task_id, type, status, cache_hit, created_at, finished_at, progress`

（比查询单个任务少 `result`、`partial_results`、`credits_charged` 等字段）

---

## 错误码

| HTTP | code | 说明 |
|---|---|---|
| 401 | MISSING_API_KEY | 未提供 Authorization |
| 401 | INVALID_API_KEY | Key 无效 |
| 402 | INSUFFICIENT_CREDITS | 积分不足 |
| 403 | KEY_DISABLED | Key 已禁用 |
| 404 | — | 路径不存在（如空 identifier） |
| 404 | TASK_NOT_FOUND | 任务不存在或已过期 |
| 409 | TASK_ALREADY_TERMINATED | 任务已终止，无法取消 |
| 422 | — | 参数校验失败（如 page_size>50、limit>100），返回 detail 数组指明具体字段 |
| 429 | TASK_LIMIT_EXCEEDED | 语义并发超限 |
| 429 | — | 频率限制 |
| 500 | TASK_SUBMIT_FAILED | 任务创建失败 |
| 503 | DB_UNAVAILABLE | 数据库不可用 |

**422 响应示例：**

```json
{
  "detail": [{
    "type": "less_than_equal",
    "loc": ["body", "page_size"],
    "msg": "Input should be less than or equal to 50",
    "input": 51,
    "ctx": {"le": 50}
  }]
}
```

> 401/402/403 错误后，应停止当前操作并处理错误（更新 Key 或充值）。skill 中的处理协议见 SKILL.md "API Key 失效处理协议"。


### 快速语义检索（v1.9.0）

**POST** `/v1/semantic/fast`，Bearer鉴权，权限沿用semantic。JSON客户端必须带 `Accept: application/json`。

```json
{"query":"一种提高电池散热效率的结构","max_results":100}
```

query必填且去首尾空白后非空；max_results可选整数1–200，省略使用服务端默认（当前100）。无market参数，单配置源不保证全球覆盖。结果按上游顺序，重复公开号去重；实际可少于请求上限。

```json
{
  "results": [{"pid":"CN108987629A","title":"示意题名","abstract":"示意摘要","similarity":0}],
  "meta": {"rank_method":"upstream_order","score_semantics":"not_provided","upstream_count":49,"candidate_count":49,"returned_count":1,"duration_ms":564},
  "credits_charged":1,
  "credits_remaining":123
}
```

示例为脱敏结构，不是逐字生产回包。列表字段兼容现有语义专利；similarity固定0表示未提供分值，不能按0%解释。meta数量、耗时均用实际返回，不把topK当总体统计。

成功默认1积分，包括成功空结果；鉴权或上游失败不扣。边界校验422；缺失/无效Key401；错误不得变成“成功空召回”。客户端fast只尝试一次，不自动重试付费POST或转深度服务；超时/非JSON/缺结构表示结果不确定，可能已扣费，应先核对记录。当前fast无幂等键，不应盲目重发。

未带JSON Accept时返回SSE：每个data JSON的event字段为patent，最后event=done携total，积分查响应头`X-PatSeek-Credits-Charged`与`X-PatSeek-Credits-Remaining`。服务端先完成检索/扣费再输出，SSE不保证更早召回。返回Cache-Control:no-store；Skill不持久化fast响应，独立semantic_fast日志只记指纹/费用，15分钟相同query和max_results阻断重复，可--force重跑。

```bash
python3 <skill-dir>/scripts/patseek_client.py semantic-fast "一种提高电池散热效率的结构" --max-results 100 --json
python3 <skill-dir>/scripts/cost_guard.py begin --task quick --budget 20 --fast-n 1 --plain-unit-cost 1
```

原semantic异步提交、任务查询/取消、semantic_batch均保持契约；深度CLI提交成功即记录收费，后续轮询失败/超时不漏记、成功不重复记账。fast不满足正式无效检索的deep semantic必经通道。空结果计费与故障不扣费有本地受控测试，不能声称均在生产故障场景实测。

### 基础详情计费衔接（待部署补丁）

新增可选billing={mode,source,reason}；entitlement.free_applied区分本次是否使用免费次数。超额auto仍返回基础说明书；保留旧字段。Idempotency-Key绑定账户、号码、增强和计费模式，重试不重复领取/扣费；复用于不同请求返回409。服务故障503不自动转付费；源失败不扣费，真实余额不足402。幂等记录保留按detail_usage_retention_days（默认30天）。API必须先部署，再发布skill。

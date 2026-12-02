# 国际专利检索参考（market=world）

> 本文件是 PatSeek 国际/外文专利检索的唯一权威参考。任何任务涉及非中国专利时，**必须先读本文件**，再构造检索式。
> `market=world` 与 `market=cn` 接受相同表面语法，但底层字段映射、分析器和数据覆盖存在实质差异。不能假定同式在两库具有相同召回率或精度。

## 1. 何时使用 world 库

> ### 🚫 硬规则：中国专利不用 world，更不用 `CC=(CN)`
> 1. **查中国专利不加 `market` 参数**（默认即 `cn`；显式写 `--market cn` 等价，但**推荐省略**）。**绝不加 `--market world`**——world 库不含中国专利，加了只会得到 HTTP 200 + 空列表，看起来像"没数据"，实为库选错。
> 2. **绝不写 `CC=(CN)`**——中国专利的国别由 cn 库本身限定，**不需要也不支持**用国家代码限定；`CC=` 只在 world 库有意义。
> 3. **不要拿 CN 公开号去 world 库查**——`PID=(CN…)` 在 world 恒返回 0（查同族请改用申请人+IPC+术语，或转外部源）。

| 场景 | 是否用 world | 说明 |
|---|---|---|
| FTO 目标国家含 US/EP/JP/KR/DE 等 | 是 | 逐国核验，`WO`/`EP` 不代表可执行国家权利 |
| 可专利性查新需覆盖国际现有技术 | 是 | 国际文献可能构成 X/Y |
| 技术调研需国际竞品/路线布局 | 是 | 配合多语言申请人检索 |
| **仅查中国专利** | **否** | **不加 `market` 参数**（默认即 cn），绝不加 `--market world` |
| 仅查中国申请人国内布局 | 否 | 同上，不加 `market` 参数 |
| 仅查国际/外文专利 | 是 | 必须显式加 `--market world` |
| 中外都要查 | 是（分两次） | 两库分别检索：一次不加 `market`，一次加 `--market world` |

命令行加 `--market world` 切换。客户端不会对 world 库的 IPC 做自动规范化（仅 CN 库自动），当前 API 兼容紧凑/带空格 IPC；对技术方向做预检，不重复付费验证等价空格写法。

## 2. CN vs world 字段支持对照表

| 字段前缀 | CN 库 | world 库 | 匹配方式 | 关键差异 |
|---|---|---|---|---|
| `AP=(申请人)` | 支持 | 支持（多语言） | match_phrase | world 库可用中/英/当地语言检索，见第 5 节 |
| `IPC=(分类号)` | 支持（自动规范化） | 支持（**不自动规范化**） | match + and | 两种写法兼容，技术方向预检见第4节 |
| `PID=(公开号)` | 支持 | 支持 | term 精确 | 大小写不敏感 |
| `AN=(申请号)` | 支持 | **不支持（无数据）** | match_phrase | world 库查询返回 0 条 |
| `AD` / `PD` | 支持 | 支持 | range | 语法相同 |
| `NOT=(排除)` | 支持 | 支持 | must_not | |
| `CC=(国家代码)` | **不支持** | 支持（仅 world） | prefix | 按公开号前缀两位过滤，见第 3 节 |

## 3. 国家/地区代码 CC=（仅 world 库）

基于公开号（`pid`）开头的两位国家代码做前缀匹配，大小写不敏感。**可单独使用**（无需搭配关键词）。

```
CC=(US)                             # 只看美国专利
CC=(US OR EP)                       # 美国 + 欧洲
CC=(US OR EP OR JP OR KR)           # 美/欧/日/韩
battery management CC=(US) IPC=(H01M)   # 关键词 + 国家 + IPC 组合
```

- 多个国家用 `OR` 连接，不支持 `AND`（一件专利只有一个国家代码）
- `WO` 不是可执行国家权利，`EP` 也不能替代逐个生效国分析（FTO 必须逐国核验）
- ⚠️ **`market` 只有 `cn` / `world` 两个取值**；传 `us`/`all`/`global`/`jp` 等一律 **HTTP 422**

### 历史覆盖快照（2026-09-05：74 个代码逐个 `CC=(XX)` 探测）

以下为当日索引观察，不证明当下覆盖完整、更新及时或法律状态齐全；不得据此声称已搜遍全球。

⚠️ `total` 上限封顶 **10000**，故只能分三档；标 `≥10000` 仅表示达到计数阈值，**不可据此比较各国规模**。

| 档位 | 代码 |
|---|---|
| **≥10000（59 个·计数可能封顶）** | US EP WO JP KR DE GB FR CA AU IT NL CH SE ES RU IN BR TW IL FI DK NO BE AT PL MX ZA SG HK TR PT IE NZ AR MY ID PH UA CZ HU GR LU CL EG SA MA LT LV SI SK BG RO HR RS CY **AP EA OA** |
| **<10000（10 个·精确量）** | IS 9731 · EE 9589 · JO 4611 · KE 1273 · MT 575 · GC 408 · VN 148 · KZ 27 · TH 19 · EM 2 |
| **=0（5 个·当日未命中）** | **CN** · AE · PK · NG · IB |

- ⚠️ **`CN` 在 world 库为 0**：world 库**完全不含中国专利**（`PID=(CN119029146A)` 在 world 亦为 0）。中国专利**不加 `market` 参数**即可（默认即 cn）。
- `AP`（ARIPO 非洲地区组织）/ `EA`（欧亚专利组织）/ `OA`（OAPI 非洲知识产权组织）/ `GC`（海湾合作委员会）是**地区组织代码**，有数据但不等于单一国家权利；`IB`（WIPO 国际局）无数据、`EM` 仅 2 条。
- **东南亚/中亚覆盖很薄：TH 仅 19 条、VN 148 条、KZ 27 条** —— 这些国家**不能依赖本库做 FTO/查新**，须转官方源。
- 可信度：控制组 `CC=(ZZ)`/`(QQ)`/`(XX)` 均为 0；pid 抽查（LU/IS/MY/TH）前缀全部正确 ⇒ 过滤逻辑可靠。

### ⚠️ cn 库不要写 `CC=`（会静默拿到假结果）

`CC=` 在 cn 库**不是"不支持"、也不是"被忽略"，而是匹配到一个几乎为空的字段**，返回极小且无意义的结果集：

| 检索式（market=cn） | total | 说明 |
|---|---|---|
| `电池` | 10000+ | 基线 |
| `电池 US` | 10000 | 当普通关键词处理 |
| `电池 CC=(US)` | **0** | 骤降，但**不是**国家限定（叠加关键词后归零） |
| `CC=(US)` | **11** | 抽查命中记录摘要**不含** "US"，标题与美国无关（乳腺癌图像分类 / 网络流量控制 / ICN 命名） |

⇒ **cn 库本身即中国单一国家库，不需要也不应写 `CC=`**；误写不报错，只静默返回极小量噪音或直接归零，**比直接报错更危险**。
⇒ **尤其不要写 `CC=(CN)`**——cn 库全是 CN 专利，该限定无任何意义，只会引入噪音。

## 4. IPC 分类号在 world 库的使用

**当前部署（2026-10-04核验）**：CN/World均接受 `IPC=(H01M10/0525)`、`IPC=(H01M 10/0525)` 和本次 `IPC:(...)` 样本。旧“World带空格必为0”规则已过时，常规检索无需对等价写法重复付费。

```bash
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M10/0525) PD=202401" --market world --page-size 3 --json
# 需要技术方向预检时查上位组，而非反复换空格
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M)" --market world --page-size 3
```

CN客户端只在明确合法IPC字段中转换，World发送保持原写法，由API兼容。缓存表示统一，并隔离历史World IPC缓存，防止旧假0复用。其他字段、引号和未知复杂IPC表达式不强行改写。

当前返回 `ipcs` 样本为带空格、分号分隔列表；客户端仍兼容历史多层级释义格式，不宣称所有索引均已迁移。

**重要**：world 库 IPC 预检必须覆盖 CN 库预检过的**所有相关分类**，不得遗漏。例如 CN 库预检了 H01R 和 F16L 两个分类，world 库也必须分别预检这两个分类——不同分类覆盖不同技术角度，遗漏会导致国际文献召回不全。

常用 IPC 速查：

| 领域 | 代码 | 领域 | 代码 |
|---|---|---|---|
| 电池 | H01M | 通信 | H04L, H04W |
| 储能/充电 | H02J | 生物医药 | A61K, A61P |
| 人工智能 | G06N | 机器人 | B25J |
| 图像处理（软件） | G06T, G06V | 光学 | G02B |
| 图像采集（硬件） | G03B, H04N23 | 半导体 | H01L |
| 自动驾驶 | B60W, G05D1 | | |

## 5. 语言与字段：以实际响应为准

先用英文技术词做小样本检索，再逐件核对返回字段。不要依据公开号国家推断正文语言，不要声称全部国家的 title/abstract/description 均为英文或 JP/KR 的 claims 必为当地语言。数据库可能返回译文，法律核验须另核官方原文。

2026-10-04 在线样本：JP2020155301A 的标题、摘要、权利要求和说明书均返回英文；JP 固态电池英文复合式显示10000上限，日文 `全固体電池 AND 硫化物固体電解質 AND CC=(JP)` 仅1条。两种检索式的差异不能解释为日本专利少，也不能外推所有日文索引缺失。历史语言矩阵已不适合作为强制规则。

- 英文对象词、机制词分别探针；复合式样本弱相关时，检查命中来自哪个字段。
- 当地语言术语与申请人别名用于补检；按真实字段和目标法域选择，避免机械多语言堆词。
- 按 PID 合并去重，保留不同公开阶段；同族关系须增强或官方源核验。
- 报告分别写响应原文、中文解释、语言/翻译核验状态。自动翻译不能替代官方权利要求。

## 5A. 报告分析：逐字段证据链

宽检 → 检查前排噪声类型 → 对象×机制收窄 → 关键候选基础详情 `--market world --no-enrichment --json` → 逐字段观察 → 人工核验技术关系 → 受限报告。

基础详情的说明书独立于增强；需要法律状态/同族/优先权时保留默认增强或查询官方源。缺失/空摘要不表示整篇无内容，授权件应继续检查 claims/description。World 的申请号 `AN=` 当前无数据；以核实的公开号读取。

```bash
python3 <skill-dir>/scripts/patseek_client.py patent US20240108253A1 --market world --no-enrichment --json > detail.json
python3 <skill-dir>/scripts/world_evidence.py detail.json --features features.json --countries US --output audit.json
```

**短语部署边界**：2026-10-04线上仍按分词AND处理双引号短语，`"dynamic covalent"` 可误命中分散术语。`osServer_world.py` 已实现显式短语 `multi_match(type=phrase, slop=0)` 并保护引号内AND/OR，需部署该服务后以反例查询重新核验；部署前不要把引号当可靠约束，依靠全文人工筛选。部署后使用 `--no-cache` 验收，旧查询缓存最长12小时。未加引号的宽检行为保持不变；短语检索可漏掉非连续同义表述，仍需宽检补召回。

`features.json` 格式为 `[{'id':'F1','terms':['microneedle']}]`（实际文件使用标准 JSON 双引号）。工具不联网、不扣积分；原文位置是从0开始、右端不含的字符范围。可将输出放入报告证据的可选 `world_audits` 列表，技术分析写入 `technical_analysis`，再用 `report_guard.py` 渲染。旧证据格式仍可渲染，但会说明尚未做逐字段核验。

**词命中不等于技术关系成立**：US20240108253A1 的 electrochemical 只命中说明书背景，不得据此归为电化学微针权利要求。EP4515948A1 的摘要/说明书提及 conditional handover，但本次 claims 无该字面短语；是否存在同义表述或相应限定须人工核验。不能由“未命中”反推不公开该特征。

报告区分：文献线索、字段观察、人工技术比对、法律核验。标题/摘要解释对象，说明书检查问题和解决方案，权利要求检查真实限定和组合；不得把不同字段或不同权利要求的零散术语拼成完整方案。

- 总量10000按“≥10000（可能封顶）”展示；前10样本不是全量，不能用于国家排名或技术路线密度排名。
- 每个分支检查 PID 前缀；仅记录本次样本范围，不声称过滤验证等于全库覆盖验证。
- 同标题 A/B、跨国相似文献不能直接计为独立发明数；按 PID 去重并保留公开阶段，同族未核验时不报同族数量。
- 关键日查新按公开日 PD 构造候选，再逐件核验日期和优先权。申请日 AD 不能直接代替公开日；未来/缺失日期需显式处理。
- WO/EP 仅是文献或地区代码，FTO需目标国家、有效权利状态、授权权项及实施方案另行核验。

## 6. 申请人多语言检索

**world 库的申请人字段和关键词均支持多语言**（2026-08-08 实测验证）。同一申请人可能以中文、英文、当地语言多种形式存储，应分别尝试后按 PID 合并去重。

### 6.1 申请人多语言检索

以"丰田"为例：

```bash
# 中文写法（实测可命中日文申请人"丰田自动车株式会社"）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(丰田) battery" --market world --page-size 5

# 英文写法（实测可命中"Toyota Motor Corp"）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(Toyota Motor) battery" --market world --page-size 5

# 日文写法
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(トヨタ) battery" --market world --page-size 5

# 韩文写法（实测 AP=(삼성) 命中"삼성 관 주식회사"，78 条）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(삼성) display" --market world --page-size 5

# 多语言组合 OR（推荐写法）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(丰田 OR Toyota OR トヨタ) battery" --market world --page-size 20
```

### 6.2 关键词多语言检索

world 库**不仅申请人支持多语言，关键词也支持**。中文、日文关键词均可命中对应语言的专利文献：

```bash
# 中文关键词（实测"固态电池"命中 9141 条，含 WO 申请）
python3 <skill-dir>/scripts/patseek_client.py bool "固态电池" --market world --page-size 5

# 日文关键词（实测"全固体電池"命中 10000 条上限，含 Toyota、日本碍子等）
python3 <skill-dir>/scripts/patseek_client.py bool "全固体電池" --market world --page-size 5

# 中英日组合检索（推荐用于国际查新）
python3 <skill-dir>/scripts/patseek_client.py bool "(固态电池 OR solid-state battery OR 全固体電池) CC=(US OR JP)" --market world --page-size 20
```

注意事项：
- 多个申请人用 `OR` 连接，不支持 `AND`
- 全称/简称效果可能不同，分别尝试
- 名称须与数据库存储一致，match_phrase 匹配
- 竞品分析时必须将同一主体的多种名称变体分别检索，按 PID/同族合并去重，不得选择命中最多的单一名称代表全部布局
- world 库包含 PCT 申请中的中文申请人（如"中国科学院物理研究所"、"比亚迪股份有限公司"），中文关键词可命中这些文献

### 6.3 外国公司跨国检索（实测验证）

分析外国公司的全球专利时，须同时检索 CN 和 world 库，且两库名称格式可能不同：

```bash
# CN 库用英文原名检索外国公司（中文名可能命中错误实体）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(NVIDIA) IPC=(G06N)" --page-size 20

# World 库用简称和全称分别检索（简称命中量可能比全称高 20 倍）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(NVIDIA) IPC=(G06N)" --market world --page-size 20
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(Nvidia Corporation)" --market world --page-size 20

# 合并两库结果后按 PID 去重
```

> **⚠️ 外国公司中文名慎用**：`AP=(英伟达)` 在 CN 库命中的是"英伟达(江苏)机床有限公司"（机床厂），不是 NVIDIA。`AP=(英伟达有限公司)` 返回 0 条。**外国公司检索优先用英文原名**，用中文名时必须核对 `applicant` 字段。详见 `technology_research_workflow.md`"跨国公司全球专利检索策略"。

## 7. 可直接复制的检索式示例

以下示例经过实测验证（2026-08-08），均可直接使用。

> **检索策略提示**：world 库 QX 三块组合检索容易触达 10000 上限。**建议优先加 `CC=(主要目标国)` 限定**，可大幅提升精度（实测从 5287 条降到 379 条，精度提升 14 倍）。FTO 检索时 CC 限定还可确保只看目标法域专利。

### 7.1 单字段检索

```bash
# 纯英文关键词
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery" --market world --page-size 20

# 国家限定
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery CC=(US)" --market world --page-size 20

# IPC 限定（须先预检写法）
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery IPC=(H01M)" --market world --page-size 20

# 申请人限定（英文）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(Toyota Motor) battery" --market world --page-size 20

# 申请人限定（中文，可命中日文申请人）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(丰田) battery" --market world --page-size 20

# 精确公开号
python3 <skill-dir>/scripts/patseek_client.py bool "PID=(US10234567B2)" --market world --page-size 5

# 日期限定
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery AD>=2023" --market world --page-size 20

# 排除
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery NOT=(lithium)" --market world --page-size 20
```

### 7.2 组合检索

```bash
# 关键词 + 国家
python3 <skill-dir>/scripts/patseek_client.py bool "battery management system CC=(US OR EP)" --market world --page-size 20

# 关键词 + IPC + 国家
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery IPC=(H01M) CC=(US OR JP)" --market world --page-size 20

# 申请人 + IPC + 日期
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(Toyota Motor) IPC=(H01M) AD>=2022" --market world --page-size 20

# 三块组合（对象 × 机制 × 区别特征）+ 国家
python3 <skill-dir>/scripts/patseek_client.py bool "(solid-state battery) (thermal management) (phase-change material OR cooling channel) CC=(US OR EP)" --market world --page-size 20

# 申请人 + 三块组合 + 排除
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(Toyota Motor OR Samsung) (solid-state battery) (electrolyte interface) NOT=(lithium)" --market world --page-size 20

# 多语言申请人 + 关键词 + IPC
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(丰田 OR Toyota OR トヨタ) (solid-state OR all-solid) IPC=(H01M)" --market world --page-size 20
```

### 7.3 翻页

```bash
# 正常翻页，不触发近似检索拦截
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery CC=(US)" --market world --page 2
```

## 7.5 返回字段差异（2026-08-08 实测验证）

world 库不同检索方式返回的字段集不统一，下表基于 18 个实测 case 汇总：

| 检索方式 | 返回字段 | 关键差异 |
|---|---|---|
| `PID=` 精确检索 | abstract, appdate, applicant, appnum(空), claims, **description**, figures, ipcs, pid, pubdate, title | **含 description**（说明书全文） |
| 普通关键词 Bool | abstract, appdate, applicant, appnum(空), cited_cnt, claims, ipcs, pid, pubdate, title（部分含 figures） | description按实际响应可选；cited_cnt部分有 |
| 专利详情 `patent` 命令 | 上述全部 + **enrichment** + **aggregation** | 含发明人、法律状态、同族等增强字段 |

关键说明：
- 普通Bool可能不返回description；已返回直接复用，需要全文优先 `patent --no-enrichment --json`；默认增强详情也含主源正文
- **字段不统一**：同一批结果中，有些专利有 `figures`/`cited_cnt`，有些没有（取决于数据源覆盖）
- **appnum 始终为空**：world 库申请号字段无数据，`AN=` 检索返回 0 条
- **enrichment 完整**：world 库专利详情支持 enrichment，含 inventors、legal_status、family_count、citation_count、priority_date、pdf_url 等
- **0 结果仍扣积分**：Bool 检索返回 0 条时仍扣 1 积分（实测确认）

enrichment 字段示例（world 库 `US10234567B2` 详情）：
```
inventors: ['Yun Young Kim']
legal_status: Active
family_count: 3
citation_count: 12
priority_date: 2016-02-19
aggregation.status: complete
```

## 8. world 库零结果四层探针

world 复合式返回 0 条时，**不得直接判定目标国家无专利**。必须依次执行四层预检，只有各层均返回可核对样本后才能组合；任一层为 0 时记录字段/语言/表达式待修复。

```bash
# 第一层：对象词 + CC
python3 <skill-dir>/scripts/patseek_client.py bool "<对象词> CC=(目标国)" --market world --page-size 5

# 第二层：核心机制/关系词 + CC
python3 <skill-dir>/scripts/patseek_client.py bool "<机制词> CC=(目标国)" --market world --page-size 5

# 第三层：IPC 子类 + CC
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M) CC=(目标国)" --market world --page-size 5

# 第四层：准确 IPC 主组（两种 IPC 写法均可）+ CC
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M10/0525) CC=(目标国)" --market world --page-size 5
# 若紧凑写法为 0，再试带空格
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M 10/0525) CC=(目标国)" --market world --page-size 5
```

任一层为 0 时记录"该字段/语言/表达式待修复"，禁止将复合式 0 条用于 FTO 排除、低密度或技术空白结论。**注意：0 结果仍扣 1 积分**（实测确认），探针时控制调用次数。

## 9. world 库行为特征（2026-08-08 实测验证）

### 9.1 结果上限

world 库宽泛检索极易触达 10000 条显示上限。实测 18 个 case 中有 12 个触达上限。达到上限时：
- 当前命中数不可用于统计或份额分析
- 必须增加关键区别特征（结构/步骤关系、特定部件、控制逻辑或参数）
- 优先配合已验证 IPC 或日期后重检
- `CC=` 单国过滤可显著减少命中（实测 `perovskite solar cell` 从 10000 降到 `CC=(JP)` 的 6960），但仍可能达上限

### 9.2 限流

- Bool 检索名义 30 次/分钟，但实测滚动窗口更严（约 10 次/分钟后开始 429）
- 连续检索建议间隔 8 秒以上（批量探针时每批不超过 6 个，批间隔 15 秒）
- 触发 429 后客户端自动指数退避重试 3 次（1s/2s/4s）
- 429 错误信息为 `Rate limit exceeded: 10 per 1 minute`

### 9.3 申请号字段

`AN=` 在 world 库**无数据**（实测所有结果 appnum 字段均为空字符串），查询返回 0 条。需要按申请号查国际专利时：
- 改用公开号 `PID=` 检索
- 或用申请人 + 关键词 + IPC 组合召回后人工筛选

### 9.4 精确短语

world 库精确短语（如 `"liquid cushion"` 加引号）疑似不保证 match_phrase，可能按分词处理。不得把引号当作精确短语保证，须以前排原文核对为准。

## 10. 国际多语言路径独立验收

每条多语言路径（英文/日文/韩文/中文等）必须独立验收，不得互相背书：

| 验收项 | 通过标准 |
|---|---|
| 语言 | 记录原始术语和回译 |
| 国家前缀核验率 | 抽样前 10 篇的 CC 与目标国一致率 |
| 样本精确率 | 抽样中技术相关比例 |
| 关键特征可观察率 | 目标特征在前 10 原文中可定位比例 |

- 当地语路径关键特征可观察率低于 50% 时，只可取词或修订翻译，不得以英文路径结果替它背书
- 英文、日文、韩文等路径的原始命中数不得相加或互相替代
- 仅把达到相同技术边界和质量门的路径合并为"多语言已覆盖"

## 11. 与 CN 库的协同检索策略

国际检索不应孤立进行，需与 CN 库协同：

1. **CN 库先行**：用 CN 库建立技术边界、提取术语和 IPC
2. **world 库扩展**：用提取的术语和 IPC 在 world 库验证国际覆盖
3. **多语言回译**：将 CN 术语回译为目标国语言，分别检索
4. **同族追踪**：CN 命中的关键文献，用**申请人 + IPC + 关键术语**在 world 库定位同族成员；或用 `enrichment.family_count` 判断是否存在同族后转外部源（Google Patents 同族页 / EPO Register）核对成员清单
   - ⚠️ **不可拿 CN 公开号去 world 库查**：`PID=(CN…)` 在 world 库恒返回 0（world 库不含中国专利，2026-09-05 实测）
   - ⚠️ `family_count` 只给数量、**不给成员清单**，无法据此去重
5. **语义补召回**：可用中文技术描述做异步语义，实测含国际公开号；其候选也需逐件World核验。fast可为CN探路提供术语，不能替代国际通道。

## 12. 常见错误与纠正

| 错误 | 后果 | 纠正 |
|---|---|---|
| 忘记加 `--market world` | 检索 CN 库，国际文献全漏 | 任务涉及国际时必须加 `--market world` |
| **查中国专利却加了 `--market world`** | **HTTP 200 + 空列表**，看似"没数据"实为库选错（世界库不含中国专利） | **中国专利不加 `market` 参数**（默认即 cn），绝不加 `--market world` |
| **用 `CC=(CN)` 限定中国** | world 库恒 0（不含中国专利）；cn 库则静默返回噪音 | **不要写 `CC=(CN)`**。中国专利靠 cn 库本身限定，无需也不支持国家代码 |
| 拿 CN 公开号去 world 库查同族 | `PID=(CN…)` 恒 0，误判"无同族" | 改用申请人+IPC+术语在 world 定位，或转外部源（Google Patents / EPO Register） |
| world 库用 `AN=` 查申请号 | 返回 0 条（appnum 字段始终为空），误判无专利 | 改用 `PID=` 或申请人+关键词组合 |
| 把旧World空格规则当现状 | 对等价写法重复付费或误判0条 | 当前部署已兼容两种输入；按技术方向预检 |
| 只用英文检索日本/韩国申请人 | 遗漏当地语言存储的专利 | 同时尝试中文/英文/当地语言（日文/韩文均实测有效） |
| **world 库优先用当地语言而非英文检索** | **遗漏大量专利**（title/abstract/description 100% 英文，当地语言只覆盖 claims） | **优先英文检索**；需核对 JP/KR/TW 的 claims 时再补充当地语言 |
| 只用英文关键词检索国际专利 | 遗漏中文/日文 PCT 申请 | 英文为主；中文/日文关键词作为补充（实测"固态电池"9141条、"全固体電池"10000条） |
| world 复合式 0 条直接下结论 | 漏判国际现有技术 | 执行四层探针后再判断（注意 0 结果仍扣 1 积分） |
| 把 `WO`/`EP` 当作可执行国家权利 | FTO 误判 | 逐国核验生效成员 |
| 宽泛检索 10000 条直接用 | 统计失真（实测 12/18 case 触达上限） | 增加 `CC=`/IPC/日期/三块组合收窄，不用于份额分析 |
| Bool 检索期待返回 description | 拿不到说明书全文 | **后台已更新（2026-08-09）**：Bool 命中 **<10 条时直接返回 description**（cn/world 一致），≥10 条不返回。仍需单篇全文时用 `bool "PID=(公开号)" --market world`（覆盖最全，含 DE/KR）；基础详情现已走主源精确PID；旧增强覆盖矩阵仅为历史样本，不能用于断言当前国家无记录。**注意：即使 <10，个别专利仍缺/空 description**（如 GB `D0` 检索报告类实测空串）——空态回退 Google Patents/官源。详见 `api_reference.md` §1/§2 |
| 连续快速 Bool 超过 10 次/分 | 触发 429（实测硬限 10 次/分钟） | 客户端已按 6.5s 间隔自动节流（≈9.2 次/分）；批量每批不超 6 个、批间停顿；详情接口独立计数 |


v1.9.0实际编号兼容：TWI授权公开号在当前详情路由被误判申请号。客户端只对World合法TWI编号直接单次PID Bool读取全文，避免先付费空查；提示无增强并按实际Bool费用记账/节流。其他PID保持原详情调用。即使默认请求增强，TWI兼容路径也只提供主源字段，FTO必须另核官方状态。

## 快速探路与异步的跨国差异（v1.9.2）

2026-10-04三场景九次fast结果全部CN；异步结果还含US/EP/JP/KR/WO等，并有fast未返回的CN候选。这是当次观察，不保证恒定国家覆盖。多次fast仍是单源，不能以方向数量证明全球补漏完成。全球任务保留World分层Bool与异步，再核官方原文、国别、同族和法律状态。探路流程见 `semantic_probe_workflow.md`。

## 原文恢复与源质量

World原文及日期核验读取 [invalidity_evidence_review.md](invalidity_evidence_review.md)。JPH/JPS年号公开号保留原号；skill兼容旧服务使用单次精确PID Bool，已核验新部署时可用PATSEEK_JP_ERA_NATIVE_DETAIL=1开启原生详情。日期appdate>pubdate不自动交换，正文/公式/版本缺口不计完整特征披露。基础英文与残余机构路线分别执行，跨领域机构线索独立于目标场景词；“World调用过”不等于外文分支已覆盖。

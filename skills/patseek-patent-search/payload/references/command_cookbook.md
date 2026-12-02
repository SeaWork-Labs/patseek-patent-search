# 命令与输出约定

相对资源路径以 Skill 根目录为准；`<skill-dir>` 指安装目录。

## Agent 的结果读取模板

首次运行 `check_environment.py` 选定可用解释器，再用 `capabilities --json` 离线核对文件能力；`cli_revision=3` 提供环境/读取助手和可选简洁回执，`client_sha256` 可区分同为1.9.2的不同包/快照。命令退出码0只确认执行成功，仍须核对结果结构。

```bash
python3 <skill-dir>/scripts/patseek_client.py bool '(液冷 OR 冷却液) (接头 OR 连接器)' --output ./results/q1.json
```

工具退出码为0后，优先由只读助手选择对应列表，不再临时编写取顶层/取第一篇代码：

```bash
<python> <skill-dir>/scripts/read_search_result.py ./results/q1.json --command bool
# 本地索引翻页，不增加检索
<python> <skill-dir>/scripts/read_search_result.py ./results/q1.json --command bool --offset 10 --limit 10
<python> <skill-dir>/scripts/read_search_result.py ./results/d1.json --command patent --pid CN123456789B --field claims --full
<python> <skill-dir>/scripts/read_search_result.py ./results/s1.json --command semantic
<python> <skill-dir>/scripts/read_search_result.py ./results/k1.json --command key-info
```

`--command` 明确指定原命令：Bool/详情用patent_list、快速/异步语义用results、任务查询用result。统一输出把Bool的 `database_total` 与 `returned_count` 分开；语义的database_total为null、total_kind为ranked_sample，不能当总体统计。默认索引仅前10条，`next_offset`指向下一个本地窗口，`preview_only=true`。条数/日期等仍以当前源回包为准，不能据索引认定相关性或在先技术资格。

指定 `--pid` 必须在原列表中唯一匹配；不存在/重复直接报错，不默认取第一篇。`--field title/abstract/claims/description` 获取指定原文，必须同时有PID。默认2000字符窗口，返回char_start/char_end/total_chars/next_start/truncated；`--start <next_start>`续读，`--full`完整返回该字段。文本不改写、不拼段；read_complete仅表示读取了原响应字段全长，不能替代来源完整性核验。缺原文字段不是没有披露。正文可以按窗口读，正式必要关系不能只依据标题/摘要预览判断。

当前CLI在缓存和新回包边界检查Bool的非负整数total及patent_list；格式错误不缓存、非零退出。读取助手同样拒绝坏结构、incomplete文件、未成功语义、简洁回执和身份缺失。已收到费用按回包记账，未知费用保留预留。不要用默认0/空数组替代异常；非JSON也不能单独证明限流。助手报错只表示本地读取失败，原API操作及费用状态须看原回包/日志，助手不会重检。

`--output` 可放在子命令前或后，隐含 `--json`；JSON文件不含缓存/费用提示，成功stdout仍保留原JSON约定。文件使用UTF-8、完整字段、原子写入和仅当前用户读写权限。新目录自动创建，已有文件在请求前拒绝；每个新操作使用本任务目录和新文件名；已有文件须确认同一查询、目标和任务后复用，不因同名就当作新结果。请求前保留 `ok=false/status=incomplete/result=null` 占位；失败/中断时不能将其当成功或0条。独立续查用新文件名，同时保留原异步任务断点。`--output` 与 `--figures-dir` 互斥。

终端工具可能将stdout/stderr合并显示，所以看到缓存提示在JSON前、积分提示在JSON后，不能证明脚本将它们写进了stdout。当前脚本诊断均在stderr。若直接用subprocess，采用 `capture_output=True`、核对 `returncode`、对 `stdout` 用 `json.loads`，把 `stderr` 另存，不使用 `stderr=STDOUT` 或 `2>&1`。简单shell落盘可用 `--json >q1.json 2>q1.stderr`，但文件名要唯一且读取前检查退出码；优先使用有失败占位保护的 `--output`。

`raw_decode` 只解码一个JSON值，既不能可靠处理前缀日志，也可能丢弃尾部错误；从混合日志猜第一个花括号更可能解析到费用/错误对象。成功回包、错误回包、HTML限流页与截断文本必须分开；非JSON是格式故障，除非存在429/Retry-After等证据，不能称为限流。解析失败后先复用已保存结果/缓存或查询原任务，不能重跑整批付费调用。

零命中时先确认上述读取成功，检查语法、库、日期、IPC和语言；再按预算对对象×机制做较宽校准、逐个叠加区别特征、扩展已观察同义词。不要把所有方案术语一次用AND锁死。只做有目的的后续检索，不机械把同一式在CN/World原样重复。World返回数与相关/日期合格/可作证据的数量分别记录，不能把25个候选称为25篇有价值在先技术。

### 解释器与简洁回执

```bash
python3 <skill-dir>/scripts/check_environment.py
# 明确的候选按顺序尝试，找到一个即停；不扫描机器或安装包
python3 <skill-dir>/scripts/check_environment.py --python /known/venv/bin/python --python python3
# 使用上一步 selected_python，不逐条试解释器
<python> <skill-dir>/scripts/patseek_client.py bool '已授权检索式' --output ./results/q2.json --quiet
```

检查脚本自身仅用标准库，通过子进程核对Python>=3.10、requests可导入及必要Skill文件；即使requests缺失仍能给结构化诊断，每个候选默认最多5秒。不请求API、不读Key、不安装依赖，选定解释器后本轮复用。缺依赖时改用已知可用运行时；无可用候选才修复部署，不把检索批次整体重跑。

`--quiet` 仅减少终端输出，原文件仍完整且原子保存；不改计费、检索结果、任务恢复或缓存。前后参数位置均支持。回执包含output_saved/command/output_file/source_sha256/source_status/returned_count/total/credits_charged/local_cache_hit，没有正文。output_saved不是语义成功；例如task为pending时source_status仍为pending，读取助手不会放行其空列表。必须读output_file指向的完整JSON，而不是把回执当API响应。未加quiet仍按原约定打印完整JSON。

Key状态未知且要开始多式付费检索时，一次key-info即可，不用两条付费检索并行探测同一Key。调用已成功或本轮已检查且资格未变，不重复探测。读取助手的key_info视图区分web_wallet/null=unknown、本地0=zero、本地正整数=positive；active、到期和路由资格分别保留。unknown不按0处理，zero不等于失效，需结合free_routes/免费详情资格。钱包模式一次实际请求明确402后停止新增付费请求，继续已有证据整理；不自动探测其他Key。

## 命令

### Bool 检索

```bash
# 中国库
python3 <skill-dir>/scripts/patseek_client.py bool '(固态电池 OR 全固态电池) (热管理 OR 温度控制) (相变材料 OR 冷却流道 OR 热失控预警)' --page-size 20

# 国际库与公开机构代码；CC 只过滤公开号前缀，不代表 FTO 法域有效性
python3 <skill-dir>/scripts/patseek_client.py bool '(solid-state battery) (thermal management) (phase-change material OR cooling channel) CC=(US OR EP)' --market world --page-size 20

# 正常翻页，不触发近似检索拦截
python3 <skill-dir>/scripts/patseek_client.py bool '(solid-state battery) (thermal management)' --market world --page 2
```

字段：`AP` 申请人、`IPC` 分类、`PID` 公开号、`AN` 申请号、`AD` 申请日、`PD` 公开日、`NOT` 排除、`CC` world 公开号前缀。`AN` 在 world 库无数据。

### 国际专利检索（market=world）

任务涉及 US/EP/JP/KR/WO 等非中国专利时，**必须先读 `references/world_search_reference.md`**。world 库与 CN 库表面语法相同，但字段行为存在实质差异：`AN=` 无数据、IPC 紧凑/带空格写法已兼容、申请人和关键词均支持多语言匹配、`CC=` 仅 world 库支持。**world 库先用英文技术词抽样，逐件核对字段语言**；JP/KR 等也可能返回英文权利要求。当地语言用于补检，不能凭国别假定原文语言或全库翻译覆盖。报告核验见国际参考第5A节。
```bash
# 英文关键词 + 国家限定
python3 <skill-dir>/scripts/patseek_client.py bool "solid-state battery CC=(US OR EP)" --market world --page-size 20

# 申请人多语言检索（中文可命中日文申请人，英文可命中英文存储的申请人）
python3 <skill-dir>/scripts/patseek_client.py bool "AP=(丰田 OR Toyota OR トヨタ) battery" --market world --page-size 20

# IPC + 国家（紧凑与带空格两种 IPC 均可）
python3 <skill-dir>/scripts/patseek_client.py bool "IPC=(H01M) solid-state battery CC=(US OR JP)" --market world --page-size 20

# 三块组合 + 国家 + 日期
python3 <skill-dir>/scripts/patseek_client.py bool "(solid-state battery) (thermal management) (phase-change material OR cooling channel) CC=(US OR EP) AD>=2022" --market world --page-size 20

# 多语言关键词组合（中/英/日均有效）
python3 <skill-dir>/scripts/patseek_client.py bool "(固态电池 OR solid-state battery OR 全固体電池) CC=(US OR JP)" --market world --page-size 20

# 精确公开号查国际专利
python3 <skill-dir>/scripts/patseek_client.py bool "PID=(US10234567B2)" --market world --page-size 5
```

world 复合式返回 0 条时，不得直接判定无专利；必须执行四层探针（对象+CC / 机制+CC / IPC子类+CC / 准确IPC主组+CC），详见 `references/world_search_reference.md` 第 8 节。

### 附图展示

`patent` 命令支持 `--show-figures`（显示附图 URL 列表）和 `--figures-dir <目录>`（下载附图到本地目录）：

```bash
# 查看附图 URL（不下载）
python3 <skill-dir>/scripts/patseek_client.py patent US10234567B2 --market world --show-figures

# 下载附图到本地目录
python3 <skill-dir>/scripts/patseek_client.py patent CN217874688U --figures-dir ./figures/CN217874688U
```

附图来源于 Google Patents，**可靠性已实测验证**（US/CN 均可成功下载且清晰可读）。重点专利在报告中应尽量展示附图以辅助读者理解技术方案。展示规范与来源可靠性详见"候选池与证据核对"中的附图展示规范。

### 专利快速链接（硬性要求）

**报告中凡出现候选池专利公开号（X/Y 候选、Y-Base、代表文献、比对表、双导读中提到的具体文献），必须附 xinxin.chat 快速阅读链接**，否则用户需自行逐个查询公开号，检索报告可用性大降。链接格式：

```
https://xinxin.chat/patent?pid=<公开号>
```

支持同时传入多个公开号进行对比阅读：

```
https://xinxin.chat/patent?pid=CN1502692A&pid2=CN101914547A
```

报告中推荐以下写法：

```markdown
# 单篇链接
[CN217874688U](https://xinxin.chat/patent?pid=CN217874688U) — 过滤型浮动盲插流体连接器插头

# 多篇对比链接
[CN217874688U vs US12247685B2](https://xinxin.chat/patent?pid=CN217874688U&pid2=US12247685B2) — 浮动盲插连接器对比

# 候选列表（每篇都带链接）
| 公开号 | 标题 | 链接 |
|---|---|---|
| CN217874688U | 过滤型浮动盲插流体连接器 | [查看](https://xinxin.chat/patent?pid=CN217874688U) |
| US12247685B2 | Self-centering blind mate fluid coupling | [查看](https://xinxin.chat/patent?pid=US12247685B2) |
```

快速链接应与附图展示配合使用——附图展示技术方案细节，快速链接提供全文阅读入口。

### 专利详情

```bash
# 查新/比对核对用（确认免额时0积分；同样返回说明书）
python3 <skill-dir>/scripts/patseek_client.py patent CN118658342A --no-enrichment

# 需要 pdf_url / 优先权日 / 法律状态 / 同族时（1 积分/次）
python3 <skill-dir>/scripts/patseek_client.py patent CN118658342A
python3 <skill-dir>/scripts/patseek_client.py patent US10234567B2 --market world
```

详情缓存12小时（两种模式的缓存互相独立）。增强字段可能缺失或来自聚合源；法律状态用于筛查，不代替目标法域官方登记簿复核。

### 详情调用与完整说明书

默认 `patent <PID>` 保留增强行为，主源说明书也应返回；`--no-enrichment` 只关闭增强，不关闭说明书。文本模式只展示前2000字符；正式特征比对用 `--json` 完整响应（保证客户端不截断，不保证来源原文完整；权利要求开头缺失、编号异常或版本不清时须核对官源/PDF），不把展示截断当作原文缺失。

```bash
# 默认详情（保留增强）同样读取说明书
python3 <skill-dir>/scripts/patseek_client.py patent CN117378070A --json
# 基础全文优先，减少不必要增强
python3 <skill-dir>/scripts/patseek_client.py patent CN117378070A --no-enrichment --json
python3 <skill-dir>/scripts/patseek_client.py patent TW202400847A --market world --no-enrichment --json
```

详情默认 `billing_mode=auto`：基础详情免费优先，额度耗尽后自动按同样内容扣积分，不改变增强开关、不丢说明书、不要求agent重复请求。预算按付费上限预留（当前详情1分/次，实际价格以服务器为准），按回包记实际费用。明确只用免费额度时加 `--no-enrichment --billing-mode free_only`，此时可 `--plain-unit-cost 0`；耗尽停止该详情请求。402是真实余额不足，429须区分频控与免费耗尽，503不得推断免费额度耗尽。重试复用Idempotency-Key；新逻辑操作使用新键，至少30天内不可复用于另一专利/增强/计费模式。旧服务器auto仍可能429，客户端不通过增强或Bool绕过。

FTO 及需要优先权、法律状态、关系清单时请求增强，核对 `aggregation.status`，不得把增强缺失解释为没有有效权利。原文缺失/null/空串时说明“本次响应未提供正文”。必要时再请求 `bool "PID=(公开号)" --market world --json`，已返回全文不做双份读取。申请号可能返回不同公开阶段，逐篇核对身份。

TWI授权公开号在当前线上详情路由有识别缺口。新版仅对World合法TWI编号直接做单次PID Bool读取，避免先付费得到假空再重复付费；默认及无增强模式均可读取主源全文，但该兼容路径不提供增强，明确提示需另核法律状态/优先权。实际费用按Bool返回，不能视作基础详情免额；其他编号保持原详情路径。服务端修复TWI识别后，可设置 `PATSEEK_TWI_NATIVE_DETAIL=1` 切回原详情路由（缓存身份分开），无需强制等待新版Skill。

JSON stdout 保留源响应结构并增加 `local_cache_hit`。缓存命中时本次 `credits_charged=0`，历史费用保存在 `cached_response_credits_charged`；新回包未提供费用时为 `null`，不能推断免费。缓存提示和统计在 stderr。`--json` 与 `--figures-dir` 分开使用；JSON保留附图字段。

### 语义检索

```bash
python3 <skill-dir>/scripts/patseek_client.py semantic '完整且去标识化的技术描述' --timeout 180
# 程序/其他 Agent 接入：前后两种参数位置均支持
python3 <skill-dir>/scripts/patseek_client.py semantic '完整且去标识化的技术描述' --timeout 180 --json
python3 <skill-dir>/scripts/patseek_client.py --no-call-log --json semantic '完整且去标识化的技术描述' --timeout 180
```

异步 `--json` 成功时 stdout 只有一个 JSON 对象：`command=semantic`、`status=succeeded`、`task_id`、完整 `results`（不受文本展示20条限制）、`total`、`total_kind=ranked_sample`、`meta.returned_count`、`local_cache_hit`、`resumed`、计费字段。`total` 仅是候选数量，不是数据库总体。缓存沿用旧列表格式；缓存回包的任务ID和历史费用不可还原时为 `null`。`credits_charged` 是本次新增提交费用，缓存/恢复旧任务为0；`task_credits_charged` 是该任务的费用，未知为 `null`。恢复任务仍按同一事件结算原费用，不能把本次0解释成历史任务免费。`credits_remaining` 仅是最近回包提供的余额快照，缺失为 `null`。进度、恢复提示、统计均在 stderr。非零退出时不能解析为成功或零结果；超时后用相同命令或 `task <task_id>` 继续查询，不重新提交。

语义检索面向中文技术描述（**语义先行**用法见"检索模式选择→语义先行"：完整深度且用户已给详细方案时，先做 1 次用于 IPC/术语确认）。**实测语义结果含国际公开号（US/WO/JP/EP/KR，约占 20-25%）**——"仅支持中国库"指查询须用中文描述，不表示结果仅 CN 公开号。只把它用于召回不同术语的候选，不把相似度当作新颖性、创造性或侵权判断。失败、取消或超时必须报告为失败，不能解释为0条结果。

语义任务不限总次数，但默认串行提交，相邻两次提交至少间隔60秒；不要并发批量提交。每次使用不同的技术角度，并记录新增术语、分类和高覆盖候选；连续两轮无新增时停止该角度。

批量语义检索逐任务流式保存结果，不要等整批结束后一次性写出。单个任务失败或服务端超时时，记录任务ID、失败状态和已接收数量，保留此前已完成结果并继续后续独立角度；失败任务不能当作0条，也不能让整批证据丢失。需要重试时使用更窄或不同机制的描述，并继续遵守60秒提交间隔。

两个以上语义角度优先使用断点脚本。任务文件为JSON数组或JSONL，每项包含`id`和`query`；检查点不保存查询原文和Key，完整结果逐任务原子写入输出目录：

```bash
python3 <skill-dir>/scripts/semantic_batch.py semantic_tasks.json \
  --checkpoint semantic_checkpoint.jsonl --output-dir semantic_results
```

重跑相同命令会跳过已成功保存的任务并恢复未完成任务；已失败/取消的任务默认不再付费提交，明确重试需加 `--retry-failed`。不要把检查点或结果目录放入公开仓库，高度敏感方案仍先去标识化。

### 缓存与重复调用

- 相同查询优先命中缓存：Bool 15分钟、详情12小时、语义60分钟。
- `--no-cache` 表示明确要求最新数据，并跳过近似拦截；它仍会更新缓存。
- `--force` 只跳过近似拦截；不要用于翻页。
- 公共参数可以放在子命令前或后。

### 无效检索 Goal Loop 控制器

`scripts/invalidity_goal.py`（不调用 API、不消耗积分），用于驱动无效检索的持续循环，全部子命令的 `case_dir` 为**位置参数**：

```bash
PY=/path/to/python; G=scripts/invalidity_goal.py
$PY $G init <case_dir> --target-patent CN1234567A --critical-date 2019-06-11 ...
$PY $G enqueue  <case_dir> actions/A01_qx_cn.json     # 入队一个动作
$PY $G next     <case_dir> --limit 3 --claim          # 按优先级认领待办
$PY $G record   <case_dir> A0001 results/A0001.result.json
$PY $G checkpoint <case_dir> --note "本轮结论"         # 结算增益、给出 recommendation
$PY $G status   <case_dir>
$PY $G complete <case_dir> --reason evidence_ready|saturated --note "..."
$PY $G suggest-diversity <case_dir> [--threshold 2]   # 未覆盖特征经≥2 Bool通道→建议语义B/C骨架
$PY $G export <case_dir> [--output evidence_skeleton.json]  # 导出 evidence.json 骨架
```

要点：

- `record` 会把结果里的 `followups` 自动入队并分配新动作号，无需手工 enqueue；检测到封顶（`total>=10000` 或 `truncated`）时输出 `narrowing_suggestions` 收窄建议（不自动入队）。
- `result.json` 的 `feature_coverage_delta` 必须是**数值**（float），填字典会抛 `TypeError`。
- `result.json` 新增结构化覆盖字段：`covered_features`（本动作确证覆盖的特征 ID 列表）和 `feature_gaps`（`[{"feature_id":"F7","reason":"..."}]` 缺口记录）。`checkpoint` 据此计算 `real_coverage_delta` 并强制饱和门第 4 条件（`all_features_covered_or_gapped`）。
- `result.json` 可选填 `credits_charged`/`credits_remaining`（从 API 回包取），`record` 累加进 `state.cost`，`status` 报累计消耗。
- 动作 JSON 可选填 `features`（特征 ID 列表），`suggest-diversity` 据此判断哪些特征已尝试过哪些 Bool 通道。
- `checkpoint` 维护**两级零增益计数**：`zero_gain_cycles`（宽松，任一正增益归零）和 `zero_decisive_cycles`（严格，仅决定性证据/高覆盖/真实覆盖增量归零）。饱和门用 `zero_decisive_cycles >= 3` 且 `all_features_covered_or_gapped` 才进 `saturation_review`；仍有特征未覆盖时即使 decisive 零增益也走 `plan_new_diverse_actions`（保护多样性续作）。
- `complete --reason evidence_ready` 在门未推荐 `saturation_review` 时**必须附 `--note`** 说明覆盖理由，否则拒绝执行；事件日志记 `override_gate=true`。
- `export` 从 goal_state 自动生成 evidence.json 骨架（searches/details/gate stub），`gate.status`/`limitations`/`conclusion` 需人工填写再交 `report_guard.py` 校验。
- `checkpoint` 的 `recommendation` 取值：`continue_required_lanes` / `continue_high_value_frontier` / `saturation_review` / `continue_frontier` / `plan_new_diverse_actions`。收到 `plan_new_diverse_actions` 意味着**必须换多样性轴**（语种、库、语义视角 A/B/C、相邻领域），而不是重跑同类检索。
- 目标专利若为授权 B 号且 PatSeek 未收录，改用同族 A 公开号做 `--target-patent`。

### 引证下钻（两层 · 硬约束）

找到高质量 Y 文件后，沿「同族 → 引证 → 引证的引证」下钻，是获取优质对比文件、分类号和英文关键词性价比最高的路径之一。实测 1 篇起始 → **49 篇 / 11 次详情调用 = 4.5 篇每积分**，第二层外文占比 42%（第一层仅 10%）。

```bash
$PY scripts/citation_drill.py --pid <Y文件公开号> --depth 2 --out drill.json
```

**起点**：✅ 从已确认的强相关候选 / Y 文件下钻。目标专利如有实际引证/被引数据亦可作起点；列表为空时转强相关候选，不从单个空样本推断所有目标均不可下钻。

**四条硬约束（违反会致错误结论，详见 `references/invalidity_search_workflow.md` §4.3）**：

1. 🔴 **`relationships` 里的 `publication_date` 不是公开日**——9/9 样本等于申请日或优先权日，0 个等于公开日。只能排序粗筛；判日期适格性前**必须**逐篇取详情用 `pubdate`（现有技术）/ `appdate`（抵触申请）。误用会把抵触申请错判为现有技术。
2. 🟠 **截断只对 `cited_by` 可自判**——`coverage=="partial"` ⟺ `returned_count < reported_family_cited_count`。`citations` 块无 reported 计数，`coverage` 恒 `unknown`，**禁止**表述为「已穷尽」。
3. 🟡 **国别覆盖不均**——JP 旧年号及TW以实际响应为准，禁止静态判不可查；历史测试中**US A1 仅 60% 可查且无号段规律**。失败均为 HTTP 200 + 空列表的**静默失败**，必须记入未跟进清单，不得静默丢弃。
4. 🟡 **同族 `document_id` 需降级**——`patent/CN108733178B/en` → 去种类码 → CN 号强制换 `A`。`application_number` 不可直接查。

**同族合并是可选增益**：实测增量 0% ~ +60%。同族 ≤ 2 件可跳过；成员 `relationships` 为空时写「同族引证覆盖不完整」，**禁止写「增量 0」**。

**禁区**：本接口无 IPC、无申请人、无权利要求全文、**无 X/Y/A 引证类别**。判证据等级须走 `register.epo.org/smartSearch` 或 CN 授权公告 PDF (56) 栏。


### 宿主与其他 Agent 的 CLI 接入

```bash
# 无需 Key，不联网，不扣费；用于部署/快照预检
python3 <skill-dir>/scripts/patseek_client.py capabilities --json
python3 <skill-dir>/scripts/patseek_client.py semantic --help
```

`cli_contract_version=1` 描述 CLI 协议，独立于 Skill 版本。当前客户端所有子命令接受 `--json`，放在子命令前或后均可；管理类命令原本即返回 JSON。字段结构仍有区别：Bool/详情是 `patent_list`，快速/异步语义是 `results`，任务查询是 `result`。宿主应按命令适配，不能把统一参数支持误当作统一响应结构，也不要将 stderr 拼到 stdout 后解析。原有文本命令、Python 函数返回和旧缓存格式不变。

旧客户端可能没有 `capabilities` 或 `semantic --json`。优先逐子命令执行 `--help` 做离线检查；不能只检查顶层 help 中出现过 `--json`，就假定每个子命令都支持。宿主宜按实际脚本内容指纹识别快照，不能仅以 `1.9.2` 版本号缓存能力。既有任务可能持有旧脚本快照，应通过宿主已有的快照更新/新阶段机制采用修复包，保留原任务ID、费用日志和证据。

仅在明确 argparse 本地拒绝未知参数、确认未发送请求时，允许按已核验能力修正一次调用；不改技术查询、不记API扣费。若旧异步命令无法提供结构化结果，停用该子命令而保留 Bool、快速语义、详情及已取得证据；不要把局部协议问题升级成整轮失败，也不要静默把快速语义当作深度语义。依赖缺失或启动失败需修复环境；鉴权/余额按原协议处理。已经提交后输出格式损坏、超时或状态未知时，先查原任务或断点，禁止盲目重发付费 POST。

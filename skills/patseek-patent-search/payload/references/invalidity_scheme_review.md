# 无效检索：理解目标方案与核对披露

本参考用于无效证据检索。执行依靠原文、Markdown/JSON记录和现有检索工具；不要求Agent系统提供Goal指令或任务控制器。可选Python校验工具只检查来源和已声明的判断，不自动解释技术方案，也不把候选写成法律结论。

## 1. 先建立目标理解记录

检索前保存目标PID、文本版本、拟挑战权项、关键日及依据，获取claims和description原文。记录授权、公开或用户节选来源；版本未核实就注明，不把A文本当作授权范围。说明书可解释术语，不自动把实施例额外限制导入权利要求。

逐项展开从属引用链。多项从属的备选引用路径分别列目标；独立项不包含未被引用的从属限制。用户指定组合时明确标为组合目标，保留各项来源。保留旧F编号，用F1.a/F1.b等子编号展开其中多个必要限制；ID唯一，不因某限制区分力低而从新颖性对象中删除。

最小记录表：

| 权项/子限定 | 原文及位置 | 解释与存疑点 | 构件/步骤及关系 | 检索表达 |
| --- | --- | --- | --- | --- |
| C1 / F1.a | 原文字符段或实际段落 | 原文限定；解释单列 | 主体→关系→客体；数量/方向/条件 | 严格同义、旧称、英文表达 |

必须保留：构件身份及归属、数量、位置和参照物、动作及作用对象、流程先后/同时/触发状态、数值范围/单位/比较对象、功能与实现机制。标题或整体摘要不能替代这些限制。核对每个权项的全部限定都已入表，未解释片段单列。

另用简短文字说明工程作用链：“输入/作用对象 → 结构或步骤如何协作 → 输出 → 在什么条件下产生什么效果”。效果有说明书依据时注明位置；自己的推测标假设。工程概括不改写法律边界。遇到会影响检索范围的解释歧义，先保留多个合理检索分支；只在无法继续且会实质改变用户目标时澄清，不逐项打断。

## 2. 每篇候选独立理解，再比较

先用候选自己的语境说明它的构件、动作、关系与作用链，再对应目标实体。不要用目标发明的话补齐候选没有记载的内容。

| 目标/子限定 | 候选对应构件或步骤 | 候选原文与位置 | 披露状态 | 支持/差异理由与未满足条件 | 公开方案/版本 |
| --- | --- | --- | --- | --- | --- |

状态统一为：

- `explicit`：直接公开完整限定及其必要关系。
- `implicit`：由原文和必要前提必然得出；记录前提、必然性及为什么合理其他实现不能成立。“通常如此”不足。
- `partial`：仅公开一部分；列明未满足的子条件。
- `contradicted`：原文明确为不同/相反关系，不用它支持目标限定。
- `ambiguous`：语义、图示、条件或对应关系不确定。
- `not_found_in_reviewed_scope`：当前已核读范围未见；记录阅读范围，不推断全文或所有现有技术不存在。
- `not_checked`：尚未核对，不能显示为未公开。

字符校验只证明引文存在。Agent必须说明它为何支持所标限定，并读邻接上下文、同一实施方式及可能的反向记载。只看局部窗口不足时扩大阅读范围；不据窗口缺失排除整篇。原文摘录与解释分开，保留原始字符；标准化翻译/显示另存。

对于“同名但不同构件”“同功能但不同动作对象”“同数量但不同位置”，先记录差异。例如：挂钩自由端形成支承面不等于另设支撑螺钉；摆臂两侧相机不等于两台同侧相机；旋转吸嘴不等于旋转承载平台。跨对象或功能类似文献可以作补充机制线索，不能据此判完整限定已公开。

数值比较须核单位、端点、基准、测量条件及所属实施例；化学/材料须核结构、组成与工艺条件；算法须核输入输出、控制对象、模型连接和反馈路径。图示需要时读取API可获得的附图；不可获得就保留图示待核，不猜尺寸/结构，不强制以PDF为执行前提。

## 3. 从矩阵构造路线

### 单篇新颖性候选

按“目标权项/解释版本 × 候选PID/公开版本 × 同一公开技术方案”比较全部必要子限定与关系。只能以该方案中已支持的限定形成单篇候选，不使用全案覆盖并集或相似度排名。

同篇文献中的相斥实施例、备选结构不能拼接。通用框架及其明确可结合的细化教导可作为同一方案依据，记录组合上下文；不机械要求所有引文都属于同一个实施例编号。隐含公开的推理也应与这个上下文一致。

日期/源质量初筛、原文可追溯、语义支持、最终法律资格和专家复核分别记录。缺任何必要限定仅降级对应路线，不停止其他证据发现。内部X称“单篇新颖性攻击候选”；正式检索报告的X/Y标记来源另列，不冒充审查机关评级。

### 创造性候选路线

逐路线回答并附依据：

1. 基础方案是什么、为什么选它；不以已覆盖F数量最高作为唯一理由。
2. 相对于该具体方案的全部区别限定及其相互作用是什么。
3. 这些区别在目标中产生什么效果、原文依据是什么；实际技术问题由效果导出，不把待加入的具体手段提前写进问题。
4. 补充手段在另一文献中承担什么作用，与目标所需作用是否一致。
5. 如何接入基础方案，接口、控制对象、材料/工况和工作原理是否兼容。
6. 结合启示、公知常识证据、预期效果及反向教导分别是什么；仅有相同领域或效果词不足。

资料不足时标“待验证组合”，保留当前基础文献、差异和下一步。公开不充分、支持/清楚性等理由与在先技术路线分开，按案情核验；不能仅因API缺正文就声称目标公开不充分。具体法域、发明/实用新型及案件适用规则分别判断。

## 4. 理解结果驱动检索

QX保留完整目标关系；QY-Base可为扩大召回移除限定，但记录删除了什么，不能改目标特征表。QY-Comp从已核读基础方案的实际差异产生。

按对象、通用机构、关系、步骤/状态和参数组织不同方向。反复遇到相似但不同的构件身份或作用对象时，将该差异提升为残余检索重点，改关系表达或独立机构路径，不重复整篇摘要。跨领域找到机构只是检索增益，是否能用于攻击另做技术作用/结合依据分析。

高优先级未读候选优先处理，或记录暂缓原因；已取文不算已读。可在相同PID缓存上复用原文，针对不同作用分别核对。发现阶段可以同族去重，证据阶段保留实际依赖的文本版本及日期；最早同族文本未必含所需内容。

## 5. 成本、兼容与工具能力

目标理解按文本/解释版本复用，不对每篇候选重复发送整个目标。先初筛再全文核读；关系相关段落和邻接上下文优先，必要时扩大窗口。仅对拟晋级路线、争议隐含公开或复杂结构/参数加强复核，不机械给所有候选安排第二次模型分析。复核不能仅重复初判，也不等于专业人员确认。

无脚本环境直接维护上述Markdown表及检索记录，继续检索/核读/交付；没有Goal工具不构成阻塞。不启动监控或定时任务。脚本和持久执行器均为可选辅助。

旧features、旧核读记录和旧命令继续有效；没有新语义记录时显示“历史理解/披露未复核”，不把qualified或covered_features自动升级为完整披露。新增理解记录独立保存为scheme_review.json，不覆盖原evidence.json或已封存案例。

## 6. 可选本地检查

```bash
python3 <skill-dir>/scripts/invalidity_scheme_review.py scheme_review.json \
  --output scheme_audit.json --report scheme_audit.md
```

工具不访问网络、不调用模型，不要求Goal。错误或缺口生成待核摘要，继续使用已有检索材料；基础输入不是JSON或文件不可读时修正输入。工具结果不自动写回旧报告或控制器。

### JSON字段

独立记录使用`schema_version: 1`，不改旧Goal/evidence的schema。

| 字段 | 内容 |
| --- | --- |
| `critical_date` | 已说明依据的关键日，YYYY-MM-DD或YYYYMMDD；没有则不晋级普通现有技术候选 |
| `target` | `pid/source_path/source_sha256/version/version_status/claims`；version_status=verified/unverified，由核读者负责真实性 |
| `target.claims[]` | 唯一id；source为claims中整项原文的field/start/end/quote；dependency_options独立项[]、从属[["C1"]]、备选[["C1"],["C2"]]；不并成[["C1","C2"]] |
| `entities[]` | 唯一id与text，登记目标构件或步骤；关系比对的参照物不能省略 |
| `atoms[]` | 唯一id、group_id旧F号、claim_id、source、interpretation、required=true、type、entity_ids、constraints |
| `atoms[].type` | component/relation/step/parameter/functional；关系/步骤/参数必须填实体及条件 |
| `atoms[].constraints` | 已解释的关键条件，如`{"count":2,"side":"opposite"}`、`{"moving_object":"nozzle"}`；同键值含义须一致；单位转换须先核验再归一化，不直接比较原始单位字符串 |
| `targets[]` | id、claim_id、claim_ids为一个实际引用闭包；组合目标kind=compound并填reason，不冒充独立项 |
| `documents[]` | id、pid、source_path、source_sha256及可选quality_flags，沿用日期与源缺陷检查 |
| `schemes[]` | id、document_id、context_reason、context_quotes、review_status=agent_reviewed/expert_reviewed；说明同一公开方案，非无依据布尔确认 |
| `mappings[]` | target_id、scheme_id、atom_id、status、reason、quotes、entity_mapping、observed_constraints；partial加unmet_conditions；implicit加inference |
| `mappings[].inference` | premises/necessity/alternatives_ruled_out三段理由；工具只检查存在，不证明必然性 |
| `creativity_routes[]` | 可选：id、target_id、base_scheme_id、secondary_scheme_ids、distinguishing_atom_ids、base_selection_reason、objective_problem、effect_quotes/effect_reason、motivation_quotes/motivation_reason、integration_analysis、compatibility_analysis、contrary_teaching、expectation |
| `target_sha256` | 将目标文本来源指纹、版本、权项、实体、子限定及闭包绑定当前解释；变化后先重核比对再更新，不为通过校验盲目重算 |

所有source原文段的start/end为0起始字符区间，end不含末位。候选引文另带document_id；创造性效果可引用`document_id="target"`或已登记文献；结合启示不能来自目标本身，须使用通过日期/源初筛的在先文献。context_quotes和逐项引文必须来自本方案所绑定的文献，跨文献拼接不能晋级单篇候选。

source_sha256是单篇匹配PID对象的规范JSON指纹，不是整个响应文件的字节哈希。沿用report_admission的fingerprint/source_document：

```python
import runpy
from pathlib import Path
review = runpy.run_path("<skill-dir>/scripts/invalidity_scheme_review.py")
admission = review["_admission"]
doc = admission.source_document(Path("raw/detail.json"), "CN实际公开号")
source_sha256 = admission.fingerprint(doc)
# 核对scheme_review的目标解释和全部比对记录后再绑定：
packet["target_sha256"] = review["target_hash"](packet)
```

creativity_routes的反向教导记录status=present/not_found_in_reviewed_scope，附reason；present附原文。预期效果expectation含status=supported/uncertain/unsupported和reason。有缺口的路线输出draft_with_gaps；字段和映射齐备只输出combination_candidate_for_review，仍需专业核验。

工具会识别重复ID、引用闭包错误、目标文字未解释、原文/指纹变化、跨文献引文、已标注条件差异、缺少隐含公开理由与路线缺项。它不能发现所有被错误“归一化”为相同值的语义误判，也不能认证expert_reviewed。输出single_document_mapping_candidate只表示声明的逐项比对通过本地检查，不等于已验证X或法律资格。

# 报告相关性与引用准入

用于技术调研、微导航和报告证据整理。独立于无效检索的关键日期、X/Y资格及FTO权利核验；不要把技术准入当成法律适格。

## 工作方式

从用户请求确定对象、机制、系统层级和待支持决策，并写入报告scope。信息足够时直接执行，不逐篇请求确认；边界不明时先做探索并标注暂定范围。扩大主题后复核旧记录，不能沿用原任务的相关性。

召回结果是候选，不是正文文献集合。按分支记录角色：`main`主路线、`component`局部组件参考、`alternative`替代路线、`background`背景、`pending`待核、`excluded`排除。同篇文献可在不同分支使用不同角色；不要强制所有特征都具备才保留有价值的局部证据。

标题/摘要用于初筛和排序。进入主路线、组件或替代路线的确定性技术陈述，核读相关权项；关系含糊、可能误删或决定结论时，定向核读说明书。只记录已读覆盖，不宣称下载全文就已通读。摘要缺少某特征不证明全文没有；快接、阀、关闭等词必须核对象、连接域、动作及作用层级。

每条正向观察记录支持的特征、精确原文和API字段位置；每个引用角色记录不能外推的能力。词命中、IPC、fast的0分、API源质量或日期适格均不能单独替代任务相关性。

## 兼容与持续交付

旧`details`、`candidate_reviews`和`qualified`保持结构与含义。缺少新核读记录的详情进入候选附录；不自动升级为正文证据，不阻止生成阶段报告。单篇来源、引文或scope失效时将该篇降级为待核，继续分析其他有效证据。核心决策缺乏证据时限定结论，而不是用候选补齐。

新报告用`report_admission`描述技术引用准入。`report_guard.py`按角色分别渲染；World词命中观察与未绑定`technical_analysis`保持附录用途。需要进入技术分析正文的结论使用`technical_claims`绑定文献、分支、角色和特征。最终仍逐句核对是否把局部、跨对象或多篇组合写成单篇完整披露；脚本无法自动理解解释是否正确。

## 数据结构

报告原有`features`是当前任务可引用特征集合。可选`report_branches`为`[{"id":"cooling","text":"冷却结构"}]`；省略时只有`main`分支。先稳定scope、as_of、features和分支，再计算scope哈希。

```json
{
  "report_admission": {
    "schema_version": 1,
    "reviews": [{
      "pid": "CN123456789A",
      "branch_id": "cooling",
      "role": "component",
      "status": "reviewed",
      "scope_sha256": "脚本生成",
      "source_path": "raw/patent.json",
      "source_sha256": "脚本生成",
      "reason": "原文公开某组件的连接关系",
      "limitation": "一般设备组件参考，未证明目标系统的完整控制链",
      "observations": [{
        "feature_id": "F1", "field": "claims",
        "start": 0, "end": 4, "quote": "原文片段"
      }]
    }]
  },
  "technical_claims": [{
    "text": "该文献支持本分支的组件连接关系。",
    "citations": [{"pid":"CN123456789A", "branch_id":"cooling",
                   "role":"component", "feature_ids":["F1"]}]
  }]
}
```

示例编号与位置仅演示结构。使用实际全文填入精确片段，字符区间从0开始、右端不含，不冒充官方段落号。`source_sha256`是匹配PID文献对象的规范JSON哈希，不是API余额等外层元数据的哈希。

生成模板后填写实际判断、限制和原文观察，才将status改为`reviewed`并合并至reviews：

```bash
python scripts/report_admission.py evidence.json --template-source raw/patent.json \
  --pid CN123456789A --branch-id cooling --role component --output review.json
python scripts/report_admission.py evidence.json --output admission_check.json
python scripts/report_guard.py evidence.json --output report.md
```

相对source_path以evidence.json所在目录解析。原始source保持可读且不要覆盖；来源、特征、范围或分支变化会使对应核读失效。哈希不是相关性判断，不能以“更新哈希”绕过重新核读。

发现申请人字段混合/异常、正文截断或乱码时，在review添加`metadata_flags`，支持`applicant_unverified:true`、`text_truncated:true`和`text_garbled:true`。异常或过长主体字段只留原值附录，不进入已确认主体列；文本存在局部缺陷时只使用可核读片段，不能升级为全权项/完整组合证明。这些标记不修正原始API数据，也不解除专项法律核验条件。

## 成本和报告深度

不默认调用额外分类LLM。确定性校验无API调用；复用详情缓存和同scope下的核读，按需要读取短段和上下文。不要把全部说明书再次灌入报告写作上下文；必要的机制解释不能为了缩短文本而截去条件、否定或作用对象。

微导航：核读代表文献，输出定性路线和缺口；初筛样本只描述观察，不外推全池精度。定量报告：继续按技术调研流程作跨页/年份/主体抽样、去重和统计验收，不能因正文准入几篇就认为总体可比。

若后续启用辅助模型，只评估需消歧的候选关系，送必要摘要/权项及短段并记录实际usage；模型输出仍须绑定原文。主Agenttoken未计量时写未知，不宣称总成本为0。


## 日期与导读兼容规则

每篇来源必须有可解析的 `pubdate`；技术报告仅收录 `pubdate <= as_of` 的文献。普通现有技术使用严格的 `pubdate < scope.critical_date`，同日或后公开的文献保留待核线索；抵触申请不能直接按普通现有技术进入正文。缺日期、日期冲突或格式错误时只降级该篇及其引用，不阻止其他结果交付。

`summary_claims` 是可选的新字段，键为 `inventor_briefing`、`agent_briefing`、`inventor_advice`、`agent_advice`，值为 `technical_claims` 的0起始索引列表，例如 `{"inventor_briefing": [0, 2]}`。只显示已通过准入的对应结论及引用、能力边界。旧自由文本保留在标明待核的草稿附录，不直接作为正文依据。

X候选闸门保留兼容输出。报告发布时重新读取 `candidate_reviews.source_path`，核验日期、原文位置、全部当前特征；新增 `combination_assessment: {"same_embodiment": true, "reason": "说明所有特征如何在同一实施方式中结合"}`。缺少核验的X候选进入 `provisional_x_candidates`，不能因 `qualified=true` 就称为已核验X证据。该判断由核读者负责，脚本只能检查来源与结构完整性，不能证明语义或替代法律意见。

## 自动源质量提示与行动输出

离线检查自动识别明确的权利要求开头缺失和空结构式位置，不消耗额外API积分或LLM token。非空全文不代表完整，检测未报警也不代表已核验。完整可读局部引文仍可准入，并附缺损提示；全权项/X映射受 `evidence_quality` 约束。FTO始终是候选筛查，当前授权权项、官方状态须另核。不能从残缺文本补造缺失结构。

双导读/建议新增可选 `summary_plan`，具体结构见 `dual_summary.md`。行动和追问不冒充事实；绑定的事实仍须通过 `technical_claims` 当前准入。准入结果新增 `claim_index`，避免相同文字的不同引用互相替代。旧输入保持可读。

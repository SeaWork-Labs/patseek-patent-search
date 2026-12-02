# 无效检索候选核读与源质量

先读 [方案理解与披露核验](invalidity_scheme_review.md)。Markdown核读表即可执行：每个必要子限定保留目标原文、候选对应实体/动作、原文位置、披露状态和未满足条件；字符通过不自动等于语义支持。持久执行工具为可选辅助。

适用于无效证据检索、稳定性报告，以及World原文核验。只在本机处理保存的API响应，不发请求、不自动升价、不改变检索日期或原始正文。

## 初始化与旧记录兼容

使用可选持久执行工具时，新无效任务可用 `invalidity_goal.py init ... --candidate-review` 开启核读检查；无该工具时以方案核读表执行同样的质量要求。schema仍为1.1；旧1.0/1.1状态、旧命令和参数继续可用。旧候选无核读记录时显示unknown，不能推定已经读过。对旧状态执行首次 `review-candidate` 时开启检查；不重写历史动作，也不追溯把旧摘要信号当作已核验证据。

`status`、`next`和`checkpoint`输出附加的 `candidate_review_queue`。摘要中的high_coverage只是强候选信号：应优先阅读或说明暂缓理由。fetched只表示取到源，不表示核读。

## 候选处置

状态为queued、priority_fulltext、fetched、reviewed、excluded、deferred或source_unavailable。对多个关键机构高度相关的候选，先看全文，再决定是否扩大查询；排名低于10并不构成排除理由。高优先级候选未完成核读或无记录的处置，不能封存为evidence_ready/saturated。用户中止可以保留未处理项。

从已保存的Bool/语义响应登记new_candidates，保留完整PID与来源动作。先根据实际摘要/正文确定优先级，不使用已知案例答案挑选。每轮台账保留待阅、已取文、已读、排除、暂缓及原因，避免固定阅读数量替代质量。

核读JSON示例（字符位置从0开始、end不含末位，必须依据本次真实响应计算）：

```json
{
  "pid": "CN1234567A",
  "status": "reviewed",
  "source_path": "raw/detail.json",
  "reason": "棘轮推动料带关系已见；目标要求的导向位置仍未确认。",
  "quotes": [
    {"feature_id": "F2", "field": "claims", "start": 0, "end": 8, "quote": "实际原文八个字符"}
  ],
  "quality_flags": {"formula_missing": false}
}
```

示例文字不是可执行证据；按真实字段、长度和偏移填写。source_path相对于核读JSON文件所在目录，亦可用绝对路径。支持单件文献对象、patent_list或results列表；必须恰有一个匹配PID。脚本保存文件SHA256并检验引文严格匹配claims/description，不接受改写、错PID或未知特征ID。

```bash
python3 <skill-dir>/scripts/invalidity_goal.py review-candidate <case-dir> <review.json>
python3 <skill-dir>/scripts/invalidity_goal.py checkpoint <case-dir> --note "核读后更新残余特征"
```

取文、实际阅读与动作record分别留痕。核读不会自动把某特征标为披露；逐项核验后再record covered_features。启用检查时，covered_features/new_decisive_evidence必须有通过源质量检查的核读引用。通过机械检查仅形成待专业核验的证据，不证明X/Y结论或隐含披露。

排除/暂缓/源不可用提供明确reason；用deferred表示预算、额度、版本待查等限制，报告保留它，不能称“已核验排除”。一次详情返回空，尤其是旧日本年号号码，不足以证明专利不存在。

## 日期与正文闸门

`evidence_quality.py`由候选核读、World字段观察和novelty候选检查共用：

- 保留原始appdate/pubdate；appdate晚于pubdate、同PID冲突日期、非法日期标为conflict，不自动交换或猜日期。
- 正常公开日早于关键日仅形成before_critical_date初筛；临界日同日单列not_before，不自动合格；优先权、抵触申请和其他证据资格另核。
- 缺claims/description、公式缺失、裁剪、权项头缺失、身份不符、源不可用、已知版本未核，阻断完整特征映射。
- 正文字数足够不证明完整；公式、头部、版本问题由读者按实际源观察填quality_flags，自动检测仅覆盖显式空白公式位置及已知权项残头；未触发不代表完整，不凭通用正则猜测未显示的公式。
- 关键参数空缺时保留缺口，不从说明书、摘要或模型记忆回填权利要求。
- 允许在未合格文献中发现词汇线索，但不能晋升普通在先证据。候选核读状态reviewed与日期/源初筛qualified分开。

legacy novelty记录仅有date_eligible/disclosed时保留候选级输出，并附源质量未核状态；新正式记录应携带原始字段和核读台账。显式源缺陷覆盖date_eligible=true。任何qualified标记都不代表官方原文完整或最终法律资格。

## World号码兼容

JPH/JPS公开号和TWI授权公开号保留原始字母/数字/种类码。旧服务下skill直接使用单次 `PID=(完整号)` World Bool取文，避免先产生错误AN详情调用；响应PID必须相符。此路径无增强，按实际回包计费，不能伪造法律状态/优先权。补取是原文恢复，不计作技术发现。

API部署兼容修复并核验后，可设置 `PATSEEK_JP_ERA_NATIVE_DETAIL=1` 使用JPH/JPS原生详情；既有 `PATSEEK_TWI_NATIVE_DETAIL`行为不变。无需改所有用户环境。普通JP年份公开号和外国申请号仍走原路径。未带种类码的年号编号不猜公开号。

## 记录与报告

在实际阅读之后checkpoint；只有新PID、新核读或新特征披露等真实增益才重置相关计数。重复PID不作新增；failed/skipped保留错误而非0命中。export附核读记录与待处理队列，报告显示日期矛盾、正文限制和未处理原因。

新候选/术语持续产生时，不仅凭连续零决定性证据轮次称“饱和”；饱和仍须完整检查必经路线、所有高优先级前沿、必要特征及未覆盖来源。

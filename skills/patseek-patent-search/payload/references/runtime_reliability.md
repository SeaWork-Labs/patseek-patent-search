# 运行状态与报告闸门

## 向前和向后兼容

版本保持 1.9.2，旧 CLI、API 返回字段和无任务 ID 的预算路径保留。新增模块仅使用 Python 标准库（文件锁在 Linux/macOS 使用 fcntl、Windows 使用 msvcrt；本轮仅实测 macOS）；不增加模型调用。共享响应缓存不随任务 ID 拆分。

开始独立任务前设置 `PATSEEK_TASK_ID` 为唯一任务标识。client 和 cost_guard 进程必须使用同一标识；不要在任务中途改变。账本仍位于共享 calls.log；预算和历史文件在 tasks/标识哈希下。旧无标识模式仍使用原 budget.json；旧记录无归属，不推定属于新任务。并发预算命令由文件锁串行化；检查预算与随后网络调用不是跨进程事务，付费调用仍按串行策略执行。

## 异步任务恢复

批处理：保持同一 tasks、checkpoint、output-dir 再次运行原命令。submitted/timeout/client_error 且有 task_id 时先查该任务；成功结果已保存则跳过。费用和远端任务 ID 先写检查点，随后按 event_id 写账本；重启补记去重。查询或账户改变不能复用相同本地 ID；另建 ID/检查点。旧检查点没有查询指纹时仍可恢复，调用方须确认任务文件未改变。

failed/cancelled 默认不产生新付费任务。明确需要重跑时批处理加 `--retry-failed`，单命令加 `--force`。提交前写 intent；响应丢失且没有 task_id 的情况不会盲目重提，可继续其他角度并用 `tasks` 核对远端任务；保留不确定费用，不标零结果。不要直接删除断点以规避这个保护。

单次 `semantic` 命令也保存哈希命名的提交日志，超时后重复原命令恢复远端任务。`--no-cache` 不禁用任务恢复，`--no-call-log` 不禁用必要的恢复日志；日志不保存查询正文或密钥。默认保留脱敏 calls.log 以自动记账；显式禁用调用日志时必须按检查点/回包手动 record 费用，未知费用另外保留预留，不能声称自动预算已覆盖。成功查询后允许新鲜检索；详情和 bool 缓存行为保持原约定。安全轮询遵循服务器等待间隔，不以网络超时作为取消证据。

## 费用与重试

`credits` 保留 null；fee_status=unknown 时按 semantic 5、bool/fast/detail 1 预留。真实价格以服务器为准。远端任务回包后来明确费用时按同一 event_id 更新未知记录，不另加一笔；首次提交/查询恢复的明确费用不会被未知预留永久覆盖。缓存命中费用为 0；未知费用不能计入免费详情次数。预算占用包含预留，结算分别输出 actual（确认费用）、reserved_unknown 和 budget_usage。旧预算状态缺少新字段时保守兼容。

GET/HEAD 与带 Idempotency-Key 的详情可有限重试；已明确拒绝的 429 可按 Retry-After（至多 60 秒一次）退避。无幂等键的付费 POST 遇 503 不自动重发，网络结果不明时先核验。鉴权和余额失败停止新增请求，不通过改变详情内容或增强选项绕过。

## 当前报告闸门

来源字段使用 source=bool、semantic、semantic_fast，或 sources 数组；total_kind=ranked_sample/sample 也被识别。语义来源自动禁用总体判断，显式 truncated=false 不能覆盖。bool 总量 >=5000 时先收窄，不放行定量比较；个别已核实文献仍保留。

旧 gate 可继续作为输入，报告会将无当前绑定的 comparable、low_density_hypothesis、partner_ready 和排名许可降为 unverified，继续交付线索。需要定量比较时新增 gate_input：

```json
{
  "kind": "route_comparison",
  "scope": {"与报告 scope": "完全相同"},
  "routes": [{"id": "路线甲", "search_id": "q1", "precision_accepted": true}]
}
```

scope 须和当前报告完全相同；search_id 指向 searches 的当前检索。总量、样本数、来源、截断、国家及预检字段由 searches 重新取值，旧 gate 中的自报数字不会沿用。opportunity 使用 channels、counterexamples 和 boundary_stable，同样绑定 search_id。精准度接受、反例与边界稳定仍是审阅者判断，不能用模型分值自动替代。合作适格性旧标签一律保留为待外部尽调，不能据模板作商业保证。

summary_plan 用受控行动/问题类型及 feature_ids 生成建议，输出特征名称和编号；事实仍须绑定 claim_indices 的准入引用。不引入额外 LLM 去噪费用。原文缺失、公式缺失或截断只可限制证据用途，不能凭 Skill 补造原文。

## CLI 协议故障与宿主隔离

异步 `semantic --json` 和全局 `--json semantic ...` 均受支持；未加参数保持文本显示。部署时离线运行 `capabilities --json`，旧包可用各子命令 `--help` 检查，不用付费检索探测参数。详见 [命令与宿主接入](command_cookbook.md)。

明确的 `unrecognized arguments: --json` 是本地参数错误，请求未发送，不是API鉴权失败。只修正调用协议一次或隔离不支持的子命令，继续其他可用检索和已有证据整理。仅凭退出码2不能断言未发送：响应解析错误也可能返回2。宿主硬编码的整轮故障锁需要由宿主修复，Skill文本不能解除它。上游提交结果未知、任务失败、余额/鉴权问题与本地参数错误分开记录；不通过这个兼容规则自动重发付费请求。


## 首次调用与文件输出

宿主可能合并标准输出和诊断流，首次结构化读取优先 `--output <新文件>`，退出码0后读取该JSON文件。文件写入前保留incomplete占位，失败/中断不沿用历史成功结果。不要把解析异常、缺字段、任务未完成转成0条；不要凭非JSON推断限流。原始诊断按敏感材料管理，不在公共仓库保存Key或用户未公开方案。当前修订号与脚本SHA256由capabilities返回，发布包/安装包/任务快照须分别核对，不能只按1.9.2版本号认定一致。

格式错误优先核对stdout/stderr是否合并、当前脚本指纹、结果文件、缓存和已提交任务；整批重跑不是解析修复。JSON文件写入失败也可能发生在付费请求已经成功之后，按缓存/原task_id/费用日志核验后再决定续作，不盲目重发。每个独立操作用新输出文件；恢复同一异步任务时保留原查询和恢复日志，只换本地输出文件名，不删断点。


## 环境选择、结果读取与输出成本

新增check_environment.py/read_search_result.py仅用标准库，不调用API或模型。环境检查只在首次或运行环境改变时执行；复用selected_python，避免每条命令重新找解释器或安装包。新包CLI修订号3，Skill仍为1.9.2，旧默认输出/函数/缓存不变。

--output --quiet仅输出文件回执；结果文件、费用日志和远端任务恢复保持原逻辑。简洁回执不代表任务已完成。只读助手默认轻量索引，按command选择列表、按PID唯一选文献、按字段提供精确窗口；显式full可读取完整响应字段。失败/未完成/坏结构不按0处理，不触发重检。只读动作的request_sent=false表示助手没有请求API，不更改原检索是否已受理或扣费的事实。

Key预检至多一次且按本轮状态复用，不并行发两条付费探测；web_wallet余额null仍未知，本地0结合免费路由判断。已提交语义等待时可读已有原文/整理证据，不新增并发付费提交、不减少既有必要深度。效率验证分别记录本地环境检查、读取、输出字节数和端到端耗时；模拟输出缩减不能当作真实任务秒数收益，不能通过缩减证据核验承诺5分30秒。

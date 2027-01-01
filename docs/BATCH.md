# 批处理工作台与外部 Agent

在研究详情打开批处理表格，也可以从「批量工作台」选择已有研究。先用「本地规则」运行默认四列，或选择特定企业与列，系统会补齐上游依赖。补采官网须单独勾选。点击单元格可以看原文、来源、耗时与判断，按需重跑或编辑。全表与选行共用同一份机会档案。

## 集成

- 在建库事务末尾执行 `app.batch.init(c)`。FastAPI 挂载 `app.batch.router`，应用启动调用 `stop, thread = app.batch.start_worker()`。退出执行 `stop.set()` 和 `thread.join()`。只启动一个批处理工作线程组。
- 页面依次加载 Vue、`batch.js` 和主脚本。注册 `app.component("trade-batch", window.TradeBatch)`，放置 `<trade-batch :sid="当前研究编号"></trade-batch>`，同时加载 `batch.css`。组件使用主应用的 api、openLead、notify、refresh 和已注册的 i-c 图标。
- 复用标准库、FastAPI、httpx、openpyxl、现有 contacts、collect 和 cloud，无额外运行依赖。单独验证用 `.venv\Scripts\python -X utf8 -m pytest -q tests\test_batch.py`，使用临时库、模拟 DNS 和模型。

## HTTP / MCP 对接

所有地址以 `/api/batch/{sid}` 开头，sid 是研究 ID。oid 和 ids 使用机会 ID，不能传企业 ID 或跨研究写入。

| 方法及后缀 | 用法 |
|---|---|
| GET 根路径 | 首次初始化列，返回 rows、columns、cells、stats、cursor |
| POST /columns | 新增动态列，例见下方 |
| PUT /columns/{key} | 更新列定义，依赖链上的旧结果标为待重算。循环依赖返回 422 |
| DELETE /columns/{key} | 只移除未被其他列依赖的自定义列 |
| POST /run | 创建一轮增量批次，返回 run_id、scheduled、reused、rows |
| POST /retry | 同运行参数，仅处理失败单元格及其被阻塞的依赖结果 |
| POST /control | 提交 paused 布尔值或 workers（1–4）。暂停保留在途任务，并阻止领取下一步 |
| GET /cells/{oid}/{key} | 返回 row、column、cell、evidence、feedback、history。未运行的 cell 为空 |
| PUT /cells/{oid}/{key} | 提交 version 与 result 编辑外联、研判或自定义列。版本冲突返回 409 |
| GET /history/{item_id} | 读取单次执行或编辑记录 |
| GET /events?since=游标 | SSE 事件 delta，id 为游标，自动识别 Last-Event-ID。reset=true 时重取快照。once=true 可单次读取 |
| GET /delta?since=游标 | 与 SSE 等价的短轮询增量。没有变化时仅含 cursor |
| POST /external/export | 按 ids 领取已就绪的外部任务。limit 默认 100，上限 500。返回 items、writeback |
| POST /external/import | 原子校验及写回 writeback，同凭据同内容重放是幂等的。已过期或版本冲突返回 409 |
| GET /export?format=xlsx&ids=1,2 | 导出 Excel，format=json 时返回 CRM 结构 |
| POST /export?format=json | 在 JSON 请求体内传 ids，适合大批量，支持 xlsx |
| POST /webhook | 需显式提交非空 ids、HTTPS 公网 url 和 confirm=true。仅即时发送所选 CRM 数据，不保存地址、不跟随跳转、不自动重试 |

创建列示例

```json
{"label":"维修能力","field":"keywords","prompt":"repair,maintenance,维修","deps":["evidence"],"gate":"target"}
```

本地 field 支持 keywords（逗号或换行分隔）、emails、phones、models、role。云端和外部 Agent 会收到 prompt、研究目标、证据、最近反馈和上游结果。gate 可以是 all、target、qualified、channel 或 has_email。系统会按闸门要求补入依赖。

运行示例

```json
{"ids":[1,2],"columns":["qualify","outreach"],"mode":"local","language":"de","force":false,"deep":false}
```

- ids 省略或为空表示全部。columns 省略或为空默认执行 evidence、qualify、contacts、outreach。fetch 为显式补采，动态列使用创建时返回的 key。force=true 明确覆盖所选列，普通增量执行保留人工编辑。
- mode 为 local、cloud 或 external，默认 local。只有明确选中的研判、外联和自定义列能调用付费模型。隐式依赖按本地规则计算。语言为 zh、en、de、es。深度邮箱服务只在 deep=true 且服务已配置时调用。示例不联网。
- 执行状态包括 pending、running、waiting、done、failed、skipped、stale。worker 全局最多同时处理 4 格，每项研究默认 3 格，同域网站和邮箱任务串行。异常中断后仅恢复本地任务，已开始的云端请求须核对账本后手动重试。
- 研判的 tier 是本表筛选等级，默认采用今日机会的 priority。人工或模型可降低筛选优先级，不能提升至档案允许范围之外。销售进度 stage 只读。当前证据冲突、客户反馈、条件和缺口由 intel_decisions.evaluate 统一核对，outreach_ready 表示能否准备草稿。
- 每格结果中的 provenance 保留执行时的原文快照和定位。confidence 表示来源、位置和原文三项齐备的比例，不代表成交概率或结论正确率。provider、elapsed、cost 分别为处理来源、毫秒耗时和人民币计费估算。
- stats 中 cost 为本表已回执模型估算额，spent 和 budget 为研究分支共享账本。gated 记录历次闸门跳过次数，cloud_avoided 是其中本应由云端处理的次数，reused 为增量复用次数，不把未执行的请求折算成虚构节省金额。

## 外部 Agent

MCP 工具 `request_enrichment`、`export_pending_llm_batch`、`ingest_ai_enrichment_results` 分别负责排队、领取和写回。写回工具接收研究编号和 `writeback.items` 列表。对 `qualify` 的每条成功回执，先读以下字段再决定是否继续。

| 字段 | 用法 |
|---|---|
| `final` | 系统采用的 `tier`、`role`、`reason`、`next` 和 `route` |
| `adjusted`、`adjustments`、`adjustment_reason` | 是否有调整、各字段的建议值与最终值，以及规则生效的原因 |
| `outreach_ready`、`outreach_skipped`、`outreach_skip_reason` | 当前判断能否进入外联、是否会跳过及原因。实际执行状态用 `read_cell` 查询 |
| `duplicate` | 同凭据、同内容的重试返回原回执并标记为真。已提交的凭据不能用于修改结果 |

例如，建议 S 级但研究尚未关联我方型号时，回执可显示 `adjustments.tier.suggested="S"`、`final.tier="B"`。用 `link_study_product` 补关联后，重新排队并领取新任务。若采购依据仍不足，外联仍会暂缓。

先用 mode=external 运行所选列，随后调用 external/export。获取 items 中的任务说明和 schema。将每项判断填进 writeback.items 对应的 result 后提交 external/import。存在上下游依赖时继续领取下一批。凭据有效期 24 小时。修改证据、反馈、产品条件、列定义、单格或强制重跑后，旧凭据不能覆盖更新后的资料。

```json
{"items":[{"ticket":"原凭据","version":1,"result":{"text":"判断及待确认项","refs":[8]}}]}
```

研判结果包含 tier、role、reason、next、refs；自定义结果包含 text、refs。refs 必须指向本企业的原文证据编号。外联结果包含 subject、email、whatsapp、evidence_id、anchor。邮件与 WhatsApp 都要逐字引用原文，不得在引文之外添加未核实的数字或否定。背调卡由系统根据引用自动生成。整批校验失败不会部分写入。

## 判定边界

外联要求 S/A 级目标、明确业务角色或采购反馈、已确认的我方型号和可引用的业务原文。数量不足、条件不符、反例、明确否定和暂停反馈会阻止外联。部分规格待核实时，询问需求的草稿不能当成适配承诺。货代、目录、竞品与老客样本按渠道处理。在正式空间打开渠道研判格，展开「沿此渠道新建研究分支」，可修改检索词并创建不调用云端 AI 的子研究。

补采最多访问首页和四个同域内页，网页超时只记录本次失败，不自动判定企业不匹配。C 级、渠道及归档对象跳过邮箱诊断。邮箱 MX、SPF 和服务商记录仅为域名层面的观察。

当地语言的沟通文字保留原始引文，便于直接核对。机器校验覆盖来源、原文、数字和否定词，不替代人工语义复核。草稿与历史保存在批处理单元格中，不自动发送邮件或 WhatsApp。导出默认包含所选企业的证据与反馈，请确认接收范围。

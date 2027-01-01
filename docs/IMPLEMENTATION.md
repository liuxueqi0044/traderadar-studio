# TradeRadar Studio 2.5 实现说明

本次在同一项目上补齐研究、档案、批处理和复盘。保留原始架构初稿与 V2 评审提案供回溯。以下说明描述当前软件行为。

## 一个工作台里的三种关系

| 视图 | 保存什么 | 用户能做什么 |
|---|---|---|
| 研究路径 | 根目标、分支、待解问题、每次工具结果、责任人、版本、预算和调查方法 | 从产品转向维修或竞品渠道，开多个分支，使用一个预算，两次运行之间保留问题和材料 |
| 企业关系 | 企业、注册主体、集团、品牌、型号、具体应用、项目、采购机构、联系人、关系和证据 | 找共同代理、区分多个型号、并查别名、加自定义关系、记录反例和修正 |
| 批量工作台 | 每项研究的列、依赖、触发条件、运行和单元格历史 | 只处理选中的企业和列，补齐依赖，按条件跳过，交给本地规则、云端模型或外部 Agent |

研究、批量执行与持续观察由 FastAPI 进程启动。页面用随包的 Vue 和图标资源，SQLite 开启 WAL。每个研究分支按顺序消费任务，最多 3 条独立路径同时推进。批量表在全局最多并发 4 个单元格，每块表的并发数单独调节。批任务有 SSE 变化游标与补取接口，普通研究详情轮询进度。网络访问、OCR 和模型调用尽量放在写事务以外。

## 从一条资料开始

把 `samples/英国脚轮-公开资料试用表.csv` 导入关联我方型号的研究，再在市场情报查询英国公告 `011893-2026`。导入公告后，企业、项目和采购机构按原公告关联。网站品牌与公司登记名称未确认一致时，各自保留原档，核实后可将它们并查。在「企业与关系」里查 Distribution Maintenance 的具体型号，再从发现客户页查找同类维修商。此前的问题、原文、来源位置和反例保留在本机。

常用公开来源包括[英国公告数据](https://www.gov.uk/government/publications/open-contracting)、[欧盟 TED 检索](https://docs.ted.europa.eu/api/latest/search.html)、[GLEIF 法人查询](https://www.gleif.org/en/lei-data/gleif-api)和[联合国贸易统计](https://comtrade.un.org/en/api-docs)。公告列表与结果页会变化。贸易趋势最多查询 6 个报告国、连续 4 个统计年度。缺失读取不填零，最近两条有效年值不连续时不报同比。统计服务的免费预览可能限速或缺项。

「持续观察」支持网页和四种检索。首次建立基线，复查内容有变时记一份差异。填写关键词后只将命中变化标为未读提醒。读取失败保留此前版本，任务在 30 分钟后重试。挂在研究下的命中变化会写入材料。页面删除一段内容只表示该版本文字有变。需要进一步核实可以从事件建立追查分支。

## 模型与费用

- 研究主模型使用兼容 Chat Completions 的工具调用。每一轮读取材料、其他分支进展、待解问题、推荐路径、进行中的批任务、用量和历史。可选择搜索、读取、转向、新建检索分支、查询公共信息、触发本地批量、记录假设或结束。
- 主线等待自己创建的自动检索分支取得结果，再读取子分支的企业和材料。关系假设需要找到相同研究树内的机会和原文，引文与目标名称必须能回到该段资料。源文相符只表示可定位，语义仍须核实。
- 自动研究、快速研判、草稿和图片分析共用根研究预算。请求前短事务预留，按响应中的输入、输出 token 与配置单价结算。明确被服务拒绝的请求释放预留。连接中断或用量缺失保留为「用量待核对」，不会自动重发中断的付费请求。定价、缓存命中、推理消耗和图片计量均可能使估算与最终账单不同。免费数据、第三方 API 与云端模型各自设定。
- 只有当前分支的执行者决定后续动作。版本变更后晚到的判断留作补充记录。外部 Agent 可在其他分支继续查资料。大批量的交接记录由单元格版本和领取票据单独管理。

## MCP 和命令行

先启动工作台，再在支持标准输入输出的 MCP 客户端中添加服务器。可执行文件为项目内 `.venv\Scripts\python.exe` 的绝对路径，参数为项目下 `mcp_server.py` 的绝对路径。两处都使用自己的项目目录。示例配置如下。

```json
{
  "mcpServers": {
    "traderadar": {
      "command": "C:/path/to/TradeRadar-Studio/.venv/Scripts/python.exe",
      "args": ["C:/path/to/TradeRadar-Studio/mcp_server.py"],
      "env": {"TRADERADAR_PORT": "8766", "PYTHONUTF8": "1"}
    }
  }
}
```

MCP 客户端按需启动适配器。无需把模型密钥写到 MCP 配置里。示例只说明连接方式，程序不会更改其他应用的全局设置。

| 目标 | 常用工具 |
|---|---|
| 了解当前工作 | `studies`、`research_brief`、`research_paths`、`product_offers`、`find_opportunities` |
| 维护供货方案 | `create_product`、`link_study_product` |
| 研究新线索 | `start_research`、`continue_research`、`discover_leads`、`discover_paths`、`crawl_domain_bundle`、`verify_contacts` |
| 查资料 | `catalog_search`、`similar_images`、`read_material`、`company_profile`、`relationships`、`record_relationship` |
| 市场与变化 | `public_markets`、`attach_public_records`、`watch_changes` |
| 提交结果 | `assign_path`、`report_findings`、`batch_board`、`request_enrichment`、`export_pending_llm_batch`、`ingest_ai_enrichment_results`、`read_cell`、`crm_rows` |
| 复盘 | `review_followups`、`trial_supply`、`review_yield`、`open_offer` |

### 从空库到外联草稿

1. 调用 `create_product(name, model, moq, specs)` 创建供货方案。将返回的 `id` 作为 `product_id` 传给 `start_research`，用 `text` 或 `urls` 提供研究起点。已有产品可通过 `product_offers` 查询。
2. 如需补录证据，从 `research_brief` 的「归属」读取版本并用 `assign_path` 领取分支。用返回的新版本调用 `report_findings`，填写企业、出处和原文。角色与采购量只在有依据时填写。每次提交用新的 token，网络重试沿用原 token。传 `release=true` 交回后台。过期写回只保留为资料。
3. 调用 `batch_board(study_id)`，从 `rows` 选取机会编号 `oid`。调用 `request_enrichment`，将机会编号列表传给 `ids`，将 `columns` 设为 `["qualify", "outreach"]`。选择 `mode="local"` 可由本地规则处理。默认的 `external` 模式需要按[批量交接说明](BATCH.md#外部-agent)领取任务、写回并继续领取下游任务。
4. 用 `read_cell(study_id, oid, "outreach")` 查看结果。`done` 时可读取邮件和 WhatsApp 草稿，系统不会自动发送。`skipped` 时先核对原因，补充缺失信息后再重跑。

已有研究未选定型号时，可调用 `link_study_product(study_id, product_id)`。同一型号重复关联返回 `linked=0`。如果正在处理任务、已绑定其他型号、机会由多个研究共用，或企业已有该型号的销售记录，请按提示待任务结束或另开研究。关联成功后刷新批量表，重跑标记为待重算的列。

也可以在项目目录直接执行以下命令。编号 1 需要替换为自己的研究或客户机会编号。

```powershell
.\.venv\Scripts\python.exe -X utf8 cli.py studies
.\.venv\Scripts\python.exe -X utf8 cli.py start "英国工业脚轮" --market "英国" --mode product --file ".\samples\英国脚轮-公开资料试用表.csv"
.\.venv\Scripts\python.exe -X utf8 cli.py brief 1
.\.venv\Scripts\python.exe -X utf8 cli.py paths 1
.\.venv\Scripts\python.exe -X utf8 cli.py board 1
.\.venv\Scripts\python.exe -X utf8 cli.py company 1
```

## 复验与实现选择

在安装了 Edge 的 Windows 机器上，从项目目录运行下面的测试。测试新建临时目录，不需要生产数据或云端密钥。默认不开浏览器测试，打开两个环境开关会加入真实的界面操作。

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
$env:TRADERADAR_TEST_BROWSER='1'
$env:TRADERADAR_INTEL_UI='1'
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

| 实现选择 | 适用范围 |
|---|---|
| SQLite、FTS5、RapidFuzz 和业务关系查询 | 处理当前单用户工作台的查询、关系遍历和别名建议。没有安装独立图数据库或向量服务 |
| pdfplumber、PDFium、RapidOCR、OpenCV | 读取文字、表格、扫描件、图片区域和外观比对。跨页表、特殊字体和手写数字需要回到原页 |
| 分层 HTTP、Trafilatura 和 Playwright | 读取可公开浏览的网页，常规读取使用 7 天缓存。受访问限制或动态资源失败的页面保留错误 |
| 本地匹配、行业词表与可选云端模型 | 没有通用行业全覆盖承诺。跨语种资料可按常见产品词和单位检索。无云端模型时可操作本地检索和规则分析 |
| 独立 Docker 增强配置 | SearXNG、地图、Reacher、Crawl4AI 需要本机 Docker 引擎和相应镜像，主服务不依赖它们 |

对照文档中的原始技术选型保留作设计参考。本版使用实际通过本机联调的库，未安装 Docling、NetworkX、OpenCLIP、Qdrant 或独立监控服务。图片搜索覆盖本机已归档材料。网页观察仅在服务运行时执行。外联只生成草稿，Webhook 需要用户选择企业并指定接收端。

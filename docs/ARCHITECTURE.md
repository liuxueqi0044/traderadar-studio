# TradeRadar Studio — 系统架构设计文档（Architecture Review Draft）

## 1. 产品定位与核心目标

**TradeRadar Studio** 是一款面向外贸企业、工贸一体工厂、独立站/B2B 出海团队与商业代理商的**私有化、低成本开源 B2B 客户发现与背调引擎**（定位为高性价比开源替代 Clay + 静态海关数据库）。

核心业务闭环：
1. **多源发现（Discovery）**：按行业关键词 + 目标国家/城市自动发现真实海外公司（或直接导入海关数据 / ImportYeti / 任意 CSV/Excel 线索表），自动归一化域名、去重并剔除电商/黄页/社媒聚合站。
2. **分层官网深挖（Tiered Crawling）**：先以低开销 HTTP 抓取并清洗正文，按需探测高价值内页（首页、`About`、`Products/Catalog`、`Contact`、欧洲法定 `Impressum/Kontakt` 等），仅在遇到 SPA 或反爬挑战时自动升级至隐身无头浏览器。
3. **实体排雷与成本熔断（Entity Gatekeeper）**：快速识别目标是否为**货代/物流中介/行业目录/死站**，不符合目标客户画像（ICP）的行在网关层直接熔断跳过下游步骤（`SKIPPED_BY_GATE`），节省 60%–80% 算力与 API 费用。
4. **务实邮箱瀑布流（Contact Waterfall）**：官网提取与反混淆 → 区分职能邮箱与决策人邮箱 → 零 25 端口依赖的免费 DNS/MX/SPF 与邮件服务商指纹验证 → 仅对高价值真买家按需触发可选自托管 SMTP 容器（Reacher）或 BYOK 第三方低价验邮 API。
5. **带原文证据链的外联生成（Evidence-Grounded Outreach）**：为通过筛选的 S/A 级真买家生成目标国母语的邮件开发信 + WhatsApp 破冰话术，并强制程序化校验草稿中引用的产品/业务细节是否真实存在于抓取的官网原文中。
6. **双栖调用能力（Web 工作台 + Agent/CLI/MCP 可调用引擎）**：
   - **独立 Web 模式**：类似 Clay 的单元格级流式刷新电子表格，配右侧原文证据抽屉、实时成本统计与 Excel/CRM 导出；
   - **Agent / CLI / MCP 模式**：底层所有采集、抓取、清洗、验邮与读写状态机均封装为独立可调用的工具接口，允许外部 AI 编码/通用智能体（如 Gemini / Codex / Claude 等）直接编排调用，甚至由外部智能体直接接管最终的分类、摘要与写信步骤（实现零外部 LLM API 费用运行小批量任务）。

---

## 2. 目标运行环境（Windows 本地优先 + 可选 Docker 增强）

当前目标开发环境已确认：
- OS: Windows 11 (x64)
- Runtime: `Node.js v22+` (`pnpm`), `Python 3.12` (`uv`), `Git`
- Container: `Docker Desktop`（支持按需启动，用于挂载独立 Go/Rust/Python 开源微服务）

**部署架构原则**：
- **核心引擎（双进程开箱即用）**：`Next.js 15` 前端工作台 + `FastAPI (Python 3.12 / uv)` 编排与抓取引擎 + 本地 `SQLite (WAL 模式)`。即使不启动 Docker 也可完整跑通端到端业务闭环。
- **可选 Docker 增强包（`docker/docker-compose.extras.yml`）**：启动 Docker 后通过 `.env` 一键激活 `gosom/google-maps-scraper`（全球地图批采）、`searxng/searxng`（免费自托管元搜索）、`reacherhq/check-if-email-exists`（SMTP/Catch-all 深度验邮，视出站 25 端口条件启用）及独立 `crawl4ai` 浏览器集群。

---

## 3. 总体系统架构

```mermaid
flowchart TD
    subgraph ENTRY["双入口层 (人机工作台 + 外部智能体调用)"]
        U1["Next.js 15 Web 工作台\nTanStack Table + Virtual + Zustand + shadcn/ui"]
        U2["CLI & MCP Server\n供 Codex / Gemini 等外部智能体直接调用"]
    end

    subgraph CORE["核心编排与状态引擎 — FastAPI + Python 3.12 (uv)"]
        E1["REST API + SSE 单元格级实时流"]
        E2["DAG 瀑布流调度器\n列依赖 / 条件熔断 / 域级限流 / 预算熔断 / 断点续跑"]
        E3["SQLite (WAL 模式)\nCampaigns / Columns / Leads / CellResults / DomainsCache"]
    end

    subgraph ADAPTERS["可插拔开源能力适配器层"]
        A1["Discovery 发现层\nCSV/Excel导入 | ddgs | Serper BYOK | Docker GoogleMaps & SearXNG"]
        A2["Fetch & Clean 抓取清洗层\nL0 Scrapling HTTP+Trafilatura -> L1 智能内页探测 -> L2 隐身浏览器/Crawl4AI"]
        A3["Contact 找邮与验邮层\n官网提取(含Impressum) -> dnspython MX/SPF指纹 -> BYOK API / Docker Reacher"]
        A4["Intelligence 研判与外联层\nMode A: 高速非思考 OpenAI兼容API | Mode B: 外部Agent写回(零API费)\nPydantic强校验 + 货代排雷 + 原文钩子核验"]
    end

    U1 <-->|"HTTP + SSE"| E1
    U2 <-->|"Local IPC / HTTP / MCP"| E1
    E1 <--> E2
    E2 <--> E3
    E2 --> A1
    E2 --> A2
    E2 --> A3
    E2 --> A4
```

---

## 4. 开源轮子复用策略（Build vs. Borrow）

核心原则：**成熟能力坚决复用 MIT/BSD/Apache 生态，自研代码仅聚焦于外贸业务壁垒与高可靠瀑布流编排。**

| 能力模块 | 复用开源项目 / 库 | 协议 | 集成方式 | 自研核心增值层 |
| :--- | :--- | :--- | :--- | :--- |
| **流式电子表格 UI** | `TanStack Table v8` + `@tanstack/react-virtual` + `Zustand` + `shadcn/ui`（交互参考 `firecrawl/fire-enrich`） | MIT | `pnpm` 前端依赖 | 单元格细粒度订阅（避免整表重绘）、状态脉冲徽章、右侧证据抽屉、动态自定义 AI 列配置、实时成本与熔断节省看板 |
| **线索发现** | `ddgs`、`openpyxl`；Docker 增强：`gosom/google-maps-scraper`、`searxng/searxng` | MIT / AGPL(独立容器) | Python 库 + HTTP Adapter | 统一 `DiscoveryAdapter` 抽象、URL/根域名归一化、跨源去重、目录/社媒/电商平台域名过滤 |
| **网页抓取与清洗** | `D4Vinci/Scrapling`、`adbar/trafilatura`；可选：`unclecode/crawl4ai` | BSD-3 / Apache-2.0 | `uv` Python 依赖（可选独立容器） | L0→L1→L2 渐进升级策略、高价值 B2B 内页定向发现（限最多 5 页/域）、7 天域名级 SQLite 缓存、单站硬超时隔离 |
| **邮箱挖掘与验证** | `dnspython`、`email-validator`；可选 Docker：`reacherhq/check-if-email-exists`；BYOK：MillionVerifier / Hunter / Apollo | MIT / AGPL(独立容器) | Python 库 + Provider 瀑布流 | 官网多页提取与反混淆（`[at]`/`mailto:`/JSON-LD）、决策人 vs 职能邮箱分层、MX/服务商指纹（Google/M365/Zoho）、仅高分买家触发付费验邮 |
| **AI 结构化研判** | `Pydantic v2` + `OpenAI Python SDK`（兼容 DeepSeek / Gemini / OpenAI / OpenRouter / Ollama） | MIT | Python 依赖 + MCP/CLI 导出写回 | **高速非思考默认配置**（禁用深度推理以保障速度与极低单价）、外贸实体排雷提示词、S/A/B/C 评分卡、开发信原文钩子程序化校验 |
| **持久化与任务流** | `FastAPI` + `SQLite (WAL)` + `SQLModel` + `sse-starlette` | MIT / BSD | 进程内持久化 | 单元格级 DAG 状态机、域级并发令牌桶、指数退避重试、崩溃重启后自动续跑未完成任务、单次预算上限熔断 |
| **外联与下游导出** | `openpyxl`、标准 CSV / Webhook JSON（兼容 Twenty CRM、飞书多维表格、Instantly/Smartlead） | MIT | 导出服务 | 刻意不自研群发邮局与非官方 WA 群控（规避 25 端口黑名单与封号风险），专注“邮件 + WA 话术 + 背调卡”三件套的人机协同审核（HITL） |

---

## 5. Intelligence 层的“非思考高速路由 + 外部 Agent 零成本协同”设计

本项目中的 AI 环节属于**高并发结构化提取、实体分类与受控文案生成**，几乎全部属于**非推理型短平快任务**，不需要开启高延迟、高单价的深度思考（Reasoning/Thinking）模式。架构支持两种无缝切换的执行模式：

### Mode A：内置高速廉价 API 批跑模式（适合 50–5,000 家批量全自动运行）
- 使用标准 OpenAI-Compatible 接口，显式分层配置两个模型槽位：
  - **Fast Tier（分类/排雷/结构化摘要/自定义研究列）**：如 `deepseek-chat`（非推理版）、`gemini-2.5-flash`（关闭 thinking budget）、`gpt-4.1-mini` 或本地 `Ollama` 小模型。单家公司仅消耗数千 Token，成本低至分毫级。
  - **Draft Tier（仅对通过闸门的 S/A 级买家写多语言开发信与 WA 破冰稿）**：默认同样使用高速非思考模型，通过注入官网抓到的真实产品与业务摘录保障质量，并由确定性代码校验钩子命中率。

### Mode B：外部智能体直调 / Agent-in-the-Loop 模式（零外部 LLM API 费用）
- 通过内置 **CLI + 轻量 MCP Server**（暴露 `discover_leads`、`crawl_domain_bundle`、`verify_contacts`、`export_pending_llm_batch`、`ingest_ai_enrichment_results` 等原子工具）：
  - 外部智能体（如 Codex / Gemini / Antigravity）可以直接驱动前半段所有确定性工程管线（发现 → 抓取 → 清洗 → 邮箱与 MX 校验），拿到高纯度结构化上下文；
  - 由外部智能体直接完成分类、背调总结与定制写信，再通过 `ingest` 接口写回本地 SQLite，前端 Web 表格实时同步展示与导出。
  - 该设计既让系统具备独立 SaaS/私有部署的商业形态，又能作为强大外挂直接赋能现有 AI 工作流。

---

## 6. 核心管道与状态机设计

### 6.1 单行（Lead）瀑布流执行路径

```mermaid
flowchart LR
    S0["Stage 0: 发现与入表"] --> S1["Stage 1: 域名归一化与黑名单过滤"]
    S1 --> S2["Stage 2: L0 HTTP+Trafilatura 抓取\n遇 SPA/403 升 L2 隐身浏览器"]
    S2 --> G1{"闸门 1: 站点存活?"}
    G1 -->|"死站/超时/停泊页"| K1["下游全部 SKIPPED_BY_GATE"]
    G1 -->|"存活"| S3["Stage 3: 智能内页补充\n最多5页含 About/Products/Contact/Impressum"]
    S3 --> S4["Stage 4: 实体分类 + S/A/B/C 评分"]
    S4 --> G2{"闸门 2: 真买家且达标?"}
    G2 -->|"货代/目录/C级"| K2["跳过验邮与写信"]
    G2 -->|"S/A/B 级真买家"| S5["Stage 5: 官网提邮 + MX指纹 + 按需BYOK验邮"]
    S5 --> S6["Stage 6: 生成多语言开发信 + WA话术\n+ 原文产品钩子硬校验"]
    S6 --> S7["Stage 7: 人工抽检(HITL) & 导出"]
```

### 6.2 单元格级 DAG 状态流转

每个 `(lead_id, column_id)` 在 `cell_results` 中独立追踪生命周期：
`PENDING` → `RUNNING` → `DONE` | `FAILED`（可单独重试，支持指数退避）| `SKIPPED_BY_GATE`（前置条件不满足熔断）| `AWAITING_EXTERNAL_AGENT`（Mode B 下等待外部智能体写回）。

每个 `DONE` 单元格强制持久化以下溯源元数据：
- `value_json`（严格符合列定义的 Pydantic Schema）
- `confidence`（`0.0–1.0`）
- `evidence_url`（来源具体网页 URL）
- `evidence_quote`（来源网页原文关键摘录片段）
- `provider_used`（实际命中的工具/模型，如 `scrapling_l0`、`dnspython_mx`、`deepseek-chat`）
- `cost_usd` & `latency_ms`

---

## 7. 核心数据模型（SQLite WAL，可平滑迁移 PostgreSQL）

```mermaid
erDiagram
    CAMPAIGNS ||--o{ COLUMNS : defines
    CAMPAIGNS ||--o{ LEADS : contains
    LEADS ||--o{ CELL_RESULTS : has
    COLUMNS ||--o{ CELL_RESULTS : produces
    DOMAINS_CACHE ||--o{ LEADS : accelerates

    CAMPAIGNS {
        string id PK
        string name
        string icp_brief
        string target_country
        string outreach_language
        string intelligence_mode "API_FAST|EXTERNAL_AGENT"
        float budget_limit_usd
        float spent_usd
        string status
        datetime created_at
    }

    COLUMNS {
        string id PK
        string campaign_id FK
        string key
        string label
        string kind "DISCOVERY|CRAWL|CLASSIFY|CONTACT|OUTREACH|CUSTOM_AI"
        json depends_on
        json gate_rule
        json provider_config
        int sort_order
    }

    LEADS {
        string id PK
        string campaign_id FK
        string company_name
        string normalized_domain
        string source_channel
        string entity_type "BUYER|DISTRIBUTOR|OEM|FORWARDER|DIRECTORY|DEAD"
        string tier "S|A|B|C|EXCLUDED"
        datetime created_at
    }

    CELL_RESULTS {
        string id PK
        string lead_id FK
        string column_id FK
        string status
        json value_json
        float confidence
        string evidence_url
        string evidence_quote
        string provider_used
        float cost_usd
        int latency_ms
        int retry_count
        string error_message
        datetime updated_at
    }

    DOMAINS_CACHE {
        string normalized_domain PK
        json fetched_pages_json
        json extracted_contacts_json
        json dns_mx_profile_json
        string fetch_tier_used
        datetime fetched_at
        datetime expires_at
    }
```

---

## 8. 拟定仓库结构与分阶段实施规划

```text
traderadar-studio/
├── docs/
│   └── ARCHITECTURE.md           # 本架构设计文档
├── apps/
│   └── web/                      # Next.js 15 + TS + Tailwind + shadcn/ui + TanStack Table + Zustand
├── services/
│   └── engine/                   # Python 3.12 (uv) + FastAPI + SQLite WAL + DAG Worker + CLI/MCP
│       ├── adapters/
│       │   ├── discovery/        # csv_import, ddgs, serper_byok, gmaps_docker, searxng_docker
│       │   ├── fetcher/          # l0_http_trafilatura, l1_subpage_scout, l2_stealth_browser
│       │   ├── contact/          # site_extractor, dns_mx_fingerprint, reacher_docker, byok_verifier
│       │   └── llm/              # openai_compat_fast, external_agent_bridge
│       ├── pipeline/             # dag_runner, gatekeeper, domain_rate_limiter, hook_verifier
│       ├── api/                  # REST + SSE stream + Excel/CSV/Webhook export
│       ├── mcp_server.py         # 供 Codex / Gemini 等外部智能体直调的 MCP Server
│       └── cli.py                # 本地自动化 CLI 入口
├── docker/
│   └── docker-compose.extras.yml # 可选容器增强: google-maps-scraper + searxng + reacher
└── tests/                        # DAG 熔断 / 断点续跑 / 反幻觉钩子校验 / API 契约测试
```

### Phase 1（核心端到端可运行 MVP）
- 单仓双进程可一键在 Windows 启动（含一键启动脚本），零外部数据库依赖；
- 打通 `CSV/Excel 导入` + `关键词搜索发现` → `L0/L1/L2 分级抓取与 7 天域名缓存` → `实体排雷与条件熔断` → `官网提邮 + 免费 MX/服务商指纹` → `Mode A 廉价高速 API & Mode B CLI/MCP 外部写回` → `原文钩子硬校验外联生成`；
- 交付完整 Clay 风格流式表格前端、右侧证据溯源抽屉、预算/节省成本仪表盘与 Excel 导出；
- 配套核心自动化单元测试与集成测试。

### Phase 2（Docker 增强包 + 动态自定义列 + 红队压力验收）
- 启用 `docker-compose.extras.yml`（Google Maps 批量采集 + SearXNG + 可选 Reacher）与 BYOK 付费验邮瀑布流；
- 增加运行时 `+ 新增自定义 AI 研究列` 并仅对选中行/全表增量补跑该列；
- 使用真实海外行业样本（混合真实买家、货代、死站、反爬站与脏 CSV）执行端到端真机与浏览器验收。

---

## 9. 架构评审重点清单（供架构评审方重点挑战与拍砖）

请评审方以资深系统架构师视角，重点审视以下高风险边界并提出具体改进建议：

1. **Windows 下的 Python 异步抓取稳定性**：`FastAPI + uvicorn` 在 Windows 上与 `Playwright / Scrapling` 子进程事件循环（`ProactorEventLoop` vs `SelectorEventLoop`）的潜在冲突，应如何做进程/线程隔离（例如将 L2 浏览器抓取放入独立子进程 Worker 或容器）？
2. **SQLite WAL 在高并发单元格流式写入下的锁竞争**：多协程并发更新 `cell_results` 与 `campaigns.spent_usd` 时，是否需要串行化写队列、批量微事务提交或 `busy_timeout` 策略来彻底杜绝 `database is locked`？
3. **SSE 断线重连与前端状态一致性**：浏览器刷新或 SSE 临时断开时，如何通过事件游标（`Last-Event-ID`）与快照拉取保证前端 Zustand 单元格状态不丢更新、不乱序？
4. **“原文钩子硬校验”的误杀与漏杀平衡**：非英文网站（如德语/西语官网）生成中文或英语/德语开发信时，简单的子串匹配可能误判，应如何设计既轻量又准确的事实锚点校验方案？
5. **Mode B（外部 Agent / MCP 调用）与 Web UI 协同的清晰契约**：如何定义批次导出（Export Pending Batch）与结构化写回（Ingest Results）接口，确保外部智能体接管 LLM 步骤时交互极简且支持幂等重放？
6. **开源轮子版本与依赖收敛**：`Scrapling`、`Trafilatura`、`ddgs`、`TanStack Table` 与 `FastAPI` 在当前环境组合时是否存在依赖冲突、安装过重或更优的替代轮子？

# 发现、采集与邮箱检查

在侧栏打开 **发现与采集**。默认使用免费公开搜索、HTTP 正文提取和本机独立浏览器。只做 DNS 诊断时，无需 Docker、SMTP、第三方密钥或模型。

## 从行业关键词到研究

1. 在「发现官网」填写行业关键词、国家或地区、城市。使用目标市场常用语言，例如 `industrial castor wheels`、`United Kingdom` 和 `Birmingham`。城市和国家会加入查询，不能据此断定企业所在地。
2. 选择来源并搜索。公开网页会查询 Yahoo! 日本、Bing 和 DuckDuckGo。DDGS 可补充其他搜索结果。单个来源失败时，其余来源仍然可用。每次保留 1 到 50 个候选官网。
3. 检查企业域名和摘要。系统使用本地公共后缀表识别可注册域名，合并同一企业的子域名，保留命中的来源和引用路径。已知行业目录、社媒、电商平台和未提供官网的地图商户另列。域名规则不能覆盖全部平台，也可能合并共用域名的不同事业部。
4. 点「试采」查看原文、联系人和优先内页，或勾选企业后新建研究。新研究会在后台访问选中的网址，每个入口最多追加四个内页，默认不调用模型。试采和单独验邮不创建客户。
5. 在「来源设置」可指定研究任务默认使用的免费来源。设置密钥后仍需单独勾选 Serper。默认来源不能包含 Serper，后台普通关键词搜索不会自动消耗该额度。

## 网页采集与证据

- HTTP 逐跳检查公网地址和标准端口，拒绝私网、本机、带凭据的网址。连接时固定本次解析通过的 IP，保留原始域名的 TLS 证书检查。单个文件最多 15 MB，同一可注册域名的页面请求启动时间至少间隔 650 毫秒。临时传输错误与 502、503、504 最多重试一次。
- 系统先分析原始 HTML，支持 JSON-LD、微数据、mailto、tel 和常见的 `[at]`、`(dot)` 写法。正文清洗会尽量剔除导航、弹窗、表单和脚本，并保留页脚的公开联系信息。短页面可使用可读文本回退。
- 试采默认 3 页，可设 1 至 5 页。优先覆盖联系页、代理与网点、产品目录或规格书、Impressum 等公司信息页。内页失败会单独列出，已读页面仍可使用。PDF 试采只预览前几段可读内容，完整文档应通过资料导入处理。
- 页面依赖 JavaScript 时，可按设置使用全新 Edge、Chrome 或 Playwright Chromium 实例。独立 Python 子进程最长运行 24 秒，不加载用户浏览器资料，不提交表单。网站要求登录、人工验证或明确拒绝访问时停止。复杂站点的受保护接口、跨域资源和必须登录后才能取得的内容可能无法显示。
- 也可选择本机 Crawl4AI。该服务会收到网址并独立联网，由容器执行抓取。本机浏览器和 Crawl4AI 二选一。测试浏览器按钮只渲染本地构造的 JavaScript 测试页。
- 成功结果按域名与具体页面 URL 缓存在当前数据目录的 SQLite 中，保留 7 天，后续成功采集时清理过期项。强制刷新会跳过缓存，失败不会覆盖上一次成功结果。试采会显示原始抓取时间和缓存标志。不同查询参数的页面分开保存，常见广告追踪参数会丢弃。

## 如何理解验邮结果

「邮箱检查」可粘贴地址，也可从已采网页带入邮箱。普通检查每次最多 100 个，先去重，再按域名并发查询，来自同一域名的多个地址共用一组 DNS 结果。

| 显示 | 可得出的结论 |
| --- | --- |
| 已配置 MX | 域名配置了接收邮件的服务器，具体地址仍需核实 |
| Null MX | 域名明确声明不收邮件 |
| 未查到 MX | 没有显式 MX，仍可能使用其他邮件路由 |
| DNS 查询未确定 | 网络或解析器没有给出可靠结果，可稍后重试 |
| SPF | 展示域名发布的发信策略文本，不证明某个地址存在 |
| 个人邮箱候选或职能邮箱 | 按地址前缀作初筛，不能确认姓名、岗位或决策权 |
| 全收域名 | 邮件服务器可能接受所有地址，无法据此确认单个收件人 |

如需深度服务，在「来源设置」选 Reacher 或 Hunter，保存后在「邮箱检查」中另行勾选。建议仅检查高价值买家的必要地址，每次最多 20 个。没有可用 MX、自动通知地址和已知临时邮箱不发起深度请求，服务故障也不会自动切换到付费渠道。

- Reacher 接收完整地址，可能向目标邮件服务器发起 SMTP 检查。网络若限制出站 25 端口，结果可能不确定。连接测试只检查本机服务是否响应。
- Hunter 接收完整邮箱，Serper 接收检索词。两者都需要用户自己的账户，可能消耗额度。检查密钥配置不会调用付费 API，也无法确认密钥有效性。第三方服务额度与模型成本分开计算。
- 如需在批量工作台启用深度检查，请先核实当前服务、目标名单与额度。系统不会借此发送开发信。

## 可选 Docker 服务

启动 Docker Desktop 并切换到 Linux 容器。以下命令在项目根目录的 PowerShell 中运行。初始化脚本只在不存在时创建 `docker/.env`，为本地搜索和浏览器服务生成独立随机值，不会启动容器或回显密钥。

```powershell
.\.venv\Scripts\python.exe .\docker\prepare-env.py
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml config --quiet
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml up -d searxng maps
```

按需追加服务，省略 `up -d` 之后的服务名会启动全部四项。

```powershell
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml up -d reacher crawl4ai
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml ps
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml logs --tail 50 maps
docker compose --env-file docker/.env -f docker/docker-compose.extras.yml stop
```

| 服务 | 本机地址 | 设置与验证 |
| --- | --- | --- |
| SearXNG | `http://127.0.0.1:18080` | 通过 [Search API](https://docs.searxng.org/dev/search_api.html) 请求 JSON。已附带启用 JSON 的 settings.yml。测试会实际搜索公开行业词。 |
| Google Maps | `http://127.0.0.1:18081` | 使用 [gosom Web 版任务接口](https://github.com/gosom/google-maps-scraper/blob/main/web/static/spec/spec.yaml)。创建任务后轮询状态并读取 CSV。首次启动可能需要下载浏览器。若 20 秒后仍在处理中，可凭任务号取回，无需重复提交。 |
| Reacher | `http://127.0.0.1:18082` | 使用 [官方后端镜像](https://docs.reacher.email/self-hosting/install) 的 `/v1/check_email`。启用前确认本地网络条件和使用许可。 |
| Crawl4AI | `http://127.0.0.1:11235` | 采用[自托管服务](https://docs.crawl4ai.com/core/self-hosting/)的 Bearer 令牌。在「来源设置」填写与 `docker/.env` 中 `TRADERADAR_CRAWL4AI_TOKEN` 相同的值，或在启动 Studio 前设置同名环境变量。 |

端口只映射到本机。若默认端口占用，请同时修改 Compose 的宿主机端口和工作台服务地址。本地服务地址只接受 `localhost`、`127.0.0.1` 或 `[::1]`，必须带端口，不填 API 路径。地图任务数据保存在卷内，停止容器不会清除它。除已固定版本的 Crawl4AI，其他镜像使用发布方的 latest 标签，建议在生产环境按已验证版本固定标签或摘要。

## 密钥与隐私

工作台填写的密钥以明文保存在本机 SQLite 中。读取设置接口只返回是否已配置，空输入保留原值，需要删除时勾选「清除」并保存。更适合由进程注入的三个环境变量为 `TRADERADAR_SERPER_API_KEY`、`TRADERADAR_HUNTER_API_KEY` 和 `TRADERADAR_CRAWL4AI_TOKEN`。环境变量优先于 SQLite。Studio 不会自行加载 Docker 的 .env 文件。

仅采集允许访问的公开资料。使用外部搜索、地图或验证渠道前，确认服务条款、联系信息的使用范围和本地数据保留要求。备份时注意数据库、下载材料、缓存和 Docker 卷内可能含有联系人信息。

## Python 与 REST

```python
from app.collect import discover, crawl_domain_bundle
from app.contacts import verify_contacts

sources = discover("industrial castors", limit=5, city="Hull", country="UK", sources=["web"])
if sources["hits"]:
    bundle = crawl_domain_bundle(sources["hits"][0]["url"], limit=3)
checks = verify_contacts(["info@example.com"])
```

| 操作 | 接口 | 参数示例 |
| --- | --- | --- |
| 读取或部分更新设置 | GET / PUT `/api/acquisition/settings` | `{"defaults":["web","ddgs"],"browser":"playwright","deep_provider":"off"}` |
| 测试来源 | POST `/api/acquisition/probe` | `{"source":"playwright"}` |
| 发现官网 | POST `/api/acquisition/discover` | `{"query":"castors","country":"UK","city":"Hull","sources":["web"],"limit":5}` |
| 取回地图任务 | GET `/api/acquisition/maps/{job_id}?limit=10` | 只访问已有任务 |
| 试采 | POST `/api/acquisition/crawl` | `{"url":"https://example.org/","limit":1,"force":false}` |
| 验邮 | POST `/api/acquisition/verify` | `{"emails":["info@example.com"],"deep":false}` |

Python 直接调用无需启动 Web 服务。使用缓存或需要持久化配置的独立脚本应先确保 Studio 已初始化同一数据目录。不要在正在运行的正式实例上重复执行数据库恢复初始化。

运行隔离的适配器契约测试及可选本机浏览器测试时，付费请求由测试替身接收。浏览器测试使用临时数据目录，不占用工作台监听端口。

```powershell
$env:TRADERADAR_TEST_BROWSER = '1'
.\.venv\Scripts\python.exe -m pytest -q tests/test_acquisition.py
```

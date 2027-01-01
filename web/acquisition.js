(function () {
  const labels = {
    web: "公开网页", ddgs: "DDGS", searxng: "SearXNG", maps: "Google Maps",
    serper: "Serper", reacher: "Reacher", hunter: "Hunter", playwright: "本机浏览器",
    crawl4ai: "Crawl4AI", http: "HTTP", off: "关闭"
  };
  const sources = ["web", "ddgs", "searxng", "maps", "serper"];
  window.TradeAcquisition = {
    data() {
      return {
        tab: "search", tabs: [["search", "发现官网"], ["crawl", "网页试采"], ["verify", "邮箱检查"], ["config", "来源设置"]],
        labels, sources, cfg: null, activeProvider: "off", secret: {}, clearKeys: {}, tested: {}, busy: "", error: "",
        query: {query: "", country: "", city: "", limit: 10, sources: ["web"]},
        results: null, selected: [], mapId: "", scan: {url: "", limit: 3, force: false},
        bundle: null, address: "", deep: false, checks: null,
        endpoints: [["searxng","searxng_url"],["maps","maps_url"],["reacher","reacher_url"],["crawl4ai","crawl_url"]],
        secrets: [["serper","serper_key"],["hunter","hunter_key"],["crawl4ai","crawl_token"]]
      };
    },
    computed: {
      emails() { return [...new Set(this.address.toLowerCase().split(/[\s,，;；]+/).filter(Boolean))]; },
      foundEmails() { return [...new Set((this.bundle?.pages || []).flatMap(p => (p.emails || "").split(/,\s*/)).filter(Boolean))]; },
      paid() { return this.query.sources.includes("serper"); },
      deepAvailable() { return this.cfg && this.activeProvider !== "off" && (this.activeProvider !== "hunter" || this.cfg.credentials.hunter_key); }
    },
    methods: {
      async run(name, fn) {
        if (this.busy) return;
        this.error = ""; this.busy = name;
        try { await fn(); }
        catch (e) { this.error = e.message || "本机服务未返回结果"; }
        finally { this.busy = ""; }
      },
      async load() {
        await this.run("load", async () => {
          this.cfg = await api("acquisition/settings");
          this.activeProvider = this.cfg.deep_provider;
          this.query.sources = [...this.cfg.defaults];
        });
      },
      change(tab) { this.tab = tab; this.error = ""; },
      probe(source) {
        this.run("probe-" + source, async () => {
          this.tested[source] = await api("acquisition/probe", {source});
        });
      },
      save() {
        this.run("save", async () => {
          const { credentials, ...body } = this.cfg;
          for (const [, key] of this.secrets) {
            if (credentials[key] === "env") continue;
            if (this.clearKeys[key]) body[key] = "";
            else if (this.secret[key]?.trim()) body[key] = this.secret[key].trim();
          }
          this.cfg = await api("acquisition/settings", body, "PUT");
          this.activeProvider = this.cfg.deep_provider;
          this.secret = {}; this.clearKeys = {}; this.tested = {};
          this.query.sources = [...this.cfg.defaults]; this.deep = false;
          this.$root.notify("已保存来源和验证设置");
        });
      },
      discover() {
        this.run("search", async () => {
          this.results = null; this.selected = []; this.mapId = "";
          const request = { ...this.query, sources: [...this.query.sources] };
          this.query.sources = request.sources.filter(s => s !== "serper");
          const res = await api("acquisition/discover", request);
          res.market = [request.city, request.country].filter(Boolean).join(" ").slice(0, 120);
          this.results = res; this.selected = res.hits.map(r => r.url);
          this.mapId = res.sources.find(s => s.job_id)?.job_id || "";
        });
      },
      pollMaps() {
        this.run("maps", async () => {
          const res = await api("acquisition/maps/" + encodeURIComponent(this.mapId.trim()) + "?limit=" + this.query.limit);
          if (!this.results) this.results = {...res, hits: [], filtered: [], sources: []};
          const old = this.results;
          old.sources = [...old.sources.filter(s => s.source !== "maps"), ...res.sources];
          if (res.sources[0].status !== "ok") return;
          for (const hit of res.hits) {
            const match = old.hits.find(h => h.domain === hit.domain);
            if (match) {
              if (!match.sources.includes("maps")) match.sources.push("maps");
              match.references.push(...hit.references);
            } else {
              old.hits.push(hit); this.selected.push(hit.url);
            }
          }
          old.filtered = [...old.filtered.filter(s => s.source !== "maps"), ...res.filtered];
          this.mapId = "";
        });
      },
      trial(url) {
        if (url) { this.scan.url = url; this.change("crawl"); }
        this.run("crawl", async () => {
          this.bundle = null;
          this.bundle = await api("acquisition/crawl", this.scan);
        });
      },
      checkCollected() {
        this.address = this.foundEmails.join("\n"); this.deep = false;
        this.checks = null; this.change("verify");
      },
      verify() {
        this.run("verify", async () => {
          this.checks = null;
          const request = {emails: this.emails, deep: this.deep && !!this.deepAvailable, expected_provider: this.activeProvider};
          this.deep = false;
          this.checks = await api("acquisition/verify", request);
        });
      },
      study(urls, goal) {
        this.run("study", async () => {
          const hits = (this.results?.hits || []).filter(hit => urls.includes(hit.url));
          const market = hits.length ? this.results.market || "" : "";
          const channels = [...new Set(hits.flatMap(hit => hit.sources))].map(s => labels[s]);
          const kind = channels.length ? "官网发现 · " + channels.join("、") : "网站试采";
          const study = await api("studies", {urls, goal: goal.slice(0, 2000), market, kind, depth: 4, ai: false});
          this.$root.go("study", study.id, false);
          await this.$root.refresh();
        });
      }
    },
    mounted() { this.load(); },
    template: `
      <section class="tr-acq">
        <div class="headline"><div><h1>发现与采集</h1><p>先筛选企业官网，再把选中的网址加入研究。试采与验邮不会新建客户。</p></div></div>
        <nav class="tabs" aria-label="采集工具">
          <button v-for="[id, label] in tabs" :key="id" :class="{current: tab === id}" :aria-current="tab === id ? 'page' : null" @click="change(id)" :disabled="!!busy">{{label}}</button>
        </nav>
        <div class="ac-notice" role="alert" v-if="error">{{error}} <button v-if="!cfg" class="link" @click="load">重试</button></div>
        <p v-if="!cfg && !error">正在读取本机设置…</p>
        <template v-if="cfg">
          <section v-if="tab==='search'">
            <form class="ac-panel" @submit.prevent="discover">
              <div class="ac-grid">
                <label>行业或关键词<input v-model.trim="query.query" required maxlength="260" placeholder="例如 industrial castor wheels"></label>
                <label>国家或地区<input v-model.trim="query.country" maxlength="90" placeholder="如 United Kingdom"></label>
                <label>城市<input v-model.trim="query.city" maxlength="90" placeholder="如 Birmingham"></label>
                <label>官网上限<input type="number" v-model.number="query.limit" required min="1" max="50"></label>
              </div>
              <div class="ac-row ac-sources">
                <label v-for="s in sources" :key="s" class="ac-check">
                  <input type="checkbox" :value="s" v-model="query.sources" :disabled="s==='serper' && !cfg.credentials.serper_key">
                  {{labels[s]}}<small v-if="s==='serper'">{{cfg.credentials.serper_key?'计费':'未配置'}}</small>
                </label>
              </div>
              <div class="ac-row ac-between">
                <p v-if="paid" class="ac-warn">将提交一次 Serper 搜索，按服务商账户计费。</p>
                <small v-else>国家和城市会加入检索词，结果所在地仍需核实。</small>
                <button class="primary" :disabled="!!busy || !query.sources.length || !query.query">{{busy==='search'?'正在检索…':paid?'搜索并使用 Serper':'搜索官网'}}</button>
              </div>
            </form>
            <div class="ac-row ac-services" v-if="results">
              <span v-for="s in results.sources" :key="s.source" :class="{'ac-warn':s.status!=='ok'}">
                {{labels[s.source]}} · {{s.message || (s.count + ' 条')}} <small>{{(s.latency_ms/1000).toFixed(1)}} 秒</small>
              </span>
            </div>
            <details v-if="query.sources.includes('maps') || mapId" class="ac-map" :open="!!mapId">
              <summary>取回已有地图任务</summary>
              <div class="ac-row"><label class="grow">本机地图任务号<input v-model.trim="mapId" placeholder="粘贴任务号，不会重复提交"></label><button class="secondary" :disabled="!mapId || !!busy" @click="pollMaps">取回结果</button></div>
            </details>
            <section v-if="results" aria-live="polite">
              <div class="ac-row ac-between ac-top">
                <h2>候选官网 <small>{{results.hits.length}} 家 · 已选 {{selected.length}} 家</small></h2>
                <button class="primary" v-if="results.hits.length" :disabled="!selected.length || !!busy || $root.demo" @click="study(selected, results.query || '地图来源企业研究')">为选中企业新建研究</button>
              </div>
              <p v-if="$root.demo">请切换到正式空间后新建研究。</p>
              <div v-if="results.hits.length" class="tablebox">
                <table><thead><tr><th><input type="checkbox" aria-label="全选官网" :checked="selected.length===results.hits.length" @change="selected=$event.target.checked?results.hits.map(h=>h.url):[]"></th><th>企业网站与搜索摘录</th><th>来源</th><th></th></tr></thead>
                  <tbody><tr v-for="h in results.hits" :key="h.domain">
                    <td><input type="checkbox" :value="h.url" v-model="selected" :aria-label="'选择 '+h.domain"></td>
                    <td><a :href="h.url" target="_blank" rel="noreferrer">{{h.title}} ↗</a><small>{{h.domain}}</small><p class="ac-snippet">{{h.snippet}}</p></td>
                    <td><small v-for="s in h.sources" :key="s">{{labels[s]}}</small></td>
                    <td><button class="link" @click="trial(h.url)" :disabled="!!busy">试采</button></td>
                  </tr></tbody>
                </table>
              </div>
              <p v-else>暂无独立官网。可以更换本地语言关键词、补充城市，或检查上方来源状态。</p>
              <details v-if="results.filtered.length" class="ac-panel ac-top">
                <summary>已分流 {{results.filtered.length}} 条平台或无官网结果</summary>
                <div class="ac-item" v-for="(h,i) in results.filtered" :key="i">
                  <small>{{labels[h.source]}} · {{h.reason}}</small><a v-if="h.url" :href="h.url" target="_blank" rel="noreferrer">{{h.title || h.url}} ↗</a><span v-else>{{h.title || h.snippet}}</span>
                </div>
              </details>
            </section>
            <div v-else-if="!busy" class="ac-tip"><strong>第一次使用</strong><p>可直接搜索公开网页。DDGS 提供另一组搜索结果。本机地图与 SearXNG 需要先启动相应容器。</p><button class="link" @click="change('config')">查看和测试来源 →</button></div>
          </section>

          <section v-if="tab==='crawl'">
            <form class="ac-panel" @submit.prevent="trial()">
              <div class="ac-row"><label class="grow">企业官网或公开 PDF<input v-model.trim="scan.url" required maxlength="2048" placeholder="https://www.example.com"></label>
                <label>采集范围<select v-model.number="scan.limit"><option v-for="n in [1,2,3,4,5]" :value="n">{{n===1?'仅当前页':'最多 '+n+' 页'}}</option></select></label>
              </div>
              <div class="ac-row ac-between ac-top"><label class="ac-check"><input type="checkbox" v-model="scan.force">跳过七天缓存，重新抓取</label>
                <button class="primary" :disabled="!!busy || !scan.url">{{busy==='crawl'?'正在采集…':'开始试采'}}</button>
              </div>
              <small class="ac-sub">优先访问联系方式、经销商名单、规格书和公司信息。遇到登录或验证要求会停止。</small>
            </form>
            <template v-if="bundle">
              <div class="ac-row ac-between ac-top"><h2>已读取 {{bundle.pages.length}} 页</h2>
                <div class="ac-row"><button v-if="foundEmails.length" class="secondary" @click="checkCollected">检查 {{foundEmails.length}} 个邮箱</button>
                  <button v-if="bundle.pages.length" class="primary" :disabled="!!busy || $root.demo" @click="study([bundle.url], bundle.pages[0].name || bundle.pages[0].title || bundle.url)">新建网站研究</button></div>
              </div>
              <p v-for="e in bundle.errors" class="ac-notice" :key="e.url">{{e.url}} · {{e.message}}</p>
              <article v-for="(p,i) in bundle.pages" :key="i" class="ac-panel ac-top">
                <small>{{labels[p.provider] || p.provider}} · {{p.cached?'缓存命中':'刚刚抓取'}} · {{new Date(p.fetched_at).toLocaleString()}}</small>
                <h3>{{p.name || p.title || p.url}}</h3>
                <a :href="p.url" target="_blank" rel="noreferrer">{{p.url}} ↗</a>
                <div class="ac-facts"><span v-if="p.emails">邮箱　{{p.emails}}</span><span v-if="p.phones">电话　{{p.phones}}</span><span v-if="p.models">型号候选　{{p.models}}</span></div>
                <details v-if="p.contacts?.length"><summary>公开联系人与提取位置</summary>
                  <p v-for="(c,j) in p.contacts" :key="j">{{[c.name,c.role,c.email||c.phone,c.source].filter(Boolean).join(' · ')}}</p>
                </details>
                <details :open="i===0"><summary>原文摘录</summary><div class="ac-quote">{{p.quote || '未提取到可读文字'}}</div></details>
                <details v-if="p.link_details?.length"><summary>优先内页 · {{p.link_details.length}}</summary>
                  <p v-for="l in p.link_details" :key="l.url">{{l.kind}}　<a :href="l.url" target="_blank" rel="noreferrer">{{l.title || l.url}} ↗</a></p>
                </details>
              </article>
            </template>
          </section>

          <section v-if="tab==='verify'">
            <form class="ac-panel" @submit.prevent="verify">
              <label>邮箱地址<textarea v-model="address" rows="4" maxlength="25000" required placeholder="每行一个，或用逗号分隔。一次最多检查 100 个地址。"></textarea></label>
              <p class="ac-sub">默认只检查格式、MX 与 SPF。DNS 查询只使用域名，无法确认具体邮箱是否存在。</p>
              <div class="ac-row ac-between ac-top">
                <label class="ac-check" v-if="deepAvailable"><input type="checkbox" v-model="deep">使用 {{labels[activeProvider]}} 深度检查</label>
                <button type="button" class="link" v-else @click="change('config')">配置可选深度检查 →</button>
                <button class="primary" :disabled="!!busy || !emails.length || emails.length>(deep?20:100)">{{busy==='verify'?'正在检查…':deep && activeProvider==='hunter'?'确认使用 Hunter 额度':'检查邮箱'}} · {{emails.length}}</button>
              </div>
              <p v-if="deep" class="ac-warn ac-sub">{{activeProvider==='hunter'?'符合条件的完整地址将提交给 Hunter，可能消耗第三方额度。':'本机 Reacher 将对符合条件的地址尝试 SMTP 检查。'}} 每次最多 20 个，建议先筛选高价值客户。</p>
              <p v-if="emails.length>(deep?20:100)" class="ac-warn">已超过本次检查上限，请减少地址。</p>
            </form>
            <div class="ac-top" v-if="checks" aria-live="polite">
              <div class="ac-row ac-between"><h2>邮箱检查结果</h2><small>去重后 {{checks.length}} 个地址 · 未发送邮件</small></div>
              <article v-for="r in checks" :key="r.email" class="ac-item">
                <div class="ac-row ac-between"><b>{{r.email}}</b><span :class="['tag',r.code==='mx'?'done':'paused']">{{r.status}}</span></div>
                <p>{{[r.kind,r.department,r.provider].filter(Boolean).join(' · ')}}</p>
                <p v-if="r.deep">{{labels[r.deep.provider]}} · {{r.deep.message}}</p>
                <p class="ac-warn" v-if="r.risks.length">{{r.risks.join(' · ')}}</p>
                <details v-if="r.domain"><summary>DNS 记录</summary>
                  <p>MX　{{r.mx.join(' / ') || '未取得记录'}}</p><p>SPF　{{r.spf || '未取得记录'}}</p></details>
              </article>
            </div>
          </section>

          <form v-if="tab==='config'" @submit.prevent="save">
            <div class="ac-row ac-between"><div><h2>默认采集方式</h2><p class="ac-sub">新研究将使用已保存的免费来源。测试使用已保存的配置。</p></div>
              <button class="primary" :disabled="!!busy || !cfg.defaults.length">{{busy==='save'?'保存中…':'保存设置'}}</button>
            </div>
            <div class="ac-row ac-sources">
              <label v-for="s in sources.slice(0,4)" :key="s" class="ac-check"><input type="checkbox" :value="s" v-model="cfg.defaults">{{labels[s]}}</label>
            </div>
            <div class="ac-duo">
              <label>动态网页回退<select v-model="cfg.browser"><option value="playwright">独立浏览器 · Edge / Chrome</option><option value="crawl4ai">本机 Crawl4AI</option><option value="off">关闭 · 仅 HTTP</option></select></label>
              <label>可选深度验邮<select v-model="cfg.deep_provider"><option value="off">关闭 · 仅 DNS</option><option value="reacher">本机 Reacher</option><option value="hunter">Hunter · 使用自有额度</option></select></label>
            </div>
            <p class="ac-sub">保存服务不会发起计费请求。Serper 需在每次搜索时勾选，深度验邮需手动开启。</p>
            <div class="ac-row ac-top"><button v-for="s in ['web','ddgs','playwright']" type="button" class="secondary" :disabled="!!busy" @click="probe(s)">{{busy==='probe-'+s?'测试中…':'测试'+labels[s]}}</button></div>
            <template v-for="s in ['web','ddgs','playwright']"><small class="ac-sub" :class="{'ac-warn':!tested[s].ok}" v-if="tested[s]">{{labels[s]}} · {{tested[s].message}}</small></template>
            <h2 class="ac-heading">本机增强服务</h2>
            <p>容器只需按需启动。地址限 localhost、127.0.0.1 或 [::1]，并填写端口。</p>
            <div class="ac-duo">
              <div v-for="[s,key] in endpoints" :key="key" class="ac-item">
                <div class="ac-row"><label class="grow">{{labels[s]}}<input required type="url" v-model.trim="cfg[key]"></label>
                  <button type="button" class="secondary" :disabled="!!busy" @click="probe(s)">{{busy==='probe-'+s?'测试中…':'测试'}}</button>
                </div>
                <small v-if="tested[s]" class="ac-sub" :class="{'ac-warn':!tested[s].ok}">{{tested[s].message}}</small>
              </div>
            </div>
            <h2 class="ac-heading">密钥与本机令牌</h2>
            <p>界面填写的密钥保存在本机数据库。可改用环境变量，已保存的值不会回显。</p>
            <div class="ac-item" v-for="[s,key] in secrets" :key="key">
              <div class="ac-row">
                <label class="grow">{{labels[s]}} {{s==='crawl4ai'?'访问令牌':'API Key'}}
                  <input type="password" autocomplete="new-password" v-model="secret[key]" maxlength="512" :disabled="cfg.credentials[key]==='env' || clearKeys[key]" :placeholder="cfg.credentials[key]==='env'?'由环境变量提供':cfg.credentials[key]?'已配置，留空保留原值':'未配置'">
                </label>
                <label class="ac-check" v-if="cfg.credentials[key]==='saved'"><input type="checkbox" v-model="clearKeys[key]">清除</label>
                <button type="button" v-if="s!=='crawl4ai'" class="secondary" :disabled="!!busy" @click="probe(s)">检查配置</button>
              </div>
              <small v-if="s!=='crawl4ai' && tested[s]" class="ac-sub" :class="{'ac-warn':!tested[s].ok}">{{tested[s].message}}</small>
            </div>
            <div class="ac-row ac-between ac-top"><small>至少选择一个默认搜索来源。</small><button class="primary" :disabled="!!busy || !cfg.defaults.length">保存全部设置</button></div>
          </form>
        </template>
      </section>`
  };
})();

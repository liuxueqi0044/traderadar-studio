/* Loaded after Vue, before app.js. No separate bundler, service or credentials. */
(() => {
  const emptyStats = () => ({ states: {}, completed: 0, total: 0, reused: 0, cost: 0, spent: 0, budget: 0 });
  const plain = (x) => JSON.parse(JSON.stringify(x));
  const keyOf = (oid, key) => oid + "/" + key;
  const regular = ["evidence", "qualify", "contacts", "outreach"];
  window.TradeBatch = {
    name: "TradeBatch",
    props: { sid: { type: Number, required: true } },
    data() {
      return {
        board: null,
        all: {},
        connected: false,
        error: "",
        message: "",
        panel: "",
        busy: false,
        checked: [],
        state: "",
        tier: "",
        query: "",
        sort: "tier",
        page: 1,
        channelQuery: "",
        job: {},
        retrying: false,
        runRows: [],
        currentCol: {},
        columnKey: "",
        colForm: {},
        agentText: "",
        hook: "",
        approved: false,
        detail: null,
        editing: {},
        historyItem: null,
        evidenceQuery: "",
        languages: { zh: "中文", en: "英语", de: "德语", es: "西班牙语" },
        providers: { local: "本地规则", external: "外部 Agent", cloud: "云端 AI" },
        gates: {
          all: "所有企业",
          target: "仅目标企业",
          qualified: "仅 S/A 级目标",
          channel: "仅渠道",
          has_email: "已有邮箱",
        },
        fields: {
          keywords: "关键词检索",
          models: "提取型号",
          emails: "汇总邮箱",
          phones: "汇总电话",
          role: "判断角色",
        },
        icons: {
          fetch: "globe",
          evidence: "file-search",
          qualify: "target",
          contacts: "mail",
          outreach: "send-horizontal",
          custom: "sparkles",
        },
        states: {
          done: "已完成",
          pending: "等待依赖",
          running: "执行中",
          waiting: "等待 Agent",
          failed: "失败",
          skipped: "已跳过",
          stale: "待重算",
        },
        marks: {
          done: "circle-check",
          pending: "clock-3",
          running: "loader-circle",
          waiting: "bot",
          failed: "triangle-alert",
          skipped: "corner-down-right",
          stale: "history",
        },
        descriptions: {
          fetch: "读取企业官网及最多四个同域内页，追加有来源的证据。访问失败会单独记录。",
          evidence: "汇总当前企业原文、型号和联系方式，区分推测与反例。",
          qualify: "默认沿用今日机会 S/A/B/C 级，仅供筛选，不更改销售进度。渠道可继续调查。",
          contacts: "分析邮箱角色、MX、SPF 和邮件服务商。深度服务须单独启用。",
          outreach: "为有可引用原文的 S/A 级目标拟写邮件、WhatsApp 与背调卡，保存前复核锚点、数字和否定词。",
        },
      };
    },
    computed: {
      stats() {
        return this.board?.stats || emptyStats();
      },
      counts() {
        return this.stats.states;
      },
      active() {
        return (this.counts.running || 0) + (this.counts.pending || 0);
      },
      filtered() {
        if (!this.board) return [];
        const search = this.query.toLowerCase();
        const rows = this.board.rows.filter((r) => {
          const grade = this.at(r, "qualify");
          if (this.tier && (grade?.state !== "done" || ![grade.tier, grade.route].includes(this.tier)))
            return false;
          if (this.state && !this.board.columns.some((col) => this.at(r, col.key)?.state === this.state))
            return false;
          return (
            !search ||
            [
              r.name,
              r.country,
              r.domain,
              r.model,
              r.role,
              ...this.board.columns.map((c) => this.at(r, c.key)?.summary),
            ]
              .join(" ")
              .toLowerCase()
              .includes(search)
          );
        });
        const rank = (r) => {
          const q = this.at(r, "qualify");
          return q?.state === "done" ? ["S", "A", "B", "C"].indexOf(q.tier) : 5;
        };
        return rows.sort((a, b) =>
          this.sort === "name"
            ? a.name.localeCompare(b.name, "zh")
            : this.sort === "id"
              ? a.oid - b.oid
              : rank(a) - rank(b) || a.oid - b.oid,
        );
      },
      pages() {
        return Math.max(1, Math.ceil(this.filtered.length / 45));
      },
      pageRows() {
        const p = Math.min(this.page, this.pages);
        return this.filtered.slice((p - 1) * 45, p * 45);
      },
      scope() {
        return this.checked.length ? [...this.checked] : this.filtered.map((r) => r.oid);
      },
      allChecked() {
        return this.filtered.length > 0 && this.filtered.every((r) => this.checked.includes(r.oid));
      },
      panelTitle() {
        return {
          run: this.retrying ? "重试失败项" : "运行批处理",
          column: this.columnKey ? "编辑自定义列" : "新增自定义列",
          menu: this.currentCol.label,
          delete: "移除自定义列",
          cell: this.detail?.column.label,
          agent: "外部 Agent 交接",
          export: "导出与推送",
          cost: "费用与执行记录",
        }[this.panel];
      },
      value() {
        return this.detail?.cell?.value || {};
      },
      evidence() {
        const q = this.evidenceQuery.toLowerCase();
        return (this.detail?.evidence || []).filter((e) =>
          [e.quote, e.source, e.location, e.models].join(" ").toLowerCase().includes(q),
        );
      },
    },
    watch: {
      sid: {
        immediate: true,
        handler() {
          this.reset();
        },
      },
      query: "clearPage",
      state: "clearPage",
      tier: "clearPage",
      sort() {
        this.page = 1;
      },
      pages(n) {
        this.page = Math.min(this.page, n);
      },
    },
    beforeUnmount() {
      this._gone = true;
      this.disconnect();
    },
    methods: {
      reset() {
        this.disconnect();
        this.board = null;
        this.all = {};
        this.panel = "";
        this.error = "";
        this.clearFilter();
        this.clearPage();
        this.$refs.dialog?.close();
        if (this.sid) this.load();
      },
      clearPage() {
        this.page = 1;
        this.checked = [];
      },
      clearFilter() {
        this.state = "";
        this.tier = "";
        this.query = "";
      },
      checkAll(enabled) {
        this.checked = enabled ? this.filtered.map((r) => r.oid) : [];
      },
      at(row, key) {
        return this.all[keyOf(row.oid, key)];
      },
      summary(row, key) {
        const cell = this.at(row, key);
        if (!cell) return "未运行";
        if (key === "contacts" && cell.mail_providers?.length && ["done","stale"].includes(cell.state))
          return (cell.state === "stale" ? "待重算 · " + cell.reason + " · " : "") +
            cell.mail_providers.join(" / ") + " · " + cell.summary;
        return cell.state === "done"
          ? cell.summary
          : this.states[cell.state] + (cell.reason ? " · " + cell.reason : "");
      },
      money(n) {
        return Number(n || 0)
          .toFixed(6)
          .replace(/0{1,4}$/, "");
      },
      date(s) {
        return new Date(s.replace(" ", "T") + "Z").toLocaleString("zh-CN", {
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
        });
      },
      list(a) {
        return Array.isArray(a) ? a.join("、") || "未获取" : a || "未获取";
      },
      isWeb(s) {
        return /^https?:\/\/[^/\s]/i.test(s);
      },
      endpoint(suffix = "") {
        return "batch/" + this.sid + suffix;
      },
      dependencyNames(c) {
        return c.deps.map((k) => this.board.columns.find((x) => x.key === k)?.label || k).join("、") || "无";
      },
      disconnect() {
        this._source?.close();
        this._source = null;
        clearInterval(this._poll);
        clearTimeout(this._reconnect);
        this.connected = false;
      },
      async load() {
        const sid = this.sid;
        if (!sid || this._gone) return;
        const token = (this._revision = Symbol());
        this.disconnect();
        try {
          const b = await api(this.endpoint());
          if (token !== this._revision || sid !== this.sid || this._gone) return;
          const index = {};
          for (const x of b.cells) index[keyOf(x.oid, x.key)] = x;
          this.all = index;
          this.board = b;
          const ids = new Set(b.rows.map((r) => r.oid));
          this.checked = this.checked.filter((id) => ids.has(id));
          if (!this.panel) this.error = "";
          this.connect(sid);
        } catch (e) {
          if (this.sid === sid && !this._gone) this.error = e.message;
        }
      },
      async merge(data, sid) {
        if (this.sid !== sid || !this.board || this._gone) return;
        if (data.reset) {
          await this.load();
          return;
        }
        if (data.cursor <= this.board.cursor) return;
        for (const x of data.cells || []) this.all[keyOf(x.oid, x.key)] = x;
        this.board.cursor = data.cursor;
        if (data.stats) this.board.stats = data.stats;
      },
      connect(sid) {
        if (!window.EventSource) {
          this.fallback(sid);
          return;
        }
        const source = (this._source = Vue.markRaw(
          new EventSource("/api/" + this.endpoint("/events?since=" + this.board.cursor)),
        ));
        source.onopen = () => {
          if (source === this._source) this.connected = true;
        };
        source.addEventListener("delta", (event) => {
          if (source !== this._source) return;
          try {
            this.merge(JSON.parse(event.data), sid);
          } catch {
            this.load();
          }
        });
        source.onerror = () => {
          if (source === this._source) {
            this.connected = false;
            if (source.readyState === EventSource.CLOSED) this.fallback(sid);
          }
        };
      },
      fallback(sid) {
        this.disconnect();
        this._poll = setInterval(async () => {
          if (this._gone || this.sid !== sid || !this.board) return;
          try {
            const data = await api(this.endpoint("/delta?since=" + this.board.cursor));
            this.connected = true;
            await this.merge(data, sid);
          } catch {
            this.connected = false;
          }
        }, 1800);
      },
      async perform(fn) {
        if (this.busy) return;
        this.busy = true;
        this.error = "";
        this.message = "";
        try {
          await fn();
        } catch (e) {
          this.error = e.message || "操作未完成";
        } finally {
          this.busy = false;
        }
      },
      show(panel) {
        this.panel = panel;
        this.error = "";
        this.message = "";
        if (panel === "export") {
          this.hook = "";
          this.approved = false;
        }
        if (panel === "agent") this.agentText = "";
        this.$nextTick(() => {
          const d = this.$refs.dialog;
          if (!d) return;
          if (!d.open) d.showModal();
          d.scrollTop = 0;
        });
      },
      dismiss() {
        this.panel = "";
        this.error = "";
        this.message = "";
        this.hook = "";
        this.approved = false;
      },
      close() {
        this.$refs.dialog?.close();
        this.dismiss();
      },
      openLead(id) {
        this.close();
        this.$root.openLead(id);
      },
      columnMenu(col) {
        this.currentCol = col;
        this.show("menu");
      },
      editColumn(col) {
        this.columnKey = col?.key || "";
        this.colForm = col
          ? { label: col.label, prompt: col.prompt, field: col.field, gate: col.gate, deps: [...col.deps] }
          : { label: "", prompt: "", deps: ["evidence"], field: "keywords", gate: "all" };
        this.show("column");
      },
      saveColumn() {
        this.perform(async () => {
          const key = this.columnKey;
          const col = await api(
            this.endpoint("/columns" + (key ? "/" + key : "")),
            this.colForm,
            key ? "PUT" : "POST",
          );
          this.close();
          await this.load();
          this.$root.notify(key ? "已更新列，历史结果可复核" : "已添加「" + col.label + "」，点击列名运行");
          this.$nextTick(() => {
            const el = this.$el.querySelector(".bt-table");
            if (el && !key) el.scrollLeft = el.scrollWidth;
          });
        });
      },
      removeColumn() {
        this.perform(async () => {
          await api(this.endpoint("/columns/" + this.columnKey), undefined, "DELETE");
          this.close();
          await this.load();
        });
      },
      showRun(key = null, oid = null, retry = false) {
        this.runRows = oid ? [oid] : this.scope;
        this.retrying = retry;
        const prev = oid ? this.all[keyOf(oid, key)] : null;
        this.job = {
          columns: retry ? [] : key ? [key] : [...regular],
          mode: "local",
          language: prev?.language || this._lastLang || "en",
          force: !!prev,
          deep: false,
        };
        this.show("run");
      },
      run() {
        this.perform(async () => {
          const params = { ...this.job, ids: this.runRows };
          const result = await api(this.endpoint(this.retrying ? "/retry" : "/run"), params);
          this._lastLang = this.job.language;
          this.close();
          await this.load();
          this.$root.notify(
            "已安排 " +
              result.scheduled +
              " 格，复用 " +
              result.reused +
              " 格" +
              (this.stats.paused ? "。当前处于暂停状态" : ""),
          );
        });
      },
      updateControl(body) {
        this.perform(async () => {
          this.board.stats = await api(this.endpoint("/control"), body);
        });
      },
      async openCell(id, key) {
        try {
          const detail = await api(this.endpoint("/cells/" + id + "/" + key));
          this.detail = detail;
          this.historyItem = null;
          this.evidenceQuery = "";
          this.editing = plain(detail.cell?.value || {});
          this.channelQuery = "";
          this.show("cell");
        } catch (e) {
          this.error = e.message;
        }
      },
      startChannel() {
        const { row } = this.detail;
        this.channelQuery = (
          (row.domain || row.name) +
          " " +
          (this.value.role === "竞品"
            ? "distributors dealers"
            : this.value.role === "货代"
              ? "clients partners"
              : "members companies")
        ).slice(0, 260);
      },
      channelResearch() {
        this.perform(async () => {
          const { row } = this.detail;
          const child = await api("studies", {
            parent_id: this.sid,
            goal: ("从 " + row.name + " 发现相关渠道").slice(0, 2000),
            kind: "批处理渠道",
            hypothesis: this.value.next,
            query: this.channelQuery,
            ai: false,
          });
          this.close();
          await this.$root.refresh();
          this.$root.go("study", child.id);
        });
      },
      saveCell() {
        this.perform(async () => {
          const { row, column, cell } = this.detail;
          this.detail = await api(
            this.endpoint("/cells/" + row.oid + "/" + column.key),
            { version: cell.version, result: this.editing },
            "PUT",
          );
          this.editing = plain(this.detail.cell.value);
          this.message = "已校验并保存新版本";
          await this.load();
        });
      },
      async readHistory(id) {
        this.historyItem = await api(this.endpoint("/history/" + id));
      },
      copy(t) {
        this.perform(async () => {
          await navigator.clipboard.writeText(t);
          this.message = "已复制";
        });
      },
      saveFile(blob, name) {
        const url = URL.createObjectURL(blob),
          a = document.createElement("a");
        a.href = url;
        a.download = name;
        document.body.append(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
      },
      exportAgent() {
        this.perform(async () => {
          const handoff = await api(this.endpoint("/external/export"), { ids: this.scope, limit: 500 });
          if (!handoff.count) {
            this.message = "当前范围没有就绪任务，请检查筛选或等待上游完成";
            return;
          }
          this.saveFile(
            new Blob([JSON.stringify(handoff, null, 2)], { type: "application/json" }),
            "Agent-" + this.sid + ".json",
          );
          this.message = "已导出 " + handoff.count + " 格，写回凭据有效期为 24 小时";
        });
      },
      async readAgent(e) {
        const file = e.target.files[0];
        if (file) this.agentText = await file.text();
      },
      importAgent() {
        this.perform(async () => {
          let data;
          try {
            data = JSON.parse(this.agentText);
          } catch {
            throw new Error("文件不是有效的 JSON");
          }
          const result = await api(this.endpoint("/external/import"), data.writeback || data);
          this.message =
            "已接收 " +
            result.items.length +
            " 格，含 " +
            result.items.filter((x) => x.duplicate).length +
            " 条重复回执";
          this.agentText = "";
          await this.load();
        });
      },
      download(format) {
        this.perform(async () => {
          const r = await fetch("/api/" + this.endpoint("/export?format=" + format), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: this.scope }),
          });
          if (!r.ok) throw new Error("导出未完成，请刷新工作表");
          this.saveFile(await r.blob(), "TradeRadar-" + this.sid + "." + format);
          this.message = "已导出 " + this.scope.length + " 家企业";
        });
      },
      push() {
        this.perform(async () => {
          const result = await api(this.endpoint("/webhook"), {
            ids: this.scope,
            url: this.hook,
            confirm: this.approved,
          });
          this.message = "目标已接收 " + result.count + " 家企业 · HTTP " + result.status;
          this.hook = "";
          this.approved = false;
        });
      },
    },
    template: String.raw`
<section class="tr-batch" aria-label="批处理工作台">
  <p v-if="!sid" class="bt-empty">请先选择一项研究。</p>
  <div class="bt-empty" v-else-if="!board"><p>{{error||'正在读取工作表…'}}</p><button v-if="error" class="secondary" @click="load">重试</button></div>
  <template v-else>
    <div class="bt-head">
      <div class="bt-group">
        <div class="bt-live" :class="{idle:!active,paused:stats.paused}"><span></span>{{stats.paused?'已暂停':active?'处理中':counts.waiting?'等待 Agent':stats.total?'处理结束':'待运行'}}</div>
        <progress :value="stats.completed" :max="stats.total||1" aria-label="单元格处理进度"></progress>
        <span class="bt-counter">{{stats.completed}} / {{stats.total}} 格</span>
        <button v-if="active||stats.paused" class="bt-text" @click="updateControl({paused:!stats.paused})"><i-c :n="stats.paused?'play':'pause'"></i-c>{{stats.paused?'恢复':'暂停'}}</button>
      </div>
      <div class="bt-group bt-billing">
        <button @click="show('cost')"><i-c n="wallet"></i-c>本表 ¥{{money(stats.cost)}}<span class="bt-dim">· 已复用 {{stats.reused}} 格</span><i-c n="chevron-right"></i-c></button>
        <span :class="{ 'bt-warn':!connected }">{{connected?'实时同步':'重连中'}}</span>
        <button class="icon" aria-label="刷新批处理表格" @click="load"><i-c n="refresh-cw"></i-c></button>
      </div>
    </div>
    <div class="bt-actions">
      <div class="bt-group">
        <button class="primary" @click="showRun()" :disabled="busy||!scope.length"><i-c n="play"></i-c>{{checked.length?'运行所选 '+checked.length+' 家':filtered.length!==board.rows.length?'运行筛选结果':'运行全表'}}</button>
        <button class="secondary" @click="editColumn()"><i-c n="plus"></i-c>新增列</button>
        <button v-if="counts.failed" class="secondary bt-warn" @click="showRun(null,null,true)" :disabled="!scope.length"><i-c n="rotate-cw"></i-c>重试失败项</button>
      </div>
      <div class="bt-group">
        <button class="secondary" @click="show('agent')"><i-c n="bot"></i-c>外部 Agent<span v-if="counts.waiting" class="bt-badge">{{counts.waiting}}</span></button>
        <button class="secondary" @click="show('export')" :disabled="!scope.length"><i-c n="download"></i-c>导出</button>
      </div>
    </div>
    <div class="bt-filters">
      <label class="bt-find"><i-c n="search"></i-c><input type="search" aria-label="查找批处理企业或结果" placeholder="搜索企业、型号或结果" v-model.trim="query"></label>
      <select aria-label="筛选研判级别" v-model="tier"><option value="">全部筛选等级</option><option v-for="t in ['S','A','B','C']" :key="t" :value="t">{{t}} 级</option><option value="渠道">仅渠道</option><option value="目标">仅目标</option></select>
      <select aria-label="筛选执行状态" v-model="state"><option value="">所有状态</option><option v-for="(title,code) in states" :key="code" :value="code">{{title}} {{counts[code]||0}}</option></select>
      <select aria-label="行排序" v-model="sort"><option value="tier">优先级排序</option><option value="name">企业名称</option><option value="id">导入顺序</option></select>
      <span class="grow"></span>
      <button v-if="checked.length" class="bt-text" @click="checked=[]">取消选择 {{checked.length}} 家</button>
      <small v-else>{{filtered.length}} 家企业 · {{board.columns.length}} 列</small>
    </div>
    <div v-if="board.rows.length&&!stats.total" class="bt-tip"><i-c n="lightbulb"></i-c><span>首次可直接运行本地研判。筛选等级沿用今日机会，只有通过证据核对的 S/A 级目标才会生成草稿。</span></div>
    <div v-if="!filtered.length" class="bt-empty"><i-c n="inbox"></i-c><h3>{{board.rows.length?'当前筛选没有匹配项':'这项研究还没有企业'}}</h3>
      <button v-if="board.rows.length" class="bt-text" @click="clearFilter">清除筛选</button>
      <p v-else>先在研究中导入企业表或补充线索，工作表会同步更新。</p>
    </div>
    <div v-else class="bt-table" role="region" aria-label="按企业执行的批处理表" tabindex="0">
      <table>
        <caption class="sr">批处理表，点击列名可运行该列，点击单元格查看证据、结果与记录</caption>
        <thead><tr>
          <th scope="col" class="bt-fixed"><div class="bt-company-head"><input type="checkbox" aria-label="全选当前筛选结果" :checked="allChecked" :indeterminate.prop="!!checked.length&&!allChecked" @change="checkAll($event.target.checked)">企业 / 官网</div></th>
          <th scope="col" v-for="col of board.columns" :key="col.key">
            <div class="bt-colhead"><button class="bt-heading" @click="showRun(col.key)" :aria-label="'运行列 '+col.label"><i-c :n="icons[col.kind]"></i-c><span>{{col.label}}</span></button>
            <button class="bt-mini" :aria-label="'设置列 '+col.label" @click="columnMenu(col)"><i-c n="chevron-down"></i-c></button></div>
          </th>
        </tr></thead>
        <tbody><tr v-for="row of pageRows" :key="row.oid" :class="{'bt-selected':checked.includes(row.oid)}">
          <th scope="row" class="bt-fixed"><div class="bt-company">
            <input type="checkbox" v-model="checked" :value="row.oid" :aria-label="'选择 '+row.name">
            <button @click="openLead(row.oid)"><b>{{row.name}}</b><small>{{row.domain||row.country||row.model||'待补官网'}}</small></button>
          </div></th>
          <td v-for="col in board.columns" :key="col.key">
            <button class="bt-cell" :class="'is-'+(at(row,col.key)?.state||'blank')" @click="openCell(row.oid,col.key)" :aria-label="row.name+' '+col.label+' '+summary(row,col.key)">
              <template v-if="col.key==='contacts' && at(row,col.key)?.mail_providers?.length && ['done','stale'].includes(at(row,col.key).state)">
                <i-c :n="marks[at(row,col.key).state]"></i-c>
                <span class="bt-mail" :title="summary(row,col.key)">
                  <b>{{at(row,col.key).mail_providers.map(x=>x.replace(' / Outlook','').replace(' / Gmail','')).join(' · ')}}</b>
                  <small>{{at(row,col.key).state==='stale'?'旧结果 · 待重算':at(row,col.key).summary.replace(' 个邮箱 · 已配置 MX，邮箱未核实',' 个 · 邮箱未核实')}}</small>
                </span>
              </template>
              <template v-else-if="at(row,col.key)?.state==='done'">
                <span v-if="col.key==='qualify'" class="bt-grade" :class="'tier-'+at(row,col.key).tier">{{at(row,col.key).tier}}</span>
                <i-c v-else :n="at(row,col.key).edited?'pencil':'circle-check'"></i-c>
                <span class="bt-result" :title="at(row,col.key).adjustment_reason||''">{{col.key==='qualify'?at(row,col.key).summary.replace(/^[SABC] · /,''):at(row,col.key).summary}}</span>
              </template>
              <template v-else-if="at(row,col.key)"><i-c :n="marks[at(row,col.key).state]"></i-c><span class="bt-result">{{summary(row,col.key)}}</span></template>
              <template v-else><i-c n="circle-plus"></i-c>{{col.key==='fetch'?'按需补采':'未运行'}}</template>
            </button>
          </td>
        </tr></tbody>
      </table>
    </div>
    <div class="bt-foot"><span>{{counts.done||0}} 完成　{{counts.skipped||0}} 跳过　{{counts.failed||0}} 失败　{{counts.stale||0}} 待重算</span>
      <div class="bt-group" v-if="pages>1"><button class="bt-text" :disabled="page===1" @click="page--">上一页</button>{{page}} / {{pages}}<button class="bt-text" :disabled="page===pages" @click="page++">下一页</button></div>
    </div>
    <p v-if="error&&!panel" class="bt-error" role="alert">{{error}}</p>
  </template>
  <dialog ref="dialog" :class="{'bt-drawer':panel==='cell'}" aria-labelledby="bt-title" @close="dismiss">
    <header class="bt-dialog-header"><h1 id="bt-title">{{panelTitle}}</h1><form method="dialog"><button class="icon" aria-label="关闭批处理对话框"><i-c n="x"></i-c></button></form></header>
    <div v-if="board" class="bt-body">
      <form v-if="panel==='run'" class="bt-stack" @submit.prevent="run">
        <div class="bt-callout"><b>{{runRows.length}} 家企业</b><span> · {{retrying?'只重试当前范围内失败的步骤':'自动补齐依赖，已完成且未变化的结果会直接复用'}}</span></div>
        <fieldset v-if="!retrying"><legend>执行列</legend>
          <div class="bt-picks"><label class="bt-check" v-for="col in board.columns" :key="col.key"><input type="checkbox" v-model="job.columns" :value="col.key" :disabled="board.demo&&col.key==='fetch'">{{col.label}}</label></div>
        </fieldset>
        <div class="bt-pair"><label>执行方式<select v-model="job.mode" aria-label="执行方式"><option value="local">本地规则</option><option value="cloud" :disabled="board.demo">云端 AI · 共享预算</option><option value="external">外部 Agent</option></select></label>
        <label>外联语言<select v-model="job.language" aria-label="外联语言"><option v-for="(title,key) in languages" :value="key">{{title}}</option></select></label></div>
        <p class="bt-help" v-if="job.mode==='cloud'">选中的研判、外联与自定义列会向配置的模型发送资料摘录并计费。共享预算剩余约 ¥{{money(Math.max(0,stats.budget-stats.spent))}}。</p>
        <p class="bt-help" v-else-if="job.mode==='external'">本地处理依赖项，完成后从「外部 Agent」导出就绪任务。在写回前，后续列会等待。</p>
        <p class="bt-help" v-else>本地规则不调用云端 AI。官网采集与 DNS 诊断会联网，未满足外联条件的企业将显示跳过原因。</p>
        <label v-if="!board.demo&&(retrying||job.columns.includes('contacts'))" class="bt-check"><input type="checkbox" v-model="job.deep">仅对 S/A 级启用已配置的深度验邮，第三方可能计费</label>
        <label v-if="!retrying" class="bt-check"><input type="checkbox" v-model="job.force">强制重算所选列，替换人工编辑并保留历史</label>
        <footer><button class="secondary" type="button" @click="close">取消</button><button class="primary" :disabled="busy||(!retrying&&!job.columns.length)">{{job.mode==='cloud'?'提交云端运行':job.mode==='external'?'准备外部任务':retrying?'重试失败项':'开始处理'}}</button></footer>
      </form>
      <form v-if="panel==='column'" class="bt-stack" @submit.prevent="saveColumn">
        <label>列名称<input autofocus v-model.trim="colForm.label" required maxlength="36" placeholder="例如，备件服务能力"></label>
        <div class="bt-pair"><label>本地处理方式<select aria-label="本地处理方式" v-model="colForm.field"><option v-for="(label,key) in fields" :value="key">{{label}}</option></select></label>
        <label>执行条件<select aria-label="执行条件" v-model="colForm.gate"><option v-for="(label,key) in gates" :value="key">{{label}}</option></select></label></div>
        <label>任务说明或关键词<textarea rows="4" v-model.trim="colForm.prompt" maxlength="1800" :required="colForm.field==='keywords'" placeholder="本地检索用逗号分隔关键词。选用 AI 或 Agent 时，在这里写明希望核实的问题。"></textarea></label>
        <fieldset><legend>依赖列</legend><div class="bt-picks"><label class="bt-check" v-for="item in board.columns.filter(c=>c.key!==columnKey)" :key="item.key"><input type="checkbox" v-model="colForm.deps" :value="item.key" :disabled="board.demo&&item.key==='fetch'">{{item.label}}</label></div></fieldset>
        <small>执行条件需要的列会自动补齐。修改定义后，依赖此列的结果会提示重算。</small>
        <footer><button type="button" v-if="columnKey" class="bt-danger" @click="show('delete')">移除此列</button><span class="grow"></span><button type="button" class="secondary" @click="close">取消</button><button class="primary" :disabled="busy">{{columnKey?'保存列':'创建列'}}</button></footer>
      </form>
      <div v-if="panel==='delete'" class="bt-stack"><p>确认从本研究移除「{{colForm.label}}」及该列当前结果？企业和来源证据会保留。</p>
        <footer><button autofocus class="secondary" @click="close">取消</button><button class="bt-danger" @click="removeColumn">确认移除</button></footer></div>
      <div v-if="panel==='menu'" class="bt-stack">
        <p>{{descriptions[currentCol.kind]||currentCol.prompt||fields[currentCol.field]}}</p>
        <dl class="bt-kv"><dt>上游依赖</dt><dd>{{dependencyNames(currentCol)}}</dd><dt>执行条件</dt><dd>{{gates[currentCol.gate]}}</dd></dl>
        <footer><button v-if="currentCol.kind==='custom'" class="secondary" @click="editColumn(currentCol)">编辑列</button><button class="primary" @click="showRun(currentCol.key)" :disabled="!scope.length">运行此列</button></footer>
      </div>
      <div v-if="panel==='cost'" class="bt-stack">
        <dl class="bt-kv"><dt>本表模型费用</dt><dd>¥{{money(stats.cost)}}</dd><dt>研究共享额度</dt><dd>已用或预留 ¥{{money(stats.spent)}} / ¥{{money(stats.budget)}}</dd>
        <dt>复用已有结果</dt><dd>{{stats.reused}} 次</dd><dt>条件拦截</dt><dd>{{stats.gated}} 次，其中 {{stats.cloud_avoided}} 次未下发云端</dd></dl>
        <p>按模型回执和配置单价累计。复用和跳过按实际次数统计，未调用模型就没有对应的真实 token 数。第三方深度验邮费用另计。</p>
        <label>同时处理的单元格<select aria-label="并发单元格" :value="stats.workers" @change="updateControl({workers:Number($event.target.value)})"><option v-for="n in 4" :value="n">{{n}} 格</option></select></label>
      </div>
      <div v-if="panel==='agent'" class="bt-stack">
        <div class="bt-callout">当前有 {{counts.waiting||0}} 个单元格等待写回。先运行外部 Agent 模式，再导出任务。每次最多导出 500 格。</div>
        <button class="secondary" :disabled="busy||!counts.waiting||!scope.length" @click="exportAgent"><i-c n="download"></i-c>导出就绪任务及写回模板</button>
        <p>交给外部 Agent 填写 writeback.items 中的 result。返回的 JSON 可直接上传。旧版本或过期凭据会被拒绝，原样重放不会重复写入。</p>
        <label>选择结果 JSON<input type="file" accept=".json,application/json" @change="readAgent"></label>
        <label>或粘贴写回内容<textarea rows="5" v-model="agentText" placeholder='{"items":[...]}'></textarea></label>
        <footer><button class="primary" :disabled="busy||!agentText.trim()" @click="importAgent">校验并写回</button></footer>
      </div>
      <div v-if="panel==='export'" class="bt-stack">
        <p>导出当前{{checked.length?'所选':'筛选范围内'}} {{scope.length}} 家企业，包括相关证据及有效结果。</p>
        <button class="secondary" @click="download('xlsx')" :disabled="busy"><i-c n="file-spreadsheet"></i-c>Excel · 企业研判、外联与背调、证据索引</button>
        <button class="secondary" @click="download('json')" :disabled="busy"><i-c n="files"></i-c>CRM JSON · 结构化结果和反馈</button>
        <details v-if="!board.demo" class="bt-stack"><summary>按需推送至 Webhook</summary>
          <div class="bt-stack"><p>仅向你填写的公网 HTTPS 地址立即发送一次 CRM 数据。含联系资料、证据及客户反馈，地址不会保存。</p>
          <label>目标地址<input v-model.trim="hook" @input="approved=false" type="url" placeholder="https://…"></label>
          <label class="bt-check"><input type="checkbox" v-model="approved">我确认目标地址和 {{scope.length}} 家企业的数据范围</label>
          <button class="primary" :disabled="busy||!approved||!hook" @click="push">推送当前数据</button></div>
        </details>
      </div>
      <div v-if="panel==='cell'&&detail" class="bt-stack">
        <div class="bt-rowtitle"><button class="bt-text" @click="openLead(detail.row.oid)">{{detail.row.name}}<i-c n="arrow-up-right"></i-c></button><span class="bt-chip">{{states[detail.cell?.state]||'未运行'}}</span></div>
        <div v-if="detail.cell" class="bt-group bt-dim"><span>{{detail.cell.provider||providers[detail.cell.mode]}}</span><span>{{detail.cell.elapsed}} ms</span><span>¥{{money(detail.cell.cost)}}</span><span>第 {{detail.cell.version}} 版</span><span v-if="value.provenance" title="来源、定位、原文三项的留存情况">出处齐备 {{Math.round(value.provenance.confidence*3)}} / 3</span></div>
        <div class="bt-callout" v-if="detail.cell?.reason">{{detail.cell.reason}}</div>
        <p v-if="!detail.cell">{{descriptions[detail.column.kind]||detail.column.prompt||fields[detail.column.field]}}</p>
        <template v-if="detail.cell?.state==='done'">
          <div v-if="detail.column.kind==='qualify'" class="bt-stack">
            <div class="bt-group"><b class="bt-grade" :class="'tier-'+value.tier">{{value.tier}}</b><b>{{value.role}}</b><span class="bt-chip">{{value.route}}</span></div>
            <dl class="bt-kv"><dt>筛选等级</dt><dd>{{value.tier}} 级<span v-if="value.priority"> · 今日机会 {{value.priority}} 级</span><span v-if="value.status"> · {{value.status}}</span></dd>
            <dt>销售进度</dt><dd>{{detail.row.stage}} · 仅在客户反馈中更新</dd>
            <dt>外联条件</dt><dd>{{value.outreach_ready?'可准备草稿':(value.blockers?.join('、')||'尚未通过，暂不生成')}}</dd>
            <dt>推断依据</dt><dd>{{value.reason}}</dd><dt>适配判断</dt><dd>{{value.fit}}</dd><dt>下一步</dt><dd>{{value.next}}</dd><template v-if="value.opinion"><dt>补充判断</dt><dd>{{value.opinion}}</dd></template></dl>
            <blockquote v-if="value.best" class="bt-quote">{{value.best.anchor}}</blockquote>
            <small v-if="value.their_model||value.business_gaps?.length">档案对照 · {{[value.their_model,...(value.business_gaps||[])].filter(Boolean).join(' · ')}}</small>
            <details v-if="value.route==='渠道'&&!board.demo" @toggle="$event.target.open&&!channelQuery&&startChannel()">
              <summary>沿此渠道新建研究分支</summary>
              <form class="bt-stack" @submit.prevent="channelResearch">
                <label>公开检索词<input v-model.trim="channelQuery" maxlength="260" required></label>
                <small>继承当前研究的产品与市场。只提交上面的公开搜索词，不调用云端模型。</small>
                <button class="secondary" :disabled="busy">启动渠道研究</button>
              </form>
            </details>
            <details v-if="value.route==='目标'&&!value.blockers?.length&&value.best">
              <summary>调整优先级和判断</summary>
              <div class="bt-stack">
                <label>筛选等级<select v-model="editing.tier" aria-label="调整优先级"><option v-for="grade in ['S','A','B','C']">{{grade}}</option></select></label>
                <label>角色<input v-model.trim="editing.role"></label>
                <label>研判依据<textarea rows="3" v-model.trim="editing.reason"></textarea></label>
                <label>建议行动<textarea rows="2" v-model.trim="editing.next"></textarea></label>
                <small>人工判断仍受证据和已知业务缺口约束。上游变化后，相关外联需重新复核。</small>
                <button class="secondary" :disabled="busy" @click="saveCell">保存研判</button><small>只调整此表的筛选优先级，不能越过档案限制或更改销售进度。</small>
              </div>
            </details>
          </div>
          <div v-else-if="detail.column.kind==='contacts'" class="bt-stack">
            <p>{{value.note}}</p>
            <article class="bt-record" v-for="m in value.contacts"><b>{{m.email}}</b><small>{{m.kind}} · {{m.status}}</small>
              <dl class="bt-kv"><dt>服务商</dt><dd>{{m.provider||'未知'}}</dd><dt>MX</dt><dd>{{list(m.mx)}}</dd><dt>SPF</dt><dd>{{m.spf||'未获取'}}</dd>
                <template v-if="m.deep"><dt>深度验证</dt><dd>{{m.deep.message||m.deep.result}}</dd></template></dl>
              <small v-if="m.risks?.length" class="bt-warn">{{list(m.risks)}}</small></article>
          </div>
          <div v-else-if="detail.column.kind==='outreach'" class="bt-stack">
            <p>保留原始引文以便核对，草稿不会自动发送。编辑后须通过来源、数字和否定词检查。</p>
            <label>邮件主题<input v-model="editing.subject"></label>
            <label>邮件正文 · {{languages[value.language]}}<textarea rows="8" v-model="editing.email"></textarea></label>
            <label>WhatsApp<textarea rows="4" v-model="editing.whatsapp"></textarea></label>
            <label>原文出处<select v-model.number="editing.evidence_id"><option v-for="e in detail.evidence.filter(x=>!['推测','反例'].includes(x.category))" :value="e.id">#{{e.id}} · {{e.source}} {{e.location}}</option></select></label>
            <label>引用原文 #{{editing.evidence_id}}<textarea rows="3" v-model="editing.anchor"></textarea></label>
            <div class="bt-group"><button class="secondary" @click="copy(editing.subject+'\n\n'+editing.email)">复制邮件</button><button class="secondary" @click="copy(editing.whatsapp)">复制短讯</button><button class="primary" @click="saveCell">校验并保存</button></div>
            <article class="bt-record"><h3>背调卡</h3><p>{{value.card.company}} · {{value.card.role}}</p><blockquote class="bt-quote">{{value.card.fact}}</blockquote><p>{{value.card.unknown}}</p><p>{{value.card.next}}</p><small>{{value.card.source}} {{value.card.location}}</small></article>
          </div>
          <div v-else-if="detail.column.kind==='custom'" class="bt-stack">
            <p>{{detail.column.prompt}}</p><label>判断与结果<textarea rows="6" v-model="editing.text"></textarea></label>
            <fieldset v-if="detail.evidence.length"><legend>引用依据</legend>
              <label v-for="e in detail.evidence.filter(x=>!['推测','反例'].includes(x.category))" class="bt-check"><input type="checkbox" :value="e.id" v-model="editing.refs">#{{e.id}}　{{e.source}} · {{e.location}}</label>
            </fieldset>
            <button class="secondary" @click="saveCell">保存判断</button>
          </div>
          <div v-else-if="detail.column.kind==='evidence'" class="bt-stack"><b>{{value.summary}}</b>
            <dl class="bt-kv"><dt>型号候选</dt><dd>{{list(value.models)}}</dd><dt>邮箱</dt><dd>{{list(value.emails)}}</dd><dt>电话</dt><dd>{{list(value.phones)}}</dd></dl></div>
          <div v-else class="bt-stack"><b>{{value.summary}}</b><p v-for="x in value.errors">{{x.url}} · {{x.error}}</p></div>
        </template>
        <div class="bt-group"><button class="secondary" @click="showRun(detail.column.key,detail.row.oid)" :disabled="['pending','running'].includes(detail.cell?.state) || (board.demo&&detail.column.key==='fetch')"><i-c n="play"></i-c>{{detail.cell?'重新运行此格':'运行此格'}}</button>
          <button v-if="detail.cell?.state==='waiting'" class="bt-text" @click="show('agent')">打开 Agent 交接</button>
          <button class="bt-text" @click="openCell(detail.row.oid,detail.column.key)">刷新详情</button></div>
        <details v-if="detail.history.length"><summary>执行与编辑历史 · {{detail.history.length}}</summary>
          <button class="bt-history" v-for="h in detail.history" @click="readHistory(h.id)">v{{h.version}} · {{states[h.state]}} · {{h.provider}} · {{date(h.created)}}</button>
          <div class="bt-quote" v-if="historyItem">{{historyItem.reason||historyItem.value.email||historyItem.value.text||historyItem.value.reason||historyItem.value.summary}}</div></details>
        <h2>来源证据 · {{detail.evidence.length}}</h2>
        <input type="search" aria-label="检索原文" placeholder="检索原文、出处或型号" v-model.trim="evidenceQuery">
        <article class="bt-record" v-for="e in evidence" :key="e.id"><div class="bt-group"><b>#{{e.id}} · {{e.category}}</b><span v-if="detail.cell?.refs.includes(e.id)" class="bt-chip">此格引用</span><small>{{date(e.created)}}</small></div>
          <a v-if="isWeb(e.source)" :href="e.source" target="_blank" rel="noreferrer">{{e.source}} ↗</a><b v-else>{{e.source}}</b><small>{{e.location}}</small>
          <blockquote class="bt-quote">{{e.open||e.quote.length<360?e.quote:e.quote.slice(0,350)+'…'}}</blockquote><button v-if="e.quote.length>=360" class="bt-text" @click="e.open=!e.open">{{e.open?'收起':'展开全文'}}</button>
        </article>
        <small v-if="!evidence.length">没有匹配的证据</small>
      </div>
      <p v-if="error" class="bt-error" role="alert">{{error}}</p>
      <p v-if="message" class="bt-message" role="status">{{message}}</p>
    </div>
  </dialog>
</section>`,
  };
})();

const { createApp, nextTick } = Vue;
async function api(path, data, method) {
  const opts = { method: method || (data === undefined ? "GET" : "POST") };
  if (data instanceof FormData) opts.body = data;
  else if (data !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(data);
  }
  const response = await fetch("/api/" + path, opts);
  const value = await response.json();
  if (!response.ok)
    throw new Error(typeof value.detail === "string" ? value.detail : "请检查必填项、数字范围和网址格式");
  return value;
}
const initial = () => ({
  goal: "",
  mode: "question",
  market: "",
  product_id: null,
  query: "",
  urls: "",
  text: "",
  files: [],
  crawl: false,
  explore:false, force:false,
  ai: false,
  budget: 1,
  rounds: 6,
  depth: 2,
});
const app = createApp({
  data() {
    return {
      nav: [
        ["today","target","今日机会"],
        ["home","compass","研究空间"],
        ["leads","building-2","客户机会"],
        ["intel","network","企业与关系"],
        ["products","package","产品库"],
        ["batch","columns-3","批量工作台"],
        ["review","chart-no-axes-column","选品与复盘"],
      ],
      resources:[
        ["catalog","library-big","资料与图片"],
        ["acquisition","scan-search","发现与采集"],
        ["signals","globe","市场情报"],
        ["watch","satellite-dish","持续观察"],
        ["methods","route","调查方法"],
      ],
      branchId:null, catalogSid:null, entityId:null, routes:{},unread:0, serverModels:"",
      modes: [
        ["question", "message-square-text", "直接提问"],
        ["product", "boxes", "产品目录"],
        ["competitor", "globe", "竞品网站"],
        ["customer", "users", "老客样本"],
      ],
      labels: { queued: "等待中", running: "进行中", done: "已完成", paused: "已暂停", partial: "部分完成" },
      bill: { reserved: "预留", unknown: "用量待核对", settled: "按用量估算", rejected: "请求被拒绝" },
      statuses: [
        "可重谈",
        "可跟进",
        "跟进中",
        "需复核",
        "待核实",
        "条件未满足",
        "参考样本",
        "暂缓",
        "已成交",
        "不跟进",
      ],
      view: "home",
      sid: null,
      demo: false,
      studies: [],
      study: null,
      products: [],
      all: [], allCount:0,
      studyRows: [],
      cfg: {},
      collapsed: false,
      navopen: false,
      offline: false, legacy:false,
      busy: false,
      notice: "",
      modal: "",
      form: initial(),
      showUrl: false,
      showText: false,
      showOptions: false,
      showAI: false,
      config: {},
      lead: null,
      entry: {},
      product: {},
      history: [],
      oldMoq: null,
      tab: "results",
      leadTab: "来源证据",
      fb: {},
      letter: "",
      material: {},
      q: "",
      checked: [],
      review: 0,
      statusFilter: "",
      productFilter: null,
      page: 1,
      sequence: 0,
      poll: null,
      timer: null,
      pendingFilter: null,
      enableAfter: false,
    };
  },
  computed: {
    title() {
      return {
        home: "研究空间",
        leads: "客户机会",
        products: "产品库",
        study: "研究详情",
        continue: "继续研究",
        review:"选品与复盘",today:"今日机会",intel:"企业与关系",batch:"批量工作台",catalog:"资料与图片",signals:"市场情报",watch:"持续观察",methods:"调查方法",acquisition:"发现与采集",
      }[this.view];
    },
    activePath(){return this.study?.tree?.paths?.find(p=>p.study_id===this.sid)},
    currentBoard(){return this.branchId||this.studies[0]?.id||null},
    tabs(){return [["results","企业机会"],["intel","关系与匹配"],["batch","批量表格"],["materials","研究资料"],...this.demo?[]:[["paths","研究路径"],["signals","市场情报"]],["logs","进度与费用"]]},
    modalTitle() {
      return {
        settings: "AI 设置",
        product: this.product.id ? "调整供货条件" : "新增产品",
        lead: this.lead?.name,
        newlead: "补充线索",
        material: "资料原文",
      }[this.modal];
    },
    matches() {
      return this.studies.filter((s) =>
        (s.goal + " " + s.market + " " + s.model).toLowerCase().includes(this.q.toLowerCase()),
      );
    },
    selectedProduct() {
      return this.products.find((p) => p.id === (this.sid ? this.study?.product_id : this.form.product_id));
    },
    running() {
      return ["running", "queued"].includes(this.study?.status);
    },
    lastLog() {
      const l = this.study?.logs?.[0];
      return l ? l.kind + " · " + this.formatLog(l.message) : "等待后台处理";
    },
    hasTable() {
      return this.form.files.some((f) => /\.(csv|tsv|xlsx)$/i.test(f.name));
    },
    hint() {
      if (this.view === "continue") return "补充一个新方向，比如从经销商转向提供备件的维修公司…";
      return {
        question: "想寻找什么客户？例如，英国有哪些提供笼车维修和脚轮更换服务的公司？",
        product: "选择我方型号，或添加目录文件，再描述想开拓的市场…",
        competitor: "想了解竞品的哪些渠道？可在下方添加一个或多个官网。",
        customer: "添加老客户表格或粘贴样本，写下你希望寻找的共同特征…",
      }[this.form.mode];
    },
    rows() {
      return this.sid ? this.studyRows : this.all;
    },
    filtered() {
      return this.rows
        .filter(
          (r) =>
            (!this.review || r.reconsidered) &&
            (!this.statusFilter || r.status === this.statusFilter) &&
            (!this.productFilter || r.product_id === this.productFilter) &&
            [r.name, r.domain, r.country, r.role, r.model, r.models, r.emails]
              .join(" ")
              .toLowerCase()
              .includes(this.q.toLowerCase()),
        )
        .sort((a, b) => this.statuses.indexOf(a.status) - this.statuses.indexOf(b.status));
    },
    paged() {
      return this.filtered.slice((this.page - 1) * 50, this.page * 50);
    },
  },
  watch: { q: "clearPage", productFilter: "clearPage", statusFilter: "clearPage", review: "clearPage" },
  methods: {
    money(n) {
      return Number(n)
        .toFixed(5)
        .replace(/0{1,3}$/, "");
    },
    date(s) {
      if (!s) return "";
      return new Date(s.replace(" ", "T") + "Z").toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
    },
    modeName(m) {
      return this.modes.find((x) => x[0] === m)?.[2];
    },
    modeIcon(m) {
      return this.modes.find((x) => x[0] === m)?.[1] || "compass";
    },
    isWeb(s) {
      return /^https?:\/\/[^/\s]/i.test(s);
    },
    tone(t) {
      if (["可跟进", "已成交"].includes(t)) return "done";
      if (t === "可重谈") return "reopen";
      if (t === "跟进中") return "running";
      if (t === "条件未满足") return "partial";
      return "neutral";
    },
    formatLog(s) {
      try {
        if (s.startsWith("搜索结果 · "))
          return JSON.parse(s.slice(s.indexOf("[")))
            .map((x) => x.title + " · " + x.url)
            .join("\n");
        if (s.startsWith("{")) {
          let item = JSON.parse(s);
          return [item.企业, item.网页, item.型号候选, item.邮箱].filter(Boolean).join(" · ");
        }
      } catch {}
      return s;
    },
    notify(s) {
      this.notice = s;
      clearTimeout(this.timer);
      this.timer = setTimeout(() => (this.notice = ""), 5200);
    },
    go(view, id = null, demo = this.demo) {
      this.navopen = false;
      const path = "#/" + (demo ? "demo/" : "") + view + (id ? "/" + id : "");
      if (location.hash === path) this.route();
      else location.hash = path;
    },
    async route() {
      if (this.modal) this.close();
      const parts = location.hash.split("/").slice(1);
      this.demo = parts[0] === "demo";
      if (this.demo) parts.shift();
      this.view = ['study','continue',...this.nav.map(n=>n[0]),...this.resources.map(n=>n[0])].includes(parts[0]) ? parts[0] : "home";
      if(this.demo&&this.resources.some(n=>n[0]===this.view))this.view="home";
      this.catalogSid=this.view==="catalog"?Number(parts[1])||null:null;
      this.entityId=this.view==='intel'?Number(parts[1])||null:null;
      this.branchId=this.view==='batch'?Number(parts[1])||null:null;
      this.sid = ["study", "continue"].includes(this.view) ? Number(parts[1]) || null : null;
      if (["study", "continue"].includes(this.view) && !this.sid) this.view = "home";
      this.study = null;
      this.studyRows = [];
      this.tab = this.tabs.some(t=>t[0]===parts[2])?parts[2]:"results";
      this.statusFilter = "";
      this.q = "";
      this.clearPage();
      this.productFilter = this.pendingFilter?.pid || null;
      this.review = this.pendingFilter?.review || 0;
      this.pendingFilter = null;
      this.form = initial();
      this.showOptions = this.showText = this.showUrl = this.showAI = false;
      document.title = this.title + " · TradeRadar Studio";
      window.scrollTo(0, 0);
      this.$refs.content.focus({ preventScroll: true });
      await this.refresh();
      if(this.view==='batch'&&this.branchId&&!this.studies.some(s=>s.id===this.branchId))this.branchId=null;
      if (this.view === "continue" && this.study) {
        this.form.budget = this.study.budget;
        this.form.ai = !!this.study.ai && this.cfg.configured;
        this.showAI = this.form.ai;
      }
    },
    async refresh() {
      const revision = ++this.sequence;
      const flag = "?demo=" + this.demo;
      try {
        const [studies, products, all, cfg, study, leads] = await Promise.all([
          api("studies" + flag),
          api("products" + flag),
          api((this.view==="leads"?"opportunities":"opportunities/count") + flag),
          api("settings"),
          this.sid ? api("studies/" + this.sid) : null,
          this.sid ? api("opportunities?study_id=" + this.sid) : [],
        ]);
        if (revision !== this.sequence) return;
        if (study && !!study.demo !== this.demo) {
          this.go("study", study.id, !!study.demo);
          return;
        }
        Object.assign(this, { studies, products, all:Array.isArray(all)?all:[],allCount:Array.isArray(all)?all.length:all.n,cfg,study,studyRows:leads,offline:false });
        if (this.page > 1 && (this.page - 1) * 50 >= this.filtered.length) this.clearPage();
      } catch (e) {
        if (revision !== this.sequence) return;
        if (e.message === "记录不存在") {
          this.go("home");
          this.notify(e.message);
        } else {
          this.offline = true;
          this.notify("连接本机服务失败，请检查启动窗口");
        }
      }
    },
    clearPage() {
      this.checked = [];
      this.page = 1;
    },
    newStudy() {
      this.go("home", null, false);
      setTimeout(() => this.$refs.goal?.focus(), 100);
    },
    toggleNav() {
      if (matchMedia("(max-width: 800px)").matches) this.navopen = !this.navopen;
      else this.collapsed = !this.collapsed;
    },
    async tryUk(){
      this.busy=true;
      try {const result=await api("examples/uk",{});this.go("study",result.id,false)}
      finally {this.busy=false}
    },
    async toggleDemo() {
      if (this.demo) this.go("home", null, false);
      else {
        const s = await api("demo", {});
        this.go("study", s.id, true);
      }
    },
    choose(m) {
      this.form.mode = m;
      this.showUrl = m === "competitor" || !!this.form.urls;
      this.showText = m === "customer" || !!this.form.text;
      this.showOptions = m !== "question" || !!this.form.product_id;
      if(m==='question')this.form.explore=false;
    },
    addFiles(files) {
      for (const f of files) {
        if (f.size > 15 * 1024 * 1024 || !/\.(csv|tsv|xlsx|pdf|txt|png|jpe?g|webp|bmp|tiff?)$/i.test(f.name))
          this.notify("不支持此文件或文件大于 15 MB");
        else this.form.files.push(f);
      }
    },
    toggleAI() {
      this.showAI = !this.showAI;
    },
    enableAI() {
      if (!this.cfg.configured) {
        this.settings();
        this.enableAfter = true;
      } else this.form.ai = true;
    },
    async launch() {
      if (this.busy) return;
      const { files, ...data } = this.form;
      data.urls = data.urls
        .split(/[\s,，;；]+/)
        .map((x) => x.trim())
        .filter(Boolean);
      if (
        !data.goal.trim() &&
        !data.urls.length &&
        !files.length &&
        !data.text.trim() &&
        !data.query.trim() &&
        !this.sid
      ) {
        if (this.selectedProduct) data.goal = [this.selectedProduct.name, this.form.market].join(" ").trim();
        else {
          this.notify("请先输入研究目标，或添加网址、文件和摘录");
          this.$refs.goal.focus();
          return;
        }
      }
      this.busy = true;
      try {
        let item;
        if (files.length) {
          const fd = new FormData();
          fd.set("config", JSON.stringify(data));
          if (this.sid) fd.set("study_id", this.sid);
          for (const f of files) fd.append("files", f);
          item = await api("import", fd);
        } else item = await api(this.sid ? "studies/" + this.sid + "/continue" : "studies", data);
        this.go("study", item.id, false);
      } finally {
        this.busy = false;
      }
    },
    async control(action) {
      await api("studies/" + this.sid + "/" + action, {});
      await this.refresh();
    },
    async show(name) {
      this.notice = "";
      this.modal = name;
      await nextTick();
      this.$refs.popup.showModal();
      this.$refs.popup.scrollTop = 0;
    },
    close() {
      this.$refs.popup.close();
      this.modal = "";
      this.notice = "";
    },
    async settings() {
      this.enableAfter = false;
      this.serverModels="";
      this.routes={...await api("cloud/routes"),compatible_key:""};
      this.config = { ...this.cfg, key: "" };
      this.show("settings");
    },
    async listModels(){
      this.serverModels="正在检查已保存的服务…";
      try{const r=await api('cloud/models');this.serverModels=(r.active?"当前模型可见 · ":"未在列表中找到所选模型 · ")+r.models.slice(0,25).join(' / ')}
      catch(e){this.serverModels=e.message}
    },
    async saveSettings(remove) {
      const {custom_configured,...routes}=this.routes;
      routes.compatible_key=remove===true?"":routes.compatible_key||null;
      await api("cloud/routes",routes,"PUT");
      const { configured, ...data } = this.config;
      data.key = remove === true ? "" : data.key || null;
      this.cfg = await api("settings", data, "PUT");
      this.config = {};this.routes={};
      this.close();
      if (this.enableAfter && this.cfg.configured) this.form.ai = true;
      if (!this.cfg.configured) this.form.ai = false;
      this.notify("已保存 AI 设置");
    },
    async editProduct(p) {
      this.product = p ? { ...p } : { name: "", model: "", moq: 1, specs: "" };
      this.history = p ? await api("products/" + p.id + "/history") : [];
      this.show("product");
    },
    filterProduct(pid, review = 0) {
      this.pendingFilter = { pid, review };
      this.go("leads");
    },
    async saveProduct() {
      const { id, name, model, moq, specs } = this.product;
      const r = await api(
        id ? "products/" + id : "products",
        { name, model, moq, specs },
        id ? "PUT" : "POST",
      );
      this.close();
      await this.refresh();
      if (this.view === "home") this.form.product_id = r.id;
      if (id && r.affected.length) this.filterProduct(id, r.affected.length);
      else this.notify(id ? "供货条件已保存，暂无需要重谈的历史记录" : "产品已保存");
    },
    async openLead(id) {
      this.lead = await api("opportunities/" + id);
      this.leadTab = "来源证据";
      const { quantity, gap, stage, draft } = this.lead;
      this.fb = { quantity, gap, stage, note: "", outcome:"", due: this.lead.feedback[0]?.due||"" };
      this.letter = draft;
      this.show("lead");
    },
    newLead() {
      this.entry = { name: "", url: "", quantity: null, gap: "", source: "", quote: "", category: "原文" };
      this.show("newlead");
    },
    async saveLead() {
      const saved = await api("studies/" + this.sid + "/leads", {
        ...this.entry,
        quantity: this.entry.quantity === "" ? null : this.entry.quantity,
      });
      this.close();
      this.q = "";
      this.statusFilter = "";
      await this.refresh();
      if (saved.duplicates?.length) {
        this.notify("已保存线索，发现疑似重复企业，请核对后确认");
        this.go("intel", saved.id);
      } else this.notify("已记录线索和来源");
    },
    async saveFeedback() {
      this.lead = await api("opportunities/" + this.lead.id + "/feedback", {
        ...this.fb,
        due:this.fb.due||null,
        quantity: this.fb.quantity === "" ? null : this.fb.quantity,
      });
      this.fb.note = "";
      this.fb.outcome = "";
      this.fb.due = this.lead.feedback[0]?.due||"";
      await this.refresh();
      await this.$refs.review?.load();
      this.notify("反馈已保存");
    },
    async draft(save) {
      const r = await api("opportunities/" + this.lead.id + "/draft", save ? { text: this.letter } : {});
      this.letter = this.lead.draft = r.draft;
      this.notify(save ? "草稿已保存" : "已生成英文草稿，请核对内容");
    },
    async copy() {
      await navigator.clipboard.writeText(this.letter);
      this.notify("已复制草稿");
    },
    showCatalog(item){
      window.TradeCatalog.open(item.study_id||this.sid,item.source,item.location,item.quote||"");
      this.close();this.go('catalog',null,false);
    },
    async readMaterial(id) {
      this.material = await api("materials/" + id);
      this.show("material");
    },
    checkAll(e) {
      this.checked = e.target.checked ? this.filtered.map((r) => r.id) : [];
    },
    download() {
      const params = new URLSearchParams({ demo: this.demo });
      if (this.sid) params.set("study_id", this.sid);
      if (this.checked.length || this.filtered.length !== this.rows.length)
        params.set("ids", (this.checked.length ? this.checked : this.filtered.map((r) => r.id)).join(","));
      location.href = "/api/export?" + params;
    },
    async recheck() {
      const selected = this.filtered.filter((s) => this.checked.includes(s.id));
      const urls = [...new Set(selected.map((r) => r.url).filter(Boolean))];
      if (!urls.length) {
        this.notify("所选企业尚未提供官网");
        return;
      }
      if (urls.length > 200) {
        this.notify("一次最多补查 200 个网站");
        return;
      }
      const pids = new Set(selected.map((r) => r.product_id));
      if (!this.sid && pids.size > 1) {
        this.notify("请先筛选同一型号，再批量补查");
        return;
      }
      const r = await api(this.sid ? "studies/" + this.sid + "/continue" : "studies", {
        goal: "补查 " + urls.length + " 家企业官网",
        urls,
        product_id: selected[0].product_id,
      });
      this.go("study", r.id);
    },
  },
  async mounted() {
    if (location.port==="8765"){
      const info=await api("health").catch(()=>null);
      if (info?.version==="2.0"){this.legacy=true;return}
    }
    window.addEventListener("hashchange", this.route);
    this.route();
    const updatePill=async()=>{if(!document.hidden&&!this.demo){try{this.unread=(await api("signals/count")).unread}catch{}}};
    updatePill();setInterval(updatePill,45000);
    this.poll = setInterval(() => {
      if (
        !document.hidden &&
        !this.busy &&
        (this.offline || this.running || this.studies.some((s) => ["queued", "running"].includes(s.status)))
      )
        this.refresh();
    }, 1400);
    window.addEventListener("focus", () => {
      if (!this.modal) this.refresh();
    });
  },
});
app.component("i-c", {
  props: ["n"],
  template:
    '<svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><use :href="\'/vendor/icons.svg#\'+n"></use></svg>',
});
app.config.errorHandler = (e, vm) => {
  console.error(e);
  vm?.$root.notify(e.message || "操作未完成");
};
for(const k of ["Review","Paths","Signals","Acquisition","Intel","Catalog","Batch"]){
  if(window["Trade"+k])app.component("trade-"+k.toLowerCase(),window["Trade"+k]);
}
app.mount("#app");

(() => {
  "use strict";
  let pending = null;
  let active = null;
  const params = (obj) => {
    const args = new URLSearchParams();
    for (const [key, value] of Object.entries(obj)) {
      if (value !== "" && value != null) args.set(key, value);
    }
    return args.toString();
  };
  const pageImage = (id) => "/api/catalog/pages/" + id + "/image";
  const thumbnail = (id) => "/api/catalog/assets/" + id + "/image";
  const accepted = ".png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff";
  const searchKinds = {
    row: "表格行", page: "目录页", material: "研究资料", evidence: "机会证据",
    product: "我方产品", feedback: "客户反馈", vision: "模型解读",
  };
  const pageTabs = [
    ["text", "原文"], ["tables", "表格"], ["pictures", "图片"], ["sources", "来源"], ["vision", "云端读图"],
  ];
  const emptyResult = () => ({ items: [], total: 0, offset: 0, limit: 32 });
  const defaultVision = () => ({ study_id: null, consent: false,
    question: "请逐行核对本页的型号、参数和单位，指出看不清或无法确认的内容。" });
  const blankPick = () => ({ locator: "", raw: "", models: [], specs: [], attributes: [] });

  window.TradeCatalog = {
    name: "TradeCatalog",
    props: ["sid", "source", "location", "quote"],
    open(sid, source, location, quote) {
      pending = { sid, source, location, quote };
      if (active) {
        const link = pending;
        queueMicrotask(() => {
          if (active && pending === link) {
            pending = null;
            active.scope = Number(link.sid) || null;
            active.locate(link);
          }
        });
      }
    },
    data() {
      return {
        accepted, searchKinds, pageTabs,
        scope: null, q: "", kind: "", mode: "browse", stats: emptyResult(),
        result: emptyResult(), busy: "", error: "", dragging: false,
        queryFile: null, queryURL: "", queryAsset: null,
        doc: null, page: null, tab: "text", zoom: 1, box: null, region: null,
        pick: blankPick(), selection: {}, action: "", product: {}, task: {},
        vision: defaultVision(), series: 0, reading: false, lastUpload: "",
      };
    },
    computed: {
      studies() { return (this.$root.studies || []).filter((s) => !s.demo); },
      products() { return (this.$root.products || []).filter((p) => !p.demo); },
      chosenStudy() { return this.studies.find((s) => s.id === this.scope); },
      allPages() { return this.doc?.pages || []; },
      items() { return this.mode === "browse" ? this.stats : this.result; },
      stamp() { return this.pick.locator || (this.page ? "第 " + this.page.number + " 页" : ""); },
      models() { return this.pick.models.length ? this.pick.models : this.page?.models || []; },
      linked() { return this.doc?.sources.filter((s) => !s.page_id || s.page_id === this.page.id) || []; },
      currentSource() { return this.linked.find((s) => s.study_id === this.scope) || this.linked[0]; },
      mark() {
        if (!this.box) return {};
        const [x, y, right, bottom] = this.box;
        return { left: (100*x)+"%", top: (100*y)+"%", width: (100*(right-x))+"%", height: (100*(bottom-y))+"%" };
      },
    },
    watch: {
      sid(value) { this.scope = Number(value) || null; this.reload(); },
      source(value) { if (value) this.locate(this); },
    },
    async mounted() {
      active = this;
      const link = pending;
      pending = null;
      this.scope = Number(link?.sid || this.sid) || null;
      if (this.$root.demo) return;
      await this.browse();
      if (link?.source || this.source) await this.locate(link || this);
    },
    beforeUnmount() { if (active === this) active = null; this.resetPhoto(); this.series++; },
    methods: {
      pageImage, thumbnail,
      web(source) { return /^https?:\/\/[^/\s]/i.test(source || ""); },
      message(e) { this.error = e.message || "操作未完成"; },
      async locate(link) {
        try {
          const found = await api("catalog/resolve?" + params({
            source: link.source, location: link.location, sid: link.sid, quote: link.quote,
          }));
          const asset = /图\s*(\d+)/.exec(link.location || "");
          await this.openPage(found.page_id, asset ? Number(asset[1]) : null);
          const match = /表\s*(\d+)\s*第\s*(\d+)\s*行/.exec(link.location || "");
          if (match && this.page) {
            this.tab = "tables";
            await this.chooseRow(Number(match[1])-1, Number(match[2])-1);
          } else if (this.page && link.quote) {
            const index = this.page.blocks.findIndex((b) => b.text.length > 2 && link.quote.includes(b.text));
            if (index >= 0) this.box = this.page.blocks[index].bbox;
          }
        } catch (e) {
          this.error = "未找到这份资料的原页。旧版导入的文件可以重新加入资料库。";
        }
      },
      async browse(offset = 0) {
        try {
          this.stats = await api("catalog/documents?" + params({ sid: this.scope, offset, limit: 24 }));
        } catch (e) { this.message(e); }
      },
      async reload() {
        this.error = "";
        this.back();
        await this.browse();
        if (this.mode !== "browse") await this.search();
      },
      async clear() {
        this.resetPhoto(); this.q = ""; this.kind = ""; this.mode = "browse"; this.error = "";
        this.result = emptyResult();
        await this.browse();
      },
      resetPhoto() {
        if (this.queryFile && this.queryURL) URL.revokeObjectURL(this.queryURL);
        this.queryFile = null; this.queryAsset = null; this.queryURL = "";
      },
      async usePhoto(files) {
        const f = files[0];
        if (!f || this.busy) return;
        this.resetPhoto();
        this.queryFile = f;
        this.queryURL = URL.createObjectURL(f);
        this.kind = "";
        await this.search();
      },
      async useAsset(id) {
        if (this.busy) return;
        this.resetPhoto();
        this.queryAsset = id;
        this.queryURL = thumbnail(id);
        this.back(); this.kind = ""; this.q = "";
        await this.search();
      },
      async search(offset = 0) {
        if (this.busy) return;
        if (!this.queryURL && !this.q.trim()) return this.clear();
        this.busy = this.queryURL ? "正在比对本机图库和相邻原文…" : "正在检索目录与历史资料…";
        this.error = "";
        try {
          if (this.queryURL) {
            const data = new FormData();
            if (this.queryFile) data.set("file", this.queryFile);
            else data.set("asset_id", this.queryAsset);
            if (this.scope) data.set("sid", this.scope);
            data.set("q", this.q.trim()); data.set("limit", 36);
            this.result = await api("catalog/similar", data);
            this.mode = "similar";
          } else {
            this.result = await api("catalog/search?" + params({ q: this.q.trim(), kind: this.kind,
              sid: this.scope, offset, limit: 24 }));
            this.mode = "search";
          }
        } catch (e) { this.message(e); }
        finally { this.busy = ""; }
      },
      async upload(files) {
        if (!files.length || this.busy) return;
        this.error = "";
        const errors = [], imported = [];
        for (const file of files) {
          this.busy = "本机处理 " + (imported.length + errors.length + 1) + "/" + files.length + " · " + file.name;
          const fd = new FormData();
          fd.set("file", file);
          if (this.scope) fd.set("sid", this.scope);
          try { imported.push(await api("catalog/documents", fd)); }
          catch (e) { errors.push(file.name + " · " + e.message); }
        }
        this.busy = "";
        if (imported.length) {
          this.lastUpload = "已读取 " + imported.length + " 份资料，共 " +
            imported.reduce((count, item) => count+item.pages_count, 0) + " 页" +
            (imported.some((item) => item.reused) ? "，重复文件已复用" : "");
          await this.clear();
          if (this.scope) await this.$root.refresh();
          if (imported.length === 1 && !errors.length) await this.openPage(imported[0].first_page);
        }
        this.error = errors.join(" · ");
      },
      async openPage(id, aid=null) {
        const ticket = ++this.series;
        this.reading = true; this.error = "";
        try {
          const page = await api("catalog/pages/" + id);
          const doc = page.document_id === this.doc?.id ? this.doc : await api("catalog/documents/" + page.document_id);
          if (ticket !== this.series) return;
          this.doc = doc; this.page = page; this.zoom = 1;
          this.tab = aid ? "pictures" : page.tables.length ? "tables" : page.body ? "text" : "pictures";
          this.vision = defaultVision();
          this.vision.study_id = this.scope || this.linked.find((s) => s.study_id)?.study_id || null;
          this.clearSelection();
          if (aid) await this.chooseImage(this.page.assets.find((a) => a.id === aid));
          await this.$nextTick();
          if (this.$refs.viewport) this.$refs.viewport.scrollTo(0, 0);
          if (this.$refs.reader) this.$refs.reader.scrollIntoView({ block: "start" });
        } catch (e) { this.message(e); }
        finally { if (ticket === this.series) this.reading = false; }
      },
      back() {
        ++this.series; this.reading = false;
        this.doc = this.page = null; this.action = ""; this.error = "";
      },
      async openResult(r) {
        if (r.page_id) {
          await this.openPage(r.page_id);
          if (this.page?.id !== r.page_id) return;
          if (r.kind === "row") {
            this.tab = "tables";
            await this.chooseRow(r.table_index, r.row_index);
            await this.$nextTick();
            this.$el.querySelector(".cat-selected")?.scrollIntoView({block: "nearest"});
          } else if (r.kind === "vision") this.tab = "vision";
          return;
        }
        if (r.opportunity_id) return this.$root.openLead(r.opportunity_id);
        if (r.kind === "product") return this.$root.go("products", null, false);
        if (r.kind === "material" && this.$root.readMaterial) return this.$root.readMaterial(r.ref);
        if (r.study_id) this.$root.go("study", r.study_id, false);
      },
      clearSelection() {
        this.box = null; this.region = null; this.selection = {}; this.action = "";
        this.pick = blankPick(); this.error = "";
      },
      async chooseImage(asset) {
        if (this.busy) return;
        this.clearSelection();
        if (!asset) return;
        if (["内嵌图", "图形区域"].includes(asset.kind)) {
          await this.select({asset_id: asset.id}, asset.bbox);
        }
        this.box = asset.bbox;
        this.region = asset;
      },
      async select(selection, box) {
        if (!this.page || this.busy) return;
        const id = this.page.id;
        this.busy = "正在读取选中内容…";
        try {
          const pick = await api("catalog/pages/" + id + "/selection", selection);
          if (id !== this.page?.id) return;
          this.clearSelection(); this.selection = selection;
          this.box = box; this.pick = pick;
        } catch (e) { this.message(e); }
        finally { this.busy = ""; }
      },
      chooseRow(t, i) {
        const cells = this.page.tables[t]?.cells[i]?.filter(Boolean);
        if (!cells?.length) return;
        return this.select({ table_index: t, row_index: i }, [
          Math.min(...cells.map((b) => b[0])), Math.min(...cells.map((b) => b[1])),
          Math.max(...cells.map((b) => b[2])), Math.max(...cells.map((b) => b[3])),
        ]);
      },
      async startAction(name) {
        if (!this.page || this.busy) return;
        if (!this.pick.locator) await this.select({}, this.box);
        if (!this.page || !this.pick.locator) return;
        const model = this.pick.models.length === 1 ? this.pick.models[0] : "";
        const snippet = (this.pick.normalized || this.pick.raw).slice(0, 1200);
        if (name === "product") {
          this.product = { name: "", model, moq: null,
            specs: this.pick.models.length > 1 ? "" : snippet };
        } else {
          this.task = {
            goal: "寻找使用" + (model || "该产品") + "的下游企业，核对用途、适配规格和采购角色",
            product_id: this.page.products.find((p) => p.locator === this.stamp)?.product_id || null,
            query: "", market: this.chosenStudy?.market || "", parent_id: this.scope,
          };
        }
        this.action = name;
        this.$nextTick(() => this.$refs.actionBox?.scrollIntoView({ block: "nearest" }));
      },
      async save() {
        if (this.busy || !this.action) return;
        const id = this.page.id, name = this.action;
        this.busy = "正在保存…"; this.error = "";
        try {
          const r = await api("catalog/pages/" + id + "/" + name, {
            ...this.selection, ...(name === "product" ? this.product : this.task),
          });
          this.action = "";
          if (name === "product") {
            await this.$root.refresh();
            if (this.page?.id === id) this.page = await api("catalog/pages/" + id);
            this.$root.notify((r.reused ? "已补充来源 · " : "已加入我方产品库 · ") + r.model);
          } else this.$root.go("study", r.id, false);
        } catch (e) { this.message(e); }
        finally { this.busy = ""; }
      },
      async analyze() {
        if (this.busy || !this.vision.consent || !this.vision.study_id) return;
        const page = this.page;
        this.busy = "等待云端读图回执…"; this.error = "";
        try {
          const reading = await api("catalog/pages/" + page.id + "/vision", this.vision);
          page.readings.unshift(reading);
          this.doc = await api("catalog/documents/" + page.document_id);
          await this.$root.refresh();
        } catch (e) { this.message(e); }
        finally { this.busy = ""; this.vision.consent = false; }
      },
      async copyTable(table) {
        try {
          const text = table.rows.map((r) => r.map((v) => {
            const raw = String(v || "").replace(/[\t\n\r]+/g, " ");
            return /^[\s]*[+=@-]/.test(raw) ? "'" + raw : raw;
          }).join("\t")).join("\n");
          await navigator.clipboard.writeText(text);
          this.$root.notify("已复制表格，可粘贴到电子表格");
        } catch { this.error = "当前浏览器未允许访问剪贴板，可直接选中单元格复制。"; }
      },
    },
    template: `

<section class="tr-catalog">
  <div v-if="$root.demo" class="empty">
    <i-c n="library-big"></i-c><h3>示例空间不读取正式资料</h3>
    <button class="link" @click="$root.go('catalog', null, false)">切换到正式资料库</button>
  </div>
  <template v-else>
    <div v-if="error" role="alert" class="cat-alert">
      <i-c n="triangle-alert"></i-c><span class="grow">{{error}}</span>
      <button class="icon" aria-label="关闭提示" @click="error=''"><i-c n="x"></i-c></button>
    </div>
    <div v-if="busy || reading" class="cat-progress" role="status"><i-c n="loader-circle"></i-c>{{busy || '正在打开原页…'}}</div>
    <template v-if="!page">
      <div class="headline">
        <div><h1>资料库</h1>
          <p>{{stats.total}} 份目录 · {{stats.pages || 0}} 页 · {{stats.pictures || 0}} 张可检索图像 · {{stats.materials || 0}} 段研究资料</p>
        </div>
        <div class="actions">
          <input type="file" :accept="accepted" ref="picture" hidden @change="usePhoto([...$event.target.files]);$event.target.value=''">
          <input type="file" :accept="'.pdf,' + accepted" ref="upload" hidden multiple @change="upload([...$event.target.files]);$event.target.value=''">
          <button class="secondary" @click="$refs.picture.click()" :disabled="!!busy"><i-c n="scan-search"></i-c>以图找货</button>
          <button class="primary" @click="$refs.upload.click()" :disabled="!!busy"><i-c n="file-up"></i-c>添加目录或图片</button>
        </div>
      </div>
      <form class="cat-search" @submit.prevent="search()">
        <label class="cat-q"><i-c n="search"></i-c>
          <input maxlength="300" type="search" v-model="q" aria-label="搜索资料" :placeholder="queryURL?'可补充型号或材质，结合图片找货':'搜型号、规格或原文，如 NY-125F、尼龙 125 mm、Bockrolle'">
        </label>
        <select v-model="kind" v-if="!queryURL" aria-label="资料类型" @change="q && search()">
          <option value="">全部类型</option><option v-for="(v,k) in searchKinds" :value="k">{{v}}</option>
        </select>
        <select v-model="scope" @change="reload" :disabled="!!busy" aria-label="研究范围">
          <option :value="null">全部研究</option><option v-for="s in studies" :value="s.id">{{s.goal}}</option>
        </select>
        <button class="primary" :disabled="!!busy">{{queryURL?'比对图片':'搜索'}}</button>
      </form>
      <div v-if="queryURL" class="cat-query">
        <img :src="queryURL" alt="查找用的图片">
        <div class="grow"><b>{{queryFile?.name || '已选目录图'}}</b>
          <small v-if="result.read">图中文字或附近原文 · {{result.read}}</small>
          <small>按轮廓、颜色和文字线索排序。匹配度只用于找候选，需核对原页规格。</small>
        </div>
        <div class="actions">
          <button v-if="queryFile" class="link" @click="upload([queryFile])" :disabled="!!busy">将此图存入资料库</button>
          <button class="secondary" @click="clear" :disabled="!!busy">结束找图</button>
        </div>
      </div>
      <div v-else class="cat-hint">
        <small v-if="chosenStudy">当前仅查看「{{chosenStudy.goal}}」的资料。新文件将同时加入这项研究。</small>
        <small v-else>本机识别扫描页，保留原文与页码。可跨研究检索目录、网页、客户反馈和产品记录。</small>
        <button v-if="mode!=='browse'" class="link" @click="clear">返回全部目录</button>
      </div>
      <div v-if="mode==='browse'" class="cat-library" :class="{'cat-dragging':dragging}"
          @dragover.prevent="dragging=true" @dragleave.self="dragging=false"
          @drop.prevent="dragging=false;upload([...$event.dataTransfer.files])">
        <div class="cat-title">
          <h2>目录与原图</h2><span class="grow"></span>
          <small>{{lastUpload || 'PDF、PNG、JPEG、WebP、BMP、TIFF · 每份最多 15 MB'}}</small>
          <button class="icon" @click="browse()" aria-label="刷新目录" title="刷新目录"><i-c n="refresh-cw"></i-c></button>
        </div>
        <div v-if="stats.items.length" class="cat-grid">
          <button v-for="doc in stats.items" :key="doc.id" class="cat-card" @click="openPage(doc.first_page)">
            <span class="cat-cover"><img loading="lazy" :src="thumbnail(doc.asset_id)" :alt="doc.filename">
              <span class="pill">{{doc.kind}} · {{doc.pages_count}} 页</span>
            </span>
            <span class="cat-label"><b>{{doc.filename}}</b>
              <small>{{doc.languages}}<span v-if="doc.ocr"> · {{doc.ocr}} 页 OCR</span><span v-if="doc.tables_count"> · {{doc.tables_count}} 页含表格</span></small>
              <small>{{doc.studies_count?'关联 '+doc.studies_count+' 项研究':'未关联研究'}} · {{doc.created.slice(0,10)}}</small>
            </span>
          </button>
        </div>
        <div v-else class="empty cat-drop">
          <i-c n="folder-open"></i-c><h3>{{scope?'这项研究还没有目录或原图':'拖入一份产品目录或一张照片'}}</h3>
          <p>选中表格中的型号或原文，就能把对应参数带入产品库或新研究。</p>
          <button class="secondary" @click="$refs.upload.click()" :disabled="!!busy">选择文件</button>
        </div>
      </div>
      <template v-else-if="mode==='search'">
        <div class="cat-title"><h2>检索结果</h2><span class="pill">{{result.total}} 条</span><span class="grow"></span>
          <small>多型号同页时，可选择「表格行」限定到同一行的参数。</small>
        </div>
        <div class="cat-hits" v-if="result.items.length">
          <article v-for="r in result.items" :key="r.kind+'-'+r.ref" class="cat-hit">
            <button class="cat-hit-open" @click="openResult(r)">
              <img v-if="r.asset_id" loading="lazy" :src="thumbnail(r.asset_id)" alt="">
              <span v-else class="cat-symbol"><i-c :n="r.opportunity_id?'building-2':r.kind==='product'?'package':'file-text'"></i-c></span>
              <span class="grow">
                <span class="cat-ref"><span class="pill">{{searchKinds[r.kind]}}</span><b>{{r.name || r.source}}</b><small>{{r.location}}</small></span>
                <span class="cat-excerpt">{{r.excerpt || r.models || r.source}}</span>
                <small>{{[r.language, r.category, r.name && r.source].filter(Boolean).join(' · ')}}</small>
              </span>
            </button>
            <button v-if="r.study_id" class="link" @click="$root.go('study',r.study_id,false)">关联研究 <i-c n="arrow-up-right"></i-c></button>
          </article>
        </div>
        <div v-else class="empty"><h3>没有同时符合这些条件的资料</h3><p>试着只保留型号或一个关键参数，或将研究范围切换到全部。</p></div>
      </template>
      <template v-else>
        <div class="cat-title"><h2>相似图片</h2><span class="pill">{{result.items.length}} 张候选</span></div>
        <div v-if="result.items.length" class="cat-grid">
          <button v-for="r in result.items" :key="r.asset_id" class="cat-card" @click="openPage(r.page_id, r.asset_id)">
            <span class="cat-cover"><img loading="lazy" :src="thumbnail(r.asset_id)" :alt="r.filename"><span class="pill">匹配度 {{Math.round(100*r.score)}}%</span></span>
            <span class="cat-label"><b>{{r.filename}} · 第 {{r.number}} 页</b>
              <small>{{r.kind}} · 外观 {{Math.round(100*r.visual)}}% <span v-if="r.text!==null"> · 文字 {{Math.round(100*r.text)}}%</span></small>
              <small class="cat-short">{{r.caption || '打开原图查看细节'}}</small>
            </span>
          </button>
        </div>
        <div v-else class="empty"><h3>当前范围还没有可比对的图片</h3><p>可先添加一批目录或原图，再用样品图检索。</p></div>
      </template>
      <div class="pages" v-if="mode!=='similar' && items.total>items.limit">
        <span>第 {{items.offset+1}}–{{Math.min(items.total,items.offset+items.limit)}} 条，共 {{items.total}} 条</span>
        <span class="grow"></span>
        <button :disabled="!items.offset || !!busy" @click="mode==='browse'?browse(items.offset-items.limit):search(items.offset-items.limit)">上一页</button>
        <button :disabled="items.offset+items.limit>=items.total || !!busy" @click="mode==='browse'?browse(items.offset+items.limit):search(items.offset+items.limit)">下一页</button>
      </div>
    </template>
    <div v-else ref="reader" class="cat-reader">
      <div class="cat-title">
        <button class="link" @click="back" :disabled="!!busy"><i-c n="arrow-left"></i-c>{{mode==='browse'?'资料库':'检索结果'}}</button>
        <h2 class="grow">{{doc.filename}}</h2>
        <a :href="'/api/catalog/documents/'+doc.id+'/original'" download><i-c n="download"></i-c> 下载原件</a>
      </div>
      <div class="cat-split">
        <div class="cat-view">
          <div class="cat-tools">
            <button :disabled="page.number<2 || !!busy" @click="openPage(allPages[page.number-2].id)" aria-label="上一页"><i-c n="arrow-left"></i-c></button>
            <select :value="page.id" @change="openPage(Number($event.target.value))" aria-label="目录页码" :disabled="!!busy">
              <option v-for="p in allPages" :value="p.id">第 {{p.number}} / {{allPages.length}} 页</option>
            </select>
            <button :disabled="page.number>=allPages.length || !!busy" @click="openPage(allPages[page.number].id)" aria-label="下一页"><i-c n="arrow-right"></i-c></button>
            <span class="grow"></span>
            <button @click="zoom=Math.max(.75,zoom-.25)" aria-label="缩小">−</button>
            <button @click="zoom=1" title="重置缩放">{{Math.round(zoom*100)}}%</button>
            <button @click="zoom=Math.min(4,zoom+.25)" aria-label="放大">＋</button>
            <a :href="pageImage(page.id)" target="_blank" rel="noopener" aria-label="在新标签页查看图片"><i-c n="external-link"></i-c></a>
          </div>
          <div class="cat-viewport" ref="viewport">
            <div class="cat-sheet" :style="{width: (zoom*100)+'%'}">
              <img :src="pageImage(page.id)" :width="page.width" :height="page.height" :alt="doc.filename+' 第 '+page.number+' 页'">
              <span class="cat-highlight" v-if="box" :style="mark"></span>
            </div>
          </div>
          <div class="cat-caption">
            <small>{{page.language}} · {{page.method}} · {{page.width}} × {{page.height}}</small>
            <button class="link" @click="useAsset(page.assets[0].id)" :disabled="!!busy">按整页找相似图</button>
          </div>
        </div>
        <div class="cat-detail">
          <div class="cat-tools cat-detail-actions">
            <span class="grow">{{stamp}}</span>
            <button class="secondary" @click="startAction('product')" :disabled="!!busy"><i-c n="package"></i-c>录入产品</button>
            <button class="primary" @click="startAction('study')" :disabled="!!busy">发起研究<i-c n="arrow-right"></i-c></button>
          </div>
          <p v-if="page.warning" class="cat-warning">{{page.warning}}</p>
          <div class="cat-pick" v-if="Object.keys(selection).length || action">
            <div class="flex">
              <b class="grow">{{selection.asset_id?'已选图片区域':Object.keys(selection).length?'已选原文':'使用整页'}}</b>
              <button class="link" @click="clearSelection" :disabled="!!busy">{{Object.keys(selection).length?'改用整页':'关闭'}}</button>
            </div>
            <p>{{pick.raw.slice(0,380) || '所选区域没有可读文字，请依据图片手动填写。'}}{{pick.raw.length>380?'…':''}}</p>
            <div class="cat-tags" v-if="pick.attributes.length">
              <span v-for="a in pick.attributes" class="pill">{{a.name}} · {{a.value}}</span>
            </div>
          </div>
          <form v-if="action" ref="actionBox" class="cat-form" @submit.prevent="save">
            <template v-if="action==='product'">
              <h3>加入我方产品库</h3>
              <small>请确认这项产品可由我方供应，并核对型号、单位和起订量。已有型号不会被覆盖。</small>
              <label>产品名称<input required maxlength="160" v-model.trim="product.name" placeholder="如 白色尼龙定向脚轮"></label>
              <div class="cat-fields">
                <label>型号<input required maxlength="100" v-model.trim="product.model" list="cat-skus" placeholder="选择或填写型号"></label>
                <datalist id="cat-skus"><option v-for="m in models" :value="m"></option></datalist>
                <label>起订量（件）<input type="number" required min="1" max="1000000000" v-model.number="product.moq" placeholder="请核实后输入"></label>
              </div>
              <label>供货规格<textarea rows="4" v-model.trim="product.specs" maxlength="2000" placeholder="逐项核实材质、尺寸、认证等信息"></textarea></label>
              <small v-if="pick.models.length>1">这段资料出现了多个型号。请只录入所选型号的参数，也可先选一行表格。</small>
            </template>
            <template v-else>
              <h3>从这段资料开始研究</h3>
              <label>研究目标<textarea rows="3" v-model.trim="task.goal" required maxlength="2000"></textarea></label>
              <div class="cat-fields">
                <label>关联我方产品<select v-model="task.product_id"><option :value="null">{{task.parent_id?'沿用上级研究':'暂不关联'}}</option>
                  <option v-for="p in products" :value="p.id">{{p.model}} · {{p.name}}</option></select></label>
                <label>目标市场<input v-model.trim="task.market" maxlength="120" placeholder="如 英国"></label>
              </div>
              <label>研究归属<select v-model="task.parent_id"><option :value="null">独立研究</option><option v-for="s in studies" :value="s.id">从「{{s.goal}}」开分支</option></select></label>
              <label>公开搜索词（可选）<input v-model.trim="task.query" maxlength="260" placeholder="填写搜索词后自动寻找新企业"></label>
              <small>留空会将所选资料保存为研究起点。填写搜索词可自动寻找新企业，目标中的网址也会被采集。这里不会启用云端模型。</small>
            </template>
            <div class="actions">
              <button class="secondary" type="button" @click="action=''" :disabled="!!busy">取消</button>
              <button class="primary" :disabled="!!busy">{{action==='product'?'确认录入':'创建研究'}}</button>
            </div>
          </form>
          <template v-else>
            <div class="tabs">
              <button v-for="t in pageTabs" :class="{current:tab===t[0]}" @click="tab=t[0]">
                {{t[1]}}<span v-if="t[0]==='tables'">{{page.tables.length}}</span><span v-if="t[0]==='pictures'">{{page.assets.length}}</span>
              </button>
            </div>
            <div v-if="tab==='text'" class="cat-panel">
              <div class="cat-tags" v-if="page.models.length || page.specs.length">
                <button class="pill" v-for="m in page.models" @click="back();resetPhoto();q=m;kind='';search()">{{m}} <i-c n="search"></i-c></button>
                <span class="pill" v-for="s in page.specs" :title="s.type+' · '+s.raw">{{s.value}}</span>
              </div>
              <small>以上为全页候选项，可能涉及多个型号。选择原文块查看位置和对应参数。</small>
              <div class="cat-text" v-if="page.blocks.length">
                <button v-for="(b,i) in page.blocks" :class="{chosen:selection.block_index===i}" @click="select({block_index:i},b.bbox)">
                  <span>{{b.text}}</span><small v-if="b.method==='OCR'" :class="{'cat-low':b.confidence<.78}">{{Math.round(100*b.confidence)}}%</small>
                </button>
              </div>
              <p v-else class="empty">请在左侧核对图片，或打开云端读图。</p>
            </div>
            <div v-else-if="tab==='tables'" class="cat-panel">
              <small v-if="page.tables.length">按行选择型号，左侧同步标出原始位置。请核对跨行、合并单元格及表头单位。</small>
              <article v-for="(t,ti) in page.tables" class="cat-table">
                <div class="flex"><b>表 {{ti+1}}</b><small class="grow">{{t.method}}</small><button class="link" @click="copyTable(t)">复制表格</button></div>
                <div class="cat-scroll">
                  <table><tbody><tr v-for="(row,ri) in t.rows" :class="{'cat-selected':selection.table_index===ti && selection.row_index===ri}" @click="chooseRow(ti,ri)">
                    <td><button class="link" @click.stop="chooseRow(ti,ri)" :aria-label="'选择表 '+(ti+1)+' 第 '+(ri+1)+' 行'">{{ri+1}}</button></td>
                    <td v-for="cell in row">{{cell===null?'':cell}}</td>
                  </tr></tbody></table>
                </div>
              </article>
              <div v-if="!page.tables.length" class="empty">未找到可靠网格，可从原文选择文字块。</div>
            </div>
            <div v-else-if="tab==='pictures'" class="cat-panel">
              <small>打开局部图或选它搜索同类产品。图旁文字只用于查找，型号需要回到参数表确认。</small>
              <div class="cat-images">
                <article v-for="a in page.assets" :class="{chosen:region?.id===a.id}">
                  <button @click="chooseImage(a)"><img loading="lazy" :src="thumbnail(a.id)" :alt="a.kind"><b>{{a.kind}}</b></button>
                  <div class="flex"><button class="link" @click="useAsset(a.id)">以图找货</button>
                    <a :href="thumbnail(a.id)+'?full=true'" target="_blank" rel="noopener">看大图</a></div>
                </article>
              </div>
              <small v-if="region?.caption">邻近文字 · {{region.caption}}</small>
            </div>
            <div v-else-if="tab==='sources'" class="cat-panel">
              <h3>原件及关联研究</h3>
              <article v-for="s in linked" class="cat-source">
                <a v-if="web(s.source)" :href="s.source" target="_blank" rel="noopener noreferrer">{{s.source}}</a>
                <b v-else>{{s.source}}</b>
                <small>{{s.created}} UTC · {{s.page_id?'关联本页':'关联整份文件'}}</small>
                <button v-if="s.study_id" class="link" @click="$root.go('study',s.study_id,false)">{{s.goal}} ↗</button>
              </article>
              <article v-for="p in page.products" class="cat-source"><b>{{p.name}} · {{p.model}}</b>
                <small>已录入产品库 · {{p.locator}}</small>
                <button class="link" @click="$root.go('products',null,false)">查看我方产品</button>
              </article>
              <small class="cat-digest">原件 SHA-256　{{doc.digest}}</small>
            </div>
            <div v-else class="cat-panel">
              <form class="cat-form" @submit.prevent="analyze">
                <h3>仅解读当前一页</h3>
                <small>需在 AI 设置中启用图像输入。解读按选定研究的共享预算计费，单独标记为待核实。</small>
                <label>记入哪项研究<select v-model="vision.study_id" required>
                  <option :value="null" disabled>选择已创建的研究</option>
                  <option v-for="s in studies" :value="s.id">{{s.goal}}</option>
                </select></label>
                <label>希望核对什么<textarea rows="3" v-model.trim="vision.question" required maxlength="900"></textarea></label>
                <label class="cat-consent"><input type="checkbox" v-model="vision.consent" required>
                  同意将第 {{page.number}} 页图片和问题发送给已配置的云端模型，使用该研究预算。</label>
                <button class="primary" :disabled="!!busy || !vision.study_id || !vision.consent">发送这一页并解读</button>
              </form>
              <article class="cat-source" v-for="v in page.readings">
                <b>{{v.model}} · 待核实</b><small>{{v.created}} UTC　{{v.cost==null?'费用待核对':'约 ¥'+Number(v.cost).toFixed(5)}}</small>
                <p>{{v.prompt}}</p><div class="cat-answer">{{v.body}}</div>
              </article>
            </div>
          </template>
        </div>
      </div>
    </div>
  </template>
</section>
    `,
  };
})();

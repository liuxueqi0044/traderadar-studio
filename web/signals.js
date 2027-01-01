window.TradeSignals = {
  props: {sid:Number, watchMode:Boolean},
  data(){return {
    sources:{uk:'英国中标',ted:'欧盟 TED',trade:'进出口趋势',lei:'法人关系'},
    form:{source:'uk',query:'',year:new Date().getFullYear()-1,country:'',flow:'M',limit:6},
    checked:[],rows:[],parents:{},busy:false,error:'',searched:false,
    watch:{kind:'web',target:'',title:'',keyword:'',study_id:this.sid||null,interval_h:24,options:{}},
    watches:[],events:[],current:null,selected:this.sid||null,pid:null,auto:false,submitting:false,showAdd:false,handle:null
  }},
  computed:{
    placeholder(){return {uk:'英文关键词、公告网址或编号，例如 011893-2026',ted:'关键词、8 位 CPV 或公告编号',trade:'HS 编码，例如 830220',lei:'企业法定名称或 20 位 LEI'}[this.form.source]},
    chosen(){return this.rows.filter(r=>this.checked.includes(r.id))},
    names(){return [...new Set(this.chosen.flatMap(r=>r.suppliers||[]))]},
    archive(){return this.$root.studies.filter(s=>!s.demo)},
    reference(){return {uk:'https://www.gov.uk/government/publications/open-contracting',ted:'https://docs.ted.europa.eu/api/latest/search.html',lei:'https://www.gleif.org/en/lei-data/gleif-api',trade:'https://comtrade.un.org/'}[this.form.source]}
  },
  mounted(){if(this.watchMode){this.refreshWatches();this.handle=setInterval(()=>{if(!document.hidden)this.refreshWatches()},5000)}else this.recent()},
  beforeUnmount(){clearInterval(this.handle)},
  methods:{
    money(value){return Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2})},
    dt(t){return this.$root.date(t)},
    pick(s){this.form.source=s;this.form.query='';this.form.country=s==='trade'?'826,276,250':'';this.rows=[];this.checked=[];this.searched=false;this.error=''},
    async recent(){this.rows=await api('signals/recent'+(this.sid?'?sid='+this.sid:''));this.checked=[];this.searched=false},
    async run(example){
      if(example)this.form.query={uk:'011893-2026',ted:'trolleys',trade:'830220',lei:'Siemens'}[this.form.source];
      this.error='';this.checked=[];this.busy=true;this.searched=true;this.rows=[];
      try{this.rows=(await api('signals/search',this.form)).items}
      catch(e){this.error=e.message}finally{this.busy=false}
    },
    async parent(r,rel){this.parents[r.code+rel]=await api('signals/company/'+r.code+'/'+rel)},
    async attach(){
      this.submitting=true;
      try{const r=await api('signals/attach',{ids:this.checked,study_id:this.selected,product_id:this.pid,investigate:this.auto&&!!this.names.length});
        this.$root.notify('已关联 '+this.checked.length+' 条资料，记录 '+r.companies.length+' 家供应方'+(r.duplicates?.length?'，请核对疑似重复企业':''));
        if(r.duplicates?.length)this.$root.go('intel',r.duplicates[0].oid,false);
        else this.$root.go('study',r.id,false)}finally{this.submitting=false}
    },
    async watchSearch(){
      const f=this.form;
      await api('signals/watches',{kind:f.source,title:this.sources[f.source]+' · '+(f.query||'近期项目'),target:f.query,study_id:this.selected,interval_h:24,options:{...f}});
      this.$root.go('watch',null,false)
    },
    async refreshWatches(){let r=await api('signals/watches');this.watches=r.watches;this.events=r.events;this.$root.unread=r.unread},
    async add(){if(!this.watch.target)return;await api('signals/watches',this.watch);this.watch.target=this.watch.title=this.watch.keyword='';this.showAdd=false;await this.refreshWatches();this.$root.notify('正在获取第一份快照')},
    async action(w,a){await api('signals/watches/'+w.id+'/'+a,{});await this.refreshWatches()},
    async open(e){this.current=await api('signals/events/'+e.id);if(!e.seen)await this.action({id:e.watch_id},'read')},
    async follow(e){let r=await api('studies',{goal:'跟踪变化 · '+e.title,parent_id:e.study_id,kind:'网页变化',text:e.diff,urls:e.kind==='web'?[e.target]:[],force:true});this.$root.go('study',r.id,false)}
  },
  template:`
  <section class="tr-signals">
    <template v-if="!watchMode">
      <div class="headline" v-if="!sid"><div><h1>市场情报</h1><p>从合同、贸易数据和法人记录，发现可以追查的企业与市场。</p></div><button class="secondary" @click="$root.go('watch')"><i-c n="satellite-dish"></i-c>持续观察</button></div>
      <div class="tabs"><button v-for="(n,k) in sources" :class="{current:form.source===k}" :disabled="busy" @click="pick(k)">{{n}}</button></div>
      <form class="tr-panel" @submit.prevent="run(false)">
        <div class="tr-row">
          <label class="tr-grow">{{form.source==='trade'?'商品编码':form.source==='lei'?'法人检索':'公告检索'}}<input :placeholder="placeholder" v-model.trim="form.query" :required="['lei','trade'].includes(form.source)" maxlength="240"></label>
          <label v-if="form.source==='ted'">采购国<input style="max-width:130px" maxlength="3" v-model="form.country" placeholder="如 DEU"></label>
          <template v-if="form.source==='trade'">
          <label>报告国代码<input required placeholder="826,276,250" v-model="form.country"></label>
          <label>截止年<input type="number" min="1965" max="2100" required v-model.number="form.year" style="max-width:110px"></label>
          <label>流向<select v-model="form.flow"><option value="M">进口</option><option value="X">出口</option></select></label>
          </template>
          <label v-else>条数<input style="max-width:76px" type="number" min="1" max="25" v-model.number="form.limit" required></label>
          <button class="primary" :disabled="busy"><i-c n="search"></i-c>{{busy?'检索中…':'查公开数据'}}</button>
        </div>
        <div class="tr-row tr-foot">
          <span class="tr-grow">{{form.source==='trade'?'按年读取 4 年公开预览。英国 826，德国 276，法国 250。缺失年份不作零值处理。':form.source==='lei'?'法人记录用于识别主体和母公司，不据此判定采购关系。':'合同金额可能涵盖多个标段。是否外购零件，需继续核对。'}}</span>
          <a target="_blank" :href="reference" rel="noreferrer">来源说明 ↗</a>
          <button type="button" class="link" :disabled="busy" @click="run(true)">试查{{ {uk:'英国笼车合同',ted:'手推车项目',trade:'脚轮进口额',lei:'Siemens'}[form.source] }}</button>
        </div>
      </form>
      <div v-if="error" class="callout tr-error">{{error}}</div>
      <div class="tr-row tr-toolbar">
        <h3>{{searched?'检索结果':sid?'已关联的情报':'近期查过的资料'}} · {{rows.length}}</h3><span class="grow"></span>
        <button v-if="searched" class="link" :disabled="busy" @click="recent">查看历史</button>
        <button v-if="searched&&!error&&!busy" class="secondary" @click="watchSearch"><i-c n="plus"></i-c>每天观察这次查询</button>
        <button v-if="rows.length" class="link" @click="checked=checked.length===rows.length?[]:rows.map(x=>x.id)">{{checked.length===rows.length?'取消全选':'全选'}}</button>
      </div>
      <div v-if="!rows.length&&!error" class="empty"><i-c n="file-search"></i-c><h3>{{busy?'正在读取公开数据':searched?'未查到相符记录':'选择上方数据源，试查一次'}}</h3><p>{{busy&&form.source==='trade'?'按年度查询，限流时会自动等待。':placeholder}}</p></div>
      <article v-for="r in rows" :key="r.id" class="tr-signal" :class="{picked:checked.includes(r.id)}">
        <input type="checkbox" v-model="checked" :value="r.id" :aria-label="'选择 '+r.title">
        <div style="min-width:0;flex:1">
          <div class="tr-row"><span class="tag done">{{r.event}}</span><small>{{sources[r.source]}} · {{r.country}}　{{r.publish_date}}　{{r.code}}</small><span class="grow"></span><a :href="r.url" target="_blank" rel="noreferrer">查看原文 ↗</a></div>
          <h3><label><input class="sr" type="checkbox" :checked="checked.includes(r.id)" @change="checked=checked.includes(r.id)?checked.filter(id=>id!==r.id):[...checked,r.id]" tabindex="-1">{{r.title}}</label></h3>
          <p v-if="r.buyer">采购方　{{r.buyer}}</p>
          <p v-if="r.suppliers?.length"><b>公告所列供应方</b>　{{r.suppliers.join(' · ')}}</p>
          <p v-if="r.start">合同期　{{r.start}} 至 {{r.end||'待核实'}}</p>
          <div class="tr-row" v-if="r.amount!=null"><b>{{money(r.amount)}} {{r.currency}}</b><span class="pill" v-if="r.change!=null">同比 {{r.change>0?'+':''}}{{r.change}}%</span></div>
          <div class="tr-bars" v-if="r.years"><div v-for="p in r.years"><span>{{p.year}}</span><div><i :style="{width:(p.value/Math.max(1,...r.years.map(y=>y.value))*100)+'%'}"></i></div><b>{{money(p.value)}}</b></div></div>
          <p v-if="r.excerpt" class="tr-excerpt">{{r.excerpt}}</p>
          <div v-for="rel in r.parents" class="tr-row"><button class="link" @click="parent(r,rel)">{{rel==='direct-parent'?'查直接母公司':'查最终母公司'}}</button><a v-if="parents[r.code+rel]" :href="parents[r.code+rel].url" target="_blank" rel="noreferrer">{{parents[r.code+rel].name}} ↗</a></div>
        </div>
      </article>
      <div v-if="checked.length" class="tr-selection tr-row"><b>已选 {{checked.length}} 条</b>
        <select aria-label="关联研究" v-model="selected"><option :value="null">创建新研究</option><option v-for="s in archive" :value="s.id">{{s.goal}}</option></select>
        <select v-if="!selected" aria-label="关联产品" v-model="pid"><option :value="null">暂不关联产品</option><option v-for="p in $root.products" :value="p.id">{{p.model}}</option></select>
        <label v-if="names.length" class="check"><input type="checkbox" v-model="auto">继续搜 {{Math.min(20,names.length)}} 家供应方</label>
        <button class="primary" :disabled="submitting" @click="attach">加入研究<i-c n="arrow-right"></i-c></button>
      </div>
    </template>
    <template v-else>
      <div class="headline"><div><h1>持续观察</h1><p>对比公开网页与市场查询的前后变化。本机服务运行时定期检查。</p></div>
      <div class="actions"><button class="secondary" @click="$root.go('signals')">观察数据源</button><button class="primary" @click="showAdd=!showAdd"><i-c n="plus"></i-c>观察网页</button></div></div>
      <form class="tr-panel" v-if="showAdd||!watches.length" @submit.prevent="add">
        <div class="tr-row"><label class="tr-grow">网页或 PDF 地址<input v-model.trim="watch.target" required placeholder="如企业新品、代理名单、供应商招募或产品目录"></label><label>名称<input v-model="watch.title" placeholder="可选"></label></div>
        <div class="tr-row"><label class="tr-grow">变化关键词<input v-model="watch.keyword" placeholder="用逗号分隔，留空关注全部变化"></label>
        <label>检查间隔（小时）<input type="number" min="1" max="8760" required v-model.number="watch.interval_h" style="width:130px"></label>
        <label>关联研究<select v-model="watch.study_id"><option :value="null">只看动态</option><option v-for="s in archive" :value="s.id">{{s.goal}}</option></select></label>
        <button class="primary">保存并建立基线</button></div>
      </form>
      <article class="tr-panel tr-watch" v-for="w in watches">
        <div class="tr-row"><span class="tag" :class="w.enabled&&w.state==='done'?'done':w.state==='failed'?'partial':'neutral'">{{!w.enabled?'暂停中':({running:'检查中',done:'已检查',failed:'需重试',queued:'排队中'})[w.state]}}</span><h3 class="tr-grow">{{w.title}}</h3>
        <button class="link" @click="action(w,w.enabled?'pause':'resume')">{{w.enabled?'暂停':'恢复'}}</button>
        <button :disabled="w.state==='running'" class="secondary" @click="action(w,'check')">立即检查</button></div>
        <p><a v-if="w.kind==='web'" :href="w.target" rel="noreferrer" target="_blank">{{w.target}}</a><span v-else>{{sources[w.kind]}} · {{w.target}}</span></p>
        <small>每 {{w.interval_h}} 小时　{{w.checked?'上次 '+dt(w.checked):'尚未取得快照'}}　{{w.enabled?'下次 '+dt(w.next_at):''}}　{{w.keyword}}</small><p class="tr-error" v-if="w.last_error">{{w.last_error}}</p>
      </article>
      <div class="tr-row tr-toolbar"><h3>变化记录</h3><span class="grow"></span><button class="link" @click="refreshWatches">刷新</button></div>
      <div v-if="!events.length" class="empty"><i-c n="history"></i-c><p>获取首份快照后，变化内容会在这里保留。</p></div>
      <article v-for="e in events" class="tr-event">
        <div class="tr-row"><span class="tag" :class="!e.seen?'reopen':'neutral'">{{e.event}}</span><b class="tr-grow">{{e.title}}</b><small>{{dt(e.created)}}</small><button class="link" @click="open(e)">看版本</button><button v-if="e.event!=='建立基线'" class="secondary" @click="follow(e)">沿变化调查</button></div>
        <pre v-if="current?.id!==e.id">{{e.diff.slice(0,380)}}</pre>
        <template v-else><p><small>加号为新增行，减号为移除行。页面删减不能证明企业停止采购。</small></p>
        <pre class="tr-full"><span v-for="line in e.diff.split('\\n')" :class="line.startsWith('+')?'tr-plus':line.startsWith('-')?'tr-minus':''">{{line}}<br></span></pre>
        <div class="tr-comparison"><details v-if="current.previous"><summary>上一版 · {{dt(current.previous.created)}}</summary><pre>{{current.previous.snapshot}}</pre></details><details><summary>此版 · {{dt(e.created)}}</summary><pre>{{current.snapshot}}</pre></details></div></template>
      </article>
    </template>
  </section>`
};

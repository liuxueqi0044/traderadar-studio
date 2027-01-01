/* Business intelligence uses the same studies, companies and evidence as the rest of Studio. */
(() => {
  const source = {
    props: ["entry"],
    computed: {
      safe() { return /^https?:\/\/[^/\s]+/i.test(this.entry.source || ""); },
    },
    template: `<div v-if="entry" class="ti-source">
      <details v-if="entry.preview || entry.quote?.length>210" :key="entry.quote" class="ti-excerpt">
        <summary><span>{{(entry.preview || entry.quote).slice(0,140)}}…</span><b>展开摘录</b><b>收起摘录</b></summary>
        <blockquote>{{entry.quote}}</blockquote>
      </details>
      <blockquote v-else>{{entry.quote}}</blockquote>
      <small><a v-if="safe" :href="entry.source" target="_blank" rel="noopener noreferrer">{{entry.source}} ↗</a><span v-else>{{entry.source}}</span>　{{entry.location}}　{{(entry.observed||entry.created||"").slice(0,10)}}</small>
    </div>`,
  };
  const makeQuery = (options) => {
    const params = new URLSearchParams();
    Object.entries(options).forEach(([key, val]) => {
      if (val !== null && val !== undefined && val !== "") params.set(key, val);
    });
    return "?" + params.toString();
  };
  const paths = [["product","产品下游","boxes"],["competitor","竞品渠道","network"],["customer","相似客户","users"]];
  const names = {product:"产品下游",competitor:"竞品渠道",customer:"相似客户",question:"直接研究"};
  const initial = () => ({
    tab: "today", busy: false, error: "", board: {items:[],counts:{},products:[],paths:[],total:0,size:30},
    q:"",status:"",page:1,pid:null,card:null,trial:null,requirement:{details:"",source:""},
    graph: {neighbors:[],edges:[],choices:[],common:[],aliases:[]},nodeSearch:"",offset:0,graphPage:0,
    editing:null,alias:{alias:"",source:""},factFilter:"",relationFilter:"", edgeId:null,results:null,edgeLimit:24,commonLimit:12,
    request:{mode:"product",oid:null,product_id:null,seed:"",market:"",sid:null},
    choices:[],urls:[],limit:5,seq:0,parentSid:null,showConditions:false,merge:{other:null,reason:""},
  });
  window.TradeIntel = {
    components: { "ti-source":source },
    props: { mode: {type:String,default:"intel"}, sid: [Number,String],oid:[Number,String] },
    data(){return {...initial(),paths,names};},
    computed:{
      demo(){return !!this.$root.demo;},
      embedded(){return this.$root.modal==="lead" && !!this.oid;},
      nav(){return [...(this.mode==="today"?[["today","今日机会"]]:[]),["archive","企业与产品"],["network","关系图谱"],["discover","发现客户"],["paths","路径效果"]];},
      visibleEdges(){return this.graph.edges.filter(e=>!this.factFilter||e.status===this.factFilter);},
      leaves(){return this.graph.neighbors.slice(this.graphPage*6,this.graphPage*6+6);},
      stats(){return ["可重谈","可跟进","近 24 小时","待核实","只差一项","需复核"];},
      products(){return this.board.products;},
      studies(){return this.$root.studies || [];},
      records(){return this.choices.length?this.choices:this.board.items;},
      graphHeight(){return Math.max(154,this.leaves.length*68+12);},
      others(){
        if(!this.card)return [];
        const existing=new Set([this.card.company_id,...this.card.linked_members.map(x=>x.company_id)]);
        const fallback=this.card.duplicates.map(x=>({...x,company_id:x.id,id:x.oid}));
        return Array.from(new Map([...fallback,...this.records].filter(x=>!existing.has(x.company_id)).map(x=>[x.company_id,x])).values());
      },
      graphY(){return this.graphHeight/2;},
    },
    watch:{
      mode:"reset", sid:"reset", oid:"reset", demo:"reset",
      "$root.modal"(now,was){if(was==="lead" && !now && !this.embedded)this.reload();},
    },
    mounted(){this.reset();},
    beforeUnmount(){clearTimeout(this._typing);this.seq++;},
    methods:{
      async run(fn) {
        const token=++this.seq;
        this.busy=true; this.error="";
        try { await fn(token); }
        catch(e) {if(this.seq===token)this.error=e.message||"暂时无法读取资料"; }
        finally { if(this.seq===token)this.busy=false; }
      },
      async reset(){
        const seq=this.seq+1;
        Object.assign(this,initial(),{seq,tab:this.mode==="today"?"today":this.oid||this.sid?"archive":"network"});
        this.parentSid=Number(this.sid)||null;
        await this.run(async t=>{
          await this.getRows(t);
          if(t!==this.seq)return;
          const id=Number(this.oid)||this.board.items[0]?.id;
          if(this.tab==="archive"&&id) await this.getCard(id,null,t);
          if(this.tab==="network") await this.getGraph(null,t);
          this.request.product_id=this.card?.product_id||this.products[0]?.id||null;
          this.request.market=this.studies.find(s=>s.id===this.parentSid)?.market||"";
        });
      },
      async getChoices(){
        const demo=this.demo;
        const choices=await api("intel/choices"+makeQuery({demo}));
        if(this.demo===demo)this.choices=choices;
      },
      async getRows(token){
        const resp=await api("intel/today"+makeQuery({sid:this.sid,demo:this.demo,q:this.q,status:this.status,pid:this.pid,page:this.page}));
        if(token!==this.seq)return;
        this.board=resp;
      },
      reload(){
        this.choices=[];
        return this.run(async t=>{
          await this.getRows(t); if(t!==this.seq)return;
          if(this.tab==="archive"&&(this.card?.id||this.board.items.length))await this.getCard(this.card?.id||this.board.items[0].id,this.trial,t);
          if(this.tab==="network")await this.getGraph(this.graph.center?.id,t);
          if(this.tab==="discover")await this.getChoices();
        });
      },
      switchTo(tab){
        this.tab=tab; this.error="";
        if(tab==="network")return this.network(this.card?.node||this.graph.center?.id);
        if(tab==="archive"&&!this.card&&this.board.items.length)return this.inspect(this.board.items[0].id);
        if(tab==="discover"&&!this.results){
          this.request.product_id=this.card?.product_id||this.products[0]?.id||null;
          if(this.request.product_id)return this.suggest();
          if(!this.choices.length)return this.run(()=>this.getChoices());
        }
      },
      pickStatus(s){this.status=this.status===s?"":s;this.tab="today";this.filter();},
      filter(page=1){this.page=page;return this.run(t=>this.getRows(t));},
      typing(network=false){
        clearTimeout(this._typing);
        this._typing=setTimeout(()=>{if(network){this.offset=0;this.network();}else this.filter();},280);
      },
      async getCard(id,pid,token){
        const [result]=await Promise.all([api("intel/company/"+id+makeQuery({pid})),this.choices.length?null:this.getChoices()]);
        if(token!==this.seq)return;
        this.card=result;this.trial=pid;this.merge={other:result.duplicates[0]?.id||null,reason:""};
        this.requirement={details:result.requirements[0]?.details||"",source:result.requirements[0]?.source||""};
        this.parentSid=Number(this.sid)||result.studies[0]?.id||null;
      },
      inspect(id,pid=null){
        this.tab="archive";this.showConditions=false;
        if(id!==this.card?.id)this.card=null;
        return this.run(t=>this.getCard(id,pid,t));
      },
      confirmMatch(d){
        const current=this.card;
        const site=d.domain||current.domain||"双方暂无官网";
        if(!window.confirm(`确认「${current.name}」与「${d.name}」属于同一企业？\n${site} · ${d.reason}\n将合并查看，原档和反馈保留，可撤销。`))return;
        return this.linkIdentity(null,{keeper:d.keeper,attached:d.attached,reason:`用户确认 · ${d.reason} · ${site}`});
      },
      linkIdentity(undo=null,proposal=null){
        return this.run(async t=>{
          if(undo)await api("intel/links/"+undo+"/undo",{});
          else await api("intel/links",proposal||{keeper:this.card.company_id,attached:this.merge.other,reason:this.merge.reason});
          await this.getCard(this.card.id,this.trial,t);await this.getRows(t);
          this.$root.notify(undo?"已撤销并查，原档案分别保留":"已合并查看，同一产品的机会按一家企业显示");
        });
      },
      createOffer(){
        if(!this.card?.tentative||!this.card?.product?.id)return;
        return this.run(async t=>{
          const result=await api("opportunities/"+this.card.id+"/offer",{product_id:this.card.product.id});
          await this.$root.refresh();
          if(t!==this.seq)return;
          this.status="";this.pid=null;this.q="";this.page=1;this.choices=[];
          await this.getRows(t);
          if(t!==this.seq)return;
          this.$root.notify(result.existed?"已打开该型号的已有机会":"已为此型号建立新机会，原记录保留");
          await this.inspect(result.id);
        });
      },
      saveRequirements(){
        return this.run(async t=>{
          await api("intel/company/"+this.card.id+"/requirements",this.requirement);
          await this.getCard(this.card.id,this.trial,t);
          await this.getRows(t);
          this.showConditions=false;this.$root.notify("已记录客户条件并重新对照供货方案");
        });
      },
      async drawer(id,tab="来源证据"){
        if(this.embedded && this.$root.lead?.id===id){this.$root.leadTab=tab;return;}
        await this.$root.openLead(id);this.$root.leadTab=tab;
      },
      async getGraph(id,token){
        const net=await api("intel/network"+makeQuery({demo:this.demo,sid:this.sid,q:this.nodeSearch,node:id,offset:this.offset,relation:this.relationFilter}));
        if(token!==this.seq)return;
        this.graph=net;this.graphPage=0;this.editing=null;this.factFilter="";this.edgeId=null;this.edgeLimit=24;this.commonLimit=12;
      },
      network(id){
        this.tab="network";
        return this.run(t=>this.getGraph(id,t));
      },
      stepGraph(change){this.offset=Math.max(0,this.offset+change*60);this.network();},
      leafY(i){return this.graphY+(i-(this.leaves.length-1)/2)*68;},
      showFact(id){
        this.edgeId=id; this.factFilter="";this.edgeLimit=Math.max(this.edgeLimit,this.graph.edges.findIndex(x=>x.id===id)+1);
        this.$nextTick(()=>this.$el.querySelector("#tr-fact-"+id)?.scrollIntoView({behavior:"smooth",block:"nearest"}));
      },
      edit(e,corrects=false){
        const origin=e?.src||this.graph.center.id;
        this.editing={src:origin,relation:e?.relation||"经销",target:e?.dst_name||"",kind:e?.dst_kind||"品牌",
          target_id:e&&!corrects?e.dst:null,source:"",location:"",quote:"",url:"",region:e?.region||"",
          event_date:e?.event_date||null,until_date:e?.until_date||null,polarity:e?(corrects?e.polarity:-1):1,
          corrects:corrects?e.id:null,study_id:Number(this.sid)||e?.study_id||null};
        this.$nextTick(()=>this.$refs.editor?.scrollIntoView({behavior:"smooth",block:"nearest"}));
      },
      saveFact(){
        return this.run(async t=>{
          let data={...this.editing,event_date:this.editing.event_date||null,until_date:this.editing.until_date||null};
          await api("intel/facts",data);
          await this.getGraph(this.graph.center.id,t);await this.getRows(t);
          if(this.card)await this.getCard(this.card.id,this.trial,t);
          this.$root.notify("已更新判断，原始资料和历史版本仍可查阅");
        });
      },
      saveAlias(){
        return this.run(async t=>{
          await api("intel/aliases",{node_id:this.graph.center.id,...this.alias});
          this.alias={alias:"",source:""};await this.getGraph(this.graph.center.id,t);
        });
      },
      find(mode,model=null,seed=""){
        const card=model||this.card;
        this.tab="discover"; this.urls=[];this.results=null;
        this.request={mode,oid:mode==="customer"||mode==="competitor"?(card?.id||null):null,
          product_id:card?.product_id||this.products[0]?.id||null,seed,
          market:this.request.market||this.studies.find(s=>s.id===this.parentSid)?.market||card?.country||"",sid:this.parentSid};
        return this.suggest();
      },
      pivot(){
        const n=this.graph.center;
        if(n.kind==="企业"&&n.oid)return this.find("competitor",{id:n.oid,product_id:this.card?.product_id});
        if(n.kind==="联系人"){this.error="请先选择企业或品牌。联系方式不会进入公开检索词。";return;}
        this.request.mode=n.kind==="品牌"||n.kind==="企业"||n.kind==="站点"?"competitor":"product";
        this.request.seed=n.kind==="站点"?n.url||n.name:n.name;
        this.request.oid=null;this.tab="discover";this.suggest();
      },
      changeMode(m){
        this.request.mode=m;this.request.seed="";this.request.oid=null;this.results=null;this.urls=[];
      },
      suggest(){
        this.results=null;this.urls=[];
        return this.run(async t=>{
          const [data]=await Promise.all([api("intel/discover",{...this.request,sid:this.parentSid,demo:this.demo}),this.choices.length?null:this.getChoices()]);
          if(t!==this.seq)return;
          this.results=data;
          this.request.market=data.market||"";
          this.request.product_id=data.product_id||null;
        });
      },
      start(proposal=null,urls=[]){
        return this.run(async()=>{
          const data=await api("intel/start",{sid:this.parentSid,demo:this.demo,mode:this.request.mode,
              product_id:this.request.product_id,market:this.request.market,query:proposal?.query||"",
              focus:proposal?.focus||"查访渠道官网",reason:proposal?.reason||"回访名单中的官网，验证品牌关系及当地采购角色",
              urls,limit:this.limit});
          await this.$root.refresh();this.$root.go("study",data.id);
        });
      },
      level(v){return ["支持","已知参数相符","相符","满足","可重谈","可跟进","S","A"].includes(v)?"good":
        ["证据冲突","冲突","需复核","反例","不符","参数不符","条件未满足","仅有反例","待补齐"].includes(v)?"warn":"muted";},
      format(n){return Number(n||0).toLocaleString("zh-CN",{maximumFractionDigits:5});},
    },
    template: String.raw`
    <section class="tr-intel" :class="{'ti-embedded':embedded}" :aria-busy="busy">
      <div v-if="!embedded" class="ti-head">
        <div><h2 v-if="sid">关系与匹配</h2><h1 v-else>{{mode==='today'?'今日机会':'企业与产品档案'}}</h1>
        <p>{{mode==='today'?'按当前供货条件和客户反馈排序。目录中的型号只能说明业务相关，采购意向还需核实。':'把来自不同研究的企业、型号、品牌和渠道放在一起核对。'}}</p></div>
        <button class="secondary" :disabled="busy" @click="reload"><i-c n="refresh-cw"></i-c>刷新</button>
      </div>
      <nav class="ti-tabs" aria-label="商业档案视图">
        <button v-for="[key,name] in nav" :key="key" :class="{active:tab===key}" :aria-pressed="tab===key" @click="switchTo(key)">{{name}}</button>
      </nav>
      <div v-if="error" class="ti-alert" role="alert"><span>{{error}}</span><button @click="error=''" aria-label="关闭提示">×</button></div>
      <div v-if="busy" class="ti-pending" role="status"><span></span>正在读取资料</div>

      <template v-if="tab==='today'">
        <div class="ti-stats">
          <button v-for="label in stats" :key="label" :class="{active:status===label}" @click="pickStatus(label)" :aria-pressed="status===label">
            <span>{{label}}</span><strong>{{board.counts[label]||0}}</strong>
          </button>
        </div>
        <div class="ti-controls">
          <input type="search" aria-label="按企业或型号筛选" placeholder="搜索企业、角色或型号" v-model="q" @input="typing()">
          <select v-model="pid" aria-label="供货型号" @change="filter()"><option :value="null">全部我方型号</option><option v-for="p in products" :value="p.id">{{p.model}} · {{p.name}}</option></select>
          <select v-model="status" aria-label="机会状态" @change="filter()"><option value="">全部机会</option>
            <option v-for="s in [...stats,'条件未满足','暂缓','历史记录','参考样本']">{{s}}</option></select>
          <button class="secondary" @click="switchTo('discover')"><i-c n="radar"></i-c>发现客户</button>
        </div>
        <div v-if="!board.items.length && !busy" class="ti-empty">
          <i-c n="inbox"></i-c><h3>{{board.counts['全部']?'没有符合条件的客户':'先从一份产品目录或客户资料开始'}}</h3>
          <p>{{board.counts['全部']?'可清除筛选条件，查看其他机会。':'导入目录、访问官网或添加客户反馈后，这里会显示匹配依据和下一步。'}}</p>
          <button v-if="board.counts['全部']" class="secondary" @click="q='';status='';pid=null;filter()">清除筛选</button>
          <button v-else class="primary" @click="$root.go('home')">打开研究空间<i-c n="arrow-right"></i-c></button>
        </div>
        <div class="ti-list" v-else>
          <article class="ti-row" v-for="r in board.items" :key="r.id">
            <div class="ti-account">
              <div class="ti-line"><span class="ti-rank" :class="level(r.priority)" :title="'本次排序分 '+r.score">{{r.priority}}</span>
              <button class="ti-name" @click="inspect(r.id)">{{r.name}}</button></div>
              <small>{{[r.country,r.role].filter(Boolean).join(' · ')}}</small>
              <div class="ti-line"><span class="ti-tag" :class="level(r.status)">{{r.status}}</span><small v-if="r.stage!==r.status">{{r.stage}}</small></div>
            </div>
            <div class="ti-detail">
              <div class="ti-line"><b>{{r.tentative?'试算':'我方'}} {{r.target||'待选型'}}</b><span v-if="r.their_model">→ {{r.their_model}}</span><span class="ti-tag" :class="level(r.fit)">{{r.fit}}</span></div>
              <p>{{r.why.join('。')}}</p>
              <details v-if="r.proof"><summary>{{r.evidence_count}} 条记录 · {{r.sources}} 个来源{{r.counter_count?' · 含反例':''}}</summary><ti-source :entry="r.proof"></ti-source>
                <button class="link" @click="drawer(r.id)">查看全部依据</button></details>
            </div>
            <div class="ti-next"><b>{{r.action}}</b><small v-if="r.gaps.length">{{r.gaps.join(' · ')}}</small>
              <small v-if="r.feedback_note||r.outcome">最近反馈 · {{[r.outcome,r.feedback_note].filter(Boolean).join(' · ')}}</small><small v-if="r.due">计划复访 · {{r.due}}</small>
              <div class="ti-line"><button class="link" @click="inspect(r.id)">对照型号</button><button class="link" @click="drawer(r.id,'记录反馈')">记录反馈</button>
              <button v-if="r.actionable" class="link" @click="drawer(r.id,'外联草稿')">准备跟进</button>
              <button v-else class="link" @click="find(r.status==='参考样本'?'competitor':'customer',r)">继续查</button></div>
            </div>
          </article>
        </div>
        <div v-if="board.total" class="ti-foot"><small>{{board.total}} 条机会 · S / A 优先跟进，B 补充核实，C 暂不跟进。</small>
          <div class="ti-line" v-if="board.total>board.size"><button :disabled="page<=1" @click="filter(page-1)">上一页</button>{{page}} / {{Math.ceil(board.total/board.size)}}<button :disabled="page*board.size>=board.total" @click="filter(page+1)">下一页</button></div>
        </div>
      </template>


      <template v-if="tab==='archive'">
        <div v-if="!embedded" class="ti-controls ti-catalog-controls">
          <input type="search" aria-label="查找企业档案" placeholder="搜索企业、角色或型号" v-model="q" @input="typing()">
          <select :value="card?.id||''" aria-label="切换企业机会" @change="inspect(Number($event.target.value))">
            <option v-if="!card" value="" disabled>选择一家企业</option>
            <option v-if="card&&!board.items.some(r=>r.id===card.id)" :value="card.id">{{card.name}} · {{card.target||'未关联产品'}}</option>
            <option v-for="r in board.items" :key="r.id" :value="r.id">{{r.name}} · {{r.target||'未关联产品'}}</option>
          </select>
          <div class="ti-line" v-if="board.total>board.size"><button :disabled="page<=1" @click="filter(page-1)">上一页</button>{{page}} / {{Math.ceil(board.total/board.size)}}<button :disabled="page*board.size>=board.total" @click="filter(page+1)">下一页</button></div>
          <button v-if="card?.node" class="secondary" @click="network(card.node)"><i-c n="network"></i-c>关系图谱</button>
        </div>
        <p v-if="q&&!board.items.length" class="ti-hint">找不到匹配的企业，请换一个关键词。</p>
        <div v-if="!card && !busy" class="ti-empty"><h3>还没有可对照的企业产品</h3><p>有企业名称和来源的资料可以直接入档。经销商名单也可以先从图谱查看。</p>
          <div class="ti-line"><button class="primary" @click="$root.go('home')">导入资料</button><button class="secondary" @click="network()">浏览关系图谱</button></div>
        </div>
        <template v-if="card">
          <section class="ti-card ti-account-head">
            <div class="ti-line"><h2>{{card.name}}</h2><span class="ti-tag" :class="level(card.status)">{{card.status}}</span>
            <small>{{[card.country,card.domain,card.role].filter(Boolean).join(' · ')}}</small></div>
            <p>{{card.why.join('。')}}</p>
            <div class="ti-line"><b>{{card.action}}</b></div>
            <small v-if="card.gaps.length">{{card.gaps.join(' · ')}}</small>
            <div class="ti-line"><button class="secondary" @click="drawer(card.id)"><i-c n="files"></i-c>{{card.linked_members.length?'当前原档':card.evidence_count+' 条依据'}}</button>
              <button class="secondary" @click="drawer(card.id,'记录反馈')">记录反馈</button>
              <button v-if="card.actionable" class="primary" @click="drawer(card.id,'外联草稿')">准备跟进</button>
              <button class="link" @click="find('customer',card)">找相似企业 ↗</button><button class="link" @click="find('competitor',card)">查渠道 ↗</button>
            </div>
          </section>
          <details class="ti-identity" v-if="card.duplicates.length||others.length||card.links.length" :open="card.duplicates.length>0 || card.linked_members.length>0">
            <summary>{{card.duplicates.length?'发现 '+card.duplicates.length+' 家疑似重复企业':card.linked_members.length?'同一企业并查 · '+card.linked_names.length+' 份原档':'核对同一企业的其他档案'}}</summary>
            <p class="ti-hint">请核对官网和注册信息。确认后合并查看同一企业的证据和型号，并按产品去重。原档、反馈和批量表格仍保留，可撤销。</p>
            <div v-for="d in card.duplicates" :key="d.id" class="ti-line">
              <button class="ti-name" @click="inspect(d.oid)">{{d.name}} ↗</button><small>{{[d.domain||'暂缺官网',d.country,d.reason,'名称相似度 '+d.similarity+'%'].filter(Boolean).join(' · ')}}</small>
              <button class="secondary" :disabled="busy" @click="confirmMatch(d)">确认合并查看</button>
            </div>
            <form v-if="others.length" class="ti-controls" @submit.prevent="linkIdentity()">
              <select required aria-label="并查企业" v-model="merge.other"><option :value="null">选择同一企业的原档</option>
                <option v-for="x in others" :value="x.company_id">{{x.name}} · {{x.domain||x.country||'暂缺官网'}}</option></select>
              <input required aria-label="同一企业依据" maxlength="600" placeholder="填写已核实的官网、注册名或客户说明" v-model.trim="merge.reason">
              <button class="secondary" :disabled="busy||!merge.other||!merge.reason">确认同一企业并查</button>
            </form>
            <div v-for="x in card.links" :key="x.id" class="ti-foot">
              <small>{{x.keeper_name}} ＋ {{x.attached_name}} · {{x.reason}} · {{x.created}}</small>
              <small v-if="x.ended">已撤销 · {{x.ended}}</small>
              <button v-else class="link" @click="linkIdentity(x.id)">撤销并查</button>
            </div>
            <div v-if="card.linked_members.length" class="ti-list">
              <div v-for="x in card.linked_members" class="ti-alt"><div><b>{{x.name}}</b><small>{{x.domain||'暂缺官网'}} · {{x.model||'无关联型号'}}</small></div>
              <div><span>{{x.stage}} · {{x.quantity==null?'数量待核实':x.quantity+' 件'}}</span><small>{{[x.feedback_note,x.gap,x.requirements].filter(Boolean).join(' · ')}}</small></div>
              <div class="ti-line"><button class="link" @click="drawer(x.id)">查看原档</button><button class="link" v-if="x.id!==card.id" @click="inspect(x.id)">切换主体</button></div></div>
            </div>
            <details class="ti-pad" v-if="card.linked_members.length"><summary>联合证据 · {{card.proofs.length}} 条</summary>
             <div v-for="e in card.proofs"><b>{{e.subject}}</b><ti-source :entry="e"></ti-source></div>
            </details>
          </details>
          <details class="ti-pad ti-archive-evidence" v-if="!card.linked_members.length && card.proofs.length">
            <summary>来源摘录 · {{card.proofs.length}} 条</summary>
            <ti-source v-for="e in card.proofs" :key="e.id" :entry="e"></ti-source>
          </details>
          <div class="ti-section">
            <div class="ti-head"><div><h2>型号对照</h2><p>只比较资料中出现的参数。未找到的字段保留为待确认。</p></div>
              <label class="ti-trial">切换我方方案试算<select :value="trial||card.product?.id||''" @change="inspect(card.id,Number($event.target.value)||null)">
                <option value="">当前关联方案</option><option v-for="p in products" :value="p.id">{{p.model}} · {{p.name}}</option></select></label>
            </div>
            <div v-if="card.product" class="ti-product">
              <div><small>我方型号{{card.tentative?' · 仅试算，未改原记录':''}}</small><h3>{{card.product.model}}　{{card.product.name}}</h3><p>{{card.product.specs||'未填写供货说明'}}</p></div>
              <div><small>起订量</small><b>{{card.product.moq}} 件</b></div><div><small>客户可订</small><b>{{card.quantity==null?'未记录':card.quantity+' 件'}}</b></div>
              <button v-if="card.tentative&&card.product?.id" class="primary" :disabled="busy" @click="createOffer">为此型号建机会</button>
              <button v-if="trial" class="link" @click="inspect(card.id)">恢复原方案</button>
            </div>
            <div class="ti-hint" v-else>尚未关联我方产品。<button class="link" @click="$root.go('products')">维护产品库 ↗</button></div>
            <p v-if="card.units.length" class="ti-hint">同站点另有 {{card.units.join('、')}}，相关型号单列，核实经营主体后再使用。</p>
            <div v-if="card.comparisons.length" class="ti-compare">
              <article class="ti-model" v-for="m in card.comparisons" :key="m.node">
                <header><div><button class="ti-name" @click="network(m.node)">{{m.model}} ↗</button><small>{{m.subject}}</small></div>
                  <span class="ti-tag" :class="level(m.state)">{{m.state}}</span></header>
                <div v-if="m.rows.length" class="ti-scroll">
                  <table><thead><tr><th>参数</th><th>我方</th><th>对方</th><th>判断</th></tr></thead>
                    <tbody><tr v-for="row in m.rows" :key="row.key"><th>{{row.label}}</th><td>{{row.own||'—'}}</td><td>{{row.target||'—'}}</td>
                      <td><span class="ti-color" :class="level(row.state)">{{row.state}}</span></td></tr></tbody>
                  </table>
                </div>
                <p v-else>已记录型号，请补充参数表或图纸。</p>
                <div class="ti-model-notes">
                  <p v-if="m.mismatch.length" class="ti-color warn">差异 · {{m.mismatch.join('、')}}</p>
                  <p v-if="m.missing.length">待核实 · {{m.missing.join('、')}}</p>
                  <details :open="!!m.disputed.length"><summary>查看 {{m.evidence.length}} 处原文与版本</summary>
                    <div v-for="e in m.evidence"><small>{{e.status}}　{{e.region}} {{e.event_date}}</small><ti-source :entry="e"></ti-source></div>
                  </details>
                </div>
              </article>
            </div>
            <div v-else class="ti-hint">尚未识别对方型号或规格。<button class="link" @click="network(card.node)">在关系图谱补一条型号依据 ↗</button></div>
          </div>
          <section class="ti-section">
            <div class="ti-head"><div><h2>客户条件与重评</h2><p>这里记录客户明确提出的条件。可订数量与其他障碍在「记录反馈」中维护。</p></div>
              <button class="secondary" @click="showConditions=!showConditions">{{showConditions?'收起':'记录客户条件'}}</button></div>
            <form v-if="showConditions" @submit.prevent="saveRequirements" class="ti-form">
              <label class="ti-all">客户条件<textarea v-model.trim="requirement.details" rows="2" maxlength="2000" placeholder="例：承载 150 kg，孔距 80 x 60 mm，交期 21 天，RoHS，GBP 6。留空提交可清除当前要求。"></textarea></label>
              <label class="ti-all">来源<input required v-model.trim="requirement.source" maxlength="600" placeholder="邮件日期、客户确认单或需求页码"></label>
              <div class="ti-line ti-all"><button class="primary" :disabled="busy">保存并重评</button><small>仅对当前企业与原关联供货方案生效。</small></div>
            </form>
            <div v-if="card.terms.length" class="ti-scroll ti-frame"><table><thead><tr><th>客户条件</th><th>要求</th><th>我方</th><th>判断</th></tr></thead>
              <tbody><tr v-for="term in card.terms"><th>{{term.label}}</th><td>{{term.target}}</td><td>{{term.own||'未注明'}}</td><td><span class="ti-color" :class="level(term.state)">{{term.state}}</span></td></tr></tbody>
            </table></div>
            <p v-if="card.opened.length" class="ti-hint ti-color good">供货条件变化已解除 · {{card.opened.join('、')}}</p>
            <p v-if="card.blocked.length" class="ti-hint ti-color warn">{{card.blocked.join('。')}}</p>
            <details v-if="card.requirements.length" class="ti-pad"><summary>条件历史 · {{card.requirements.length}} 次记录</summary>
              <ti-source v-for="r in card.requirements" :entry="{...r,quote:r.details||'已清除本项条件'}"></ti-source>
            </details>
            <p v-else-if="!showConditions" class="ti-hint">尚未单独记录交期、价格或认证要求。供货说明变更后，可据此找回可重谈的机会。</p>
          </section>
          <section v-if="card.alternatives.length>1" class="ti-section">
            <h2>替代方案</h2><p class="ti-hint">至少两项已知参数相符且没有已知冲突时，列为候选。缺失参数需要客户确认。</p>
            <div class="ti-list">
              <div v-for="p in card.alternatives.filter(x=>x.id!==card.product_id)" :key="p.id" class="ti-alt">
                <div><b>{{p.model}} · {{p.name}}</b><small>起订 {{p.moq}} 件</small></div>
                <div><span>{{p.best?p.best+' · '+p.fit.join('、')+'相符':'缺少足够的匹配依据'}}</span><small>{{p.reasons.join('。')|| (p.missing.length?'待确认 '+p.missing.join('、'):'')}}</small></div>
                <button class="secondary" @click="inspect(card.id,p.id)">{{p.eligible?'试算替代':'查看差异'}}</button>
              </div>
            </div>
          </section>
          <section class="ti-section" v-if="card.studies.length"><h3>关联研究</h3><div class="ti-line"><button class="link" v-for="s in card.studies" @click="$root.go('study',s.id)">{{s.goal}} ↗</button></div></section>
        </template>
      </template>

      <template v-if="tab==='network'">
        <div class="ti-controls ti-catalog-controls">
          <input type="search" v-model="nodeSearch" @input="typing(true)" placeholder="名称、别名、域名或关系" aria-label="搜索关系图谱">
          <select aria-label="按关系筛选" v-model="relationFilter" class="ti-relation-filter" @change="offset=0;network()">
            <option value="">全部关系</option><option v-for="r in graph.used_relations||[]" :key="r" :value="r">{{r}}</option>
          </select>
          <select v-if="graph.choices.length" :value="graph.center?.id" @change="network(Number($event.target.value))" aria-label="图谱焦点">
            <option v-if="graph.center&&!graph.choices.some(n=>n.id===graph.center.id)" :value="graph.center.id">{{graph.center.kind}} · {{graph.center.name}}</option>
            <option v-for="n in graph.choices" :key="n.id" :value="n.id">{{n.kind}} · {{n.name}}</option></select>
          <div v-if="graph.total>60" class="ti-line"><button :disabled="offset===0" @click="stepGraph(-1)">上一页</button>{{1+offset/60}}/{{Math.ceil(graph.total/60)}}<button :disabled="offset+60>=graph.total" @click="stepGraph(1)">下一页</button></div>
          <button v-if="graph.center" class="secondary" @click="pivot"><i-c n="scan-search"></i-c>沿此线索调查</button>
        </div>
        <div v-if="graph.common.length" class="ti-common">
          <h3>共同经销多个品牌 · {{graph.common.length}} 家</h3>
          <div class="ti-line"><button class="ti-brand" v-for="c in graph.common.slice(0,commonLimit)" :key="c.id" @click="network(c.id)"><b>{{c.name}}</b><span>{{c.brands.join(' · ')}}</span></button><button v-if="graph.common.length>commonLimit" class="link" @click="commonLimit+=24">查看更多渠道</button></div>
        </div>
        <div v-if="!graph.center&&!busy" class="ti-empty"><i-c n="network"></i-c><h3>{{nodeSearch?'没有匹配的实体':'还没有企业或渠道记录'}}</h3>
          <p>导入经销商名录、带型号的产品目录或企业官网后，即可沿企业、品牌和应用关系继续调查。</p>
          <button v-if="!nodeSearch" class="secondary" @click="$root.go('home')">进入研究空间</button></div>
        <template v-if="graph.center">
          <div class="ti-graph">
            <div class="ti-center">
              <span>{{graph.center.kind}}</span><strong>{{graph.center.name}}</strong>
              <small v-if="graph.aliases.length">又名 {{graph.aliases.map(x=>x.alias).join('、')}}</small>
              <button v-if="graph.center.oid" @click="inspect(graph.center.oid)">企业档案 ↗</button>
              <a v-if="/^https?:\/\//i.test(graph.center.url)" :href="graph.center.url" target="_blank" rel="noopener noreferrer">来源站点 ↗</a>
            </div>
            <svg v-if="leaves.length" :style="{height:graphHeight+'px'}" :viewBox="'0 0 100 '+graphHeight" preserveAspectRatio="none" aria-hidden="true" class="ti-links">
              <path v-for="(leaf,i) in leaves" :d="'M0 '+graphY+' C 50 '+graphY+' 48 '+leafY(i)+' 100 '+leafY(i)" :class="level(leaf.status)" vector-effect="non-scaling-stroke"/>
            </svg>
            <div v-if="leaves.length" class="ti-leaves">
              <div v-for="leaf in leaves" :key="leaf.fact_id" class="ti-leaf">
                <button class="ti-relation" :class="level(leaf.status)" @click="showFact(leaf.fact_id)" :title="'查看依据 · '+leaf.status">{{leaf.outgoing?'':'← '}}{{leaf.relation}}{{leaf.outgoing?' →':''}}</button>
                <button class="ti-node" @click="network(leaf.id)" :title="leaf.name"><b>{{leaf.name}}</b><small>{{leaf.kind}} · {{leaf.status}}</small></button>
              </div>
            </div>
            <p v-else class="ti-none">暂无关联，点击下方「补充关系」添加有来源的判断。</p>
          </div>
          <div class="ti-foot"><small>点击实体切换视角，点击关系查看依据。一般外链仅作为待核实线索。</small>
            <div class="ti-line" v-if="graph.neighbors.length>6"><button :disabled="!graphPage" @click="graphPage--">上一组</button>{{graphPage+1}} / {{Math.ceil(graph.neighbors.length/6)}}<button :disabled="graphPage*6+6>=graph.neighbors.length" @click="graphPage++">下一组</button></div>
          </div>
          <details class="ti-pad"><summary>登记别名与来源{{graph.aliases.length?' · '+graph.aliases.length:''}}</summary>
            <div v-for="a in graph.aliases" class="ti-line"><b>{{a.alias}}</b><small>{{a.source}}</small></div>
            <form @submit.prevent="saveAlias" class="ti-controls"><input aria-label="别名" required maxlength="170" v-model.trim="alias.alias" placeholder="确认是同一主体的别名">
              <input aria-label="别名来源" required maxlength="500" v-model.trim="alias.source" placeholder="核对依据"><button class="secondary" :disabled="busy">保存别名</button></form>
          </details>
          <div class="ti-head ti-section"><div><h2>关系与依据</h2><p>反例和修正会保留旧版本，过期及待核实内容不计入共同经销。</p></div>
            <div class="ti-line"><select aria-label="判断状态" v-model="factFilter" class="ti-short"><option value="">全部判断</option><option v-for="s in ['支持','待核实','反例','冲突','已修正','已过期','未生效']">{{s}}</option></select>
              <button class="secondary" @click="edit()"><i-c n="plus"></i-c>补充关系</button></div>
          </div>
          <form v-if="editing" class="ti-form" ref="editor" @submit.prevent="saveFact">
            <h3 class="ti-all">{{editing.corrects?'修正关系 #'+editing.corrects:editing.target_id?'追加相反证据':'补充有依据的关系'}}</h3>
            <label>主体<input disabled :value="editing.src===graph.center.id?graph.center.name:graph.edges.find(e=>e.src===editing.src)?.src_name"></label>
            <label>关系名称<input aria-label="关系名称" required maxlength="32" list="ti-relation-options" v-model.trim="editing.relation" :disabled="!!editing.target_id" placeholder="选择常用关系，或输入授权维修点等">
                <datalist id="ti-relation-options"><option v-for="r in graph.relations" :value="r"></option></datalist></label>
            <label>对象类型<select aria-label="对象类型" v-model="editing.kind" :disabled="!!editing.target_id"><option v-for="k in graph.kinds">{{k}}</option></select></label>
            <label>对象名称<input aria-label="对象名称" required maxlength="170" v-model.trim="editing.target" :disabled="!!editing.target_id" placeholder="品牌、型号或经营主体"></label>
            <label>判断<select aria-label="判断" v-model="editing.polarity"><option :value="1">支持</option><option :value="0">待核实</option><option :value="-1">反例</option></select></label>
            <label>适用地区<input maxlength="90" v-model.trim="editing.region" placeholder="例如英国"></label>
            <label>发生时间<input type="date" v-model="editing.event_date"></label>
            <label>有效截止<input type="date" v-model="editing.until_date"></label>
            <label>来源<input required maxlength="1200" v-model.trim="editing.source" placeholder="具体网址、目录或客户记录"></label>
            <label>定位<input maxlength="250" v-model.trim="editing.location" placeholder="页码、表格行或章节"></label>
            <label v-if="!editing.target_id && ['站点','企业'].includes(editing.kind)" class="ti-all">对象网址<input type="url" v-model.trim="editing.url" placeholder="https://"></label>
            <label class="ti-all">原文或修正依据<textarea required rows="3" maxlength="2000" v-model.trim="editing.quote" placeholder="保留原语言。记录型号时写明参数和单位。"></textarea></label>
            <div class="ti-line ti-all"><button class="primary" :disabled="busy">保存判断</button><button type="button" @click="editing=null">取消</button></div>
          </form>
          <div class="ti-list">
            <article class="ti-fact" v-for="f in visibleEdges.slice(0,edgeLimit)" :key="f.id" :id="'tr-fact-'+f.id" :class="{selected:edgeId===f.id}">
              <div class="ti-line"><span class="ti-tag" :class="level(f.status)">{{f.status}}</span><button class="ti-name" @click="network(f.src)">{{f.src_name}}</button>
                <span>{{f.relation}} →</span><button class="ti-name" @click="network(f.dst)">{{f.dst_name}}</button>
                <small>#{{f.id}} · {{f.origin}}{{f.region?' · '+f.region:''}}{{f.corrects?' · 修正 #'+f.corrects:''}}{{f.replaced_by?' · 更新见 #'+f.replaced_by:''}}</small></div>
              <ti-source :entry="f"></ti-source>
              <div class="ti-foot"><small>{{f.event_date?'发生于 '+f.event_date:'发生时间未注明'}}{{f.until_date?' · 有效至 '+f.until_date:''}} · 观察于 {{f.observed}}</small>
                <div class="ti-line" v-if="!f.replaced_by"><button class="link" @click="edit(f,true)">修正</button><button class="link" @click="edit(f)">追加反例</button></div>
              </div>
            </article>
            <button v-if="visibleEdges.length>edgeLimit" class="link" @click="edgeLimit+=30">再看较早的判断 · 还有 {{visibleEdges.length-edgeLimit}} 条</button>
            <p class="ti-hint" v-if="!visibleEdges.length">该视角暂无相应判断。</p>
          </div>
        </template>
      </template>


      <template v-if="tab==='discover'">
        <div class="ti-route">
          <button v-for="[m,label,icon] in paths" :key="m" :class="{active:request.mode===m}" :aria-pressed="request.mode===m" @click="changeMode(m)"><i-c :n="icon"></i-c>{{label}}</button>
        </div>
        <form class="ti-form" @submit.prevent="suggest">
          <label>关联我方型号<select v-model="request.product_id" @change="results=null"><option :value="null">暂不关联</option><option v-for="p in products" :value="p.id">{{p.model}} · {{p.name}}</option></select></label>
          <label>目标市场<input maxlength="120" v-model.trim="request.market" @input="results=null" placeholder="英国、德国或自定义市场"></label>
          <label v-if="request.mode!=='product'">{{request.mode==='competitor'?'竞品或渠道企业':'指定参考客户'}}
            <select aria-label="选择样本企业" v-model="request.oid" @change="results=null"><option :value="null">{{request.mode==='competitor'?'使用输入品牌或已有关系':'综合成交客户与反例'}}</option>
            <option v-if="request.oid&&!records.some(r=>r.id===request.oid)" :value="request.oid">所选机会 #{{request.oid}}</option>
            <option v-for="r in records" :value="r.id">{{r.name}} · {{r.model||r.target||'未选型'}} · {{r.stage}}</option></select>
          </label>
          <label :class="{'ti-all':request.mode==='product'}">{{request.mode==='competitor'?'品牌或官网':request.mode==='product'?'产品或补充应用场景':'希望查找的业务特征'}}
            <input v-model.trim="request.seed" maxlength="300" @input="results=null" :placeholder="request.mode==='competitor'?'如竞品品牌或官网域名':request.mode==='customer'?'如上门维修、配件目录。请勿输入私人信息':'例如脚轮、轴承、工业泵或整机应用'">
          </label>
          <label>接续研究<select v-model="parentSid" @change="results=null"><option :value="null">独立新研究</option><option v-for="s in studies" :value="s.id">{{s.goal}}</option></select></label>
          <label>每次检索的结果上限<input type="number" v-model.number="limit" min="1" max="12" required></label>
          <div class="ti-line ti-all"><button class="primary" :disabled="busy">生成调查建议<i-c n="arrow-right"></i-c></button><small>先在本机比对已有线索。点击「开始检索」或「查访官网」才会访问公开网站。</small></div>
        </form>
        <template v-if="results">
          <div v-if="results.features.length" class="ti-pad"><h3>{{request.mode==='customer'?'区分样本的特征':'调查依据'}}</h3>
            <div class="ti-line"><span v-for="f in results.features" class="ti-tag muted">{{f}}</span></div>
          </div>
          <div v-if="request.mode==='customer'" class="ti-cohorts">
            <div><b>成交与指定样本 · {{results.samples.length}}</b><p v-for="s in results.samples">{{s.name}} · {{s.features.slice(0,5).join('、')||'特征待补'}}</p></div>
            <div><b>失败与排除 · {{results.failures.length}}</b><p v-for="s in results.failures">{{s.name}} · {{s.reason}}</p></div>
            <div><b>未回复 · {{results.neutral.length}}</b><p>{{results.neutral.join('、')||'无此类记录'}}</p><small>不作为明确失败样本。</small></div>
          </div>
          <div v-if="demo" class="ti-hint">示例空间仅供本地试算。切换到正式空间后可发起公开检索。</div>
          <div class="ti-section" v-if="results.queries.length">
            <h2>可执行的检索</h2>
            <p class="ti-hint">可先编辑检索词。检索会新建研究或分支，并把检索词提交给搜索服务。</p>
            <div class="ti-list"><article class="ti-query" v-for="(p,i) in results.queries" :key="i">
              <div><b>{{p.focus}}</b><small>{{p.reason}}</small></div>
              <input :aria-label="p.focus+'检索词'" v-model.trim="p.query" maxlength="260">
              <button class="secondary" :disabled="busy||demo||!p.query" @click="start(p)">开始检索<i-c n="arrow-up-right"></i-c></button>
            </article></div>
          </div>
          <div v-else class="ti-hint">尚无足够的公开检索词。选择一个产品、输入品牌或填写要找的业务特征后重试。</div>
          <section class="ti-section" v-if="results.links.length">
            <div class="ti-head"><h2>已发现的官网与渠道</h2><button class="primary" :disabled="busy||demo||!urls.length||urls.length>30" @click="start(null,urls)">查访官网 · {{urls.length}}</button></div>
            <div class="ti-list"><label v-for="l in results.links" :key="l.url" class="ti-check">
              <input type="checkbox" v-model="urls" :value="l.url"><span><b>{{l.title}}</b>　{{l.reason}}<small>{{l.url}}</small></span>
            </label></div>
            <small>一次选取至多 30 个网址。访问后由后台提取网页资料、联系方式和关联证据。</small>
          </section>
          <section v-if="results.candidates.length" class="ti-section"><h2>档案中已有的候选</h2>
            <div class="ti-list">
              <article class="ti-alt" v-for="r in results.candidates" :key="r.node||r.id">
                <div><b>{{r.name}}</b><small>{{r.why.join('、')}}</small></div>
                <div><p v-if="r.difference.length">{{request.mode==='competitor'?'经营品牌':'其他特征'}} · {{r.difference.join('、')}}</p>
                  <small v-if="r.missing.length">待核实 · {{r.missing.join('、')}}</small>
                  <small class="ti-color warn" v-if="r.caution?.length">与失败样本共同点 · {{r.caution.join('、')}}</small></div>
                <div class="ti-line"><button class="link" v-if="r.id" @click="inspect(r.id)">看档案</button><button class="link" v-if="r.node" @click="network(r.node)">看关系</button></div>
              </article>
            </div>
          </section>
        </template>
      </template>
      <template v-if="tab==='paths'">
        <div class="ti-head"><div><h2>路径效果</h2><p>按企业去重。独有企业只在这条路径出现，重复率按已有档案中较早的研究计算。</p></div></div>
        <div v-if="board.paths.length" class="ti-scroll ti-frame">
          <table>
            <thead><tr><th>研究与路径</th><th>企业</th><th>独有</th><th>重复率</th><th>证据</th><th>有效响应</th><th>成交</th><th>不跟进</th><th>费用</th><th>每次响应</th></tr></thead>
            <tbody><tr v-for="s in board.paths" :key="s.id">
              <th><button class="link" @click="$root.go('study',s.id)">{{s.goal}} ↗</button>
                <small>{{names[s.kind]||s.kind}} · {{s.market||'不限市场'}}</small></th><td>{{s.total}}</td><td>{{s.unique}}</td>
              <td>{{s.duplicate_rate}}%</td><td>{{s.evidence}}</td><td>{{s.positive}}</td><td>{{s.won}}</td><td>{{s.lost}}</td>
              <td>¥{{format(s.spent)}}</td><td>{{s.cost_per_positive==null?'—':'¥'+format(s.cost_per_positive)}}</td>
            </tr></tbody>
          </table>
        </div>
        <div class="ti-empty" v-else><h3>还没有研究记录</h3><button class="secondary" @click="$root.go('home')">新建研究</button></div>
        <p class="ti-hint">有效响应包括明确回复、询价、索样，或有意向、已报价、已打样与成交记录。跨路径共有的客户按当前阶段显示，不代表某条路径直接促成成交。暂无有效响应时，单次响应费用留空。</p>
      </template>
    </section>
    `,
  };
})();


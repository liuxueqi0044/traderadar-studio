window.TradeReview={
 data(){return {section:'复访与反馈',data:null,paths:[],product:null,moq:1,specs:'',trial:null,
   a:null,b:null,size:20,blind:null,selected:[],result:null,begin:0,loading:false}},
 computed:{
   current(){return this.$root.products.find(p=>p.id===this.product)},
   readyId(){return this.$root.products[0]?.id},
   pair(){return {a:this.a,b:this.b,demo:this.$root.demo,size:this.size}},
 },
 watch:{readyId(id){if(id&&!this.product){this.product=id;this.choose()}}},
 async mounted(){await this.load()},
 methods:{
   async load(){
     const flag='?demo='+this.$root.demo
     ;[this.data,this.paths]=await Promise.all([api('review'+flag),api('review/funnel'+flag)])
     if(this.paths.length&&!this.a)this.a=this.paths[0].id
     if(this.paths.length>1&&!this.b)this.b=this.paths[1].id
     if(!this.product&&this.$root.products.length){this.product=this.$root.products[0].id;this.choose()}
   },
   choose(){this.moq=this.current?.moq||1;this.specs=this.current?.specs||'';this.trial=null},
   async follow(id){await this.$root.openLead(id);this.$root.leadTab='记录反馈'},
   async run(){this.loading=true;try{this.trial=await api('review/trial',{product_id:this.product,moq:this.moq,specs:this.specs})}finally{this.loading=false}},
   async start(){this.loading=true;try{this.blind=await api('review/blind',this.pair);this.selected=[];this.begin=Date.now();this.result=null}finally{this.loading=false}},
   async score(){this.loading=true;try{this.result=await api('review/score',{...this.pair,seen:this.blind.rows.map(r=>r.cid),picked:this.selected,seconds:Math.round((Date.now()-this.begin)/1000)});this.blind=null;await this.load()}finally{this.loading=false}},
   cost(v){return v==null?'—':'¥'+v.toFixed(4)}
 },
 template:`
 <section class="tr-review tr-path">
 <div class="headline"><div><h1>选品与复盘</h1><p>汇总客户反馈，试算供货条件，比较哪条路径更值得继续。</p></div><button class="secondary" @click="load"><i-c n="refresh-cw"></i-c>刷新</button></div>
 <div class="tabs tr-section-tabs"><button v-for="t in ['复访与反馈','供货试算','找客盲评','路径成效']" :class="{current:section===t}" @click="section=t">{{t}}<span v-if="t==='复访与反馈'&&data?.due">{{data.due}}</span></button></div>
 <template v-if="data">
 <template v-if="section==='复访与反馈'">
   <div class="tr-row tr-toolbar"><h2 class="tr-grow">跟进日程</h2><span class="pill" :class="{amber:data.due}">到期 {{data.due}} / 共 {{data.pending.length}} 项</span></div>
   <div class="tr-panel" v-if="!data.pending.length"><b>还没有约定跟进日期</b><div class="tr-row"><span class="tr-grow tr-foot">在客户的「记录反馈」里填入下次跟进日期，临近或逾期的客户会排在最前面。</span><button class="link" @click="$root.go('leads')">去客户机会</button></div></div>
   <article class="tr-panel tr-row" v-for="p in data.pending"><div><b>{{p.due}}</b><p class="tr-foot">{{p.days===0?'今天到期':p.days<0?'逾期 '+(-p.days)+' 天':p.days+' 天后'}}</p></div>
   <div class="tr-grow"><b>{{p.name}}</b> · {{p.model||'未指定型号'}}<p class="tr-foot">{{[p.stage,p.outcome,p.note,p.gap].filter(Boolean).join(' · ')}}</p></div><button class="secondary" @click="follow(p.id)">记录进展</button></article>
   <div class="tr-row tr-toolbar"><h2 class="tr-grow">哪些条件挡住了订单</h2><small>按型号、相同反馈和独立企业统计</small></div>
   <div v-if="!data.issues.length" class="tr-panel tr-foot">目前没有低于起订量的记录，也没有未满足的供货条件。</div>
   <article class="tr-panel" v-for="i in data.issues"><div class="tr-row"><b class="tr-grow">{{i.model}} · {{i.condition}}</b><span>{{i.count}} 家</span></div>
    <div class="tr-row"><button class="link" v-for="r in i.examples" @click="follow(r.id)">{{r.name}}{{r.quantity==null?'':' · '+r.quantity+' 件'}}</button></div></article>
   <div v-if="data.outcomes.length" class="tr-row tr-foot">历史沟通结果按机会去重 <span class="pill" v-for="r in data.outcomes">{{r.outcome}} {{r.n}}</span></div>
 </template>
 <template v-if="section==='供货试算'">
  <form class="tr-panel tr-toolbar" v-if="$root.products.length" @submit.prevent="run">
   <div class="tr-row"><label class="tr-grow">我方产品<select v-model="product" @change="choose" required><option v-for="p in $root.products" :value="p.id">{{p.name}} · {{p.model}}</option></select></label><label class="tr-grow">试算起订量（现为 {{current?.moq}} 件）<input type="number" v-model.number="moq" min="1" max="1000000000" required @input="trial=null"></label></div>
   <label>试算产品参数<textarea v-model="specs" rows="2" maxlength="2000" @input="trial=null"></textarea></label>
   <div class="tr-row"><span class="tr-grow tr-foot">只作试算，不改产品和历史记录。已成交、不跟进和参考样本不列为可重谈客户。</span><button class="primary" :disabled="loading">查看影响</button></div>
  </form>
  <div v-else class="empty"><h3>还没有我方产品</h3><p>添加型号和起订量后，可试算对现有客户的影响。</p><button class="primary" @click="$root.go('products')">打开产品库</button></div>
  <template v-if="trial">
   <div class="tr-row tr-toolbar"><h2 class="tr-grow">匹配 {{trial.checked}} 家 · 变化 {{trial.changed}} 家 · 新增可跟进 {{trial.unlocked}} 家</h2><button class="secondary" @click="$root.go('products')">去产品库调整</button></div>
   <article class="tr-panel" v-for="r in trial.changes">
    <div class="tr-row"><button class="link tr-grow" @click="$root.go('intel',r.id)">{{r.name}}</button><span>{{r.quantity==null?'数量待核实':r.quantity+' 件'}}</span><span>{{r.before}} → <b>{{r.after}}</b></span></div>
    <div class="tr-foot">型号对照 · {{r.prior_fit}} → {{r.fit}}<br v-if="r.removed.length"><span v-if="r.removed.length">原条件变化 · {{r.removed.join('，')}}</span><br>仍需核实 · {{r.gaps.join('，')||r.action}}</div>
   </article>
  </template>
 </template>
 <template v-if="section==='找客盲评'">
  <form class="tr-panel tr-toolbar" @submit.prevent="start" v-if="paths.length>=2&&!blind">
    <div class="tr-row"><label class="tr-grow">研究 A<select v-model="a"><option v-for="s in paths" :value="s.id">#{{s.id}} {{s.goal}}</option></select></label><label class="tr-grow">研究 B<select v-model="b"><option v-for="s in paths" :value="s.id">#{{s.id}} {{s.goal}}</option></select></label><label>各取前几家<input type="number" min="1" max="50" required v-model.number="size"></label></div>
    <div class="tr-row"><span class="tr-foot tr-grow">按当前机会排序，去重后打乱，隐藏发现路径。推荐选相同产品与市场。</span><button class="primary" :disabled="a===b||loading">开始盲评</button></div>
  </form>
  <div v-if="paths.length<2" class="empty"><h3>对比需要两项研究</h3><p>可以从同一产品开两条分支，分别尝试关键词搜索和渠道追踪。</p><button class="secondary" @click="$root.go('home')">查看研究</button></div>
  <template v-if="blind">
   <div class="tr-row tr-toolbar"><h2 class="tr-grow">哪几家值得进一步跟进？</h2><button class="link" @click="blind=null">重选研究</button></div>
   <p v-if="blind.warning" class="tr-foot">产品或市场不同，本轮只适合探索性比较。</p><p class="tr-foot" v-if="!blind.rows.length">两项研究还没有符合条件的企业。</p>
   <label class="tr-signal" :class="{picked:selected.includes(r.cid)}" v-for="r in blind.rows"><input type="checkbox" :value="r.cid" v-model="selected"><div class="tr-grow"><b>{{r.name}}</b> · {{[r.country,r.role,r.model,r.fit].filter(Boolean).join(' · ')}}<p>{{r.excerpt}}</p><small>{{r.gaps.join('，')}}</small></div></label>
   <div v-if="blind.rows.length" class="tr-row tr-selection"><b class="tr-grow">选中 {{selected.length}} / {{blind.rows.length}} 家</b><button class="primary" @click="score" :disabled="loading">揭晓路径并保存</button></div>
  </template>
  <article v-if="result" class="tr-panel"><h2>认可 {{result.picked}} / {{result.total}} 家 · 用时 {{result.seconds}} 秒</h2>
   <div v-for="s in result.paths" class="tr-review-result"><b>#{{s.id}} {{s.goal}}</b><p>入围 {{s.total}} 家，认可 {{s.accepted}} 家，独有 {{s.exclusive}} 家</p><p class="tr-foot">已计费用 {{cost(s.spent)}} · 每家独有认可客户 {{cost(s.cost)}}<br>{{s.names.join('、')||'暂无独有认可客户'}}</p></div><p class="tr-foot">共同认可 · {{result.common.join('、')||'无'}}</p>
  </article>
  <div v-if="data.history.length&&!blind" class="tr-panel"><b>历次盲评</b><button class="link" v-for="h in data.history" @click="result=h.report">#{{h.a}} 与 #{{h.b}} · {{h.report.picked}} / {{h.report.total}} 家 · {{$root.date(h.created)}}</button></div>
 </template>
 <template v-if="section==='路径成效'">
   <div class="tr-panel tr-toolbar"><b>研究带来的客户进展</b><span class="tr-foot">按企业去重。有效回复包含询价、索样与成交。同一客户可出现在多个研究中，各行不能直接相加。费用按本机模型账本统计。</span>
   <div class="tr-review-scroll"><table><thead><tr><th>研究</th><th>企业</th><th>有效回复</th><th>询价</th><th>索样</th><th>成交</th><th>已计费用</th><th>单次有效回复</th></tr></thead><tbody><tr v-for="p in paths"><td><button class="link" @click="$root.go('study',p.id)">#{{p.id}} {{p.goal}}</button></td><td>{{p.customers}}</td><td>{{p.answers}}</td><td>{{p.inquiries}}</td><td>{{p.samples}}</td><td>{{p.wins}}</td><td>{{cost(p.spent)}}</td><td>{{cost(p.cost)}}</td></tr></tbody></table></div>
   <p v-if="!paths.length" class="tr-foot">创建研究并记录反馈后即可追踪进展。</p></div>
 </template>
 </template>
 </section>`
}

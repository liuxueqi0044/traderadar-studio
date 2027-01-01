window.TradePaths = {
 props:{sid:Number,tree:Object},
 data(){return {form:{goal:'',query:'',hypothesis:'',ai:false},recipe:{name:'',query:'',instructions:''},plans:[],section:'',owner:'Codex',limit:this.tree?.budget,locked:false,
 repeat:{product_id:null,market:'',budget:1,ai:false},selected:null}},
 computed:{
  current(){return this.tree?.paths.find(r=>r.study_id===this.sid)},
  total(){return this.tree?.paths.reduce((s,r)=>s+r.candidates,0)||0}
 },
 mounted(){this.load()},
 methods:{
  async load(){this.plans=await api('paths/recipes')},
  tab(n){this.section=this.section===n?'':n},
  async task(f){this.locked=true;try{await f();await this.$root.refresh()}finally{this.locked=false}},
  async branch(){await this.task(async()=>{const r=await api('studies',{...this.form,parent_id:this.sid,kind:'手动分支'});this.$root.go('study',r.id,false)})},
  async transfer(user){await this.task(async()=>{await api('paths/'+this.sid+'/owner',{owner:user,version:this.current.version});this.section='';this.$root.notify('已交给'+user+'，其他分支继续处理')})},
  async adjust(){await this.task(async()=>{await api('paths/'+this.sid+'/budget',{amount:this.limit},'PUT');this.section='';this.$root.notify('共享预算已更新')})},
  async save(){await this.task(async()=>{await api('paths/'+this.sid+'/recipe',this.recipe);this.section='';await this.load();this.$root.notify('已保存到调查方法')})},
  choose(p){this.selected=p;this.repeat={product_id:p.product_id,market:p.market||'',ai:false,budget:1};this.section='repeat'},
  async run(){await this.task(async()=>{let r=await api('paths/recipes/'+this.selected.id+'/run',this.repeat);this.$root.go('study',r.id,false)})}
 },
 template:`<section class="tr-path">
   <template v-if="tree&&current">
    <div class="tr-row tr-toolbar"><div class="tr-grow"><h2>同一目标下的 {{tree.paths.length}} 条路径</h2><small>各自推进调查，关联同一批档案。反馈包含有效回复、询价、索样、意向、报价、打样或成交。</small></div>
    <button class="secondary" @click="tab('budget')">已用 ¥{{$root.money(tree.spent)}} / {{tree.budget}}</button>
    <button class="secondary" @click="tab('save')">保存为调查方法</button>
    <button class="primary" @click="tab('branch')"><i-c n="plus"></i-c>开新分支</button></div>
    <form class="tr-panel" v-if="section==='branch'" @submit.prevent="branch">
      <label>新问题<input required v-model.trim="form.goal" placeholder="跟进一个新的应用、渠道或反例"></label>
      <div class="tr-row"><label class="tr-grow">调查依据<input v-model.trim="form.hypothesis" placeholder="哪条发现改变了方向？"></label><label class="tr-grow">检索词<input v-model.trim="form.query" placeholder="可选，优先用当地语言"></label></div>
      <div class="tr-row"><label class="check"><input type="checkbox" :disabled="!$root.cfg.configured" v-model="form.ai">使用云端 AI，共用剩余 ¥{{$root.money(tree.remaining)}}</label><span class="grow"></span><button :disabled="locked" class="primary">开始调查</button></div>
    </form>
    <form class="tr-panel" v-if="section==='save'" @submit.prevent="save">
      <div class="tr-row"><label class="tr-grow">方法名称<input required v-model.trim="recipe.name" placeholder="例如 从笼车维修网点找常备件商"></label>
      <label class="tr-grow">复用检索词<input v-model.trim="recipe.query" placeholder="例如 {market} roll cage spare parts"></label></div>
      <label>适用条件、有效线索和失败例子<textarea rows="2" v-model.trim="recipe.instructions" placeholder="记录什么情况下值得追查，用 {product}、{model}、{market} 代入产品、型号和市场"></textarea></label>
      <button class="primary" :disabled="locked">保存调查方法</button>
    </form>
    <form class="tr-panel tr-row" v-if="section==='budget'" @submit.prevent="adjust"><label>整组研究的总预算（元）<input type="number" step="any" min="0" required v-model.number="limit"></label><button class="primary" :disabled="locked">更新预算</button><small>包含分支、批量 AI 和已开启的视觉分析。第三方数据服务单独计费。</small></form>
    <article class="tr-pathline" v-for="r in tree.paths" :class="{chosen:r.study_id===sid}">
     <div><div class="tr-row"><span class="tag" :class="r.status">{{$root.labels[r.status]}}</span><small>#{{r.study_id}} · {{r.parent_id?'从 #'+r.parent_id+' 延伸':'初始问题'}}　{{ $root.modeName(r.kind)||r.kind }}　{{r.owner}}</small></div>
     <h3>{{r.goal}}</h3><p v-if="r.hypothesis">{{r.hypothesis}}</p><p v-if="r.open_question">待核实　{{r.open_question}}</p><p v-if="r.summary" class="tr-excerpt">{{r.summary}}</p></div>
     <div class="tr-pathstats"><div><b>{{r.candidates}}</b>候选</div><div><b>{{r.unique_hits}}</b>独有</div><div><b>{{r.responses}}</b>反馈</div><div><b>¥{{$root.money(r.spent)}}</b>分支费用</div></div>
     <button v-if="r.study_id!==sid" class="secondary" @click="$root.go('study',r.study_id,false)">打开</button><span v-else class="pill">当前路径</span>
     <small v-if="r.cost_per_response!=null">每条有效反馈 ¥{{$root.money(r.cost_per_response)}}</small>
    </article>
    <details class="tr-panel"><summary>外部 Agent 接续当前分支 · {{current.owner}} · 版本 {{current.version}}</summary>
     <div class="tr-row"><span class="tr-grow">外部 Agent 可用 CLI 或 MCP 读取简报并写回。本分支交回后可恢复后台研究。</span>
     <input aria-label="接手人" v-model.trim="owner" style="max-width:140px"><button class="secondary" :disabled="locked||!owner" @click="transfer(owner)">交给 Agent</button><button v-if="current.owner!=='后台'" class="primary" @click="transfer('后台')">交回后台</button></div>
     <code>.venv\\Scripts\\python.exe cli.py brief {{sid}}</code>
    </details>
   </template>
   <div v-else class="headline"><div><h1>调查方法</h1><p>把一条真正有效的路径，带到下一个市场或型号。</p></div></div>
   <div v-if="plans.length" class="tr-toolbar"><h2>已保存的方法</h2></div>
   <form v-if="section==='repeat'&&selected" @submit.prevent="run" class="tr-panel">
     <h3>复用 · {{selected.name}}</h3><div class="tr-row"><label class="tr-grow">目标市场<input v-model="repeat.market" placeholder="国家或地区"></label>
     <label class="tr-grow">我方产品<select v-model="repeat.product_id"><option :value="null">沿用原方案</option><option v-for="p in $root.products" :value="p.id">{{p.model}} · {{p.name}}</option></select></label>
     <label class="check"><input type="checkbox" v-model="repeat.ai" :disabled="!$root.cfg.configured">使用 AI</label><label v-if="repeat.ai">总预算<input type="number" v-model.number="repeat.budget" min="0" step="0.01"></label>
     <button class="primary" :disabled="locked">建立独立研究</button></div></form>
   <article v-for="p in plans" class="tr-panel"><div class="tr-row"><h3 class="tr-grow">{{p.name}}</h3><small>已复用 {{p.reused}} 次 · 有效反馈 {{p.responses}} 家</small><button class="link" @click="$root.go('study',p.study_id)">原始研究</button><button class="secondary" @click="choose(p)">换市场复用</button></div><p>{{p.instructions||p.goal}}</p><small>{{p.query}}</small></article>
   <div v-if="!sid&&!plans.length" class="empty"><i-c n="route"></i-c><h3>从一次有效的调查开始</h3><p>打开研究详情，在「研究路径」里保存检索词、适用条件和反例。</p><button class="secondary" @click="$root.go('home')">前往研究空间</button></div>
 </section>`
};

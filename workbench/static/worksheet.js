'use strict';
const $=id=>document.getElementById(id), el=(tag,t,cls)=>{let e=document.createElement(tag);if(t!=null)e.textContent=t;if(cls)e.className=cls;return e;};
let inv,edit='',review,dirty=false,bounded=true,focus='';
const attrs='name question scope actor table key fields parent via target relation extra'.split(' '), keys='title field op value case yes no quote'.split(' '),ops=['说明','属于','不属于','有值','同列值','不同列值'];
const split=v=>v.trim().split(/[,，、\s]+/).filter(Boolean);
function tell(s,bad=false){$('message').className=bad?'bad':'';$('message').textContent=s}
function invalidate(){dirty=true;$('inspect').hidden=true;$('downloads').replaceChildren();review=null;}
async function call(path,payload,operationId){
 const r=await fetch('/api/knowledge/'+path,{method:payload?'POST':'GET',headers:{'X-Workbench-Token':document.querySelector('[name=session-token]').content,'Content-Type':'application/json'},body:payload?JSON.stringify({...payload,revision:inv.revision,operation_id:operationId||crypto.randomUUID()}):undefined});
 const obj=await r.json();if(!r.ok)throw Error(obj.error);return obj;
}
let busy=false;
function action(id,fn){$(id).onclick=async()=>{
 if(busy)return;
 let b=$(id);busy=true;b.disabled=true;tell('正在核对…');
 const locked=[document.querySelector('aside'),$('editor'),$('bulk')];
 locked.forEach(x=>x.inert=true);
 try{await fn()}catch(e){tell(e.message,true)}finally{locked.forEach(x=>x.inert=false);b.disabled=false;busy=false}
}}
const list=(id,options)=>$(id).replaceChildren(...options.map(k=>new Option(k,k)));
function fields(){
 for(let [src,to,dst,options] of [['table','fields','mainFields','baseCols'],['parent','extra','refFields','parentCols']]){
  let cols=inv.fields[$(src).value]||{}, chosen=split($(to).value);
  list(options,Object.keys(cols));$(dst).replaceChildren();
  for(let [k,v] of Object.entries(cols)){
   let a=el('label'),b=el('input'); b.type='checkbox';b.checked=chosen.includes(k);a.append(b,' '+k+'　'+v.replace(/ ADD_BIND_[0-9a-f]{64}$/,''));$(dst).append(a);
   b.onchange=()=>{$(to).value=b.checked?[...chosen,k].join(','):chosen.filter(n=>n!==k).join(',');fields();invalidate()};
  }
 }
 list('outputs',Array.from(new Set([...split($('fields').value),$('key').value,$('via').value,...split($('extra').value+','+$('target').value).map(x=>'ref_'+x)])));
}
function row(c={}){
 let r=el('div',null,'card');keys.forEach((k,i)=>{
 let l=el('label',['判断名称','所用字段','判断方式','比较值','同一笔实例','采纳结果','另一结果','业务答复原话'][i],i===4?'span2':i===7?'full':'');
 let f=el(k==='op'?'select':k==='quote'?'textarea':'input');if(k==='op')ops.forEach(t=>f.add(new Option(t,t)));
 if(k==='field'||k==='value')f.setAttribute('list','outputs');f.value=c[k]??(k==='op'?'说明':''); f.dataset.k=k;l.append(f); r.append(l)});
 let x=el('button','移除此行');x.onclick=()=>{r.remove();invalidate()};r.append(x);
 if(edit&&bounded){
  let fix=el('button','仅纠正本项');
  fix.onclick=()=>{
   if(dirty){tell('请先保存或放弃其他修改，再进入单项纠正',true);return}
   focus='r'+([...$('rules').children].indexOf(r)+1);lock(r);tell('本次只改一项，其他项继续使用已保存的决定。核对影响后保存。')
  };r.append(fix)
 }
 $('rules').append(r)
}
function form(){return {...Object.fromEntries(attrs.map(k=>[k,$(k).value.trim()])),...(bounded?{context:'bounded',scope:$('boundary').value}:{}),cards:[...$('rules').children].map(r=>Object.fromEntries([...r.querySelectorAll('[data-k]')].map(f=>[f.dataset.k,f.value.trim()])))}}
function lock(active){
 for(let e of document.querySelectorAll('#editor input,#editor textarea,#editor select,#rules button,#apply,#more')){
  e.disabled=!!active && (!active.contains(e)||e.tagName==='BUTTON')
 }
 $('resume').hidden=!active
}
$('resume').onclick=()=>openSheet(inv.sheets.find(s=>s.id===edit));
function openSheet(s,force=false){
 if(!force&&dirty&&!confirm('当前未保存的内容将被替换，继续吗？'))return;
 if(!force)$('bulk').open=false;
 focus='';lock(null);bounded=!s||s.form.context==='bounded';
 $('scope').hidden=bounded;$('boundary').hidden=!bounded;
 if(bounded)$('boundary').selectedIndex=0;
 if(s&&bounded)$('boundary').value=s.form.scope;
 edit=s?.id||'';attrs.forEach(k=>$(k).value=s?.form[k]??(k==='key'?'id':''));$('name').readOnly=!!edit;
 $('rules').replaceChildren();(s?.form.cards||[{}]).forEach(row);$('lookup').open=!!$('parent').value;$('paste').value='';fields();invalidate();dirty=false;window.scrollTo(0,0)
}
async function refresh(){
 let latest=await call('sheets'),opened=edit&&inv?.sheets.find(s=>s.id===edit);
 if(inv&&latest.revision!==inv.revision){
  review=null;$('inspect').hidden=true;$('downloads').replaceChildren();
  if(bulkReview&&bulkReview.revision!==latest.revision)resetBulk();
 }
 inv=latest;list('tables',Object.keys(inv.tables));$('stat').textContent=Object.keys(inv.tables).length+' 张表　'+inv.sheets.length+' 份清单　修订 '+inv.revision;
 $('sheets').replaceChildren();for(let s of inv.sheets){let b=el('button',s.form.name);b.onclick=()=>openSheet(s);$('sheets').append(b)}
 $('search').oninput();
 // 批量核对也会刷新项目。同步其他窗口改过的单份清单，避免旧表单套用新修订号。
 if(opened&&!dirty){
  const current=inv.sheets.find(s=>s.id===edit);
  if(canonical(opened)!==canonical(current))openSheet(current,true);
 }
}
$('search').oninput=()=>{
 let q=$('search').value.trim().toLowerCase();$('hits').replaceChildren();if(!q)return;
 for(let [k,v] of Object.entries(inv.tables)){
 if(!(k+' '+v+' '+JSON.stringify(inv.fields[k])).toLowerCase().includes(q))continue;
 let b=el('button',k+' · '+v);b.onclick=()=>{$('table').value=k;fields();invalidate()};$('hits').append(b);
 if($('hits').children.length>=35)break}
};
$('editor').addEventListener('input',e=>{if(e.target.type!=='radio'){invalidate();if('table parent fields extra via target key'.split(' ').includes(e.target.id))fields()}});
$('more').onclick=()=>{row();invalidate()};$('add').onclick=()=>openSheet(null);
action('apply',()=>{
 let lines=$('paste').value.split(/\r?\n/).filter(x=>x.trim()).map(x=>x.split(/[|\t]/).map(t=>t.trim()));
 if(!lines.length||lines.some(x=>x.length!==8||!ops.includes(x[2])))throw Error('请核对每行八栏和判断方式，原输入已保留');
 if(form().cards.length===1&&!form().cards[0].title)$('rules').replaceChildren();
 lines.forEach(line=>row(Object.fromEntries(keys.map((k,i)=>[k,line[i]]))));$('paste').value='';invalidate();tell('已填入 '+lines.length+' 行，请核对')
});
action('load',async()=>{
 let f=$('file').files[0];if(!f||!(/\.(sql|ddl)$/i.test(f.name))||f.size>33554432)throw Error('请选择 32 MB 以内的 .sql 或 .ddl 文件');
 if(Object.keys(inv.tables).length||dirty)throw Error('请从原项目资料页更新，或在新项目导入');
 let b=new Uint8Array(await f.arrayBuffer()),t='';for(let i=0;i<b.length;i+=8192)t+=String.fromCharCode(...b.subarray(i,i+8192));
 await call('import',{filename:f.name,content_base64:btoa(t),seed_draft:true});await refresh();fields();tell('已读回 '+Object.keys(inv.tables).length+' 张表，请选主表核对字段')
});
action('preview',async()=>{
 let original=form(), r=await call('sheet-review',{form:original,editing:edit,focus});
 if(JSON.stringify(form())!==JSON.stringify(original))throw Error('预览期间有修改，请重新核对');
 review=r;let box=$('diff');box.replaceChildren(el('b','待核 '+r.changed.length+' 项　继承 '+r.inherited.length+' 项　写入 '+r.writes.length+' 个对象','pill'),bindingView(r));
 for(let c of r.cards){
  if(!r.changed.includes(c.id)){box.append(el('p','沿用 · '+c.condition+'　'+c.proposal));continue}
  let d=el('div',null,'choice');d.append(el('b',c.effect),el('p',c.situation));
  for(let v of [c.proposal,c.other]){let l=el('label'),b=el('input');b.type='radio';b.name=c.id;b.value=v;l.append(b,' '+v);d.append(l)}
  box.append(d)
 }
 box.append(el('p','变更对象　'+(r.writes.join('、')||'无')+'　其他下游　'+(r.dependents.join('、')||'无')));
 $('inspect').hidden=false;$('inspect').scrollIntoView();tell('只需核对待核项。选另一结果请修订原行再预览')
});
action('save',async()=>{
 if(!review)throw Error('先预览待核差异');
 const current=form();
 let r=await call('sheet-save',{form:current,editing:edit,focus,token:review.token,accepted:Object.fromEntries([...$('diff').querySelectorAll('input:checked')].map(k=>[k.name,k.value]))});
 await refresh();let s=inv.sheets.find(x=>x.id===r.root);
 if(!s||inv.revision!==r.revision||canonical(current)!==canonical(s.form))throw Error('已返回写入回执，但当前版本变化，请重新打开核实');
 openSheet(s,true);tell((r.saved?'已保存并读回 ':'内容未变 ')+s.form.name+'　核对 '+r.changed.length+' 项，继承 '+r.inherited.length+' 项，写入 '+r.writes.length+' 个对象')
});
action('publish',async()=>{
 if(dirty||!inv.sheets.length)throw Error('请先完成清单保存，或重开已保存的版本');
 let r=await call('publish',{draft:true,asset_ids:inv.sheets.map(s=>s.id)});
 let url=r.result.download_url;await refresh();$('downloads').replaceChildren();
 for(let [label,suffix] of [['下载本体草稿',''],['下载 Neo4j 审阅包','?format=neo4j&purpose=review']]){
 let a=el('a',label);a.href=url+suffix;a.download='';$('downloads').append(a)}
 tell('演练快照已生成，未连接外部数据库')
});
// A file carries a draft, never a grant or evidence of a verified source.
const reuseVersion='add.sheet-reuse/1', recordLimit=8*1024*1024;
function bindingView(preview){
 const panel=el('div',null,'binding');
 for(const [role,d] of Object.entries(preview.bindings)){
  panel.append(el('strong',(role==='row'?'主表 ':'核对表 ')+d.table+'　唯一编号 '+d.key.join('、')+
    (d.origin.startsWith('table:')?'　按表比对':'　按整个来源比对')));
  const source=d.source;
  if(source?.scope||source?.domain)panel.append(el('p','来源范围　'+[source.domain,source.scope].filter(Boolean).join(' · ')));
  if(source?.effective_from||source?.effective_to)panel.append(el('p','来源有效期　'+(source.effective_from||'未指定')+' 至 '+(source.effective_to||'未指定')));
  const table=el('table'),head=el('tr');
  for(const k of ['输出字段','类型','当前含义'])head.append(el('th',k));
  table.append(head);
  for(const [out,f] of Object.entries(d.columns)){
   const tr=el('tr');
   tr.append(el('td',out+(out!==f.column?' ← '+f.column:'')+(f.primary?' · 主键':'')),el('td',f.type),el('td',f.label));
   table.append(tr);
  }
  panel.append(table);
 }
 return panel;
}
action('exportRecords',async()=>{
 if(dirty)throw Error('请先保存单份修改或重开清单');
 await refresh();
 if(!inv.sheets.length)throw Error('请先保存至少一份清单');
 if(inv.sheets.length>500)throw Error('每次最多导出 500 份，请分项目核对清单');
 const records=[],revision=inv.revision;
 for(const sheet of inv.sheets){
  tell('核对已存来源　'+sheet.form.name);
  const r=await call('sheet-review',{form:sheet.form,editing:sheet.id,export_record:true});
  if(!r.record||r.revision!==revision)throw Error('项目已变化，请刷新后再试');
  records.push(r.record);
 }
 const blob=new Blob([JSON.stringify({format:reuseVersion,records})],{type:'application/json'});
 if(blob.size>recordLimit)throw Error('记录超过 8 MB，请分项目核对清单');
 const anchor=el('a');anchor.href=URL.createObjectURL(blob);anchor.download='ADD-清单核对记录.json';
 anchor.click();setTimeout(()=>URL.revokeObjectURL(anchor.href),2000);
 tell('已生成 '+records.length+' 份清单核对记录，含原答复和实例，不含业务明细');
});
let bulkReview=null;
function resetBulk(){
 bulkReview=null;$('bulkRows').replaceChildren();$('bulkActions').hidden=true;
 $('importCheck').checked=false;$('importConfirm').hidden=true;
}
$('recordFile').onchange=resetBulk;
$('bulkPaste').oninput=$('bulkActor').oninput=resetBulk;
$('bulkClear').onclick=()=>{
 if($('bulkPaste').value&&!confirm('清空本批输入？已保存的清单将保留。'))return;
 resetBulk();$('bulkPaste').value='';$('bulkActor').value='';$('recordFile').value='';tell('');
};
function bulkForm(line,actor){
 const cols=line.split(line.includes('\t')?'\t':'|').map(x=>x.trim());
 if(cols.length!==8||cols.some(x=>!x))throw Error('请填全八栏，使用制表符或竖线分隔');
 const [name,table,time,question,quote,example,yes,no]=cols;
 const scope=$('boundary').options[['快照','所属','事件','历史'].indexOf(time)]?.value;
 if(!scope)throw Error('时间请填快照、所属、事件或历史');
 if(!Object.hasOwn(inv.tables,table))throw Error('目录中找不到 '+table+'，请查找并核对表名');
 const columns=Object.keys(inv.fields[table]||{});
 if(!columns.includes('id'))throw Error(table+' 缺少 id，请在单份编辑中选择唯一编号');
 return {name,table,question,scope,actor,context:'bounded',key:'id',fields:columns.join(','),
  parent:'',via:'',target:'',relation:'',extra:'',
  cards:[{title:name,field:'id',op:'说明',value:'',case:example,yes,no,quote}]};
}
// 读回的 JSON 对象键顺序可能不同，数组顺序和所有业务值必须相同。
const canonical=value=>JSON.stringify(value,(_,v)=>v && typeof v==='object'&&!Array.isArray(v)
 ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
function bulkCount(){
 const pending=bulkReview.rows.filter(r=>!r.done);
 const admitted=pending.filter(x=>x.entry?$('importCheck').checked:x.check?.checked).length;
 $('bulkCount').textContent='已核对 '+admitted+' / '+pending.length+' 份待存清单'+
  (bulkReview.blocked?'，另有 '+bulkReview.blocked+' 份待补，不写入':'');
}
function sheetChanges(saved,candidate){
 const differences=[];
 const compare=(label,before,after)=>{
  if(before!==after)differences.push(label+'　已存 '+(before||'（空）')+' → 本次 '+(after||'（空）'));
 };
 const labels=['名称','业务目标','时间','答复人','来源表','唯一编号','输出字段','核对表','关联列','核对表唯一列','关系含义','核对表输出'];
 attrs.forEach((k,i)=>compare(labels[i],saved[k],candidate[k]));
 if(Array.isArray(candidate.cards)){
  compare('判断数',saved.cards.length,candidate.cards.length);
  const parts=['判断','字段','方式','比较值','实例','采纳','另一结果','答复'];
  saved.cards.forEach((card,i)=>keys.forEach((k,j)=>compare('第 '+(i+1)+' 项'+parts[j],card[k],candidate.cards[i]?.[k])));
 }
 return differences.join('；');
}
$('importCheck').onchange=()=>{if(bulkReview)bulkCount()};
function bulkCard(item){
 const {data,preview,box,label,done}=item;
 box.replaceChildren(el('b',label+'　'+data.scope+'　'+data.actor),el('p','目标　'+data.question));
 for(const c of preview.cards)box.append(
  el('p','判断与答复　'+c.effect),el('p','同一笔　'+c.situation+'　采纳 '+c.proposal+'　另一结果 '+c.other));
 if(done){box.append(el('span','已保存并读回','pill'));return}
 const view=bindingView(preview);
 if(item.entry){
  const block=el('details');block.append(el('summary','字段与来源匹配 · 查看 '+data.table+' 的绑定'),view);box.append(block);
  return;
 }
 box.append(el('p','八栏说明没有旧字段绑定，请按当前含义重新核对。','warn'),view);
 const extra=preview.outside;
 if(extra.length)box.append(el('p','本表缺少答复中出现的列名　'+extra.join('、')+'。如应参与本表判断，请补齐来源后重建。仅在用作外部参照时继续。','warn'));
 const verify=el('button',extra.length?'确认以上列仅作外部参照，其余字段已核实':'已对照原件核实本表字段含义','verifyFields');
 verify.onclick=()=>{
  const l=el('label'),check=el('input');item.check=check;check.type='checkbox';
  check.onchange=()=>{bulkCount();tell($('bulkCount').textContent)};
  l.append(check,' 作为新答复采纳「'+preview.cards[0].proposal+'」');box.append(l);
  verify.replaceWith(el('span','已核对当前字段，不继承旧确认','pill'));
 };
 box.append(verify);
}
function openCandidate(record){
 // No implicit copy of old attestations or commitments into an altered source.
 const data=record.form;
 if(inv.sheets.some(s=>s.form.name===data.name))throw Error('请打开已保存清单核对');
 if(!Array.isArray(data.cards)||!data.cards.length||data.cards.length>40||data.cards.some(c=>!c||typeof c!=='object'))
  throw Error('记录不完整，请重新导出');
 const draft={...data,actor:'',cards:data.cards.map(c=>({...c,value:'',quote:'',yes:'',no:''}))};
 openSheet({form:draft});dirty=true;
 tell('已带入原问题与待核字段，请核实当前来源、时间和输出，重新填写条件值、答复人、原话与实例结果。',true);
}
action('bulkImport',async()=>{
 resetBulk();
 if(dirty)throw Error('请先处理未保存的单份修改');
 const file=$('recordFile').files[0];
 if(!file||!file.size||file.size>recordLimit)throw Error('请选择不超过 8 MB 的清单核对记录 JSON');
 let doc;
 try{doc=JSON.parse(await file.text())}catch{throw Error('核对记录格式不正确，请从原项目重新导出')}
 if(doc?.format!==reuseVersion||Object.keys(doc).length!==2||!Array.isArray(doc.records)||!doc.records.length||doc.records.length>500)
  throw Error('仅接受工作台导出的 1 至 500 份核对记录');
 await previewRows(doc.records,true);
});
action('bulkPreview',async()=>{
 resetBulk();
 if(dirty)throw Error('下方有未保存的单份修改，请先保存或重开原清单。本批输入已保留');
 const lines=$('bulkPaste').value.split(/\r?\n/);
 if(!$('bulkActor').value.trim()||!lines.some(x=>x.trim()))throw Error('请填共同答复人，并粘贴至少一行清单');
 if(lines.length>500)throw Error('每批最多 500 行，请分批填写');
 await previewRows(lines,false);
});
async function previewRows(lines,importing){
 await refresh();
 if(!Object.keys(inv.tables).length)throw Error('请先从左侧导入表结构');
 const names=new Set(),rows=[];let errors=0;
 const seen=new Set();
 if(importing)for(const entry of lines){
  const name=entry?.form?.name;
  if(!name||typeof name!=='string'||seen.has(name))throw Error('核对记录清单名称缺失或重复，请重新导出');
  seen.add(name);
 }
 for(const [index,line] of lines.entries()){
  if(!importing&&!line.trim())continue;
  const item={label:'第 '+(index+1)+' 行',box:el('div',null,'choice')};
  $('bulkRows').append(item.box);
  try{
   const data=item.data=importing?line.form:bulkForm(line,$('bulkActor').value.trim());
   item.label+=' · '+data.name;
   if(names.has(data.name))throw Error('本批清单名称重复，请改名或合并重复行');
   names.add(data.name);
   const old=inv.sheets.find(s=>s.form.name===data.name);
   if(old&&canonical(old.form)!==canonical(data))throw Error('已有同名清单且内容不同，请从左侧打开核对或另取名称。'+sheetChanges(old.form,data));
   tell('正在预览 '+item.label);
   item.entry=importing?line:null;
   item.context=importing?{reuse:line}:{input_mode:'table_text'};
   if(importing){
    for(const b of Object.values(line.bindings||{})){
     if(typeof b?.table!=='string'||!b.columns||typeof b.columns!=='object'||
        Object.values(b.columns).some(f=>typeof f?.column!=='string'))throw Error('核对记录缺少字段依据，请从原项目重新导出');
     if(!Object.hasOwn(inv.tables,b.table))throw Error('缺少来源表 '+b.table+'，请先核对当前目录');
     const missing=Object.values(b.columns).map(f=>f.column).filter(k=>!Object.hasOwn(inv.fields[b.table]||{},k));
     if(missing.length)throw Error(b.table+' 缺少依赖列 '+missing.join('、')+'，旧答复不能沿用');
    }
   }
   const r=item.preview=await call('sheet-review',{form:data,editing:old?.id||'',focus:'',...item.context});
   if(old&&(old.id!==r.root||r.writes.length||r.changed.length))throw Error('已存清单的来源或判断有变化，请从左侧打开重新核对');
   if(!old&&(r.changed.length!==data.cards.length||r.cards.length!==data.cards.length))
    throw Error('待核对的判断有变化，请重新预览');
   item.done=!!old;bulkCard(item);rows.push(item);
  }catch(e){
   errors++;item.box.classList.add('failed');item.box.textContent=item.label+'　'+e.message;
   if(importing&&item.data&&!inv.sheets.some(s=>s.form.name===item.data.name)){
    for(const c of Array.isArray(item.data.cards)?item.data.cards.slice(0,40):[]){
     if(typeof c?.quote==='string')item.box.append(el('p','原答复（仅供对照）　'+c.quote.slice(0,900)));
    }
    const start=el('button','转入单份重核');
    start.onclick=()=>{if(!dirty)try{openCandidate(line)}catch(err){tell(err.message,true)}else tell('请先处理单份修改',true)};
    item.box.append(el('div'));item.box.append(start);
   }
  }
 }
 if(errors&&!importing){
  $('bulkRows').querySelectorAll('input,button').forEach(x=>x.disabled=true);
  throw Error(errors+' 行未通过，请按行内提示修改并重新预览。本次未写入');
 }
 const pending=rows.filter(r=>!r.done).length;
 bulkReview={revision:inv.revision,rows,blocked:errors};$('bulkActions').hidden=!pending;
 $('importConfirm').hidden=!importing;bulkCount();
 tell('待存 '+pending+' 份，已存 '+(rows.length-pending)+' 份。'+
  (errors?errors+' 份需另行核实，未纳入本次写入。':'')+
  (pending?(importing?'仅导入比对通过的草稿':'请逐份核对当前字段和答复'):(errors?'请处理差异后再预览':'已存内容与输入一致，无需重复保存')),!!errors);
}
// 每次写入都会推进项目修订号。只允许本批上一次已核实的写入推进基线。
function reviewContent({revision,token,...content}){return canonical(content)}
async function saveBulkRow(item){
 const {data,preview}=item,req={form:data,editing:'',focus:'',...item.context};
 const r=await call('sheet-review',req);
 if(r.revision!==bulkReview.revision||reviewContent(r)!==reviewContent(preview)||
    (r.revision===preview.revision&&r.token!==preview.token))throw Error('预览内容有变化');
 const op=crypto.randomUUID();
 let revision;
 try{
  const accepted=Object.fromEntries(r.cards.filter(c=>r.changed.includes(c.id)).map(c=>[c.id,c.proposal]));
  const result=await call('sheet-save',{...req,token:r.token,accepted,checked_binding:preview.binding_check},op);
  if(!result.saved||result.root!==r.root)throw Error('未取得对应清单的保存回执');
  revision=result.revision;
 }catch(e){
  // 响应丢失时查原操作，不自动重发。
  const status=await call('operation/'+op).catch(()=>null);
  if(!status?.found)throw Error(e.message+'，尚未查到保存回执');
  revision=status.receipt.revision;
 }
 if(revision!==r.revision+1)throw Error('保存回执的修订号有变化');
 bulkReview.revision=revision;
 await refresh();
 const saved=inv.sheets.find(x=>x.id===r.root);
 if(inv.revision!==revision||!saved||canonical(saved.form)!==canonical(data))throw Error('保存后读回的清单或项目修订有变化');
 item.done=true;bulkCard(item);bulkCount();
}
action('bulkSave',async()=>{
 if(!bulkReview||bulkReview.revision!==inv.revision||dirty)throw Error('请先处理单份修改并重新逐份预览');
 const pending=bulkReview.rows.filter(x=>!x.done);
 const missing=pending.find(x=>x.entry?!$('importCheck').checked:!x.check?.checked);
 if(missing){
  if(missing.entry)throw Error('请先确认核对记录的适用范围，再导入匹配项。本次未写入');
  missing.box.scrollIntoView({block:'center'});throw Error(missing.label+' 尚未核对字段及答复。本次未写入');
 }
 let saved=0;
 for(const item of pending){
  tell('正在保存 '+item.label+'　'+(saved+1)+' / '+pending.length);
  try{await saveBulkRow(item);saved++}
  catch(e){
   bulkReview=null;$('bulkActions').hidden=true;
   $('importCheck').checked=false;
   $('bulkRows').querySelectorAll('input,button').forEach(x=>{x.checked=false;x.disabled=true});
   item.box.classList.add('failed');item.box.append(el('div',e.message));
   throw Error('本次已读回 '+saved+' 份，停在'+item.label+'。'+e.message+'。请重新逐份预览，已存相同内容会跳过');
  }
 }
 $('bulkActions').hidden=true;
 tell('已保存并读回 '+saved+' 份清单，可从左侧重开或生成演练快照');
});
refresh().then(()=>openSheet(null,true)).catch(e=>tell(e.message,true));

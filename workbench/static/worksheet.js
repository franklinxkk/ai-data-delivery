'use strict';
const $=id=>document.getElementById(id), el=(tag,t,cls)=>{let e=document.createElement(tag);if(t!=null)e.textContent=t;if(cls)e.className=cls;return e;};
let inv,edit='',review,dirty=false,bounded=true,focus='';
const attrs='name question scope actor table key fields parent via target relation extra'.split(' '), keys='title field op value case yes no quote'.split(' '),ops=['说明','属于','不属于','有值','同列值','不同列值'];
const split=v=>v.trim().split(/[,，、\s]+/).filter(Boolean);
function tell(s,bad=false){$('message').className=bad?'bad':'';$('message').textContent=s}
function invalidate(){dirty=true;$('inspect').hidden=true;$('downloads').replaceChildren();review=null;}
async function call(path,payload){
 const r=await fetch('/api/knowledge/'+path,{method:payload?'POST':'GET',headers:{'X-Workbench-Token':document.querySelector('[name=session-token]').content,'Content-Type':'application/json'},body:payload?JSON.stringify({...payload,revision:inv.revision,operation_id:crypto.randomUUID()}):undefined});
 const obj=await r.json();if(!r.ok)throw Error(obj.error);return obj;
}
function action(id,fn){$(id).onclick=async()=>{let b=$(id);b.disabled=true;tell('正在核对…');try{await fn()}catch(e){tell(e.message,true)}finally{b.disabled=false}}}
const list=(id,options)=>$(id).replaceChildren(...options.map(k=>new Option(k,k)));
function fields(){
 for(let [src,to,dst,options] of [['table','fields','mainFields','baseCols'],['parent','extra','refFields','parentCols']]){
  let cols=inv.fields[$(src).value]||{}, chosen=split($(to).value);
  list(options,Object.keys(cols));$(dst).replaceChildren();
  for(let [k,v] of Object.entries(cols)){
   let a=el('label'),b=el('input'); b.type='checkbox';b.checked=chosen.includes(k);a.append(b,' '+k+'　'+v);$(dst).append(a);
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
 focus='';lock(null);bounded=!s||s.form.context==='bounded';
 $('scope').hidden=bounded;$('boundary').hidden=!bounded;
 if(bounded)$('boundary').selectedIndex=0;
 if(s&&bounded)$('boundary').value=s.form.scope;
 edit=s?.id||'';attrs.forEach(k=>$(k).value=s?.form[k]??(k==='key'?'id':''));$('name').readOnly=!!edit;
 $('rules').replaceChildren();(s?.form.cards||[{}]).forEach(row);$('lookup').open=!!$('parent').value;$('paste').value='';fields();invalidate();dirty=false;window.scrollTo(0,0)
}
async function refresh(){
 inv=await call('sheets');list('tables',Object.keys(inv.tables));$('stat').textContent=Object.keys(inv.tables).length+' 张表　'+inv.sheets.length+' 份清单　修订 '+inv.revision;
 $('sheets').replaceChildren();for(let s of inv.sheets){let b=el('button',s.form.name);b.onclick=()=>openSheet(s);$('sheets').append(b)}
 $('search').oninput()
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
 review=r;let box=$('diff');box.replaceChildren(el('b','待核 '+r.changed.length+' 项　继承 '+r.inherited.length+' 项　写入 '+r.writes.length+' 个对象','pill'));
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
 let r=await call('sheet-save',{form:form(),editing:edit,focus,token:review.token,accepted:Object.fromEntries([...$('diff').querySelectorAll('input:checked')].map(k=>[k.name,k.value]))});
 await refresh();let s=inv.sheets.find(x=>x.id===r.root);
 if(!s||inv.revision!==r.revision)throw Error('已返回写入回执，但当前版本变化，请重新打开核实');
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
refresh().then(()=>openSheet(null,true)).catch(e=>tell(e.message,true));

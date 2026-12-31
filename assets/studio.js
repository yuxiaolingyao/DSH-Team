const views = [
  ['任务详情', '.overview'], ['用量分析','[aria-labelledby="usageTitle"]'],
  ['交付文件','[aria-labelledby="outputsTitle"]'], ['事件记录','[aria-labelledby="eventsTitle"]'],
  ['消息','[aria-labelledby="messagesTitle"]'], ['操作','[aria-labelledby="approvalTitle"]']
];
let currentView=0, graphSignature='';
function switchView(index) {
  currentView=index;
  views.forEach(([,selector],position)=>{
    document.querySelector(selector).hidden=index!==position;
    $('views').children[position].setAttribute('aria-pressed',String(index===position));
  });
}
views.forEach(([label],position)=>{
  const button=create('button','',label);
  button.type='button';
  button.onclick=()=>switchView(position);
  $('views').append(button);
});
switchView(0);
const roles=new Map(Object.entries({execute:'执行',build:'开发',review:'评审',test:'测试',organize:'整理',research:'调研'}));
function drawStudio(batch) {
  const jobs=Object.values(batch.jobs), complete=jobs.filter(job=>job.state==='done').length;
  $('evidence').hidden=batch.state!=='accepted'||!app.snap.evidence;
  $('decision').textContent=app.snap.evidence||'';
  $('progressText').textContent=complete+' / '+jobs.length+' 已完成';
  $('views').lastChild.hidden=batch.state==='accepted';
  if(currentView===5 && batch.state==='accepted') switchView(0);
  document.querySelectorAll('.action-group').forEach(group=>group.hidden=!group.querySelector('[data-action]:not([hidden])'));
  const graph=app.snap.graph || {layers:[Object.keys(batch.jobs)],priority:{}};
  const stamp=JSON.stringify([graph,app.selected,jobs.map(job=>[job.state,job.attempts,job.tokens])]);
  if(graphSignature===stamp) return;
  graphSignature=stamp;
  const positions=new Map(), rows=Math.max(1,...graph.layers.map(layer=>layer.length));
  graph.layers.forEach((layer,col)=>layer.forEach((name,row)=>{
    positions.set(name,[24+col*246,22+((rows-layer.length)/2+row)*100]);
  }));
  const canvas=create('div','canvas');
  canvas.style.width=graph.layers.length*246-6+'px';
  canvas.style.height=rows*100+24+'px';
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  canvas.append(svg);
  for(const [name,[x,y]] of positions){
    const job=batch.jobs[name];
    for(const parent of needsOf(job.needs)){
      if(!positions.has(parent)) continue;
      linkNodes(svg,positions.get(parent),[x,y],app.selected===name || app.selected===parent);
    }
    canvas.append(nodeFor(name,job,x,y,graph.priority[name],batch.jobs));
  }
  const focused=$('flow').contains(document.activeElement);
  $('flow').replaceChildren(canvas);
  const active=canvas.querySelector('[aria-pressed=true]');
  if(focused) active?.focus({preventScroll:true});
  if(active && app.graphTask!==app.selected){
    app.graphTask=app.selected;
    $('flow').scrollLeft=Math.max(0,active.offsetLeft-($('flow').clientWidth-192)/2);
    $('flow').scrollTop=Math.max(0,active.offsetTop-90);
  }
}
function linkNodes(svg,[left,top],[x,y],active){
  const path=document.createElementNS(svg.namespaceURI,'path');
  path.setAttribute('d', 'M'+(left+192)+' '+(top+40)+' C'+(left+224)+' '+(top+40)+' '+(x-32)+' '+(y+40)+' '+x+' '+(y+40)+' m-6 -4 l6 4 -6 4');
  path.setAttribute('stroke',active?'#595ae6':'#a4acc2');
  svg.append(path);
}
function nodeFor(name,job,x,y,priority,jobs){
  const button=create('button','node'), state=stateMeta(job.state);
  button.style.left=x+'px';button.style.top=y+'px';
  button.setAttribute('aria-pressed',String(name===app.selected));
  button.title=(job.claim ? job.claim+' · ' : '')+name+' · 调度优先级 '+(priority||0);
  button.append(create('strong','',name),create('span','tone-'+state.tone,job.state==='pending' ? (Array.from(needsOf(job.needs)).some(key=>jobs[key]?.state!=='done')?'等待依赖':'依赖就绪') : state.label),
    create('small','',(roles.get(job.role)||job.role)+'   /   第 '+job.attempts+' 轮'));
  button.onclick=()=>{
    app.selected=name; setActionMessage('',''); renderSidebar(); renderDetail();
  };
  return button;
}
function drawPortfolio(data,id){
  $('portfolio').hidden=false;
  app.batch=id;
  const project=$('projectPick'),batch=$('batchPick'),list=data.batches;
  const roots=[...new Set(list.map(row=>row.root))];
  const selected=list.find(row=>row.id===id);
  if(!selected)return;
  const signature=JSON.stringify(list);
  if(app.portfolioSignature!==signature){
    project.replaceChildren(...roots.map(root=>new Option(root.split(/[\\/]/).pop()+'  ·  '+root,root)));
    project.value=selected.root;
    batch.replaceChildren(...list.filter(row=>row.root===selected.root).map(row=>
      new Option(stateMeta(row.state).label+'  /  '+row.id.slice(0,8)+'  /  '+new Date(row.started*1000).toLocaleString(),row.id)));
    batch.value=id;
    app.portfolioSignature=signature;
  }
  const active=data.queue.filter(row=>row.state==='active').length;
  $('queueCount').textContent=roots.length+' 个项目 · '+list.length+' 批次 · '+active+'/6 执行 · '+(data.queue.length-active)+' 等待';
  $('expedite').hidden=!data.queue.some(row=>row.batch===id && row.task===app.selected && row.state==='waiting');
  project.onchange=()=>navigate(list.find(row=>row.root===project.value).id);
  batch.onchange=()=>navigate(batch.value);
  function navigate(target){
    if(app.busy||app.confirm){batch.value=id;project.value=selected.root;return;}
    app.batch=target; app.selected=null; app.portfolioSignature='';app.sig={};graphSignature='';
    actionNote.value='';$('detailView').hidden=true;refreshNow();
  }
}
$('expedite').onclick=async()=>{
  if(!app.selected||app.busy||!confirm('加急选中任务，允许中断其他批次的一项低优先级工作并消耗其剩余尝试？'))return;
  await executeAction({action:'expedite',task:app.selected,note:''},$('expedite'));
};

function usageBars(rows){
  const chart=$('costChart'),max=Math.max(1,...rows.map(r=>r.tokens||0));
  const fragment=document.createDocumentFragment();
  for(const row of rows){
    const bar=create('div','bar'),track=create('div','track'),fill=create('div','spent'),hit=create('div','hit');
    fill.style.width=(100*(row.tokens||0)/max)+'%';
    hit.style.width=Math.min(100,100*(row.cached||0)/Math.max(1,row.tokens||0))+'%';
    fill.append(hit);track.append(fill);
    bar.append(create('span','',row.task+' · '+row.attempt),track,create('strong','',fmt(row.tokens)));
    bar.title='缓存读取 '+fmt(row.cached)+' / 总计 '+fmt(row.tokens);
    fragment.append(bar);
  }
  chart.hidden=!rows.length;
  chart.replaceChildren(create('p','sub','每轮 Token 用量 · 绿色表示缓存读取，蓝色表示其余用量'),fragment);
}
async function showHistory(seq){
  const selected=app.batch||app.snap?.team.id;
  if(!selected)return;
  const node=$('frameData');
  try{
    const data=await fetchJson('/frames',{headers:{'X-Team-Key':key(),'X-Frame':String(seq)}});
    if(selected!==(app.batch||app.snap?.team.id))return;
    if(!seq){
      $('framePick').replaceChildren(...data.slice().reverse().map(row=>new Option(
        new Date(row.at*1000).toLocaleString()+' · '+stateMeta(row.state).label+' #'+row.seq,row.seq)));
      if(data.length)return showHistory(data[data.length-1].seq);
      node.textContent='此批次暂无状态快照';
      return;
    }
    node.textContent=Object.entries(data.jobs).map(([name,job])=>
      name+'  ·  '+stateMeta(job.state).label+'  ·  '+job.attempts+' 轮\n'+(job.error||job.summary||'')).join('\n\n');
  }catch(error){node.textContent='历史读取失败，请重新打开。'}
}
$('past').ontoggle=()=>{if($('past').open)showHistory(0)};
$('framePick').onchange=()=>showHistory(Number($('framePick').value));
$('portfolio').addEventListener('change',()=>{$('past').open=false;$('frameData').textContent=''});

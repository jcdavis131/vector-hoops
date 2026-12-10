"use strict";
function init(DATA){
const NODES = DATA.nodes, META = DATA.meta || {};
const byId = new Map(NODES.map(n=>[n.id,n]));
const unlocks = new Map(NODES.map(n=>[n.id,[]]));
NODES.forEach(n=>(n.prereqs||[]).forEach(p=>{if(unlocks.has(p))unlocks.get(p).push(n.id);}));
const BRANCHES = {
 foundations:["Foundations","#2563eb"], strings:["Strings & text","#7c3aed"],
 optimization:["Optimization","#db2777"], classical:["Classical ML","#0f766e"],
 deep:["Deep learning","#c2410c"], rl:["RL · planning · control","#b45309"],
 probabilistic:["Probabilistic","#0369a1"], causal:["Causal & econometrics","#4d7c0f"],
 modern:["Modern · agentic","#be123c"]};
const ERAS = [[-9999,1799,"Ancient–1700s"],[1800,1899,"1800s"],[1900,1949,"1900–1949"],[1950,1969,"1950s–60s"],[1970,1989,"1970s–80s"],[1990,1999,"1990s"],[2000,2009,"2000s"],[2010,2016,"2010–2016"],[2017,2020,"2017–2020"],[2021,2100,"2021–now"]];
const fmtYear = y => y<0 ? Math.abs(y)+" BCE" : y;
const eraOf = y => ERAS.find(e=>y>=e[0]&&y<=e[1])[2];
const $ = s=>document.querySelector(s);
const esc = s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let branchFilter = "", query = "", eraFilter = "", selected = null;
const learned = new Set(JSON.parse(localStorage.getItem("tech-tree-learned")||"[]"));

// depth = longest prereq chain (graph is validated acyclic at build time)
const depthMemo = new Map();
function depth(id, seen=new Set()){
  if(depthMemo.has(id)) return depthMemo.get(id);
  if(seen.has(id)) return 0; seen.add(id);
  const n = byId.get(id); if(!n) return 0;
  const d = (n.prereqs||[]).filter(p=>byId.has(p)).reduce((m,p)=>Math.max(m,depth(p,seen)+1),0);
  depthMemo.set(id,d); return d;
}
NODES.forEach(n=>{n._depth=depth(n.id); n._era=eraOf(n.year);});
function ancestors(id){const out=new Set();const stack=[...(byId.get(id)?.prereqs||[])];
  while(stack.length){const x=stack.pop();if(out.has(x)||!byId.has(x))continue;out.add(x);stack.push(...(byId.get(x).prereqs||[]));}return out;}
function matches(n){
  if(branchFilter && n.branch!==branchFilter) return false;
  if(eraFilter && n._era!==eraFilter) return false;
  if(query){const q=query.toLowerCase();
    return (n.name+" "+n.id+" "+n.idea+" "+n.use+" "+(BRANCHES[n.branch]?.[0]||"")).toLowerCase().includes(q);}
  return true;
}

// ---------- header / stats / controls ----------
$("#hdr-count").textContent = NODES.length+" nodes";
$("#coverage").innerHTML = "<b>Coverage, honestly:</b> "+NODES.length+" canonical algorithms. Inclusion rule: a named algorithm or architecture family that changed what practitioners can do, is taught in standard curricula, or is load-bearing in modern systems. Variants fold into their parent node unless the variant changed the game. No tree contains literally every named variant ever published — this one contains every canonical family we know, with the rule stated so you can audit the gaps.";
const edgeCount = NODES.reduce((s,n)=>s+(n.prereqs||[]).filter(p=>byId.has(p)).length,0);
const years = NODES.map(n=>n.year);
$("#stats").innerHTML = [
 [NODES.length,"algorithms"],[edgeCount,"unlock edges"],[Object.keys(BRANCHES).filter(b=>NODES.some(n=>n.branch===b)).length,"branches"],
 [(Math.min(...years)<0?Math.abs(Math.min(...years))+" BCE":Math.min(...years))+"–"+Math.max(...years),"year span"],[NODES.filter(n=>n.stack).length,"★ live in our stack"],
 [Math.max(...NODES.map(n=>n._depth))+1,"deepest chain"]
].map(([v,l])=>`<div class="stat"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
$("#integrity").textContent = META.integrity || "";
const eraSel = $("#era"); [...new Set(NODES.map(n=>n._era))].sort((a,b)=>ERAS.findIndex(e=>e[2]===a)-ERAS.findIndex(e=>e[2]===b))
  .forEach(e=>{const o=document.createElement("option");o.value=e;o.textContent=e;eraSel.appendChild(o);});
const chips = $("#branches");
function renderChips(){
  chips.innerHTML = `<button class="chip ${!branchFilter?"on":""}" data-b="" type="button">All branches</button>` +
    Object.entries(BRANCHES).filter(([b])=>NODES.some(n=>n.branch===b)).map(([b,[label,color]])=>
    `<button class="chip ${branchFilter===b?"on":""}" data-b="${b}" type="button" ${branchFilter===b?`style="background:${color}"`:""}><i style="background:${color}"></i>${label} · ${NODES.filter(n=>n.branch===b).length}</button>`).join("");
  chips.querySelectorAll(".chip").forEach(c=>c.onclick=()=>{branchFilter=c.dataset.b;renderChips();refresh();});
}
renderChips();
$("#search").addEventListener("input",e=>{query=e.target.value.trim();refresh();});
eraSel.addEventListener("change",e=>{eraFilter=e.target.value;refresh();});
document.querySelectorAll(".views button").forEach(b=>b.onclick=()=>{
  document.querySelectorAll(".views button").forEach(x=>x.classList.toggle("on",x===b));
  ["tree","list","climb"].forEach(v=>$("#"+v+"-wrap").hidden = v!==b.dataset.view);
  if(b.dataset.view==="tree") fitTree(); if(b.dataset.view==="climb") renderClimb(); if(b.dataset.view==="list") renderList();
});

// ---------- tech tree layout ----------
const NW=168, NH=40, GX=196, GY=48;
const pos = new Map(); let treeW=0, treeH=0;
(function layout(){
  const order = Object.keys(BRANCHES);
  let y = 30;
  for(const b of order){
    const ns = NODES.filter(n=>n.branch===b).sort((a,c)=>a._depth-c._depth||a.year-c.year||a.name.localeCompare(c.name));
    if(!ns.length) continue;
    // rows within branch: greedy by depth column occupancy
    const colRows = new Map(); let maxRow = 0;
    for(const n of ns){
      let r = colRows.get(n._depth)||0;
      // avoid overlap with already-placed same-depth nodes in this branch
      while(ns.some(m=>pos.has(m.id)&&m._depth===n._depth&&pos.get(m.id).row===r)) r++;
      colRows.set(n._depth,r+1); maxRow=Math.max(maxRow,r);
      pos.set(n.id,{x:24+n._depth*GX, y:y+26+r*GY, row:r, laneY:y, branch:b});
    }
    y += 26 + (maxRow+1)*GY + 26;
  }
  treeW = 24 + (Math.max(...NODES.map(n=>n._depth))+1)*GX + 30;
  treeH = y + 20;
})();
let view = {x:0,y:0,k:0.55};
const svg = $("#tree");
function renderTree(){
  const anc = selected ? ancestors(selected) : new Set();
  const pathSet = selected ? new Set([selected,...anc]) : new Set();
  let h = `<g transform="translate(${view.x},${view.y}) scale(${view.k})">`;
  // lane labels
  const lanes = {};
  NODES.forEach(n=>{const p=pos.get(n.id); if(p&&!(n.branch in lanes)) lanes[n.branch]=p.laneY;});
  for(const [b,y] of Object.entries(lanes))
    h += `<text class="lane-label" x="24" y="${y+16}">${esc(BRANCHES[b][0].toUpperCase())}</text>`;
  for(const n of NODES){
    const p = pos.get(n.id); if(!p) continue;
    for(const pre of (n.prereqs||[])){
      const q = pos.get(pre); if(!q) continue;
      const onPath = pathSet.has(n.id)&&pathSet.has(pre);
      const dim = (branchFilter||query||eraFilter) && !(matches(n)&&matches(byId.get(pre)));
      const x1=q.x+NW, y1=q.y+NH/2, x2=p.x, y2=p.y+NH/2, mx=(x1+x2)/2;
      h += `<path class="edge ${onPath?"path":dim?"dim":""}" d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}"/>`;
    }
  }
  for(const n of NODES){
    const p = pos.get(n.id); if(!p) continue;
    const color = BRANCHES[n.branch]?.[1]||"#888";
    const dim = !matches(n);
    const name = n.name.length>24 ? n.name.slice(0,23)+"…" : n.name;
    h += `<g class="node ${dim?"dim":""} ${selected===n.id?"sel":pathSet.has(n.id)?"path":""}" data-id="${n.id}" transform="translate(${p.x},${p.y})" tabindex="0" role="button" aria-label="${esc(n.name)}">
      <rect width="${NW}" height="${NH}" rx="8" stroke="${color}"></rect>
      <text x="10" y="17">${esc(name)}${n.stack?" ★":""}</text>
      <text class="yr" x="10" y="32">${fmtYear(n.year)} · depth ${n._depth}${learned.has(n.id)?" · ✓ learned":""}</text></g>`;
  }
  h += "</g>";
  svg.innerHTML = h;
  svg.querySelectorAll(".node").forEach(g=>{
    g.addEventListener("click",e=>{e.stopPropagation();select(g.dataset.id);});
    g.addEventListener("keydown",e=>{if(e.key==="Enter")select(g.dataset.id);});
  });
}
function fitTree(){
  const r = $("#tree-viewport").getBoundingClientRect();
  view.k = r.width < 640 ? 0.52 : 0.66; // start readable, pan for rest
  view.x = 8; view.y = 8; renderTree();
}
$("#zin").onclick=()=>{view.k=Math.min(2.2,view.k*1.25);renderTree();};
$("#zout").onclick=()=>{view.k=Math.max(0.08,view.k/1.25);renderTree();};
$("#zfit").onclick=fitTree;
(function panZoom(){
  const vp = $("#tree-viewport"); let drag=null;
  vp.addEventListener("pointerdown",e=>{drag={x:e.clientX,y:e.clientY,vx:view.x,vy:view.y};vp.setPointerCapture(e.pointerId);});
  vp.addEventListener("pointermove",e=>{if(!drag)return;view.x=drag.vx+(e.clientX-drag.x);view.y=drag.vy+(e.clientY-drag.y);renderTree();});
  vp.addEventListener("pointerup",()=>drag=null);
  vp.addEventListener("wheel",e=>{e.preventDefault();const f=e.deltaY<0?1.12:1/1.12;
    const r=vp.getBoundingClientRect(), mx=e.clientX-r.left, my=e.clientY-r.top;
    view.x=mx-(mx-view.x)*f; view.y=my-(my-view.y)*f; view.k=Math.max(0.08,Math.min(2.2,view.k*f)); renderTree();},{passive:false});
})();

// ---------- list view ----------
function renderList(){
  const wrap = $("#list-wrap");
  const shown = NODES.filter(matches);
  if(!shown.length){wrap.innerHTML="<p class='mut'>No algorithms match. Clear the search or branch filter.</p>";return;}
  wrap.innerHTML = ERAS.map(e=>e[2]).filter(e=>shown.some(n=>n._era===e)).map(era=>{
    const ns = shown.filter(n=>n._era===era).sort((a,b)=>a.year-b.year||a.name.localeCompare(b.name));
    return `<section class="era-col"><h2>${esc(era)}</h2><p class="mut">${ns.length} algorithms</p><div class="cards">`+
      ns.map(n=>`<button class="card" data-id="${n.id}" type="button" style="border-left-color:${BRANCHES[n.branch][1]}">
        <span class="meta">${fmtYear(n.year)} · ${esc(BRANCHES[n.branch][0])}${n.stack?" · ★ our stack":""}</span><br><b>${esc(n.name)}</b><p>${esc(n.idea)}</p></button>`).join("")+
      "</div></section>";
  }).join("");
  wrap.querySelectorAll(".card").forEach(c=>c.onclick=()=>select(c.dataset.id));
}

// ---------- climb mode ----------
function renderClimb(){
  const wrap = $("#climb-wrap");
  const pct = Math.round(100*learned.size/Math.max(1,NODES.length));
  const next = NODES.filter(n=>!learned.has(n.id)&&(n.prereqs||[]).every(p=>learned.has(p)||!byId.has(p)))
    .sort((a,b)=>a._depth-b._depth||a.year-b.year).slice(0,12);
  wrap.innerHTML = `<h2>Climb mode — ${learned.size}/${NODES.length} learned (${pct}%)</h2>
    <div class="bar"><i style="width:${pct}%"></i></div>
    <p class="mut">Tick what you actually understand. “Unlocked next” = every prerequisite ticked. Progress stays in this browser.</p>
    <h3>Unlocked next</h3>` +
    (next.length?next.map(n=>climbRow(n)).join(""):"<p class='mut'>Nothing unlocked — tick a foundation node below.</p>") +
    `<h3>All nodes by depth</h3>` +
    NODES.filter(matches).sort((a,b)=>a._depth-b._depth||a.year-b.year).map(n=>climbRow(n)).join("");
  wrap.querySelectorAll("input[type=checkbox]").forEach(c=>c.onchange=()=>{
    c.checked?learned.add(c.dataset.id):learned.delete(c.dataset.id);
    localStorage.setItem("tech-tree-learned",JSON.stringify([...learned])); renderClimb(); renderTree();
  });
  wrap.querySelectorAll("[data-open]").forEach(b=>b.onclick=()=>select(b.dataset.open));
}
function climbRow(n){
  return `<div class="climb-row"><input type="checkbox" data-id="${n.id}" ${learned.has(n.id)?"checked":""} aria-label="Learned ${esc(n.name)}">
  <div><b>${esc(n.name)}</b> <span class="mut small">${fmtYear(n.year)} · ${esc(BRANCHES[n.branch][0])} · depth ${n._depth}</span>
  <div class="small mut">${esc(n.idea)}</div>
  <button class="tag" data-open="${n.id}" type="button">Open detail</button></div></div>`;
}

// ---------- detail panel + demos ----------
function demoKind(n){
  if(n.demo) return n.demo;
  const id=n.id;
  if(/sort|quickselect/.test(id))return"sort"; if(/binary-search|search/.test(id)&&!/tree|thought|planning/.test(id))return"search";
  if(/dijkstra|a-star|bellman|floyd/.test(id))return"dijkstra";
  if(/gradient|sgd|adam|momentum|rmsprop|adagrad/.test(id))return"gradient";
  if(/linear-regression|ridge|lasso/.test(id))return"linear";
  if(/logistic|perceptron/.test(id))return"logistic";
  if(/decision-tree|cart/.test(id))return"tree"; if(/random-forest|extra-trees/.test(id))return"forest";
  if(/boost|xgboost|lightgbm|catboost|adaboost/.test(id))return"boost";
  if(/knn|k-nearest/.test(id))return"knn"; if(/k-means|k-medoids|dbscan|gmm|clustering/.test(id))return"kmeans";
  if(/attention|transformer|bert|gpt/.test(id))return"attention";
  if(/bandit|ucb|thompson/.test(id))return"bandit"; if(/kalman|particle/.test(id))return"kalman";
  if(/mcmc|metropolis|gibbs|hmc|nuts/.test(id))return"mcmc";
  return null;
}
let demoTimer=null;
function select(id){
  const n = byId.get(id); if(!n) return; selected=id;
  const anc=[...ancestors(id)].map(x=>byId.get(x)).sort((a,b)=>a._depth-b._depth||a.year-b.year);
  const kids=(unlocks.get(id)||[]).map(x=>byId.get(x));
  const kind=demoKind(n);
  $("#panel-body").innerHTML = `
    <div class="mono small" style="color:${BRANCHES[n.branch][1]}">${esc(BRANCHES[n.branch][0].toUpperCase())} · ${fmtYear(n.year)} · ${esc(n._era)} · DEPTH ${n._depth}</div>
    <h2>${esc(n.name)}${n.stack?" ★":""}</h2>
    <p><b>${esc(n.idea)}</b></p>
    <h3>How it works</h3><p>${esc(n.how)}</p>
    <h3>Math core</h3><div class="math">${esc(n.math)}</div>
    <h3>Complexity / cost</h3><p>${esc(n.complexity)}</p>
    <h3>Strength</h3><p>${esc(n.strength)}</p>
    <h3>Where it breaks</h3><p>${esc(n.fail)}</p>
    <h3>Real use</h3><p>${esc(n.use)}</p>
    ${n.stack?`<h3>In our stack</h3><p class="stack">★ ${esc(n.stack)}</p>`:""}
    ${kind?`<h3>Live mini-demo</h3><canvas id="demo" width="640" height="380"></canvas><p class="small mut">Toy instance, real mechanism — runs in your browser.</p>`:""}
    <h3>Prerequisites (${(n.prereqs||[]).length})</h3>
    ${(n.prereqs||[]).map(p=>`<button class="tag" data-go="${p}" type="button">${esc(byId.get(p)?.name||p)}</button>`).join("")||"<p class='mut'>Root node — start here.</p>"}
    <h3>Unlocks (${kids.length})</h3>
    ${kids.map(k=>`<button class="tag" data-go="${k.id}" type="button">${esc(k.name)}</button>`).join("")||"<p class='mut'>Leaf — for now.</p>"}
    <h3>Full unlock chain (${anc.length} ancestors)</h3>
    <p class="small">${anc.map(a=>esc(a.name)).join(" → ")}${anc.length?" → ":""}<b>${esc(n.name)}</b></p>
    <button id="mark" type="button">${learned.has(id)?"✓ Learned — untick":"Mark learned"}</button>`;
  $("#panel").hidden=false;
  $("#panel-body").querySelectorAll("[data-go]").forEach(b=>b.onclick=()=>select(b.dataset.go));
  $("#mark").onclick=()=>{learned.has(id)?learned.delete(id):learned.add(id);
    localStorage.setItem("tech-tree-learned",JSON.stringify([...learned]));select(id);renderTree();};
  renderTree();
  if(kind) runDemo(kind);
}
$("#panel-close").onclick=()=>{$("#panel").hidden=true;selected=null;clearInterval(demoTimer);renderTree();};
function runDemo(kind){
  clearInterval(demoTimer);
  const cv=$("#demo"); if(!cv)return; const ctx=cv.getContext("2d");
  const W=cv.width,H=cv.height; let t=0;
  const ink=getComputedStyle(document.body).getPropertyValue("--ink")||"#222";
  const acc="#c2410c", teal="#0f766e";
  const rnd=(s=>()=>((s=(s*1103515245+12345)%2147483648)/2147483648))(42);
  const pts=Array.from({length:60},()=>({x:rnd(),y:rnd()}));
  function frame(){
    t++; ctx.clearRect(0,0,W,H); ctx.fillStyle=ink; ctx.font="20px ui-monospace,monospace";
    if(kind==="sort"){const a=Array.from({length:28},(_,i)=>((i*37+t)%28)+1);
      a.forEach((v,i)=>{ctx.fillStyle=i===t%28?acc:teal;ctx.fillRect(20+i*21,H-20-v*11,16,v*11);});
      ctx.fillStyle=ink;ctx.fillText("compare → swap → sorted",20,32);}
    else if(kind==="search"){let lo=0,hi=31,mid=15;const target=21;
      for(let i=0;i<32;i++){ctx.fillStyle=i===mid?acc:(i>=lo&&i<=hi?teal:"#999");ctx.fillRect(16+i*19,150,15,60);}
      ctx.fillStyle=ink;ctx.fillText("halve the range each step: O(log n)",20,60);ctx.fillText("target "+target,20,260);}
    else if(kind==="dijkstra"){const N=7;const nodes=Array.from({length:N},(_,i)=>({x:70+i*82,y:190+Math.sin(i*1.7)*95}));
      ctx.strokeStyle="#999";for(let i=0;i<N-1;i++){ctx.beginPath();ctx.moveTo(nodes[i].x,nodes[i].y);ctx.lineTo(nodes[i+1].x,nodes[i+1].y);ctx.stroke();
        ctx.beginPath();ctx.moveTo(nodes[i].x,nodes[i].y);ctx.lineTo(nodes[Math.min(N-1,i+2)].x,nodes[Math.min(N-1,i+2)].y);ctx.stroke();}
      nodes.forEach((p,i)=>{ctx.fillStyle=i<=t%N?acc:teal;ctx.beginPath();ctx.arc(p.x,p.y,17,0,7);ctx.fill();
        ctx.fillStyle="#fff";ctx.fillText(String(i),p.x-6,p.y+7);});
      ctx.fillStyle=ink;ctx.fillText("settle cheapest frontier node, relax edges",20,36);}
    else if(kind==="gradient"){for(let r=150;r>20;r-=26){ctx.strokeStyle="#999";ctx.beginPath();ctx.ellipse(320,200,r*1.5,r,0,0,7);ctx.stroke();}
      let x=560,y=70;ctx.strokeStyle=acc;ctx.lineWidth=3;ctx.beginPath();ctx.moveTo(x,y);
      for(let i=0;i<Math.min(40,t);i++){x+=(320-x)*0.09;y+=(200-y)*0.09;ctx.lineTo(x,y);}ctx.stroke();
      ctx.fillStyle=acc;ctx.beginPath();ctx.arc(x,y,8,0,7);ctx.fill();ctx.fillStyle=ink;ctx.fillText("step downhill: θ ← θ − η∇L",20,36);}
    else if(kind==="kmeans"||kind==="knn"){const cents=[[.25,.3],[.7,.25],[.5,.75]];
      pts.forEach(p=>{let bi=0,bd=9;cents.forEach((c,i)=>{const d=(p.x-c[0])**2+(p.y-c[1])**2;if(d<bd){bd=d;bi=i;}});
        ctx.fillStyle=["#2563eb","#c2410c","#0f766e"][bi];ctx.beginPath();ctx.arc(40+p.x*560,50+p.y*300,6,0,7);ctx.fill();});
      cents.forEach(c=>{ctx.fillStyle=ink;ctx.fillRect(32+c[0]*560,42+c[1]*300,16,16);});
      ctx.fillStyle=ink;ctx.fillText(kind==="knn"?"nearest neighbours vote":"assign → move centres → repeat",20,32);}
    else if(kind==="attention"){const words=["the","cat","sat","on","mat"];
      words.forEach((w,i)=>words.forEach((_,j)=>{const a=Math.exp(-Math.abs(i-j)*0.7)*(i===2?1:0.55);
        ctx.fillStyle=`rgba(194,65,12,${a})`;ctx.fillRect(150+j*78,60+i*56,70,48);}));
      ctx.fillStyle=ink;words.forEach((w,i)=>{ctx.fillText(w,40,92+i*56);ctx.fillText(w,160+i*78,44);});
      ctx.fillText("softmax(QKᵀ/√d)V",420,360);}
    else if(kind==="bandit"){const means=[.3,.55,.45,.7];means.forEach((m,i)=>{const pulls=Math.min(60,Math.max(0,t-i*4));
        ctx.fillStyle=i===3?acc:teal;ctx.fillRect(80+i*130,H-40-m*260,80,m*260);
        ctx.fillStyle=ink;ctx.fillText("arm "+(i+1),90+i*130,H-12);ctx.fillText("n="+pulls,90+i*130,H-60-m*260);});
      ctx.fillText("explore vs exploit",20,36);}
    else if(kind==="kalman"){ctx.strokeStyle="#999";ctx.beginPath();
      for(let x=0;x<W;x+=8){const y=200+Math.sin(x/70)*70;ctx.lineTo(x,y);}ctx.stroke();
      ctx.strokeStyle=acc;ctx.lineWidth=3;ctx.beginPath();let est=200;
      for(let x=0;x<Math.min(W,t*9);x+=8){const obs=200+Math.sin(x/70)*70+Math.sin(x*1.3)*26;est+=0.35*(obs-est);ctx.lineTo(x,est);}ctx.stroke();
      ctx.fillStyle=ink;ctx.fillText("predict → update with noisy measurement",20,36);}
    else if(kind==="mcmc"){let x=.5;ctx.fillStyle=teal;
      for(let i=0;i<Math.min(300,t*4);i++){const prop=x+(Math.sin(i*12.9898)*43758.5453%1)*0.08;
        const ratio=Math.exp(-((prop-.62)**2-(x-.62)**2)/0.02);if((Math.sin(i*78.233)*12543%1+1)%1<ratio)x=prop;
        ctx.fillRect(40+x*560,330-(i%40)*6,4,4);}
      ctx.fillStyle=ink;ctx.fillText("samples gather where posterior is high",20,36);}
    else{ // linear/logistic/tree/forest/boost scatter
      pts.forEach(p=>{ctx.fillStyle=p.y>0.25+0.5*p.x?acc:teal;ctx.beginPath();ctx.arc(40+p.x*560,40+p.y*310,6,0,7);ctx.fill();});
      ctx.strokeStyle=ink;ctx.lineWidth=3;ctx.beginPath();
      if(kind==="tree"||kind==="forest"||kind==="boost"){ctx.moveTo(40,300);ctx.lineTo(300,300);ctx.lineTo(300,180);ctx.lineTo(600,180);}
      else{ctx.moveTo(40,330);ctx.lineTo(600,80);}ctx.stroke();
      ctx.fillStyle=ink;ctx.fillText({linear:"fit the line: y = Wx + b",logistic:"bend the line: σ(Wx+b)",tree:"yes/no splits",forest:"many trees vote",boost:"each tree fixes residuals"}[kind]||kind,20,32);}
    if(t>220) t=0;
  }
  frame(); demoTimer=setInterval(frame,90);
}

// ---------- share card ----------
$("#share").onclick=()=>{
  const cv=document.createElement("canvas");cv.width=1200;cv.height=1500;const c=cv.getContext("2d");
  c.fillStyle="#f4efe4";c.fillRect(0,0,1200,1500);c.fillStyle="#1c1a15";
  c.font="800 84px system-ui";c.fillText("ALGORITHM",70,170);c.fillText("TECH TREE",70,265);
  c.font="34px ui-monospace,monospace";c.fillStyle="#c2410c";
  c.fillText(NODES.length+" algorithms · "+edgeCount+" unlock edges",70,350);
  let y=450;
  for(const [b,[label,color]] of Object.entries(BRANCHES)){
    const n=NODES.filter(x=>x.branch===b).length; if(!n)continue;
    c.fillStyle=color;c.fillRect(70,y-30,26,26);c.fillStyle="#1c1a15";c.font="600 36px system-ui";
    c.fillText(label,120,y);c.font="34px ui-monospace,monospace";c.fillText(String(n),1030,y);y+=78;}
  c.font="32px system-ui";c.fillStyle="#5f594c";
  c.fillText("Euclid → Jev. Every canonical family, one tree.",70,y+50);
  c.fillText("dumbmodel",70,1400);
  const a=document.createElement("a");a.download="algorithm-tech-tree.png";a.href=cv.toDataURL("image/png");a.click();
};

function refresh(){renderTree();renderList();if(!$("#climb-wrap").hidden)renderClimb();}
refresh(); fitTree();
// no auto-open panel: it would cover controls on phones. Click any node.

}
if(window.TECH_TREE){init(window.TECH_TREE);}else{fetch("assets/algorithm-tech-tree-data.json?v=e31cc676").then(r=>r.json()).then(init).catch(e=>{document.querySelector("#coverage").textContent="Data failed to load: "+e;});}

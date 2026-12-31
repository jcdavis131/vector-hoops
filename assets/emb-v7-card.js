// UPDATE-READY: replace metrics here when same-protocol v5 / player-split results land.
const DATA=[
 {label:"Val top1 — v7",v:.4549,c:"v7"},{label:"Val top1 — 14-d",v:.3209,c:"v14"},{label:"Val top1 — v5*",v:.2668,c:"v5"},
 {label:"Val top5 — v7",v:.6856,c:"v7"},{label:"Val top5 — 14-d",v:.5503,c:"v14"},{label:"Val top5 — v5*",v:.6807,c:"v5"},
 {label:"Test top1 — v7",v:.5214,c:"v7"},{label:"Test top1 — 14-d",v:.2872,c:"v14"},{label:"Test top1 — v5*",v:.438,c:"v5"},
 {label:"Test top5 — v7",v:.7179,c:"v7"},{label:"Test top5 — 14-d",v:.5214,c:"v14"},{label:"Test top5 — v5*",v:.757,c:"v5"}];
document.getElementById("chart").innerHTML=DATA.map(d=>
 `<div class="bar-row"><span>${d.label}</span><div class="track"><div class="fill ${d.c}" style="width:${(d.v*100).toFixed(1)}%"></div></div><b>${d.v.toFixed(4).replace(/^0/,"")}</b></div>`).join("");

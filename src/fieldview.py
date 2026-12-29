"""Offline field table. The full reader and the selected-only page share controls."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
from html import escape
import json

from columns import schema
from publish import atomic
from offline_workbook import WORKBOOK_JS


def _hash(text):
    return b64encode(sha256(text.encode("utf-8")).digest()).decode("ascii")


def export_table(path, data, keys, *, complete, supplement=0, listing=False, archived=False):
    # This document never receives the article objects or any unselected columns.
    payload=json.dumps(dict(columns=schema(keys),rows=data),ensure_ascii=False,separators=(",",":"))
    payload=payload.translate({60:r"\u003c",62:r"\u003e",38:r"\u0026",8232:r"\u2028",8233:r"\u2029"})
    notes=[]
    if archived:
        notes.append("本地存档按保存时的显示值整理。")
    if listing:
        notes.append("仅读取微信列表，数值可能有延迟，未按链接去重。")
    if "body" not in keys:
        notes.append("本次没有保存正文。")
    notes.append("未获取的字段标为未知。")
    warning="" if complete else "仅显示本次取得的结果，采集范围未核全。"
    if supplement:
        warning+=f"其中 {supplement} 条仅根据列表补记。"
    css=PAGE_CSS+TABLE_CSS
    js=TABLE_JS+"""
(() => {
  const input=document.getElementById("fieldData");
  const data=JSON.parse(input.textContent);
  input.remove();
  const grid=mountTable(data.columns, data.columns.map(c=>c[0]), true);
  grid.update(data.rows);
})();
"""
    csp=(f"default-src 'none'; script-src 'sha256-{_hash(js)}'; style-src 'sha256-{_hash(css)}'; "
         "base-uri 'none'; form-action 'none'; object-src 'none'; connect-src 'none'; frame-src 'none'")
    page=(
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer"><meta name="shiye-view" content="fields">'
        f'<title>拾页 · 字段对照</title><style>{css}</style></head><body>'
        '<header><strong>拾页</strong><span>内容分析</span></header><main>'
        '<section class="pagehead"><h1>字段对照</h1>'
        f'<p>已收录 {len(data):,} 篇　·　{len(keys)} 个字段</p></section>'
        f'<p class="scope">{escape("".join(notes))}</p>'
        + (f'<p class="partial">{escape(warning)}</p>' if warning else "")
        + TABLE_HTML + '</main>'
        f'<script id="fieldData" type="application/json">{payload}</script>'
        f'<script>{js}</script></body></html>')
    atomic(path,page.encode("utf-8"))


TABLE_HTML="""
<section id="fieldPane" aria-label="字段对照">
  <noscript>请打开同一目录的 Excel 明细，或在浏览器启用脚本后查看。</noscript>
  <div class="gbar">
    <label id="gridSearchBox">查找记录<input id="gridSearch" type="search" placeholder="搜索已选列" maxlength="200" autocomplete="off"></label>
    <label id="readBox">阅读量<select id="readFilter">
      <option value="">全部阅读量</option><option value="high">已确认 10万+</option>
      <option value="known">有显示值</option><option value="missing">阅读量未知</option>
    </select></label>
    <div class="gspace"></div>
    <button id="gridFields" aria-controls="gridChoices" aria-expanded="false" type="button">自选字段</button>
    <button id="gridTxt" type="button">导出 TXT</button>
    <button id="gridXlsx" class="gprimary" type="button">导出 Excel</button>
  </div>
  <div id="gridChoices" hidden>
    <div class="shortcuts">
      <button id="gridTrio" type="button">标题＋编辑＋阅读量</button>
      <button id="gridAll" type="button">全选</button><button id="gridNone" type="button">清空</button>
      <span>仅勾选的列会写入新文件</span>
    </div>
    <div id="gridChecks"></div>
  </div>
  <div class="gmeta"><span id="gridTotal" aria-live="polite"></span><span id="gridHint">点列名排序，导出包含全部匹配页</span></div>
  <div class="gframe" tabindex="0" aria-label="对照明细"><table id="gridTable"><thead></thead><tbody></tbody></table>
    <p id="gridEmpty" hidden></p></div>
  <nav id="gridPager" aria-label="明细翻页"><button id="gridBack">上一页</button><span id="gridPage"></span><button id="gridNext">下一页</button></nav>
  <p id="gridStatus" role="status"></p>
</section>
"""

PAGE_CSS="""
*{box-sizing:border-box}
:root{color-scheme:light;--rule:#d8e3de;--muted:#506961;--ink:#183c36;--accent:#096b55}
body{background:#f5f7f4;margin:0;color:var(--ink);font:15px/1.6 "Microsoft YaHei UI","PingFang SC",sans-serif}
header{display:flex;align-items:center;gap:20px;background:#103c34;color:white;padding:15px max(4vw,calc((100vw - 1440px)/2))}
header strong{font-size:19px}header span{border-left:1px solid #73918a;padding-left:20px}
main{width:92%;max-width:1440px;margin:auto;padding:28px 0}
.pagehead{display:flex;gap:18px;align-items:baseline;flex-wrap:wrap}
h1,p{margin:0}h1{font-size:29px}.pagehead p,.scope{color:var(--muted);font-size:14px}
.scope{margin:6px 0 18px}.partial{color:#7d5010;background:#fff2da;border-left:3px solid #bd8030;padding:8px 14px;margin:12px 0}
[hidden]{display:none!important}
:focus-visible{outline:3px solid #99681b;outline-offset:2px}
"""

TABLE_CSS="""
#fieldPane{font-size:14px;color:var(--ink);font-variant-numeric:tabular-nums}
#fieldPane button,#fieldPane select,#fieldPane input[type=search]{font:inherit;line-height:1.45;border:1px solid #c4d4ce;border-radius:7px;padding:8px 14px;background:white;color:#164940;min-height:39px}
#fieldPane button,#fieldPane select,#fieldPane input[type=checkbox]{cursor:pointer}
#fieldPane button:not(:disabled):hover,#fieldPane button[aria-expanded=true]{background:#e5f2ec;border-color:#82ad9f}
#fieldPane button:disabled{opacity:.5;cursor:default}
#fieldPane button.gprimary{background:#086d59;border-color:#086d59;color:white}
#fieldPane button.gprimary:hover:not(:disabled){background:#064e42}
.gbar,.gmeta,#gridPager,.shortcuts{display:flex;align-items:center;flex-wrap:wrap;gap:9px}
.gbar{border-top:1px solid var(--rule);padding-top:14px;align-items:end}
.gbar label{display:grid;gap:5px;color:var(--muted);font-size:13px;min-width:135px}
.gbar label:first-child{flex:0 1 320px}
.gbar select,.gbar input{height:39px;width:100%}
.gspace{flex:1}.gmeta{justify-content:space-between;margin:14px 0 9px;color:var(--muted);font-size:13px}
#gridTotal{font-weight:600;color:#11604e}
#gridChoices{padding:14px 17px;margin-top:13px;border:1px solid var(--rule);background:white;border-radius:9px}
.shortcuts span{margin-left:auto;font-size:13px;color:var(--muted)}
#gridChoices button,#gridPager button{font-size:13px;padding:5px 12px;min-height:32px}
#gridChecks{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px 12px;margin-top:14px}
#gridChecks label{display:flex;gap:7px;align-items:center;cursor:pointer;color:var(--ink);font-size:14px}
#gridChecks input{height:17px;width:17px;margin:0;accent-color:#086d59}
.gframe{max-height:65vh;border:1px solid var(--rule);border-radius:10px;background:white;overflow:auto}
#gridTable{border-collapse:separate;border-spacing:0;width:100%;font-size:14px;line-height:1.65}
#gridTable td,#gridTable th{padding:12px 17px;border-bottom:1px solid #e2ebe6;text-align:left;vertical-align:top;min-width:124px;white-space:pre-wrap;overflow-wrap:anywhere}
#gridTable th{position:sticky;top:0;background:#e6f0eb;color:#134d40;z-index:1;white-space:nowrap;padding:0}
#gridTable th button{width:100%;text-align:left;font-weight:650;background:transparent;border:0;padding:11px 17px;min-height:45px;border-radius:0}
#gridTable th button:focus-visible{outline-offset:-3px}
#gridTable tr:nth-child(even){background:#f8faf9}
#gridTable tr:hover{background:#edf7f2}
#gridTable td[data-col=title]{min-width:300px;font-weight:550}
#gridTable td[data-col=body]{min-width:390px}
#gridTable td[data-col=url]{min-width:220px}
#gridTable td[data-col=read]{color:#09634e;font-weight:650}
#gridTable td[data-col=published]{min-width:172px}
#gridTable td.absent,#gridTable td.absent[data-col=read]{color:#976317;font-weight:400}
#gridTable a{color:#09634e;text-underline-offset:3px}
#gridTable details{margin-top:0;font:inherit;color:inherit}
#gridTable summary{cursor:pointer;color:#116550;white-space:normal}
#gridTable details p{margin:9px 0;max-height:54vh;overflow:auto}
#gridEmpty{text-align:center;padding:50px 20px;color:var(--muted)}
#gridPager{justify-content:center;padding-top:15px;gap:18px}
#gridStatus{font-size:13px;color:var(--muted);margin:10px 0;min-height:17px}
@media(max-width:720px){
 .gbar{display:grid;grid-template-columns:1fr 1fr}.gspace{display:none}
 .gbar label:first-child{grid-column:1/-1}.gbar #gridXlsx{grid-column:1/-1}
 .gbar:has(#gridSearchBox:not([hidden])):has(#readBox:not([hidden])) #gridTxt{grid-column:1/2}
 .gbar:has(#gridSearchBox:not([hidden])):has(#readBox:not([hidden])) #gridXlsx{grid-column:2/3}
 #gridTable td,#gridTable th button{padding:10px 8px;font-size:13px}
 #gridTable td{min-width:86px}
 #gridTable td[data-col=title]{min-width:134px}
 .shortcuts span{width:100%;margin:0}
}
"""

TABLE_JS=WORKBOOK_JS+r"""
function mountTable(columns, initial, standalone) {
  const byId=id=>document.getElementById(id);
  const node=(tag,text)=>{
    const n=document.createElement(tag);
    if(text!==undefined)n.textContent=text;
    return n;
  };
  const val=(r,k)=>String(r[k] || (r.bylines && r.bylines[k==="credit_source"?"source":k]) || "未知");
  let source=[],matched=[],page=0,sortKey="",ascending=true;
  const pageSize=50,fields=new Map(),pane=byId("fieldPane"),query=byId("gridSearch"),reads=byId("readFilter");
  const pick=()=>columns.filter(([k])=>fields.get(k).checked);
  const trio=["title","editor","read"];
  byId("gridSearchBox").hidden=!standalone;
  byId("gridTrio").hidden=!trio.every(k=>columns.some(c=>c[0]===k));
  for(const [key,caption] of columns){
    const check=node("input"), label=node("label");
    check.type="checkbox";check.value=key;check.checked=initial.includes(key);
    check.addEventListener("change",refresh);
    fields.set(key,check);
    label.append(check,caption);
    byId("gridChecks").append(label);
  }
  function select(keys) {
    for(const [k,box] of fields)box.checked=keys.includes(k);
    refresh();
  }
  byId("gridTrio").onclick=()=>select(trio);
  byId("gridAll").onclick=()=>select([...fields.keys()]);
  byId("gridNone").onclick=()=>select([]);
  byId("gridFields").onclick=()=>{
    const box=byId("gridChoices");
    box.hidden=!box.hidden;
    byId("gridFields").setAttribute("aria-expanded",String(!box.hidden));
  };
  function counter(s) {
    if(s==="未知")return null;
    const n=parseFloat(s.replace(/,/g,""));
    return Number.isFinite(n)?n*(s.includes("万")?10000:1):null;
  }
  function confirmed(v) {
    const n=counter(v);
    return n!==null && (n>100000 || n===100000 && (!v.includes("万")||v.endsWith("+")));
  }
  function refresh(){
    const cols=pick(),term=query.value.trim().toLowerCase();
    const hasRead=fields.has("read");
    byId("readBox").hidden=!hasRead;
    if(!hasRead)reads.value="";
    if(!cols.some(c=>c[0]===sortKey))sortKey="";
    matched=source.filter(r=>{
      if(term&&!cols.some(([k])=>val(r,k).toLowerCase().includes(term)))return false;
      const v=val(r,"read");
      if(reads.value==="high")return confirmed(v);
      if(reads.value==="missing")return v==="未知";
      if(reads.value==="known")return v!=="未知";
      return true;
    });
    if(sortKey){
      const isNum=["read","like_num","old_like_num","chars"].includes(sortKey);
      matched.sort((a,b)=>{
        const x=val(a,sortKey),y=val(b,sortKey);
        if(x==="未知"||y==="未知")return Number(x==="未知")-Number(y==="未知");
        return (ascending?1:-1)*(isNum?counter(x)-counter(y):x.localeCompare(y,"zh-CN"));
      });
    }
    page=0;
    byId("gridStatus").textContent="";
    render();
  }
  function render(){
    const cols=pick(),enabled=!!(matched.length&&cols.length);
    const table=byId("gridTable"),head=node("tr"),body=table.tBodies[0];
    table.tHead.replaceChildren(head);body.replaceChildren();
    byId("gridTotal").textContent=matched.length+" / "+source.length+" 篇　·　已选 "+cols.length+" 列";
    byId("gridXlsx").disabled=byId("gridTxt").disabled=!enabled;
    byId("gridEmpty").hidden=enabled;table.hidden=!enabled;
    byId("gridEmpty").textContent=cols.length?"没有匹配结果，请调整筛选条件。":"请至少勾选一个字段。";
    byId("gridPager").hidden=!enabled||matched.length<=pageSize;
    byId("gridBack").disabled=!page;
    byId("gridNext").disabled=(page+1)*pageSize>=matched.length;
    byId("gridPage").textContent=(page+1)+" / "+Math.ceil(matched.length/pageSize);
    if(!enabled)return;
    for(const [key,caption] of cols){
      const th=node("th"),btn=node("button",caption+(key===sortKey?(ascending?" ↑":" ↓"):""));
      th.scope="col";
      th.setAttribute("aria-sort",key===sortKey?(ascending?"ascending":"descending"):"none");
      btn.onclick=()=>{
        ascending=sortKey===key?!ascending:!["read","like_num","chars","old_like_num","published"].includes(key);
        sortKey=key;refresh();
      };
      th.append(btn);head.append(th);
    }
    for(const r of matched.slice(page*pageSize,(page+1)*pageSize)){
      const tr=node("tr");
      for(const [key] of cols){
        const td=node("td"),text=val(r,key);
        td.dataset.col=key;
        if(text==="未知")td.className="absent";
        if(key==="url"&&text.startsWith("https://mp.weixin.qq.com/")){
          const a=node("a","查看微信原文 ↗");
          a.target="_blank";a.rel="noopener noreferrer";a.href=text;a.title=text;td.append(a);
        }else if(text.length>170){
          const details=node("details");
          details.append(node("summary",text.slice(0,96)+"…"),node("p",text));td.append(details);
        }else td.textContent=text;
        tr.append(td);
      }
      body.append(tr);
    }
    pane.querySelector(".gframe").scrollTop=0;
  }
  function download(format){
    const cols=pick();
    if(!cols.length||!matched.length)return;
    const records=matched.map(row=>cols.map(([k])=>val(row,k)));
    const status=byId("gridStatus");
    try{
      const partial=document.querySelector(".partial");
      let file;
      if(format==="xlsx"){
        file=makeWorkbook(cols,records,partial?partial.textContent:"");
      }else{
        let lines=[];
        if(partial)lines.push(partial.textContent,"");
        records.forEach(r=>{
          r.forEach((v,i)=>lines.push(cols[i][1]+"\t"+v));
          lines.push("");
        });
        file=new Blob(["\ufeff",lines.join("\r\n")],{type:"text/plain;charset=utf-8"});
      }
      const url=URL.createObjectURL(file),a=node("a");
      a.download="拾页_字段对照_"+records.length+"篇."+format;
      a.href=url;a.hidden=true;document.body.append(a);
      try{a.click();}finally{a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);}
      status.textContent="已生成 "+records.length+" 篇、"+cols.length+" 列的文件，请查看浏览器下载记录。";
    }catch(err){status.textContent="文件生成失败，请减少选中的列或缩小筛选范围后再试。";}
  }
  byId("gridXlsx").onclick=()=>download("xlsx");
  byId("gridTxt").onclick=()=>download("txt");
  byId("gridBack").onclick=()=>{if(page){page--;render();}};
  byId("gridNext").onclick=()=>{if((page+1)*pageSize<matched.length){page++;render();}};
  query.oninput=refresh;reads.onchange=refresh;
  return {update(rows){source=rows;refresh();},clear(){query.value=reads.value=sortKey="";refresh();}};
}
"""

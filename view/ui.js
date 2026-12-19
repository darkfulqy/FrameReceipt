"use strict";
const reports = JSON.parse(document.querySelector("#data").textContent);
let mode=Object.keys(reports)[0];
let evidence=reports[mode];
const $ = sel => document.querySelector(sel);
const el = (tag, text, style) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (style) node.className = style;
  return node;
};
const micros = x => (x / 1000).toFixed(3);
const titles = { A:"常速记录", B:"高速记录", C:"提交停顿", D:"缺失回执", E:"读回异常" };
const names = { A:"本机实测", B:"本机实测", C:"实测 + 人工停顿", D:"离线对照", E:"离线对照" };
const labels = {
  A:"单线程连续写入，逐帧请求完整刷盘。",
  B:"提高帧率，保持帧大小和刷盘方式相同。",
  C:"第 17 帧写入前主动等待 75 ms，实际时刻由单调时钟记录。",
  D:"从 A 的日志删去第 17 帧，检验缺行是否会被当作正常。",
  E:"将 A 的第 23 帧读回标记改为失败，验证数据完整性优先级。"
};
const action = evidence.actions;
let id = "C", phase = 1, selected = 17, item;
function metric(name, value, unit, alert=false) {
  const box = el("div", undefined, alert ? "metric alert" : "metric");
  const display = el("strong", String(value));
  if (unit) display.append(el("small", unit));
  box.append(el("span", name), display);
  return box;
}
function selectFrame(n, moveFocus=false) {
  selected = Math.min(48, Math.max(1,n));
  const x = item.rows.find(row => row.frame === selected);
  $("#focus").textContent = "第 " + selected + " 帧";
  $("#prev").disabled = selected === 1;
  $("#next").disabled = selected === 48;
  const bars = document.querySelectorAll(".bar");
  bars.forEach((bar,i) => {
    bar.setAttribute("aria-pressed", i + 1 === selected ? "true" : "false");
    bar.tabIndex = i + 1 === selected ? 0 : -1;
    bar.querySelector("span").textContent = i + 1 === selected || ((i === 0 || (i+1)%8 === 0) && Math.abs(i+1-selected)>2) ? i+1 : "";
  });
  if (moveFocus) bars[selected-1].focus({preventScroll:true});
  const measures = $("#metrics");
  if (!x) {
    $("#row-hint").textContent = "缺少回执，不能用相邻帧补值。";
    measures.replaceChildren(...["提交前等待","写入与刷盘","总用时","截止余量"].map(t=>metric(t,"—","")));
    $("#row").textContent = "序号 " + (selected-1) + " 和 " + (selected+1) + " 之间缺少记录。";
    return;
  }
  const budget = item.period;
  const lag = x.start_us-x.planned_us;
  const slack = budget-x.ready_us;
  $("#row-hint").textContent = (x.read_ok ? "读回一致" : "读回异常") +
      "  ·  " + (slack<0 ? "超过期限" : "按时完成") + "  ·  点击任意一帧可查看明细";
  measures.replaceChildren(metric("提交前等待",micros(lag),"ms",lag>budget),
      metric("写入与刷盘",micros(x.write_us),"ms"),
      metric("总用时",micros(x.ready_us),"ms",slack<0),
      metric("截止余量",micros(slack),"ms",slack<0));
  $("#row").textContent = "原始回执 / µs   计划 " + x.planned_us + "    开始 " + x.start_us +
      "    返回 " + x.finish_us + "    截止 " + (x.planned_us+budget) + "    read_ok " + x.read_ok;
}
function chart() {
  const series = el("div",undefined,"series");
  const max = Math.max(item.period, ...item.rows.map(r=>r.ready_us));
  const step = Math.max(1000,Math.ceil(max/4000)*1000);
  const ceiling = step*4;
  for (let t=0;t<=4;t++) {
    const tick=el("small",String(step*t/1000)+(t===4?" ms":""),"tick");
    tick.style.bottom=t*25+"%";
    series.append(tick);
  }
  for (let frame=1;frame<=48;frame++) {
    const row=item.rows.find(r=>r.frame===frame);
    const bar=el("button",undefined,"bar");
    bar.setAttribute("aria-label","第 "+frame+" 帧"+(row?"，"+micros(row.ready_us)+" 毫秒":"，无记录"));
    bar.title=bar.getAttribute("aria-label");
    if (row) {
      const lag=row.start_us-row.planned_us;
      const a=el("i"),b=el("i");
      a.style.height=100*lag/ceiling+"%";
      b.style.height=100*row.write_us/ceiling+"%";
      bar.append(a,b);
      if (row.ready_us>item.period) bar.classList.add("late");
      if (lag>item.period) bar.classList.add("wait");
      if (!row.read_ok) bar.classList.add("bad");
    } else bar.classList.add("gap");
    bar.append(el("span"));
    bar.addEventListener("click",()=>selectFrame(frame));
    series.append(bar);
  }
  const line=el("div",undefined,"deadline");
  line.style.bottom=100*item.period/ceiling+"%";
  line.append(el("em","期限 "+item.period/1000+" ms"));
  series.append(line);
  $("#plot").replaceChildren(series);
  selectFrame(selected);
}
function showStats() {
  const s=item.stats, c=item.check;
  $("#skill-stats").replaceChildren(metric("有效行数", s.count, "/ 48",s.count!==48),
    metric("平均总用时",(s.mean/1000).toFixed(3),"ms"),
    metric("最大总用时",micros(s.max),"ms"),
    metric("观察到的超期帧",c.late.length,"帧",c.late.length>0));
  const msg = s.iqr_count ? "离群用时样本为 "+s.iqr_samples.map(micros).join("、")+" ms。":"未检出用时离群点。";
  $("#iqr-info").replaceChildren(el("strong",s.iqr_count+" 个统计离群点"),
    el("p",msg+" 四分位区间为 "+micros(s.q1)+" 至 "+micros(s.q3)+" ms。离群只表示和这组数据中的其他帧相差较大。"));
  const desc = c.missing.length ? "缺少第 "+c.frame+" 帧，已记录的行不能代表全部帧。" :
    c.read_errors.length ? "第 "+c.frame+" 帧校验异常，需先检查数据完整性。" :
    c.late.length ? "第 "+c.late[0]+" 帧首次超过期限。一次超期可能挤占后续帧的写入时间。" :
    "每一帧都在预算内完成，读回校验均通过。";
  $("#deadline-info").replaceChildren(el("strong","每帧 "+item.period/1000+" ms"),el("p",desc));
  $("#skill-source").textContent = "global/csv-data-analyzer  ·  20260819.151555  ·  ready_us  ·  1.5 × IQR   /   统计时保留输入行，不插值";
}
function showModel() {
  const c=item.check;
  const lines=["预算 "+item.period+" µs  ·  记录 "+item.rows.length+" / 48"];
  if (item.shown.channels) {
    for (const [label,group] of Object.entries(item.shown.channels)){
      lines.push(label + "  " + group.count + " 帧" + (group.first ? "  ·  首帧 #"+group.first.frame+" ("+group.first.ready_us+" µs)" : ""));
    }
    const missing = item.shown.unobserved_frame_ids;
    if(missing.length) lines.push("缺少回执  #"+missing.join(", "));
    $("#input-note").textContent="输入包括各通道的首条原始回执与技能统计，未提供动作标签。";
  } else if (item.shown.receipts) {
    lines.push("帧号    提交延迟    总用时    读回");
    for(const r of item.rows.filter(x=>Math.abs(x.frame-c.frame)<=1)){
      lines.push([r.frame,r.start_us-r.planned_us,r.ready_us,r.read_ok]
        .map((v,i)=>String(v).padStart([3,10,9,8][i])).join(""));
    }
    $("#input-note").textContent="输入包括全组逐帧表和统计摘要。这里展示核验帧附近的回执。";
  } else {
    const spans=item.shown.spans || item.shown.observations;
    lines.push(...spans.map(x=>typeof x==="string"?x.split(" | ").slice(0,2).join(" · "):"帧号 "+x.start+"–"+x.end+" · "+x.observation));
    $("#input-note").textContent="按实测状态分段。各段包括首帧和峰值帧的信息。";
  }
  $("#packet").textContent=lines.join("\n");
  $("#raw").textContent = item.raw || "尚未运行本地模型。现有回执可以独立查验。";
  $("#timing").textContent = item.result ? "单次请求 "+(item.result.latency_ms/1000).toFixed(2)+" s  ·  "+item.result.usage.completion_tokens+" 个生成 token" : "未推理";
  $("#runtime").textContent=evidence.runtime ? "Spark-X2.6-4B  ·  Q4_K_M  ·  "+evidence.runtime.version+
    "  ·  仅本机回环  ·  "+evidence.runtime.revision.slice(0,10) : "等待模型推理";
}
function showChecks() {
  const c=item.check, r=item.result, ans=item.parsed;
  const ok=r && r.verified;
  const x=item.rows.find(q=>q.frame===c.frame);
  const badge=$("#outcome");
  badge.className="outcome"+(!ok || c.action!=="SAMPLE_OK" ? " alert":"");
  badge.replaceChildren(el("h2", ok ? action[c.action] : r?"需要人工复核":"仅完成回执核对"),
    el("p", (ok?"三项与回执相符。":r?"模型结论与原始记录不一致，不予自动采信。":"尚无模型输出。")+
      " 独立检查指向第 "+c.frame+" 帧。"));
  const cells=[];
  for (const [k,label] of [["action","下一步"],["frame","关键帧"],["ready_us","总用时（µs）"]]) {
    const value=v=>v===null?"无回执":v===undefined?"—":k==="action"?(action[v]||"未知"):String(v);
    const row=el("tr");
    const match=r?.match[k];
    row.append(el("td",label),el("td",value(ans?.[k])),el("td",value(c[k])),
      el("td",r?(match?"一致":"需复核"):"待核验",match?"":"miss"));
    cells.push(row);
  }
  $("#checks").replaceChildren(...cells);
  const note={
    SAMPLE_OK:"这是本组回执中返回最晚的一帧，仍在期限内。请按实际采集时长继续做稳定性测试。",
    CHECK_START:"这一帧还没写入就已经超过期限。应先排查提交时间，不宜将整个等待时间归给存储设备。",
    REDUCE_RATE:"这一帧提交时未超期，写入及刷盘返回时已超过期限。先降频复测，再排查系统负载。",
    REPEAT:"第 "+c.frame+" 帧没有回执。需要保留完整日志再测，不能用均值补齐。",
    CHECK_DATA:"读回校验失败，即使用时满足要求也需要重新核对文件。"
  };
  $("#cause").textContent=(x?"第 "+c.frame+" 帧用时 "+micros(x.start_us-x.planned_us)+" + "+micros(x.write_us)+
    " = "+micros(x.ready_us)+" ms，预算 "+item.period/1000+" ms。":"")+note[c.action];
  const values=Object.values(evidence.cases);
  const complete=values.filter(v=>v.result);
  $("#all-results").textContent="所有组 · "+complete.filter(v=>v.result.verified).length+" / "+complete.length+
    " 组结构化字段匹配。实测 A、B、C，离线对照 D、E。解释文字需人工查看。";
}
function links(){
  const refs=[["原始 CSV","traces/"+id+".csv"],["技能输出","analysis/"+id+".skill.json"]];
  if (item.result) refs.push(["模型请求",evidence.run+"/"+id+".request.json"],["原始回复",evidence.run+"/"+id+".raw.txt"]);
  refs.push(["核验值","analysis/"+id+".check.json"]);
  $("#downloads").replaceChildren(...refs.map(([name,href])=>{
    const a=el("a",name+" ↗");a.href=evidence.base+href;a.target="_blank";a.rel="noreferrer";return a;
  }));
}
function render(){
  const route=location.hash.match(/^#([A-E])-([1-4])(?:-([a-z]+))?$/);
  mode=route && Object.hasOwn(reports, route[3]) ? route[3] : Object.keys(reports)[0];
  evidence=reports[mode];
  $("#compare").value=mode;
  $("#manifest").href=evidence.base+"traces/capture.json";
  id=route?route[1]:"C";phase=route?Number(route[2]):1;
  item=evidence.cases[id];selected=item.check.frame;
  document.querySelectorAll("#cases button").forEach(b=>b.setAttribute("aria-current",String(b.dataset.id===id)));
  document.querySelectorAll(".phase button").forEach(b=>b.setAttribute("aria-current",Number(b.dataset.phase)===phase?"step":"false"));
  document.querySelectorAll(".stage").forEach(p=>p.hidden=p.id!=="panel"+phase);
  $("#source").replaceChildren(el("b",names[id], id==="D"||id==="E"?"replay":""), el("span",labels[id]));
  $("#advance").textContent=["查看技能统计 →","查看模型判断 →","独立核对 →","返回逐帧回执 ↥"][phase-1];
  $("#machine").textContent=evidence.machine;
  $("#load-note").textContent=evidence.note;
  $("#footer").textContent=evidence.label+" · "+evidence.captured+"  ·  本地证据回放  ·  "+id;
  chart();showStats();showModel();showChecks();links();
  document.title="帧回执 · "+titles[id];
}
const address=(k,p,m=mode)=>k+"-"+p+"-"+m;
for (const [value,report] of Object.entries(reports)){
  const opt=el("option",report.label);
  opt.value=value;
  $("#compare").append(opt);
}
$("#compare").hidden=Object.keys(reports).length<2;
$("#compare").onchange=e=>location.hash=address(id,phase,e.target.value);
for (const k of Object.keys(titles)) {
  const btn=el("button");btn.dataset.id=k;
  btn.append(el("b",k),el("strong",titles[k]),el("small",evidence.cases[k].fps+" 帧/秒 · "+(k==="D"||k==="E"?"回放":"实测")));
  btn.onclick=()=>location.hash=address(k,phase);
  $("#cases").append(btn);
}
document.querySelectorAll(".phase button").forEach(b=>b.onclick=()=>location.hash=address(id,b.dataset.phase));
$("#advance").onclick=()=>location.hash=address(id,phase%4+1);
$("#prev").onclick=()=>selectFrame(selected-1);
$("#next").onclick=()=>selectFrame(selected+1);
$("#about").onclick=()=>$("#method").showModal();
$("#close").onclick=()=>$("#method").close();
document.addEventListener("keydown",e=>{
  if($("#method").open||phase!==1||e.metaKey||e.ctrlKey||e.altKey)return;
  if(["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();selectFrame(selected+(e.key==="ArrowLeft"?-1:1),true);}
});
window.addEventListener("hashchange",render);render();

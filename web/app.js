import {state, $, esc, icon, api, overlay, close, toast, btn, link, mod, modules, pill, num, cleanDate, display, empty, actionAttrs} from "./core.js";

import {
  chartSection, cleanValue, dashboard, handoverSections, inbox, loadCharts,
  mountHomePreviews, pagination, reportLink, retryPreview, schedule, table, visibleRecordFields
} from "./workbench.js";
import { analysisFilters, analysisSection, loadAnalysis, selectRank } from "./analytics.js";
import { boundaryField, mountBoundary } from "./boundary.js";

const root = $("#root");
const mobile = matchMedia("(max-width: 820px)");
const roleName = () => state.boot?.user?.role_label || "";
let panel = null, expanded = "", currentReport = "", modalVersion = 0;
let activeForm = null;
let publicData = null;
let scheduleTab = "queue", chartDays = 30, inboxFilter = "all";
let stopHomePreviews, activeChart;

const groups = {
  资源与古树: "contact-round", 养护与工单: "clipboard-list", 病虫害防治: "activity",
  灌溉与设施: "route", 公众与认养: "hand-heart", 系统管理: "folder",
};
const groupTones = {
  资源与古树: "sage", 养护与工单: "sky", 病虫害防治: "lilac",
  灌溉与设施: "rose", 公众与认养: "gold", 系统管理: "peach",
};
const recordTones = ["sage", "sky", "gold", "rose", "peach", "lilac"];
const pageLabels = { home: "今日工作台", notifications: "通知中心", handover: "值班交接",
  reports: "运营分析", public: "绿地与认养公示" };
const canHandover = () => state.boot?.user && state.boot.user.role !== "public";
const routeParams = () => new URLSearchParams(location.hash.split("?")[1] || "");
const readRoute = () => {
  try { return decodeURIComponent(location.hash.split("?")[0].replace(/^#\/?/, "")) || "home"; }
  catch { return "home"; }
};

function railButton(label,symbol,attributes) {
  return `<button type="button" class="section-tool" aria-label="${label}" title="${label}" ${attributes}>${icon(symbol)}<span>${label}</span></button>`;
}

function shell() {
  document.body.classList.add("workspace-mode");
  const user = state.boot?.user;
  root.innerHTML = `<div class="shell">
    <aside id="sidebar" class="sidebar" aria-label="工作台导航">
      <button type="button" class="mobile-close iconbtn" data-menu aria-label="关闭导航">${icon("x")}</button>
      <div class="section-rail">
        <a class="rail-logo" href="/" aria-label="青荫首页"><img src="/assets/mark.svg" alt="" width="34" height="34"></a>
        <div class="section-buttons" id="section-buttons"></div>
        <div class="rail-utilities">
          ${railButton("大字","text",`data-large aria-pressed="${document.documentElement.classList.contains("large")}"`)}
          ${user ? railButton("账号","user-round","data-account aria-haspopup='dialog'") : ""}
        </div>
      </div>
      <div id="sidebar-panel" class="sidebar-panel" hidden><div class="sidebar-brand">青荫</div><div class="side-links"><div id="nav"></div></div></div>
    </aside>
    <button class="scrim" aria-label="关闭导航" tabindex="-1" data-menu></button>
    <div class="workspace"><header class="topbar"><div class="crumb">
      <button type="button" class="menu-button iconbtn" aria-label="展开导航" aria-controls="sidebar" aria-expanded="false" data-menu>${icon("panel-left",19)}</button>
      <nav id="crumb" class="crumb-trail" aria-label="页面路径"></nav></div>
      <div class="header-tools">
        ${mod("notices") ? `<a class="iconbtn alert-button" href="${link("notifications")}" aria-label="通知中心" title="通知中心">${icon("bell",19)}<span data-unread aria-hidden="true"></span></a>`
          : !user ? `<button type="button" class="iconbtn alert-button" data-login aria-label="登录后查看通知" title="登录后查看通知">${icon("bell",19)}</button>` : ""}
        ${user ? '<button type="button" class="btn login-trigger" data-account aria-haspopup="dialog">已登录</button>' : '<button type="button" class="btn primary login-trigger" data-login aria-haspopup="dialog">登录</button>'}
      </div></header><main id="main" tabindex="-1"></main>
    </div></div>`;
  updateNav();
}

function navLink(key,label,symbol="chevron-right") {
  const active = key === state.route;
  return `<a class="nav-item${active?" active":""}" href="${link(key)}" ${active?'aria-current="page"':""}>${icon(symbol,16)}<span>${esc(label)}</span></a>`;
}

function updateNav() {
  const user = state.boot?.user;
  $(".shell").classList.toggle("sidebar-expanded",Boolean(panel));
  $("#sidebar-panel").hidden = !panel;
  const home = `<a class="rail-home section-tool" href="#/home" ${state.route==="home"?'aria-current="page"':""}>${icon("house",18)}<span>主页</span></a>`;
  $("#section-buttons").innerHTML = home + railButton("功能","layout-dashboard",`data-nav="work" aria-expanded="${panel==="work"}"`) +
    (user ? railButton("台账","folder",`data-nav="records" aria-expanded="${panel==="records"}"`) : "");
  if (!panel) { $("#nav").innerHTML = ""; return; }
  if (panel === "work") {
    $("#nav").innerHTML = `<nav aria-label="功能"><div class="nav-label">工作空间</div>
      ${mod("notices") ? navLink("notifications","通知中心","bell") : ""}
      ${canHandover() ? navLink("handover","值班交接","notebook-tabs") : ""}
      ${user ? navLink("reports","运营分析","chart-no-axes-combined") : ""}
      ${navLink("public","绿地与认养公示","shield-check")}</nav>`;
    return;
  }
  $("#nav").innerHTML = `<nav aria-label="业务台账"><div class="nav-label">业务台账</div>${Object.entries(groups).map(([group,symbol]) => {
    const items = modules().filter(item => item.group === group);
    return items.length ? `<button type="button" class="nav-item nav-parent" data-group="${group}" aria-expanded="${expanded===group}">
      ${icon(symbol,16)}<span>${group}</span>${icon("chevron-right",14)}</button>
      <div class="subnav" ${expanded===group?"":"hidden"}>${items.map(item => navLink(item.id,item.label)).join("")}</div>` : "";
  }).join("")}</nav>`;
}

function drawer(open) {
  $(".shell")?.classList.toggle("menu-open",open);
  $(".menu-button")?.setAttribute("aria-expanded",String(open));
  if ($(".workspace")) $(".workspace").inert = open;
}

function heading(label,actions="") {
  return `<header class="page-heading module-heading"><h1>${esc(label)}</h1><div class="actions">${actions}</div></header>`;
}
function reportTabs(active) {
  return `<nav class="analysis-tabs" aria-label="运营分析页面">${Object.entries({visual:"专题图表",workflow:"业务流程",tables:"统计视图"}).map(([key, name]) =>
    `<a href="${link("reports")}${key === "visual" ? "" : "?section="+key}"
      ${active === key ? 'aria-current="page"' : ""}>${name}</a>`).join("")}</nav>`;
}
function updateUnread(count) {
  const badge = $("[data-unread]");
  if (!badge) return;
  badge.textContent = count > 99 ? "99+" : (count || "");
  badge.parentElement.setAttribute("aria-label", count ? `通知中心，${count} 条未读` : "通知中心");
}

async function refreshUnread() {
  const user = state.boot?.user;
  if (!mod("notices") || !user) return;
  try {
    const data = await api("notifications/unread");
    if (state.boot.user === user) updateUnread(data.unread);
  } catch { /* The notification page handles fetch failures with its retry control. */ }
}

function changeSchedule(tab, focus = false) {
  const panel = $("[data-schedule-panel]");
  if (!panel || !state.dash) return;
  scheduleTab = tab;
  panel.innerHTML = schedule(state.dash, tab);
  if (focus) {
    panel.scrollIntoView({ block: "nearest" });
    $(`[data-schedule="${tab}"]`, panel).focus({ preventScroll: true });
  }
}

async function render() {
  const version = ++state.version;
  stopHomePreviews?.();
  stopHomePreviews = null;
  const key = readRoute();
  const orderQueue = key === "work_orders" && routeParams().get("preset") === "queue";
  const changed = state.route !== key || state.orderQueue !== orderQueue;
  if (changed) { state.query=""; state.status=""; state.searchMode="content"; state.pageNo=1; }
  state.route=key;
  state.orderQueue = orderQueue;
  const group = key.startsWith("group/") ? key.slice(6) : "";
  const parent = mod(key)?.group;
  const label = orderQueue ? "待办工单" : (mod(key)?.label || pageLabels[key] || (Object.hasOwn(groups, group) ? group : "工作台"));
  $("#crumb").innerHTML = `<a href="#/home" data-home-crumb>工作空间</a>${icon("chevron-right",13)}
    ${parent ? `<a href="${link("group/" + parent)}">${esc(parent)}</a>${icon("chevron-right",13)}` : ""}
    <strong aria-current="page">${esc(label)}</strong>`;
  document.title = label + " · 青荫";
  updateNav();
  const main = $("#main");
  if (changed||!main.firstChild) main.innerHTML = '<p class="loading">正在读取工作台内容…</p>';
  main.setAttribute("aria-busy","true");
  try {
    if (key==="public") {
      publicData = await api("public");
      if (version===state.version) showPublic();
    } else if (!state.boot.user) {
      main.innerHTML = `<section class="panel guest-workbench"><span class="guest-symbol">${icon("user-round",25)}</span>
        <h1>登录后查看工作台</h1><a class="text-link" href="#/public">查看绿地与认养公示</a></section>`;
    } else if (key==="home") {
      const data = await api("dashboard");
      if (version!==state.version) return;
      state.dash = data;
      updateUnread(data.unread);
      main.innerHTML = dashboard(data, state.boot.user, state.boot.date, scheduleTab, chartDays);
      loadAnalysis($("[data-analysis-section]", main));
      loadCharts($(".garden-chart-section", main), chartDays);
      stopHomePreviews = mountHomePreviews($(".workbench-home", main));
    } else if (key==="notifications" && mod("notices")) {
      const data = await api("notifications?" + new URLSearchParams({ filter: inboxFilter, page: state.pageNo }));
      if (version!==state.version) return;
      updateUnread(data.unread);
      main.innerHTML = heading(label, btn("刷新", "data-refresh", "refresh-cw")) + inbox(data, inboxFilter);
    } else if (key==="handover" && canHandover()) {
      const data = await api("handover");
      if (version!==state.version) return;
      main.innerHTML = heading(label, btn("刷新", "data-refresh", "refresh-cw") + btn("打印交接单", "data-print", "printer", true)) +
        `<p class="garden-handover-date">生成时间 ${esc(cleanDate(data.generated_at))} · ${esc(state.boot.user.name)} · ${esc(roleName())}</p>` +
        handoverSections(data, false);
    } else if (group && Object.hasOwn(groups, group) && modules().some(item => item.group === group)) {
      main.innerHTML = heading(label) + `<section class="panel garden-group-directory">
        ${modules().filter(item => item.group === group).map(item => navLink(item.id, item.label)).join("")}</section>`;
    } else if (key==="reports") {
      const params = routeParams();
      const requestedReport = params.get("view");
      const tab = ["workflow", "tables"].includes(params.get("section")) ? params.get("section") : requestedReport ? "tables" : "visual";
      const header = heading(label) + reportTabs(tab);
      if (tab === "visual") {
        main.innerHTML = header + analysisSection();
        loadAnalysis($("[data-analysis-section]", main));
        return;
      }
      if (tab === "workflow") {
        main.innerHTML = header + chartSection(chartDays);
        loadCharts($(".garden-chart-section", main), chartDays);
        return;
      }
      const options = await api("reports");
      if (version!==state.version) return;
      if (options.some(r => r.id===requestedReport)) currentReport = requestedReport;
      if (!options.some(r => r.id===currentReport)) currentReport = options[0]?.id;
      if (!currentReport) {
        main.innerHTML = header + empty("当前账号暂无可见统计视图");
        return;
      }
      const data=await api("reports/"+currentReport+"?page="+state.pageNo);
      if (version!==state.version) return;
      main.innerHTML = header + `<section class="panel records"><div class="filters report-controls">
        <label>统计视图 <select id="report-select">${options.map(r => `<option value="${r.id}" ${r.id===currentReport?"selected":""}>${r.label}</option>`).join("")}</select></label>
        </div>${table(data.columns,data.rows)}${pagination(data)}</section>`;
    } else if (mod(key)) {
      const args=new URLSearchParams({q:state.query,status:state.status,page:state.pageNo,mode:state.searchMode});
      if (orderQueue) args.set("preset", "queue");
      const data=await api("modules/"+key+"?"+args);
      if (version!==state.version) return;
      const showAll = orderQueue ? `<a class="btn" href="${link("work_orders")}">全部工单</a>` : "";
      const create = data.can_create ? btn("新增记录",`data-create="${key}"`,"plus",true) : "";
      const supportsSearchModes = data.supports_search_modes ?? (parent === "病虫害防治");
      const modeSelect = supportsSearchModes ? `<select name="mode" aria-label="检索方式">
        <option value="content" ${state.searchMode==="content"?"selected":""}>内容检索</option>
        <option value="id" ${state.searchMode==="id"?"selected":""}>编号检索</option></select>` : "";
      const placeholder = state.searchMode==="id" ? "输入编号，精确匹配" : "搜索名称、内容等";
      main.innerHTML = heading(orderQueue ? label : data.label,showAll+create)+
        `<section class="panel records"><form id="search-form" class="filters"><div class="filter-query">
        ${modeSelect}
        <label class="search">${icon("search",16)}<input name="q" aria-label="搜索台账" placeholder="${placeholder}" value="${esc(state.query)}"></label>
        ${data.statuses.length?`<select name="status" aria-label="状态"><option value="">全部状态</option>${data.statuses.map(s => `<option ${s===state.status?"selected":""}>${esc(s)}</option>`).join("")}</select>`:""}
        <button class="btn" type="submit">查询</button>${state.query||state.status?btn("重置","data-reset"):""}</div></form>
        ${table(data.columns,data.rows,key)}${pagination(data)}</section>`;
    } else {
      main.innerHTML = empty("当前账号无法访问该页面");
    }
  } catch(error) {
    if (version===state.version) main.innerHTML = `<section class="panel"><p class="form-error" role="alert">${esc(error.message)}</p>${btn("重试","data-refresh")}</section>`;
  } finally {
    if (version===state.version) main.removeAttribute("aria-busy");
  }
}

function showPublic(district="",longitude=null,latitude=null) {
  const sites=publicData.sites.filter(r => !district||r.district===district);
  if (longitude!==null) {
    const rad=Math.PI/180;
    for (const site of sites) {
      const a=Math.sin((site.latitude-latitude)*rad/2)**2+Math.cos(latitude*rad)*Math.cos(site.latitude*rad)*Math.sin((site.longitude-longitude)*rad/2)**2;
      site.distance=(12742*Math.asin(Math.sqrt(Math.min(1,a)))).toFixed(2);
    }
    sites.sort((a,b) => Number(a.distance)-Number(b.distance));
  }
  const siteColumns=[{key:"name",label:"绿地"},{key:"district",label:"行政区"},{key:"type",label:"类型"},{key:"area",label:"面积（㎡）"},{key:"grade",label:"等级"}];
  if (longitude!==null) siteColumns.push({key:"distance",label:"距离（km）"});
  const agreementColumns=[{key:"name",label:"认养对象"},{key:"object_type",label:"类型"},{key:"amount",label:"协议金额"},{key:"cycle",label:"履约周期"},{key:"published_at",label:"公示时间"}];
  const targetColumns=[{key:"id",label:"项目编号"},{key:"name",label:"认养对象"},{key:"object_type",label:"类型"}];
  $("#main").innerHTML = heading("绿地与认养公示")+`<section class="panel records garden-public">
  <form id="nearby-form" class="filters"><div class="filter-controls">
    <label>行政区 <select name="district"><option value="">全部辖区</option>${[...new Set(publicData.sites.map(r=>r.district))].map(r=>`<option ${r===district?"selected":""}>${esc(r)}</option>`).join("")}</select></label>
    <label>经度 <input name="longitude" type="number" min="-180" max="180" step="any" value="${longitude??""}"></label>
    <label>纬度 <input name="latitude" type="number" min="-90" max="90" step="any" value="${latitude??""}"></label>
    <button class="btn" type="submit">查询附近绿地</button></div></form>${table(siteColumns,sites)}
    </section><section class="panel records garden-public"><div class="panel-head"><h2>认养项目</h2></div>${table(targetColumns,publicData.targets||[])}</section>
    <section class="panel records garden-public"><div class="panel-head"><h2>认养协议公示</h2></div>${table(agreementColumns,publicData.agreements)}</section>`;
}

function login() {
  overlay("登录青荫",`<form id="login-form">
    <label class="field"><span>账号</span><input name="username" required autocomplete="username" maxlength="60" autofocus></label>
    <label class="field"><span>密码</span><input name="password" type="password" required autocomplete="current-password" maxlength="128"></label>
    <p class="form-error" role="alert" hidden></p><button class="btn primary" type="submit">登录工作台</button></form>`,"login-dialog");
}
function account() {
  overlay("当前账号",`<div class="profile"><i class="avatar">${icon("user-round")}</i><div><b>${esc(state.boot.user.name)}</b>
    <p>${esc(roleName())}</p></div></div><div class="form-footer">${btn("退出登录","data-logout","log-out")}</div>`,"form-dialog");
}
function field(f, emptyLabel = "请选择") {
  if (f.key === "boundary") return boundaryField(f);
  const value=esc(f.value??"");
  const required=f.required?"required":"";
  const key=esc(f.key);
  if (f.computed) {
    return `<label class="field"><span>${esc(f.label)}</span>
      <input name="${key}" type="number" step="0.01" value="${value}" readonly aria-readonly="true" placeholder="按起止时间自动计算"></label>`;
  }
  if (f.locked) {
    const choice=f.options.find(option=>String(option.value)===String(f.value));
    return `<div class="field"><span>${esc(f.label)}</span><b>${esc(choice?.label ?? f.value)}</b>
      <input type="hidden" name="${key}" value="${value}"></div>`;
  }
  let control;
  if (f.type==="select") {
    control=`<select name="${key}" ${required}><option value="">${esc(emptyLabel)}</option>${f.options.map(o=>`<option value="${esc(o.value)}" ${String(o.value)===String(f.value)?"selected":""}>${esc(o.label)}</option>`).join("")}</select>`;
  } else if (f.type==="textarea"||f.type==="json") {
    control=`<textarea name="${key}" rows="${f.type==="json"?4:3}" ${required}>${value}</textarea>`;
  } else if (f.type==="bool") {
    control=`<input name="${key}" type="checkbox" ${f.value?"checked":""}>`;
  } else if (f.type==="image") {
    control=`<input name="${key}" type="file" accept="image/png,image/jpeg,image/webp" ${required}>`;
  } else {
    const type=f.type==="int"?"number":f.type;
    control=`<input name="${key}" type="${type}" value="${value}" ${type==="number"?`step="${f.type==="int"?"1":"any"}"`:""} ${required}>`;
  }
  return `<label class="field${["textarea","json"].includes(f.type)?" wide":""}"><span>${esc(f.label)}</span>${control}</label>`;
}
const orderPlanFields = ["green_site_id", "team_id", "project"];

function syncOrderForm(form, fields) {
  const {plan_id: source, green_site_id: site, team_id: team, project} = form.elements;
  const options = Object.fromEntries(fields.map(field => [field.key, field.options]));
  const plan = options.plan_id.find(option => String(option.value) === source.value);
  if (plan) {
    site.value = plan.green_site_id;
    project.value = plan.project;
  }

  const selectedSite = options.green_site_id.find(option => String(option.value) === site.value);
  const availableTeams = selectedSite ? options.team_id.filter(option =>
    option.organization_id === selectedSite.organization_id || option.value === plan?.team_id
  ) : [];
  const selectedTeam = plan ? String(plan.team_id) : team.value;
  const placeholder = selectedSite ? (availableTeams.length ? "请选择" : "该绿地暂无可选班组") : "请先选择绿地";
  team.replaceChildren(new Option(placeholder, ""), ...availableTeams.map(option => new Option(option.label, option.value)));
  if (availableTeams.some(option => String(option.value) === selectedTeam)) team.value = selectedTeam;

  for (const key of orderPlanFields) {
    const control = form.elements[key];
    control.disabled = Boolean(plan);
    if (plan) control.setAttribute("aria-describedby", "work-order-plan-note");
    else control.removeAttribute("aria-describedby");
  }
  $("#work-order-plan-note", form).hidden = !plan;
}

async function showForm(path,method,title) {
  const version=++modalVersion;
  overlay("正在读取",'<p class="loading">正在准备表单…</p>',"form-dialog");
  try {
    const data=await api(path);
    if (version!==modalVersion||!$("#overlay").open) return;
    activeForm = {url:path.split("?")[0].replace(/\/form$/,""),method,fields:data.fields};
    const workOrder = method === "POST" && activeForm.url === "modules/work_orders";
    const fields = data.fields.map(f => field(f, workOrder && f.key === "plan_id" ? "无来源计划（临时工单）" : undefined));
    if (workOrder) fields.splice(-1, 0, '<p id="work-order-plan-note" class="field-help" hidden>以上信息来自所选计划。更换计划可更新这三项。</p>');
    overlay(data.label||title,`<form id="record-form" ${workOrder ? "data-work-order" : ""}><div class="form-grid">${fields.join("")}</div>
      ${data.fields.length ? "" : "<p>确认执行此操作？</p>"}
      <p class="form-error" role="alert" hidden></p>
      <div class="form-footer">${btn("取消","data-close")}<button class="btn primary" type="submit">确认提交</button></div></form>`,"form-dialog");
    const form = $("#record-form");
    if (workOrder) syncOrderForm(form, data.fields);
    const boundary = data.fields.find(f => f.key === "boundary");
    if (boundary) activeForm.readBoundary = mountBoundary(form, boundary.value);
    if (activeForm.url === "modules/adoption_targets" && method === "POST") {
      const type = form.elements.object_type;
      const targets = data.fields.filter(f => f.adoption_type);
      const syncTargets = () => {
        let available = false;
        for (const f of targets) {
          const control = form.elements[f.key];
          const active = f.adoption_type === type.value;
          control.closest("label").style.display = active ? "" : "none";
          control.disabled = !active;
          control.required = active;
          if (!active) control.value = "";
          if (active && f.options.length) available = true;
          if (active && !f.options.length) control.options[0].text = "没有可新增的对象，请先登记新的" + f.label + "档案，或更换类型";
        }
        form.querySelector('[type="submit"]').disabled = !available;
      };
      type.addEventListener("change", syncTargets);
      syncTargets();
    }
  } catch(error) { if(version===modalVersion&&$("#overlay").open) overlay("无法读取表单",`<p role="alert">${esc(error.message)}</p>`); }
}
function detailValue(f) {
  if (f.type === "image" && f.value) {
    return `<a class="text-link" href="${esc(f.value)}" target="_blank" rel="noopener">查看现场照片</a>`;
  }
  return esc(display(cleanValue(f.value)));
}

async function detail(key,id) {
  const version=++modalVersion;
  const terrain = key === "green_sites" || key === "ancient_trees";
  const tone = terrain ? recordTones[(Number(id) - 1) % recordTones.length] : groupTones[mod(key)?.group];
  const mode = "drawer record-detail tone-" + (tone || "sage");
  overlay("读取详情",'<p class="loading">正在读取记录…</p>',mode);
  try {
    const d=await api("modules/"+key+"/"+id);
    if (version!==modalVersion||!$("#overlay").open) return;
    const fields = visibleRecordFields(d.fields, key);
    const buttons=d.actions.map(a=>btn(a.label,`data-act="${esc(a.id)}" data-key="${key}" data-id="${id}"`,"arrow-right",true));
    for (const item of d.create_related) {
      buttons.push(btn(item.label,`data-create="${esc(item.module)}" data-source-id="${id}"`,"plus",true));
    }
    if(d.can_edit) buttons.unshift(btn("编辑",`data-edit="${key}" data-id="${id}"`));
    for (const related of d.related) buttons.push(btn(related.label, actionAttrs(related.module, related.id), "chevron-right"));
    const historyPanel = d.events.length ? `<aside class="detail-history"><h3>操作记录</h3><ol class="timeline">
      ${d.events.map(event => `<li><b>${esc(event.operation)}</b><time>${esc(cleanDate(event.created_at))}</time></li>`).join("")}
      </ol></aside>` : "";
    overlay(d.label+" · "+d.title,`
     ${buttons.length?'<div class="detail-actions">'+buttons.join("")+"</div>":""}
     <div class="detail-layout ${historyPanel ? "has-history" : ""}">
       <section><dl class="field-list">${fields.map(f=>`<div><dt>${esc(f.label)}</dt><dd>${detailValue(f)}</dd></div>`).join("")}</dl></section>
       ${historyPanel}
     </div>`,mode,"记录编号 #"+id);
  } catch(error) { if(version===modalVersion&&$("#overlay").open) overlay("无法读取记录",`<p role="alert">${esc(error.message)}</p>`); }
}

async function openChart(chart, page = 1) {
  const version = ++modalVersion;
  activeChart = chart;
  overlay("读取统计明细", '<p class="loading">正在读取记录…</p>', "drawer garden-chart-dialog");
  try {
    const args = new URLSearchParams({ ...chart.filters, category: chart.category, days: chart.days, page });
    const data = await api((chart.filters ? "analysis/" : "charts/") + chart.id + "/records?" + args);
    if (version !== modalVersion || !$("#overlay").open) return;
    overlay(data.label, `<p class="garden-chart-total">统计值 <strong>${num(data.value)}</strong> ${esc(data.unit)}</p>
      ${table(data.columns, data.rows, data.module)}${pagination(data, "data-chart-page")}`,
      "drawer garden-chart-dialog");
  } catch (error) {
    if (version === modalVersion && $("#overlay").open) overlay("无法读取统计明细", `<p role="alert">${esc(error.message)}</p>`);
  }
}

function openAnalysisChart(target, id, category) {
  const filters = analysisFilters(target.closest("[data-analysis-section]"));
  if (target.dataset.district) filters.district = target.dataset.district;
  return openChart({ id, category, days: filters.days, filters });
}

async function start() {
  state.boot=await api("bootstrap");
  panel=null; expanded=""; currentReport=""; state.pageNo=1; state.query=""; state.status=""; state.searchMode="content";
  scheduleTab = "queue"; chartDays = 30; inboxFilter = "all"; state.dash = null;
  shell();
  if (readRoute() !== "home") refreshUnread();
  await render();
}
try { document.documentElement.classList.toggle("large",localStorage.getItem("garden-large")==="1"); } catch {}

document.addEventListener("click",async event=>{
  const anchor=event.target.closest("#nav a,.rail-home,[data-home-crumb],.skip-link");
  if (anchor) {
    if (anchor.matches(".skip-link")) { event.preventDefault(); $("#main")?.focus(); return; }
    drawer(false);
    if (anchor.matches(".rail-home,[data-home-crumb]")) {
      panel = null;
      updateNav();
      if (state.route === "home") window.scrollTo(0, 0);
    }
  }
  const button=event.target.closest("button");
  if (!button||button.disabled) return;
  const data=button.dataset;
  try {
    if ("close" in data) close();
    else if ("menu" in data) { const open=!$(".shell").classList.contains("menu-open"); drawer(open); $(open?".mobile-close":".menu-button").focus(); }
    else if ("large" in data) {
      const large=document.documentElement.classList.toggle("large");
      button.setAttribute("aria-pressed",String(large));
      try { localStorage.setItem("garden-large",large?"1":"0"); } catch {}
    }
    else if (data.nav) { panel=panel===data.nav?null:data.nav; updateNav(); $(`[data-nav="${data.nav}"]`).focus(); }
    else if (data.group) { expanded=expanded===data.group?"":data.group; updateNav(); $(`[data-group="${data.group}"]`).focus(); }
    else if ("login" in data) login();
    else if ("account" in data) account();
    else if ("logout" in data) {
      button.disabled=true; await api("logout",{}); state.boot.user=null; state.version++; $("#main").replaceChildren(); close();
      history.replaceState(null,"","/workspace/");
      await start();
    } else if (data.detail) await detail(data.detail,data.id);
    else if (data.notice || data.markNotice) {
      const routeVersion = state.version;
      const user = state.boot.user;
      const notice = data.notice || data.markNotice;
      button.disabled = true;
      const result = await api("notifications/" + notice + "/read", {});
      button.disabled = false;
      if (state.boot.user !== user) return;
      updateUnread(result.unread);
      if (routeVersion !== state.version) return;
      const detailVersion = state.route === "notifications" ? state.version + 1 : state.version;
      if (state.route === "notifications") await render();
      if (state.version === detailVersion) {
        if (data.notice) await detail("notices", notice);
        else {
          toast("已标为已读");
          $(`[data-notice="${notice}"]`)?.focus();
        }
      }
    }
    else if (data.schedule) changeSchedule(data.schedule, true);
    else if (data.inboxFilter) {
      inboxFilter = data.inboxFilter; state.pageNo = 1;
      await render();
      $(`[data-inbox-filter="${inboxFilter}"]`)?.focus();
    }
    else if (data.chart) await openChart({ id: data.chart, category: data.category, days: data.days });
    else if (data.analysisChart) await openAnalysisChart(button, data.analysisChart, data.category);
    else if (data.rankView) selectRank(button);
    else if ("retryAnalysis" in data) await loadAnalysis(button.closest("[data-analysis-section]"));
    else if (data.chartPage && activeChart) await openChart(activeChart, Number(data.chartPage));
    else if ("retryCharts" in data) await loadCharts(button.closest(".garden-chart-section"), chartDays);
    else if ("retryPreview" in data) await retryPreview(button);
    else if ("print" in data) window.print();
    else if (data.create) {
      const source = data.sourceId ? "?" + new URLSearchParams({ source: data.sourceId }) : "";
      await showForm("modules/"+data.create+"/form"+source,"POST","新增 · "+mod(data.create).label);
    }
    else if (data.edit) await showForm("modules/"+data.edit+"/"+data.id+"/form","PUT","编辑 · "+mod(data.edit).label);
    else if (data.act) await showForm("modules/"+data.key+"/"+data.id+"/actions/"+data.act,"POST","确认操作");
    else if (data.page) { state.pageNo=Number(data.page); await render(); }
    else if ("reset" in data) { state.query="";state.status="";state.searchMode="content";state.pageNo=1;await render(); }
    else if ("refresh" in data) await render();
    else if ("retry" in data) await start();
  } catch(error) { button.disabled=false; toast(error.message); }
});
document.addEventListener("change",event=>{
  const mode=event.target.closest('#search-form select[name="mode"]');
  if (!mode) return;
  state.searchMode=mode.value==="id"?"id":"content";
  const input=mode.form.querySelector('input[name="q"]');
  if (input) input.placeholder=state.searchMode==="id"?"输入编号，精确匹配":"搜索名称、内容等";
});
document.addEventListener("submit",async event=>{
  const form=event.target;
  event.preventDefault();
  const values=Object.fromEntries(new FormData(form));
  if (form.id==="search-form") {
    state.query=values.q;state.status=values.status||"";
    if (values.mode) state.searchMode=values.mode==="id"?"id":"content";
    state.pageNo=1;await render();return;
  }
  if (form.id==="nearby-form") {
    if(Boolean(values.longitude)!==Boolean(values.latitude)){ toast("请同时填写经度和纬度。");return; }
    showPublic(values.district,values.longitude===""?null:Number(values.longitude),values.latitude===""?null:Number(values.latitude)); return;
  }
  const button=$("[type=submit]",form), error=$(".form-error",form);
  if (!button||button.disabled) return;
  const command=activeForm;
  const identify = form.id === "record-form" && command?.url.endsWith("/actions/identify");
  button.disabled=true; error.hidden=true;
  if (identify) button.textContent = "正在识别…";
  try {
    if (form.id==="login-form") {
      await api("login",values); close(); await start(); return;
    }
    if (form.hasAttribute("data-work-order") && values.plan_id) {
      for (const key of orderPlanFields) values[key] = form.elements[key].value;
    }
    if (command.readBoundary) {
      const boundary = command.readBoundary();
      if (!boundary) return;
      Object.assign(values, boundary);
    }
    for (const f of command.fields.filter(field=>field.type==="image")) {
      const file=values[f.key];
      if (!file?.size) {delete values[f.key]; continue;}
      const payload=new FormData();payload.append("photo",file);
      const response=await fetch("/api/photos",{method:"POST",body:payload});
      const photo=await response.json();
      if(!response.ok) throw new Error(photo.error||"照片上传失败。");
      values[f.key]=photo.path;
    }
    const result=await api(command.url,values,command.method);
    if (!form.isConnected) return;
    close(); toast(result.rework_id?`已创建返工工单 #${result.rework_id}`:result.message); await render();
  } catch(problem) { error.textContent=problem.message;error.hidden=false; }
  finally {
    button.disabled=false;
    if (identify) button.textContent = "确认提交";
  }
});
document.addEventListener("change",async event=>{
  if (event.target.matches("[data-analysis-filters] select")) {
    await loadAnalysis(event.target.closest("[data-analysis-section]"));
    return;
  }
  const orderForm = event.target.form;
  if (orderForm?.hasAttribute("data-work-order") && ["plan_id", "green_site_id"].includes(event.target.name)) {
    syncOrderForm(orderForm, activeForm.fields);
    $(".form-error", orderForm).hidden = true;
  }
  const recordForm = event.target.form;
  if (recordForm?.id === "record-form" && recordForm.elements.hours && ["started_at", "ended_at"].includes(event.target.name)) {
    const span = (new Date(recordForm.elements.ended_at.value) - new Date(recordForm.elements.started_at.value)) / 3600000;
    recordForm.elements.hours.value = Number.isFinite(span) && span > 0 ? (Math.floor(span * 100) / 100).toFixed(2) : "";
  }
  if (event.target.id === "report-select") {
    state.pageNo = 1;
    history.replaceState(null, "", reportLink(event.target.value));
    await render();
    $("#report-select")?.focus();
  }
  if (event.target.matches("[data-chart-period]")) {
    chartDays = Number(event.target.value);
    await loadCharts(event.target.closest(".garden-chart-section"), chartDays);
  }
});
$("#overlay").addEventListener("close",()=>{if(!$("#overlay").open){modalVersion++;activeForm=null;activeChart=null;$("#login-form")?.reset();}});
$("#overlay").addEventListener("click",event=>{if(event.target===$("#overlay"))close();});
window.addEventListener("hashchange",()=>{close();drawer(false);window.scrollTo(0,0);render();});
window.addEventListener("care:expired",()=>{close();state.version++;state.boot.user=null;$("#main")?.replaceChildren();start().then(()=>toast("登录已过期，请重新登录。")).catch(startError);});
window.addEventListener("pageshow",event=>{if(event.persisted) start().catch(startError);});
mobile.addEventListener("change",()=>{if(!mobile.matches)drawer(false);});
function startError(error) { root.innerHTML=`<main class="startup"><h1>青荫工作台</h1><p role="alert">${esc(error.message)}</p>${btn("重试","data-retry")}</main>`; }
start().catch(startError);
setInterval(() => {
  if (document.visibilityState === "visible") refreshUnread();
}, 45000);

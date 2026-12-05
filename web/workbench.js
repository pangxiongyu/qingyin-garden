import { $, api, btn, esc, icon, link, mod, modules, pill, cleanDate, display, prettyDate, num, empty, actionAttrs } from "./core.js";
import { analysisSection } from "./analytics.js";

const metricIcons = {
  green_sites: "landmark", work_orders: "clipboard-list", monitoring: "activity",
  facilities: "route", applications: "hand-heart", feedback: "notebook-tabs",
};
const metricTones = ["green", "blue", "amber", "rose"];

export const reportLink = (id) => link("reports") + "?" + new URLSearchParams({ view: id });
export const cleanValue = (value) =>
  typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value) ? cleanDate(value) : value;

export const visibleRecordFields = (fields, module) =>
  module === "moisture_readings" ? fields.filter(field => field.key !== "source") : fields;

export function table(columns, rows, module, preview = false) {
  if (!rows.length) return preview ? '<p class="workbench-placeholder">暂无记录</p>' : empty("暂无符合条件的记录");
  const visibleColumns = visibleRecordFields(columns, module);
  const status = preview && module && visibleColumns.find(c => c.key === "status");
  const fields = status ? [...visibleColumns.filter(c => c !== status).slice(0, 2), status]
    : preview ? visibleColumns.slice(0, 3) : visibleColumns;
  const cell = (column, row, index) => {
    const value = display(cleanValue(row[column.key]));
    if (preview && module && index === 0) {
      return `<button type="button" class="preview-record" ${actionAttrs(module, row.id)} title="${esc(value)}">${esc(value)}</button>`;
    }
    return column.key === "status" ? pill(row[column.key]) : esc(value);
  };
  const actions = module && !preview;
  return `<div class="table-scroll" tabindex="0" aria-label="数据表"><table${preview ? ' class="preview-table"' : ""}><thead><tr>
    ${fields.map(c => `<th scope="col" title="${esc(c.label)}">${esc(c.label)}</th>`).join("")}
    ${actions ? '<th scope="col" class="row-action">操作</th>' : ""}
    </tr></thead><tbody>${rows.map(row => `<tr>${fields.map((c, i) => `<td title="${esc(display(cleanValue(row[c.key])))}">${cell(c, row, i)}</td>`).join("")}
    ${actions ? `<td class="row-action"><button type="button" class="table-link" ${actionAttrs(module, row.id)}>详情 ${icon("chevron-right", 13)}</button></td>` : ""}</tr>`).join("")}</tbody></table></div>`;
}

export function pagination(data, attribute = "data-page") {
  const max = Math.max(1, Math.ceil(data.total / data.size));
  return `<div class="paginate"><span>共 ${num(data.total)} 条，${data.page} / ${max} 页</span><div>
    ${btn("上一页", `${attribute}="${data.page - 1}" ${data.page <= 1 ? "disabled" : ""}`)}
    ${btn("下一页", `${attribute}="${data.page + 1}" ${data.page >= max ? "disabled" : ""}`)}</div></div>`;
}

const textLink = (label, path) => `<a class="text-link" href="${path}">${label} ${icon("arrow-up-right", 13)}</a>`;

export function schedule(data, tab) {
  const rows = data[tab].map(r => `<button type="button" class="garden-row" ${actionAttrs("work_orders", r.id)} title="${esc(cleanDate(r.due_at))}">
    <time datetime="${esc(r.due_at)}">${esc(cleanDate(r.due_at).slice(5))}</time>
    <span><b>${esc(r.site)} · ${esc(r.project)}</b></span>${pill(r.status)}</button>`).join("");
  return `<div class="panel-head"><h2>${icon("clipboard-list", 19)}养护调度</h2>
    <div class="garden-list-tools"><div class="seg-tabs" role="group" aria-label="养护调度范围">
      <button type="button" data-schedule="today" aria-pressed="${tab === "today"}">今日安排</button>
      <button type="button" data-schedule="queue" aria-pressed="${tab === "queue"}">待办队列</button>
    </div>${textLink("全部工单", link("work_orders"))}</div></div>
    ${rows || `<p class="workbench-placeholder">${tab === "today" ? "今天暂无到期工单" : "当前暂无待办工单"}</p>`}`;
}

export function chartSection(days) {
  return `<section class="workbench-group garden-chart-section">
    <div class="workbench-heading"><h2>业务流程分析</h2><div class="garden-period">
      <span data-chart-range></span><select data-chart-period aria-label="统计时段">
        ${[7, 30, 90].map(n => `<option value="${n}" ${n === days ? "selected" : ""}>最近 ${n} 天</option>`).join("")}
      </select></div></div>
    <div data-chart-content aria-live="polite"><p class="workbench-placeholder">正在读取统计数据…</p></div>
  </section>`;
}

const chartStyles = { workflow: "sage", projects: "sage", pest: "lilac", water: "sky", feedback: "peach", adoption: "gold" };
const chartColors = { 轻: "green", 中: "amber", 重: "rose", 已办结: "green", 驳回: "rose", 通过: "green" };
export async function loadCharts(section, days) {
  const body = $("[data-chart-content]", section);
  body.dataset.loadingDays = days;
  body.setAttribute("aria-busy", "true");
  try {
    const data = await api("charts?days=" + days);
    if (!section.isConnected || body.dataset.loadingDays !== String(days)) return;
    $("[data-chart-range]", section).textContent = data.from + " 至 " + data.through;
    body.innerHTML = data.charts.length ? `<div class="garden-chart-grid">${data.charts.map(chart => {
      const max = Math.max(1, Number(chart.total), ...chart.bars.map(bar => Number(bar.value)));
      return `<article class="panel garden-chart chart-${chartStyles[chart.id]}">
        <div class="panel-head"><h3>${esc(chart.title)}</h3><span class="garden-muted">${num(chart.total)} ${esc(chart.unit)}</span></div>
        <div class="garden-chart-bars">${chart.bars.map(bar => `<button type="button" class="garden-chart-row"
          data-chart="${chart.id}" data-category="${esc(bar.id)}" data-days="${days}" ${Number(bar.value) === 0 ? "disabled" : ""}
          aria-label="${esc(chart.title)}，${esc(bar.label)}，${num(bar.value)} ${esc(chart.unit)}">
          <span>${esc(bar.label)}</span><i class="garden-bar ${chartColors[bar.label] || ""}" aria-hidden="true"><i style="width:${Number(bar.value)*100/max}%"></i></i>
          <b>${num(bar.value)}</b></button>`).join("")}</div>
      </article>`;
    }).join("")}</div>` : '<p class="workbench-placeholder">当前账号暂无可见图表</p>';
  } catch (error) {
    if (section.isConnected && body.dataset.loadingDays === String(days)) {
      body.innerHTML = `<p class="workbench-placeholder" role="alert">${esc(error.message)} ${btn("重试", "data-retry-charts")}</p>`;
    }
  } finally {
    if (body.dataset.loadingDays === String(days)) body.removeAttribute("aria-busy");
  }
}

const previewCard = (label, path, body, attrs = "") => `<article class="panel ledger-preview">
  <div class="workbench-heading"><h3>${esc(label)}</h3>${textLink("全表", path)}</div>
  <div ${attrs}>${body}</div></article>`;
const pending = '<p class="workbench-placeholder">正在读取…</p>';
const sourceCard = (item, kind) => previewCard(item.label, kind === "reports" ? reportLink(item.id) : link(item.id),
  pending, `data-preview-path="${kind}/${item.id}?size=3" ${kind === "modules" ? `data-module="${item.id}"` : ""}`);

export function handoverSections(data, preview) {
  if (!data.sections.length) return empty("当前账号暂无关联的交接事项");
  return `<div class="${preview ? "ledger-grid" : "garden-handover-grid"}">${data.sections.map(section =>
    previewCard(section.label + " · " + num(section.total), link(section.id),
      table(section.columns, section.rows, section.id, preview) +
      (!preview && section.total > section.rows.length ?
        `<p class="workbench-placeholder">列出前 ${num(section.rows.length)} 项，其余记录见原台账。</p>` : ""))).join("")}</div>`;
}

export function dashboard(data, user, date, tab, days) {
  const metrics = data.metrics.map(({id, label, n}, i) => {
    const tone = metricTones[i % metricTones.length];
    return `<a class="metric metric-${tone}" href="${link(id)}"><div class="metric-head"><i class="iconbox ${tone}">${icon(metricIcons[id], 16)}</i><span>${esc(label)}</span></div><div class="metric-value">${num(n)}</div></a>`;
  }).join("");
  const notes = data.notices.map(r => `<button type="button" class="garden-row" data-notice="${r.id}">
    <span><b>${esc(r.title)}</b><small>${esc(cleanDate(r.created_at))}</small></span>${icon("chevron-right", 14)}</button>`).join("");
  const max = Math.max(1, ...data.trend.map(r => Number(r.orders)));
  const bars = data.trend.map(r => {
    const label = `${r.day}，工单 ${r.orders}，验收 ${r.accepted}`;
    return `<div class="bar-day" aria-label="${esc(label)}" title="${esc(label)}">
    <div class="bar-pair"><i style="height:${100 * Number(r.orders) / max}%"></i><i style="height:${100 * Number(r.accepted) / max}%"></i></div>
    <small>${esc(r.day.slice(5))}</small></div>`;
  }).join("");
  return `<div class="workbench-home">
    <header class="desk-intro"><div class="desk-heading"><h1 id="hero-title">你好，${esc(user.name)}</h1><span class="desk-date">${esc(prettyDate(date))}</span></div>
    <div class="hero-actions">${mod("work_orders") ? `<a class="btn" href="${link("work_orders")}?preset=queue">查看待办 ${icon("arrow-right",16)}</a>` : ""}
      ${data.can_create_orders ? btn("新建工单", 'data-create="work_orders"', "plus", true) : ""}</div></header>
    <div class="metrics garden-metrics">${metrics}</div>
    <div class="garden-panels">
      ${mod("work_orders") ? `<section class="panel schedule" data-schedule-panel>${schedule(data, tab)}</section>` : ""}
      ${mod("notices") ? `<section class="panel alerts-panel"><div class="panel-head"><h2>${icon("bell", 19)}预警提醒</h2>${textLink("通知中心", link("notifications"))}</div>
        ${notes || '<p class="workbench-placeholder">暂无预警</p>'}</section>` : ""}
      ${mod("work_orders") ? `<section class="panel trend-panel">
        <div class="panel-head"><h2>${icon("chart-no-axes-combined", 19)}近七日工单</h2><span class="garden-muted">单位 · 单</span></div>
        <div class="legend"><i></i>工单<i></i>已验收</div>
        <div class="garden-trend-plot"><div class="garden-trend-scale" aria-hidden="true"><span>${max}</span><span>0</span></div>
          <div class="bars">${bars}</div></div></section>` : ""}
    </div>
    ${analysisSection({ home: true })}
    ${chartSection(days)}
    ${user.role !== "public" ? `<section class="workbench-group" data-handover-section><div class="workbench-heading"><h2>值班交接</h2>${textLink("查看交接单", link("handover"))}</div><div data-handover-preview>${pending}</div></section>` : ""}
    <section class="workbench-group" data-report-section><div class="workbench-heading"><h2>统计视图</h2>${textLink("运营分析", link("reports"))}</div><div class="ledger-grid" data-report-previews>${pending}</div></section>
    <section class="workbench-group"><div class="workbench-heading"><h2>业务台账</h2><span class="workbench-row-limit">每表预览 3 条</span></div>
      ${[...new Set(modules().map(item => item.group))].map(group => `<div class="garden-ledger-group"><h3>${esc(group)}</h3>
        <div class="ledger-grid">${modules().filter(item => item.group === group).map(item => sourceCard(item, "modules")).join("")}</div></div>`).join("")}
    </section>
  </div>`;
}

async function mountPreview(node) {
  node.innerHTML = pending;
  try {
    const data = await api(node.dataset.previewPath);
    if (node.isConnected) node.innerHTML = table(data.columns, data.rows, node.dataset.module, true);
  } catch (error) {
    if (node.isConnected) node.innerHTML = `<p class="workbench-placeholder" role="alert">${esc(error.message)} ${btn("重试", "data-retry-preview")}</p>`;
  }
}

export function retryPreview(button) {
  return mountPreview(button.closest("[data-preview-path]"));
}

export function mountHomePreviews(home) {
  const observer = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
    for (const entry of entries.filter(item => item.isIntersecting)) {
      observer.unobserve(entry.target);
      if (home.isConnected) load(entry.target);
    }
  }, { rootMargin: "180px 0px" }) : null;
  const observe = (node) => observer ? observer.observe(node) : load(node);
  async function load(node) {
    if (node.dataset.previewPath) return mountPreview(node);
    const reports = node.hasAttribute("data-report-previews");
    try {
      const data = await api(reports ? "reports" : "handover?preview=1");
      if (!home.isConnected) return;
      node.innerHTML = reports
        ? data.map(item => sourceCard(item, "reports")).join("") || '<p class="workbench-placeholder">当前账号暂无可见统计视图</p>'
        : handoverSections(data, true);
      node.querySelectorAll("[data-preview-path]").forEach(observe);
    } catch (error) {
      if (home.isConnected) node.innerHTML = `<p class="workbench-placeholder" role="alert">${esc(error.message)} ${btn("重试", "data-refresh")}</p>`;
    }
  }
  home.querySelectorAll("[data-preview-path],[data-report-previews],[data-handover-preview]").forEach(observe);
  return () => observer?.disconnect();
}

export function inbox(data, filter) {
  return `<section class="panel records garden-inbox">
    <div class="filters"><div class="seg-tabs" role="group" aria-label="通知筛选">
      <button type="button" data-inbox-filter="all" aria-pressed="${filter === "all"}">全部通知</button>
      <button type="button" data-inbox-filter="unread" aria-pressed="${filter === "unread"}">未读 ${num(data.unread)}</button>
    </div></div>
    ${data.rows.length ? `<ul class="garden-inbox-list">${data.rows.map(row => `<li class="garden-inbox-row">
      <button type="button" class="garden-notice-record ${row.read_at ? "is-read" : ""}" data-notice="${row.id}">
        ${icon("bell", 16)}<span><b>${esc(row.title)}</b><small>${esc(row.kind)} · ${esc(cleanDate(row.created_at))}</small></span>
        <span class="garden-read-status">${row.resolved_at ? "已补履约" : row.read_at ? "已读" : "未读"}</span></button>
      ${row.read_at || row.resolved_at ? "" : btn("标为已读", `data-mark-notice="${row.id}"`)}
    </li>`).join("")}</ul>` : empty(filter === "unread" ? "没有未读通知" : "暂无通知")}
    ${pagination(data)}</section>`;
}

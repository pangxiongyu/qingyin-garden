import { $, api, btn, esc, icon, link, num } from "./core.js";

const dateRange = [7, 30, 90];
const healthColors = ["#367553", "#52798d", "#a36327", "#9c4945"];
const warningColors = ["#9c4945", "#a36327", "#52798d"];
const facilityColors = ["#367553", "#9c4945", "#686956"];
const emptyPlot = message => `<p class="analysis-empty">${message}</p>`;
const chartCard = (title, hint, body, className = "") => `<section class="panel analysis-card ${className}">
  <header class="analysis-card-head"><h3>${title}</h3><span>${hint}</span></header>${body}</section>`;
const option = label => `<option value="${esc(label)}">${esc(label)}</option>`;
const totalOf = rows => rows.reduce((sum, row) => sum + Number(row.value), 0);
const drill = (id, category, district) => `data-analysis-chart="${id}" data-category="${esc(category)}"${district ? ` data-district="${esc(district)}"` : ""}`;

export function analysisSection({ home = false } = {}) {
  return `<section class="workbench-group analysis-section" data-analysis-section ${home ? "data-analysis-home" : ""} aria-label="专题图表">
    ${home ? `<div class="workbench-heading"><h2>专题图表</h2>
      <a class="text-link" href="${link("reports")}">运营分析 ${icon("arrow-up-right", 13)}</a></div>` : ""}
    <form class="analysis-filters" data-analysis-filters>
      <p data-analysis-range></p>
      <label>辖区 <select name="district" aria-label="分析辖区"><option value="">全部辖区</option></select></label>
      <label title="时段用于接入趋势与预警统计">时段 <select name="days" aria-label="分析时段">${dateRange.map(days =>
        `<option value="${days}" ${days === 30 ? "selected" : ""}>最近 ${days} 天</option>`).join("")}</select></label>
      <label data-analysis-source hidden>接入来源 <select name="source" aria-label="接入来源"><option value="">全部来源</option></select></label>
    </form>
    <div data-analysis-content aria-live="polite"><p class="workbench-placeholder">正在读取专题统计…</p></div>
  </section>`;
}

export function analysisFilters(section) {
  return Object.fromEntries(new FormData($("[data-analysis-filters]", section)));
}

function fillOptions(select, choices) {
  const selected = select.value;
  select.length = 1;
  select.insertAdjacentHTML("beforeend", choices.map(option).join(""));
  select.value = choices.includes(selected) ? selected : "";
}

function overview(data) {
  const tile = (label, value, unit, id, category) => `<button type="button" class="analysis-metric" ${drill(id, category)} ${Number(value) ? "" : "disabled"}>
    <span>${label}</span><strong>${num(value)}<small>${unit}</small></strong></button>`;
  const today = data.intake?.at(-1);
  const totals = data.intake?.reduce((a, r) => ({ total: a.total+r.total, verified: a.verified+r.verified }), { total: 0, verified: 0 });
  const ratio = totals?.total ? Math.round(1000*totals.verified/totals.total)/10 : null;
  return `<div class="analysis-overview" aria-label="运行指标">
    ${today ? tile("今日采集", today.total, " 条", "intake", today.date) : ""}
    ${tile("时段内未结提醒", data.open_notices, " 条", "warnings", "open")}
    ${data.facilities ? tile("故障设施", data.facilities.find(row => row.label === "故障").value, " 处", "facilities", "故障") : ""}
    ${data.open_repairs === undefined ? "" : tile("未闭环维修", data.open_repairs, " 条", "repairs", "open")}
    ${totals ? `<div class="analysis-metric" title="当前筛选范围内，已核验记录占全部接入记录的比例">
      <span>已核验占比</span><strong>${ratio === null ? "—" : `${num(ratio)}<small>%</small>`}</strong></div>` : ""}
  </div>`;
}

function intakeTrend(rows) {
  if (!rows.some(r => r.total)) return emptyPlot("当前时段与来源暂无接入记录");
  const left = 43, width = 508, top = 12, height = 132;
  const ceiling = Math.ceil(Math.max(...rows.map(r => r.total))/4)*4;
  const x = i => left + i*width/(rows.length-1);
  const y = value => top + height - height*value/ceiling;
  const line = field => rows.map((row, i) => `${x(i)},${y(row[field])}`).join(" ");
  const ticks = [...new Set([0, Math.round((rows.length-1)/3), Math.round((rows.length-1)*2/3), rows.length-1])];
  const days = rows.filter(r => r.total).reverse();
  return `<svg class="analysis-trend" viewBox="0 0 570 174" aria-hidden="true">
      ${[0, 1, 2, 3, 4].map(i => {
        const value = ceiling*i/4, position = y(value);
        return `<line x1="${left}" x2="${left+width}" y1="${position}" y2="${position}" class="analysis-gridline"/>
          <text x="${left-8}" y="${position+4}" text-anchor="end">${num(value)}</text>`;
      }).join("")}
      ${ticks.map(i => `<text x="${x(i)}" y="164" text-anchor="${i === rows.length-1 ? "end" : i === 0 ? "start" : "middle"}">${rows[i].date.slice(5)}</text>`).join("")}
      <polyline points="${line("total")}" class="analysis-line-total"/>
      <polyline points="${line("abnormal")}" class="analysis-line-abnormal"/>
      ${rows.map((row, i) => row.total ? `<circle class="analysis-plot-point" data-plot-date="${row.date}" cx="${x(i)}" cy="${y(row.total)}" r="${rows.length > 30 ? 3 : 5}"><title>${row.date} · ${num(row.total)} 条接入，${num(row.abnormal)} 条异常</title></circle>` : "").join("")}
    </svg>
    <div class="analysis-trend-footer"><div class="analysis-legend"><span><i style="--series:#367553"></i>接入总量</span><span><i style="--series:#9c4945"></i>异常量</span></div>
      <div class="analysis-day"><select data-intake-date aria-label="明细日期">${days.map(r => `<option value="${r.date}">${r.date} · ${num(r.total)} 条</option>`).join("")}</select>
        ${btn("查看当日", "data-intake-detail")}</div></div>`;
}

function distributionChart(rows, colors, id, unit, ring = false) {
  const total = totalOf(rows);
  let offset = 0;
  const slices = rows.flatMap((row, i) => {
    if (!row.value) return [];
    const start = offset;
    offset += 100*row.value/total;
    return `${colors[i]} ${start}% ${offset}%`;
  });
  const names = rows.map((row, i) => `<button type="button" ${drill(id, row.label)} ${row.value ? "" : "disabled"} style="--series:${colors[i]}">
    <i aria-hidden="true"></i><span>${esc(row.label)}</span><strong>${num(row.value)}</strong><small>${total ? Math.round(100*row.value/total) : 0}%</small></button>`).join("");
  return `<div class="analysis-distribution"><div class="analysis-disc ${ring ? "analysis-ring" : ""}" aria-hidden="true"
    style="${total ? `background:conic-gradient(${slices.join(",")})` : ""}">${ring ? `<div><strong>${num(total)}</strong><span>共 ${unit}</span></div>` : ""}</div>
    <div class="analysis-disc-list">${names}</div></div>`;
}

function rankBars(rows, id) {
  if (!rows.length) return emptyPlot("当前辖区暂无可排行的绿地记录");
  const max = Math.max(...rows.map(row => Number(row.value)), 1);
  return `<div class="analysis-rank-list">${rows.map(row => `<button type="button" ${drill(id, row.id)} title="${esc(row.name)}">
    <span>${esc(row.name)}</span><i aria-hidden="true"><i style="width:${Number(row.value)*100/max}%"></i></i><b>${num(row.value)}</b></button>`).join("")}</div>`;
}

function resourcesRank(data) {
  return `<div data-analysis-rank>${data.tree_rank ? `<div class="seg-tabs analysis-rank-tabs" aria-label="排行指标">
    <button type="button" data-rank-view="areas" aria-pressed="true">绿地面积（m²）</button>
    <button type="button" data-rank-view="tree_rank" aria-pressed="false">古树数量（株）</button></div>` : ""}
    <div data-rank-panel="areas">${rankBars(data.areas, "areas")}</div>
    ${data.tree_rank ? `<div data-rank-panel="tree_rank" hidden>${rankBars(data.tree_rank, "tree_rank")}</div>` : ""}</div>`;
}

export function selectRank(button) {
  const rank = button.closest("[data-analysis-rank]");
  for (const tab of rank.querySelectorAll("[data-rank-view]")) tab.setAttribute("aria-pressed", String(tab === button));
  for (const panel of rank.querySelectorAll("[data-rank-panel]")) panel.hidden = panel.dataset.rankPanel !== button.dataset.rankView;
}

function facilityBars(rows) {
  const max = Math.max(...rows.map(row => row.value), 1);
  return `<div class="analysis-columns">${rows.map((row, i) => `<button type="button" ${drill("facilities", row.label)} ${row.value ? "" : "disabled"}
      aria-label="${esc(row.label)}设施 ${num(row.value)} 处" style="--series:${facilityColors[i]};--fraction:${row.value/max}">
    <span class="analysis-column-track"><i aria-hidden="true"></i><b>${num(row.value)}</b></span><span>${esc(row.label)}</span></button>`).join("")}</div>`;
}

function healthByDistrict(rows) {
  if (!rows.length) return emptyPlot("当前辖区暂无古树健康记录");
  const districts = [...new Set(rows.map(row => row.district))].map(name => {
    const byStatus = rows.filter(row => row.district === name);
    return { name, total: totalOf(byStatus), values: byStatus };
  });
  const max = Math.max(...districts.map(row => row.total), 1);
  const levels = ["良好", "一般", "衰弱", "濒危"];
  return `<div class="analysis-health-districts">${districts.map(district => `<div class="analysis-health-row">
    <span>${esc(district.name)}</span><div class="analysis-stack" aria-label="${esc(district.name)}各健康状态">
      ${levels.map((level, i) => {
        const n = district.values.find(row => row.label === level)?.value;
        return n ? `<button type="button" ${drill("health", level, district.name)} style="--fraction:${100*n/max}%;--series:${healthColors[i]}"
          title="${esc(district.name)} · ${level} ${num(n)} 株" aria-label="${esc(district.name)}，${level} ${num(n)} 株">${num(n)}</button>` : "";
      }).join("")}</div><b>${num(district.total)}</b></div>`).join("")}
      <div class="analysis-legend">${levels.map((level, i) => `<span><i style="--series:${healthColors[i]}"></i>${level}</span>`).join("")}</div></div>`;
}

function renderMap(target, id, all, rows = all) {
  const heat = id === "heat_map";
  if (!rows.length) {
    target.innerHTML = emptyPlot(heat ? "当前时段暂无可定位的预警" : "当前辖区暂无可定位的绿地");
    return;
  }
  const longitudes = rows.map(r => Number(r.longitude)), latitudes = rows.map(r => Number(r.latitude));
  const west = Math.min(...longitudes), east = Math.max(...longitudes), south = Math.min(...latitudes), north = Math.max(...latitudes);
  const minRange = rows !== all ? 1e-9 : heat ? .02 : .001;
  const xRange = Math.max(east-west, minRange), yRange = Math.max(north-south, minRange);
  const clusters = [];
  for (const [i, row] of rows.entries()) {
    const x = 50 + (longitudes[i]-(west+east)/2)*88/xRange;
    const y = 50 - (latitudes[i]-(south+north)/2)*76/yRange;
    const cluster = clusters.find(group => Math.abs(group.x-x)<7 && Math.abs(group.y-y)<10);
    if (cluster) cluster.rows.push(row);
    else clusters.push({ x, y, rows: [row] });
  }
  const max = Math.max(...clusters.map(cluster => totalOf(cluster.rows)), 1);
  const heatColors = ["#e9cbad", "#d9a27d", "#bc785f", "#9c5848", "#7d4139"];
  target.innerHTML = `<div class="analysis-map" aria-label="${heat ? "预警地理分布" : "绿地坐标分布"}">
    <span class="analysis-map-north">北 · ${north.toFixed(3)}°</span>
    ${clusters.map(({x, y, rows: points}, index) => {
      const [row] = points;
      const zoom = points.length > 1;
      const value = totalOf(points);
      const color = heatColors[Math.ceil(5*value/max)-1];
      const label = zoom ? `放大查看 ${num(value)} ${heat ? "条预警" : "处绿地"}` : heat ?
        `${row.longitude.toFixed(3)}°, ${row.latitude.toFixed(3)}° · ${num(value)} 条预警` :
        `${row.name}${value > 1 ? `等 ${num(value)} 处` : ""}`;
      return `<button type="button" class="analysis-map-point ${heat ? "analysis-heat-point" : ""}"
        ${zoom ? `data-map-zoom="${index}"` : drill(id, row.id)}
        style="--x:${x}%;--y:${y}%;${heat ? `--marker:${color};--marker-ink:${value/max>.6 ? "#fff" : "#39291f"}` : ""}"
        aria-label="${esc(label)}" title="${esc(label)}">${heat || value > 1 ? num(value) : ""}</button>`;
    }).join("")}
  </div><div class="analysis-map-caption"><span>${west.toFixed(3)}° 至 ${east.toFixed(3)}° 经度 · ${heat ? "0.02° 网格，颜色越深预警越多" : "经纬度示意"}</span>
    ${rows !== all ? btn("返回全图", "data-map-reset") : ""}</div>`;
  target.onclick = event => {
    const zoom = event.target.closest("[data-map-zoom]");
    if (zoom || event.target.closest("[data-map-reset]")) {
      renderMap(target, id, all, zoom ? clusters[Number(zoom.dataset.mapZoom)].rows : all);
      $(".analysis-map-point", target)?.focus({ preventScroll: true });
    }
  };
}

function visualizations(data, showMetrics) {
  return `${showMetrics ? overview(data) : ""}<div class="analysis-grid">
    ${data.intake ? chartCard("多源数据接入趋势", "按采集日期 · 条", intakeTrend(data.intake), "analysis-wide") : ""}
    ${chartCard("预警类型分布", `${num(totalOf(data.warnings))} 条`, distributionChart(data.warnings, warningColors, "warnings", "条"))}
    ${chartCard("绿地资源排行", data.tree_rank ? "当前 · 前 10 处" : "当前 · 面积前 10 处 · m²", resourcesRank(data))}
    ${data.facilities ? chartCard("灌溉设施状态", `当前 · ${num(totalOf(data.facilities))} 处`, facilityBars(data.facilities)) : ""}
    ${data.health ? chartCard("古树健康分布", "当前 · 株", distributionChart(data.health, healthColors, "health", "株", true)) : ""}
    ${data.health_districts ? chartCard("辖区古树健康对比", "当前 · 株", healthByDistrict(data.health_districts)) : ""}
    <div class="analysis-maps">
      ${chartCard("绿地资源地图", `当前 · ${num(totalOf(data.resource_map))} 处`, '<div data-location-map="resource_map"></div>')}
      ${chartCard("预警热力图", `${num(totalOf(data.heat_map))} 条可定位`, '<div data-location-map="heat_map"></div>')}
    </div></div>`;
}

export async function loadAnalysis(section) {
  const body = $("[data-analysis-content]", section);
  const request = new URLSearchParams(analysisFilters(section)).toString();
  const version = String(Number(body.dataset.version || 0)+1);
  body.dataset.version = version;
  body.setAttribute("aria-busy", "true");
  body.innerHTML = '<p class="workbench-placeholder">正在读取专题统计…</p>';
  const current = () => section.isConnected && body.dataset.version === version;
  try {
    const data = await api("analysis?" + request);
    if (!current()) return;
    $("[data-analysis-range]", section).textContent = `${data.from} 至 ${data.through}`;
    fillOptions($("[name=district]", section), data.districts);
    $("[data-analysis-source]", section).hidden = !data.sources;
    fillOptions($("[name=source]", section), data.sources || []);
    body.innerHTML = visualizations(data, !section.hasAttribute("data-analysis-home"));
    for (const target of body.querySelectorAll("[data-location-map]")) {
      const map = target.dataset.locationMap;
      renderMap(target, map, data[map]);
    }
  } catch (error) {
    if (current()) body.innerHTML = `<p class="workbench-placeholder" role="alert">${esc(error.message)} ${btn("重试", "data-retry-analysis")}</p>`;
  } finally {
    if (current()) body.removeAttribute("aria-busy");
  }
}

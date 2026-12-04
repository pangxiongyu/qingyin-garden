export const state = {
  boot: null,
  dash: null,
  page: null,
  route: "home",
  orderQueue: false,
  version: 0,
  tab: null,
  query: "",
  status: "",
  searchMode: "content",
  pageNo: 1,
};
export const $ = (s, el = document) => el.querySelector(s);
export const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const num = (v) => Number(v ?? 0).toLocaleString("zh-CN");
export const icon = (id, size = 18) =>
  '<svg class="icon" width="' +
  size +
  '" height="' +
  size +
  '" aria-hidden="true" focusable="false"><use href="/assets/icons.svg#' +
  id +
  '"></use></svg>';
export const modules = () => state.boot?.modules ?? [];
export const mod = (id) => modules().find((m) => m.id === id);
export const link = (id) => "#/" + encodeURIComponent(id);
export const display = (v) =>
  v === null || v === undefined || v === "" ? "—" : String(v);
export function tone(value) {
  const s = String(value ?? "");
  if (/紧急|高优|超时|异常|告警|待响应|整改|退回|重度/.test(s)) return "rose";
  if (/待|未|暂停|中度/.test(s)) return "amber";
  if (/处置中|服务中|已接单|进行中|审核中/.test(s)) return "blue";
  if (
    /完成|完工|验收|确认|正常|有效|已处置|已公示|通过|已核验|已支付/.test(
      s,
    )
  )
    return "green";
  return "slate";
}
export const pill = (value) =>
  '<span class="pill ' +
  tone(value) +
  '"><i></i>' +
  esc(display(value)) +
  "</span>";
export const btn = (text, attrs = "", sym = "", primary = false) =>
  '<button type="button" class="btn ' +
  (primary ? "primary" : "") +
  '" ' +
  attrs +
  ">" +
  (sym ? icon(sym, 16) : "") +
  esc(text) +
  "</button>";
export const compactTime = (v) => {
  const s = String(v || "");
  return (s.match(/(?:^|[ T])(\d{2}:\d{2})(?::\d{2})?/) || [])[1] || s || "—";
};
export const cleanDate = (v) =>
  String(v || "")
    .replace("T", " ")
    .replace(/(\d{2}:\d{2}):\d{2}(?:\.\d+)?$/, "$1");
export function overlay(title, body, mode = "drawer", subtitle = "") {
  const dlg = $("#overlay");
  dlg.className = mode;
  dlg.innerHTML =
    '<div class="dialog-head"><div><h2 id="overlay-title">' +
    esc(title) +
    "</h2>" +
    (subtitle ? "<p>" + esc(subtitle) + "</p>" : "") +
    '</div><button type="button" class="iconbtn" data-close aria-label="关闭">' +
    icon("x") +
    '</button></div><div class="dialog-body">' +
    body +
    "</div>";
  if (!dlg.open) dlg.showModal();
  dlg.querySelector(".dialog-body").scrollTop = 0;
}
export function close() {
  const d = $("#overlay");
  if (d.open) d.close();
}
let toastTimer;
export function toast(message) {
  const e = $("#toast");
  e.textContent = message;
  e.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => e.classList.remove("shown"), 3200);
}
export async function api(url, body, method) {
  let response;
  try {
    response = await fetch("/api/" + url, {
      method: method || (body === undefined ? "GET" : "POST"),
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch {
    throw new Error("未能连接服务，请确认本地服务已启动后重试。");
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && state.boot?.user && url !== "login") {
      window.dispatchEvent(new Event("care:expired"));
    }
    const err = new Error(
      result.error?.message ||
        result.error ||
        result.message ||
        "操作未完成，请重试。",
    );
    err.status = response.status;
    throw err;
  }
  return result;
}
export const empty = (title, description = "") =>
  '<div class="empty">' +
  icon("inbox", 27) +
  "<strong>" +
  esc(title) +
  "</strong>" +
  (description ? "<span>" + esc(description) + "</span>" : "") +
  "</div>";
export function groupIcon(group) {
  return (
    {
      档案与计划: "contact-round",
      服务与派单: "clipboard-list",
      人员与排班: "calendar-days",
      健康与应急: "heart-pulse",
      补贴与监管: "wallet-cards",
    }[group] || "folder"
  );
}
export const prettyDate = (iso) => {
  const d = new Date(String(iso).slice(0, 10) + "T12:00:00");
  return isNaN(d)
    ? ""
    : new Intl.DateTimeFormat("zh-CN", {
        year: "numeric",
        month: "long",
        day: "numeric",
        weekday: "long",
      }).format(d);
};
export const actionAttrs = (module, id) =>
  'data-detail="' + esc(module) + '" data-id="' + esc(id) + '"';
export function series(d) {
  return Array.isArray(d) ? d : [];
}

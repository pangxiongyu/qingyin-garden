import { $, btn, esc } from "./core.js";

function editablePoints(value) {
  let shape;
  try {
    shape = typeof value === "string" ? JSON.parse(value) : value;
  } catch {
    return null;
  }
  if (shape?.type !== "Polygon" || !Array.isArray(shape.coordinates) || shape.coordinates.length !== 1) return null;
  const [ring] = shape.coordinates;
  if (!Array.isArray(ring) || !ring.length || !ring.every(point =>
    Array.isArray(point) && point.length === 2 && point.every(Number.isFinite)
  )) return null;
  const [first] = ring;
  return ring.length > 1 && first.every((value, i) => value === ring.at(-1)[i]) ? ring.slice(0, -1) : ring;
}

export function boundaryField(field) {
  return `<details class="boundary-editor wide" data-boundary ${field.value ? "open" : ""}>
    <summary>绿地边界 <small>选填</small></summary>
    <div class="boundary-content">
      <div data-boundary-legacy hidden>
        <p>已有边界。重新填写后可用新的边界替换。</p>
        ${btn("重新填写", "data-boundary-replace")}
      </div>
      <div data-boundary-points>
        <p id="boundary-help">沿绿地边缘依次填写至少 3 个不同的点，系统会自动连接首尾。</p>
        <div class="boundary-row boundary-columns" aria-hidden="true"><span>点</span><span>经度</span><span>纬度</span></div>
        <div class="boundary-rows" data-boundary-rows></div>
        ${btn("添加点", "data-boundary-add", "plus")}
      </div>
      ${field.value ? btn("清空边界", "data-boundary-clear") : ""}
      <p data-boundary-status aria-live="polite"></p>
      <p class="form-error" id="boundary-error" role="alert" hidden></p>
    </div>
  </details>`;
}

export function mountBoundary(form, value) {
  const editor = $("[data-boundary]", form);
  const rows = $("[data-boundary-rows]", editor);
  const add = $("[data-boundary-add]", editor);
  const error = $("#boundary-error", editor);
  const legacy = $("[data-boundary-legacy]", editor);
  const pointForm = $("[data-boundary-points]", editor);
  const status = $("[data-boundary-status]", editor);
  const points = editablePoints(value);
  let edited = false;
  let cleared = false;

  function numberRows() {
    Array.from(rows.children).forEach((row, i) => {
      const number = i + 1;
      $("span", row).textContent = number;
      $("input", row).setAttribute("aria-label", `第 ${number} 点经度`);
      $("input:last-of-type", row).setAttribute("aria-label", `第 ${number} 点纬度`);
      $("button", row).setAttribute("aria-label", `移除第 ${number} 点`);
    });
  }
  function appendPoint([longitude, latitude] = []) {
    rows.insertAdjacentHTML("beforeend", `<div class="boundary-row">
      <span aria-hidden="true"></span>
      <input type="text" inputmode="decimal" autocomplete="off" aria-describedby="boundary-help" placeholder="如 116.235" value="${esc(longitude)}">
      <input type="text" inputmode="decimal" autocomplete="off" aria-describedby="boundary-help" placeholder="如 39.858" value="${esc(latitude)}">
      <button type="button" class="btn" data-boundary-remove>移除</button>
    </div>`);
    return $("input", rows.lastElementChild);
  }
  function resetRows(initial = []) {
    rows.replaceChildren();
    for (const point of initial) appendPoint(point);
    while (rows.children.length < 3) appendPoint();
    numberRows();
  }
  function clearError() {
    error.hidden = true;
    for (const input of rows.querySelectorAll("[aria-invalid]")) {
      input.removeAttribute("aria-invalid");
      input.setAttribute("aria-describedby", "boundary-help");
    }
  }
  function showError(message, target = add) {
    editor.open = true;
    error.textContent = message;
    error.hidden = false;
    if (target.matches("input")) {
      target.setAttribute("aria-invalid", "true");
      target.setAttribute("aria-describedby", "boundary-help boundary-error");
    }
    target.focus();
  }
  function revealPoints() {
    legacy.hidden = true;
    pointForm.hidden = false;
    $("input", rows).focus();
  }

  resetRows(points || []);
  legacy.hidden = !value || Boolean(points);
  pointForm.hidden = !legacy.hidden;
  rows.addEventListener("input", () => {
    edited = true;
    status.textContent = "";
    clearError();
  });
  editor.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button === add) {
      const input = appendPoint();
      numberRows();
      input.focus();
    } else if (button.matches("[data-boundary-remove]")) {
      const row = button.closest(".boundary-row");
      const next = row.nextElementSibling || row.previousElementSibling;
      edited ||= Array.from(row.querySelectorAll("input")).some(input => input.value.trim());
      row.remove();
      numberRows();
      (next ? $("input", next) : add).focus();
      clearError();
    } else if (button.matches("[data-boundary-replace]")) {
      revealPoints();
    } else if (button.matches("[data-boundary-clear]")) {
      edited = true;
      cleared = true;
      resetRows();
      revealPoints();
      clearError();
      status.textContent = "提交后将清空原有边界。";
    }
  });

  return () => {
    if (!edited) return {};
    clearError();
    const entries = [];
    for (const [index, row] of Array.from(rows.children).entries()) {
      const inputs = Array.from(row.querySelectorAll("input"));
      const texts = inputs.map(input => input.value.normalize("NFKC").trim().replace("−", "-"));
      if (texts.every(text => text === "")) continue;
      const pair = texts.map(Number);
      const limits = [180, 90];
      for (const [i, text] of texts.entries()) {
        const label = i === 0 ? "经度" : "纬度";
        const max = limits[i];
        if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(text) || Math.abs(pair[i]) > max) {
          showError(`第 ${index + 1} 点的${label}须是 −${max} 到 ${max} 之间的数字。`, inputs[i]);
          return;
        }
      }
      entries.push({ pair, inputs, number: index + 1 });
    }
    if (!entries.length) return !value || points || cleared ? { boundary: null } : {};
    const first = entries[0];
    if (entries.length > 1 && first.pair.every((n, i) => n === entries.at(-1).pair[i])) entries.pop();
    const seen = new Set();
    for (const { pair, inputs, number } of entries) {
      const key = pair.join(",");
      if (seen.has(key)) {
        showError(`第 ${number} 点与前面的点重复，请修改或移除这一行。`, inputs[0]);
        return;
      }
      seen.add(key);
    }
    if (entries.length < 3) {
      showError("绿地边界至少需要 3 个不同的点。", Array.from(rows.querySelectorAll("input")).find(input => !input.value.trim()) || add);
      return;
    }
    return { boundary: { type: "Polygon", coordinates: [[...entries.map(entry => entry.pair), first.pair]] } };
  };
}

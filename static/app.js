// 地铁5号线运营风险监测预警平台 - 前端逻辑
// 依赖：原生 JS，无第三方库；图表使用手写 SVG

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const LEVEL = { 3: "严重", 2: "较重", 1: "一般" };
const STATE_CLASS = {
  "待派发": "st-open", "处置中": "st-doing", "待复核": "st-check", "已结案": "st-closed",
};
const state = { alarmPage: 1, alarmTotal: 0, orderPage: 1, orderTotal: 0,
                auditPage: 1, loaded: {} };

// 显示设置：真值以数据库为准（/api/settings），这里只是本页缓存与默认值
const SET = { trend_days: 14, latest_count: 8, page_size: 10, sim_interval: 30 };
const SET_DEFAULT = { trend_days: 14, latest_count: 8, page_size: 10, sim_interval: 30 };
let SET_OPTIONS = { trend_days: [7, 14, 30], latest_count: [5, 8, 15],
                    page_size: [10, 20, 50], sim_interval: [10, 30, 60] };
let SET_UNITS = { trend_days: " 天", latest_count: " 条", page_size: " 条/页", sim_interval: " 秒" };
let SET_LABELS = { trend_days: "趋势图天数", latest_count: "最新告警条数",
                   page_size: "列表每页条数", sim_interval: "模拟生成间隔" };

// 登录态：浏览公开，删改需要账号（会话存在服务端，前端只记当前用户名）
const ME = { user: null, role: null, loaded: false };

// 车站与监测点缓存（上报表单要用）
const META = { stations: [], points: [], loaded: false };

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2800);
}

async function loadMeta() {
  if (META.loaded) return META;
  const [m, p] = await Promise.all([api("/api/meta"), api("/api/points")]);
  META.stations = m.stations;
  META.points = p.points;
  META.loaded = true;
  return META;
}

// ---------------------------------------------------------------- 基础工具
async function api(url, opt) {
  const res = await fetch(url, opt);
  const text = await res.text();
  if (!res.ok) throw new Error(text || "接口错误 " + res.status);
  return JSON.parse(text);
}
async function post(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let d = {};
  try { d = await res.json(); } catch (e) { d = { error: "服务返回异常 " + res.status }; }
  if (res.status === 401 && d.need_login) openLogin(d.error);
  return d;
}
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badgeLevel = (lv) => `<span class="badge lv${lv}">${LEVEL[lv] || "-"}</span>`;
const badgeState = (st) => `<span class="badge ${STATE_CLASS[st] || ""}">${esc(st)}</span>`;
const fmtT = (t) => (t || "").slice(5, 16);

// ---------------------------------------------------------------- 显示设置
async function loadSettings() {
  const d = await api("/api/settings");
  Object.assign(SET, d.current || {});
  if (d.options) SET_OPTIONS = d.options;
  if (d.units) SET_UNITS = d.units;
  if (d.labels) SET_LABELS = d.labels;
  $("#set-readonly").textContent = d.readonly_note || "";
  renderSetSegs();
}

function renderSetSegs() {
  Object.keys(SET_OPTIONS).forEach((key) => {
    const el = $("#seg-" + key);
    if (!el) return;
    el.innerHTML = SET_OPTIONS[key].map((v) =>
      `<button type="button" class="${SET[key] === v ? "on" : ""}" data-k="${key}" data-v="${v}">${v}${SET_UNITS[key] || ""}</button>`
    ).join("");
  });
  $$(".seg button").forEach((b) =>
    b.addEventListener("click", () => saveSetting(b.dataset.k, Number(b.dataset.v))));
}

async function saveSetting(key, val) {
  if (needLogin("改设置需要登录；浏览和查询不用登录。")) return;
  if (SET[key] === val) return;
  const r = await post("/api/settings/save", { key, value: val });
  if (r.error) return alert(r.error);
  Object.assign(SET, r.current || {});
  renderSetSegs();
  toast(`${SET_LABELS[key] || key}已改为 ${val}${SET_UNITS[key] || ""}`);
  refreshAll();
}

$("#btn-settings").addEventListener("click", () => {
  renderSetSegs();
  $("#settings-modal").classList.add("show");
});
$("#set-close").addEventListener("click", () => $("#settings-modal").classList.remove("show"));
$("#settings-modal").addEventListener("click", (e) => {
  if (e.target.id === "settings-modal") $("#settings-modal").classList.remove("show");
});
$$("[data-set-close]").forEach((b) =>
  b.addEventListener("click", () => $("#settings-modal").classList.remove("show")));
$("#set-reset").addEventListener("click", async () => {
  if (needLogin()) return;
  const r = await post("/api/settings/save", { reset: true });
  if (r.error) return alert(r.error);
  Object.assign(SET, r.current || {});
  renderSetSegs();
  toast("已恢复默认：14 天 / 8 条 / 10 条一页 / 30 秒一条");
  refreshAll();
});

// ---------------------------------------------------------------- 登录与权限（浏览公开，删改要账号）
function renderAuth() {
  const box = $("#auth-box");
  const banner = $("#ro-banner");
  if (ME.user) {
    box.innerHTML = `<span class="who">${esc(ME.user)}</span>
      <button class="btn ghost sm" id="btn-chpwd">改密码</button>
      <button class="btn ghost sm" id="btn-logout">退出</button>`;
    $("#btn-chpwd").addEventListener("click", openPassword);
    $("#btn-logout").addEventListener("click", async () => {
      await post("/api/auth/logout", {});
      ME.user = null; ME.role = null;
      renderAuth();
      toast("已退出，回到只读浏览");
      refreshAll();
    });
    if (banner) banner.classList.add("hide");
  } else {
    box.innerHTML = `<span class="ro-tag">只读浏览</span><button class="btn sm" id="btn-login">登录</button>`;
    $("#btn-login").addEventListener("click", () => openLogin());
    if (banner) banner.classList.remove("hide");
  }
}

async function loadMe() {
  try {
    const d = await api("/api/me");
    ME.user = d.logged_in ? d.user : null;
    ME.role = d.role || null;
  } catch (e) { ME.user = null; }
  ME.loaded = true;
  renderAuth();
}

function openLogin(msg) {
  $("#login-err").textContent = msg || "";
  $("#login-modal").classList.add("show");
  setTimeout(() => $("#login-user").focus(), 60);
}
function closeLogin() { $("#login-modal").classList.remove("show"); }

// 写操作统一先问一句：没登录就把登录框弹出来，别让用户点半天没反应
function needLogin(msg) {
  if (ME.user) return false;
  openLogin(msg || "这一步是删改操作，需要管理员登录；浏览和查询不用登录。");
  return true;
}

async function submitLogin() {
  const username = $("#login-user").value.trim();
  const pwd = $("#login-pass").value;
  if (!username || !pwd) { $("#login-err").textContent = "账号和密码都要填"; return; }
  const r = await post("/api/auth/login", { username, password: pwd });
  if (r.error) { $("#login-err").textContent = r.error; return; }
  ME.user = r.user; ME.role = r.role;
  $("#login-pass").value = "";
  closeLogin();
  renderAuth();
  toast(`已登录：${r.user}（会话 ${r.expire_hours} 小时）`);
  refreshAll();
}

$("#login-submit").addEventListener("click", submitLogin);
$("#login-pass").addEventListener("keydown", (e) => { if (e.key === "Enter") submitLogin(); });
$("#login-user").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#login-pass").focus(); });
$("#login-close").addEventListener("click", closeLogin);
$$("[data-login-close]").forEach((b) => b.addEventListener("click", closeLogin));
$("#login-modal").addEventListener("click", (e) => { if (e.target.id === "login-modal") closeLogin(); });
$("#ro-login").addEventListener("click", () => openLogin());

function openPassword() {
  $("#pwd-err").textContent = "";
  $("#pwd-old").value = ""; $("#pwd-new").value = "";
  $("#pwd-modal").classList.add("show");
  setTimeout(() => $("#pwd-old").focus(), 60);
}
function closePassword() { $("#pwd-modal").classList.remove("show"); }

async function submitPassword() {
  const oldv = $("#pwd-old").value;
  const newv = $("#pwd-new").value;
  if (newv.length < 8) { $("#pwd-err").textContent = "新密码至少 8 位"; return; }
  const r = await post("/api/password", { old: oldv, new: newv });
  if (r.error) { $("#pwd-err").textContent = r.error; return; }
  closePassword();
  toast("密码已更新，管理员账号.txt 里的记录也同步改了");
}

$("#pwd-submit").addEventListener("click", submitPassword);
$("#pwd-close").addEventListener("click", closePassword);
$$("[data-pwd-close]").forEach((b) => b.addEventListener("click", closePassword));
$("#pwd-modal").addEventListener("click", (e) => { if (e.target.id === "pwd-modal") closePassword(); });

// ---------------------------------------------------------------- 时钟与标签
function tickClock() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  $("#clock").textContent = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
setInterval(tickClock, 1000); tickClock();

const VIEWS = ["overview", "alarms", "orders", "stats", "audit"];

$$(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$(".tab").forEach((b) => b.classList.remove("active"));
    $$(".view").forEach((v) => v.classList.remove("active"));
    btn.classList.add("active");
    $("#view-" + btn.dataset.view).classList.add("active");
    try { history.replaceState(null, "", "#" + btn.dataset.view); } catch (e) { }
    load(btn.dataset.view);
  });
});
$$("[data-jump]").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.remove("active"));
  const target = b.dataset.jump;
  const tab = $$(".tab").find((t) => t.dataset.view === target);
  if (tab) tab.click();
}));

function load(view) {
  if (view === "overview") return loadOverview();
  if (view === "alarms") return loadAlarms(1);
  if (view === "orders") return loadOrders(1);
  if (view === "stats") return loadStats();
  if (view === "audit") return loadAudit(1);
}

// ---------------------------------------------------------------- KPI
function renderKpi(k) {
  const cards = [
    { label: "今日告警", value: k.today_alarm, foot: "近 7 日累计 " + k.alarm_7d + " 条", cls: "warn" },
    { label: "未结案工单", value: k.open_order, foot: "待派发告警 " + k.wait_dispatch + " 条", cls: "" },
    { label: "超期工单", value: k.overdue_order, foot: "超处置时限未结案", cls: "danger" },
    { label: "平均处置时长", value: k.avg_close_hours, foot: "近 30 日已结案工单（小时）", cls: "good" },
    { label: "在线监测点", value: k.point_online, foot: "共 " + k.point_total + " 个，离线 " + (k.point_total - k.point_online), cls: "" },
    { label: "监测点覆盖率", value: (Math.round(k.point_online / Math.max(1, k.point_total) * 100)) + "%", foot: "线路全覆盖 · 41 站", cls: "" },
  ];
  $("#kpi-row").innerHTML = cards.map((c) => `
    <div class="kpi ${c.cls}">
      <div class="k-label">${c.label}</div>
      <div class="k-value">${c.value}</div>
      <div class="k-foot">${c.foot}</div>
    </div>`).join("");
}

// ---------------------------------------------------------------- 线路态势
function renderLineStrip(list) {
  $("#line-strip").innerHTML = list.map((s) => {
    const lv = s.open_level;
    const cls = lv === 3 ? "lv3" : lv === 2 ? "lv2" : lv === 1 ? "lv1" : "";
    return `<div class="station-node" title="${esc(s.name)}｜近7日告警 ${s.alarm_7d} 条${lv ? "｜未结案最高等级：" + LEVEL[lv] : ""}">
      <i class="dot ${cls} ${s.is_transfer ? "tr" : ""}"></i>
      <div class="s-name">${esc(s.name)}</div>
      <div class="s-cnt">${s.alarm_7d ? s.alarm_7d : "·"}</div>
    </div>`;
  }).join("");
}

// ---------------------------------------------------------------- SVG 柱状图（柱高=当日新增，深色=其中已结案）
function renderTrend(trend) {
  const W = 760, H = 350, PL = 44, PR = 16, PT = 26, PB = 36;
  const iw = W - PL - PR, ih = H - PT - PB;
  const max = Math.max(4, ...trend.map((d) => d.alarm));
  const stepX = iw / Math.max(1, trend.length);
  const bw = Math.min(30, stepX * 0.6);
  const cx = (i) => PL + stepX * (i + 0.5);
  const yv = (v) => PT + ih - (v / max) * ih;

  const grid = [0, .25, .5, .75, 1].map((p) => {
    const gy = PT + ih - p * ih;
    return `<line x1="${PL}" y1="${gy}" x2="${W - PR}" y2="${gy}" stroke="#1a2c42" stroke-width="1"/>
      <text x="${PL - 8}" y="${gy + 4}" fill="#8ba4bf" font-size="12" text-anchor="end">${Math.round(p * max)}</text>`;
  }).join("");

  const bars = trend.map((d, i) => {
    const bx = cx(i) - bw / 2;
    const hClosed = (d.closed / max) * ih;
    const hOpen = ((d.alarm - d.closed) / max) * ih;
    const baseY = PT + ih;
    return `<rect x="${bx.toFixed(1)}" y="${(baseY - hClosed).toFixed(1)}" width="${bw.toFixed(1)}" height="${hClosed.toFixed(1)}" rx="2" fill="#2ed3e0"/>
      ${hOpen > 0.4 ? `<rect x="${bx.toFixed(1)}" y="${(baseY - hClosed - hOpen).toFixed(1)}" width="${bw.toFixed(1)}" height="${hOpen.toFixed(1)}" rx="2" fill="#ffa726"/>` : ""}
      <text x="${cx(i).toFixed(1)}" y="${(yv(d.alarm) - 7).toFixed(1)}" fill="#c9dcee" font-size="11.5" text-anchor="middle">${d.alarm}</text>`;
  }).join("");

  // x 轴标签：按柱距自动定间隔，末点单独标；离末日太近的偶数标签跳过，免得两个日期叠在一起
  const labelEvery = Math.max(2, Math.ceil(40 / stepX));
  const labels = trend.map((d, i) => {
    const isLast = i === trend.length - 1;
    const gap = trend.length - 1 - i;
    const show = isLast || (i % labelEvery === 0 && gap >= labelEvery);
    return show
      ? `<text x="${cx(i).toFixed(1)}" y="${H - 12}" fill="#8ba4bf" font-size="12" text-anchor="middle">${d.date.slice(5)}</text>`
      : "";
  }).join("");

  $("#trend-chart").innerHTML = `
  <svg class="chart" viewBox="0 0 ${W} ${H}">
    ${grid}
    ${bars}
    ${labels}
    <g>
      <rect x="${W - 236}" y="6" width="10" height="10" rx="2" fill="#2ed3e0"/>
      <text x="${W - 220}" y="15" fill="#a9c4dd" font-size="12.5">已结案</text>
      <rect x="${W - 150}" y="6" width="10" height="10" rx="2" fill="#ffa726"/>
      <text x="${W - 134}" y="15" fill="#a9c4dd" font-size="12.5">在办未结案</text>
    </g>
  </svg>`;
}

// ---------------------------------------------------------------- 横向条形
function renderBars(sel, data, opt = {}) {
  const max = Math.max(1, ...data.map((d) => d.value));
  $(sel).innerHTML = data.map((d) => `
    <div class="hbar">
      <div class="row"><span>${esc(d.label)}</span><span class="v">${d.value}${opt.unit || ""}</span></div>
      <div class="track"><div class="fill ${d.cls || ""}" style="width:${(d.value / max * 100).toFixed(1)}%"></div></div>
    </div>`).join("") || `<div class="hint">暂无数据</div>`;
}

// ---------------------------------------------------------------- 总览
async function loadOverview() {
  const d = await api("/api/overview");
  renderKpi(d.kpi);
  $("#trend-h2").textContent = `近 ${d.trend_days || SET.trend_days} 日告警趋势`;
  renderLineStrip(d.station_status);
  renderTrend(d.trend);
  renderBars("#level-chart", d.level_dist.map((x) => ({ label: x.level_name + "（" + x.level + "级）", value: x.cnt, cls: "lv" + x.level })));
  renderBars("#type-chart", d.type_dist.map((x) => ({ label: x.type, value: x.cnt })));

  $("#latest-body").innerHTML = d.latest_alarms.map((a) => `
    <tr class="r${a.level}${a.status === "已结案" ? " dim" : ""}">
      <td class="mono">${fmtT(a.created_at)}</td>
      <td class="st">${esc(a.station)}</td>
      <td>${esc(a.type)}</td>
      <td class="ellipsis">${esc(a.message)}</td>
      <td>${badgeLevel(a.level)}</td>
      <td>${badgeState(a.status)}</td>
    </tr>`).join("");
}

// ---------------------------------------------------------------- 告警中心
async function loadAlarms(page) {
  state.alarmPage = page || 1;
  const p = new URLSearchParams({
    page: state.alarmPage, size: SET.page_size,
    level: $("#f-level").value, status: $("#f-status").value,
    type: $("#f-type").value, station: $("#f-station").value.trim(),
    source: $("#f-source").value,
    keyword: $("#f-keyword").value.trim(),
  });
  const d = await api("/api/alarms?" + p);
  state.alarmTotal = d.total;
  $("#alarm-total").textContent = `共 ${d.total} 条`;
  $("#alarm-body").innerHTML = d.items.map((a) => `
    <tr class="r${a.level}${a.status === "已结案" ? " dim" : ""}">
      <td class="mono">${esc(a.alarm_no)}</td>
      <td class="mono">${fmtT(a.created_at)}</td>
      <td class="st">${esc(a.station)}</td>
      <td>${esc(a.point_name)}${a.source === "manual" ? '<span class="src-tag">人工</span>' : ""}</td>
      <td>${esc(a.type)}</td>
      <td class="mono num">${a.value}${esc(a.unit)}</td>
      <td>${badgeLevel(a.level)}</td>
      <td>${badgeState(a.status)}</td>
      <td class="mono">${a.order_no ? esc(a.order_no) : "—"}</td>
      <td><button class="btn ghost sm" data-alarm="${a.id}">查看</button></td>
    </tr>`).join("") || `<tr><td colspan="10" class="hint" style="padding:24px">没有符合条件的告警</td></tr>`;
  bindDetailButtons("#alarm-body");
  renderPager("#alarm-pager", d.page, Math.ceil(d.total / d.size) || 1, (n) => loadAlarms(n));
}

$("#btn-search").addEventListener("click", () => loadAlarms(1));
$("#btn-reset").addEventListener("click", () => {
  ["f-level", "f-status", "f-type", "f-source"].forEach((id) => ($("#" + id).value = ""));
  $("#f-station").value = ""; $("#f-keyword").value = "";
  loadAlarms(1);
});
$("#f-source").addEventListener("change", () => loadAlarms(1));
$("#f-keyword").addEventListener("keydown", (e) => { if (e.key === "Enter") loadAlarms(1); });

// ---------------------------------------------------------------- 工单
async function loadOrders(page) {
  state.orderPage = page || 1;
  const p = new URLSearchParams({
    page: state.orderPage, size: SET.page_size,
    status: $("#o-status").value, dept: $("#o-dept").value,
    overdue: $("#o-overdue").checked ? "1" : "",
  });
  const d = await api("/api/orders?" + p);
  $("#order-total").textContent = `共 ${d.total} 条`;
  $("#order-body").innerHTML = d.items.map((o) => `
    <tr class="r${o.level}${o.status === "已结案" ? " dim" : ""}">
      <td class="mono">${esc(o.order_no)}</td>
      <td class="mono">${esc(o.alarm_no)}</td>
      <td>${badgeLevel(o.level)}</td>
      <td>${esc(o.dept)}</td>
      <td>${esc(o.priority)}</td>
      <td class="mono">${fmtT(o.created_at)}</td>
      <td class="mono">${fmtT(o.deadline)}</td>
      <td>${badgeState(o.status)} ${o.is_overdue ? '<span class="badge overdue">超期</span>' : ""}</td>
      <td class="mono">${o.cost_min != null ? (o.cost_min < 60 ? o.cost_min + " 分钟" : o.cost_hours + " 小时") : "—"}</td>
      <td><button class="btn ghost sm" data-alarm="${o.alarm_id}">查看</button></td>
    </tr>`).join("") || `<tr><td colspan="10" class="hint" style="padding:24px">没有符合条件的工单</td></tr>`;
  bindDetailButtons("#order-body");
  renderPager("#order-pager", d.page, Math.ceil(d.total / d.size) || 1, (n) => loadOrders(n));
}
$("#btn-order-search").addEventListener("click", () => loadOrders(1));
$("#o-status").addEventListener("change", () => loadOrders(1));
$("#o-dept").addEventListener("change", () => loadOrders(1));
$("#o-overdue").addEventListener("change", () => loadOrders(1));

// ---------------------------------------------------------------- 分页
function renderPager(sel, page, pages, onGo) {
  const el = $(sel);
  el.innerHTML = `
    <button ${page <= 1 ? "disabled" : ""} data-go="1">首页</button>
    <button ${page <= 1 ? "disabled" : ""} data-go="${page - 1}">上一页</button>
    <span class="cur">${page} / ${pages}</span>
    <button ${page >= pages ? "disabled" : ""} data-go="${page + 1}">下一页</button>
    <button ${page >= pages ? "disabled" : ""} data-go="${pages}">末页</button>`;
  $$("button", el).forEach((b) => b.addEventListener("click", () => onGo(Number(b.dataset.go))));
}

// ---------------------------------------------------------------- 详情弹层
function bindDetailButtons(sel) {
  $$("[data-alarm]", $(sel)).forEach((b) =>
    b.addEventListener("click", () => openDetail(Number(b.dataset.alarm))));
}

async function openDetail(alarmId) {
  const d = await api("/api/alarms/" + alarmId);
  const a = d.alarm, o = d.order;
  $("#modal-title").textContent = `告警详情 · ${a.alarm_no}`;
  $("#modal-body").innerHTML = `
    <div class="info-grid">
      <div><div class="k">告警时间</div><div class="v mono">${esc(a.created_at)}</div></div>
      <div><div class="k">车站</div><div class="v">${esc(a.station)}</div></div>
      <div><div class="k">监测类型</div><div class="v">${esc(a.type)}</div></div>
      <div><div class="k">监测点</div><div class="v">${esc(a.point_name)}（${esc(a.point_code)}）</div></div>
      <div><div class="k">实测值</div><div class="v mono">${a.value} ${esc(a.unit)}</div></div>
      <div><div class="k">阈值</div><div class="v mono">预警 ${a.warn_threshold} / 报警 ${a.alarm_threshold} ${esc(a.unit)}</div></div>
      <div><div class="k">告警等级</div><div class="v">${badgeLevel(a.level)}</div></div>
      <div><div class="k">告警状态</div><div class="v">${badgeState(a.status)}</div></div>
      <div><div class="k">事件来源</div><div class="v">${a.source === "manual"
        ? "人工上报（" + esc(a.reporter || "—") + "·" + esc(a.reporter_post || "—") + "）"
        : "系统监测自动告警"}</div></div>
      <div><div class="k">换乘信息</div><div class="v">${a.transfer_lines ? "可换乘 " + esc(a.transfer_lines.split(",").join("、")) + " 号线" : "—"}</div></div>
    </div>
    <div class="sec-title">告警描述</div>
    <div style="color:#a9bdd4;line-height:1.7">${esc(a.message)}</div>
    ${o ? `
      <div class="sec-title">工单信息</div>
      <div class="info-grid">
        <div><div class="k">工单编号</div><div class="v mono">${esc(o.order_no)}</div></div>
        <div><div class="k">责任部门</div><div class="v">${esc(o.dept)}</div></div>
        <div><div class="k">优先级</div><div class="v">${esc(o.priority)}</div></div>
        <div><div class="k">派单时间</div><div class="v mono">${esc(o.created_at)}</div></div>
        <div><div class="k">处置时限</div><div class="v mono">${esc(o.deadline)} ${o.is_overdue ? '<span class="badge overdue">已超期</span>' : ""}</div></div>
        <div><div class="k">处置时长</div><div class="v mono">${o.cost_min != null ? (o.cost_min < 60 ? o.cost_min + " 分钟" : o.cost_hours + " 小时") : "进行中"}</div></div>
      </div>
      <div class="sec-title">处置流转</div>
      <div class="timeline">
        ${d.logs.map((l) => `
          <div class="tl-item">
            <div class="tl-head">
              <span class="tl-act">${esc(l.action)}</span>
              <span class="tl-op">${esc(l.operator)}</span>
              <span class="tl-time">${esc(l.created_at)}</span>
            </div>
            <div class="tl-note">${esc(l.note)}</div>
          </div>`).join("")}
      </div>` : `<div class="sec-title">工单信息</div><div class="hint">该告警尚未派发工单</div>`}
  `;
  renderModalActions(a, o);
  $("#modal").classList.add("show");
}

function renderModalActions(a, o) {
  const foot = $("#modal-foot");
  if (a.status === "待派发") {
    foot.innerHTML = `
      <div class="op-form">
        <select id="op-dept">
          <option>车站值班室</option><option>工务车间</option><option>机电车间</option>
          <option>通号车间</option><option>客运部</option><option>安保部</option>
        </select>
        <div style="display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap">
          <button class="btn ghost" data-close>关闭</button>
          <button class="btn ghost" id="btn-edit-alarm">修改事件</button>
          <button class="btn ghost" id="btn-del-alarm">撤销事件</button>
          <button class="btn" id="btn-dispatch">派发工单</button>
        </div>
      </div>`;
    $("#btn-dispatch").addEventListener("click", async () => {
      if (needLogin("派单需要登录")) return;
      const r = await post(`/api/alarms/${a.id}/dispatch`, { dept: $("#op-dept").value });
      if (r.error) return alert(r.error);
      const h = a.level === 3 ? 2 : a.level === 2 ? 8 : 24;
      $("#modal").classList.remove("show");
      toast(`已派发至${$("#op-dept").value}，处置时限 ${h} 小时`);
      refreshAll();
    });
    $("#btn-edit-alarm").addEventListener("click", () => {
      if (needLogin("修改事件需要登录")) return;
      $("#modal").classList.remove("show");
      openReport(a);
    });
    $("#btn-del-alarm").addEventListener("click", async () => {
      if (needLogin("撤销事件需要登录")) return;
      if (!confirm(`确认撤销 ${a.alarm_no}？删除后不可恢复（仅限未派单事件）。`)) return;
      const r = await post(`/api/alarms/${a.id}/delete`, {});
      if (r.error) return alert(r.error);
      $("#modal").classList.remove("show");
      toast(`已撤销 ${a.alarm_no}`);
      refreshAll();
    });
  } else if (o && o.status === "处置中") {
    foot.innerHTML = `
      <div class="op-form">
        <textarea id="op-note" placeholder="填写现场处置情况，例如：已启动排水泵组，清理排水沟杂物，水位回落至预警线以下"></textarea>
        <div style="display:flex;gap:10px;justify-content:flex-end">
          <button class="btn ghost" data-close>关闭</button>
          <button class="btn" id="btn-dispose">提交处置结果</button>
        </div>
      </div>`;
    $("#btn-dispose").addEventListener("click", async () => {
      if (needLogin("提交处置结果需要登录")) return;
      const note = $("#op-note").value.trim();
      if (!note) return alert("请填写处置说明");
      const r = await post(`/api/orders/${o.id}/dispose`, { note });
      if (r.error) return alert(r.error);
      $("#modal").classList.remove("show"); refreshAll();
    });
  } else if (o && o.status === "待复核") {
    foot.innerHTML = `
      <div class="op-form">
        <input id="op-result" placeholder="复核结论（默认：复核通过，隐患消除）">
        <div style="display:flex;gap:10px;justify-content:flex-end">
          <button class="btn ghost" data-close>关闭</button>
          <button class="btn" id="btn-review">复核结案</button>
        </div>
      </div>`;
    $("#btn-review").addEventListener("click", async () => {
      if (needLogin("复核结案需要登录")) return;
      const r = await post(`/api/orders/${o.id}/review`, { result: $("#op-result").value.trim() });
      if (r.error) return alert(r.error);
      $("#modal").classList.remove("show"); refreshAll();
    });
  } else {
    foot.innerHTML = `<button class="btn ghost" data-close>关闭</button>`;
  }
  $$("[data-close]", foot).forEach((b) => b.addEventListener("click", () => $("#modal").classList.remove("show")));
}

$("#modal-close").addEventListener("click", () => $("#modal").classList.remove("show"));
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") $("#modal").classList.remove("show"); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  $("#modal").classList.remove("show");
  closeLogin();
  closePassword();
  $("#settings-modal").classList.remove("show");
});

// ---------------------------------------------------------------- 事件上报（人工录入）
const POSTS = ["站务员", "值班员", "车控室值班员", "调度员", "巡检员", "客服中心"];
let editingAlarm = null;

$("#btn-report").addEventListener("click", () => { if (needLogin("上报事件需要登录")) return; openReport(null); });

function currentPoint() {
  return META.points.find((p) => p.id === Number($("#rep-point").value)) || null;
}

function updateTip(autoLevel) {
  const p = currentPoint();
  const el = $("#rep-tip");
  if (!p) {
    el.textContent = "该车站暂无可用监测点，请换一个车站。人工上报需要落到一个具体监测点上。";
    return;
  }
  const v = parseFloat($("#rep-value").value);
  let s = `该监测点阈值：预警 ${p.warn_threshold}、报警 ${p.alarm_threshold} ${esc(p.unit)}。`
    + `规则：超报警值判「严重（3 级）」，超预警值判「较重（2 级）」，其余为「一般（1 级）」。`;
  if (!isNaN(v)) {
    const lv = v >= p.alarm_threshold ? 3 : v >= p.warn_threshold ? 2 : 1;
    s += `<br>当前 ${v} ${esc(p.unit)} → 系统建议 <b style="color:var(--lv${lv})">${LEVEL[lv]}</b>`;
    if (autoLevel) $("#rep-level").value = String(lv);
  }
  el.innerHTML = s;
}

function fillPoints(stationId, selectedId) {
  const pts = META.points.filter((p) => p.station_id === Number(stationId));
  $("#rep-point").innerHTML = pts.length
    ? pts.map((p) => `<option value="${p.id}">${esc(p.type)} · ${esc(p.name)}</option>`).join("")
    : `<option value="0">该站暂无监测点，请换一个车站</option>`;
  if (selectedId) $("#rep-point").value = String(selectedId);
  updateTip(false);
}

function closeReport() {
  $("#report-modal").classList.remove("show");
  editingAlarm = null;
}

async function openReport(prefill) {
  if (needLogin(prefill ? "修改事件需要登录" : "上报事件需要登录")) return;
  await loadMeta();
  editingAlarm = prefill || null;

  const stations = META.stations.map((s) =>
    `<option value="${s.id}">${esc(s.name)}${s.is_transfer ? "（换乘）" : ""}</option>`).join("");

  $("#rep-title").textContent = prefill
    ? `修改事件 · ${prefill.alarm_no}`
    : "事件上报 · 车控室受理登记";

  $("#rep-body").innerHTML = `
    <div class="rep-grid">
      <label>发生车站<select id="rep-station">${stations}</select></label>
      <label>监测点 / 事件类型<select id="rep-point"></select></label>
      <label>告警等级<select id="rep-level">
        <option value="1">一般（1 级）</option>
        <option value="2">较重（2 级）</option>
        <option value="3">严重（3 级）</option>
      </select></label>
      <label>实测值<input id="rep-value" type="number" step="0.1" placeholder="客流填 人/㎡，积水填 mm"></label>
      <label>发现时间<input id="rep-time" type="datetime-local"></label>
      <label>上报人<input id="rep-reporter" maxlength="20" placeholder="如：张伟"></label>
      <label>上报岗位<select id="rep-post">${POSTS.map((p) => `<option>${p}</option>`).join("")}</select></label>
      <label class="full">情况描述<textarea id="rep-msg" maxlength="200"
        placeholder="例：站台客流密度明显上升，乘客出现滞留，已向车控室报告，建议启动站厅限流"></textarea></label>
    </div>
    <div class="rep-tip" id="rep-tip"></div>`;

  $("#rep-foot").innerHTML = `
    <div style="display:flex;gap:10px;justify-content:flex-end">
      <button class="btn ghost" id="rep-cancel">取消</button>
      <button class="btn primary" id="rep-submit">${prefill ? "保存修改" : "提交上报"}</button>
    </div>`;

  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  $("#rep-time").value = prefill && prefill.created_at
    ? prefill.created_at.slice(0, 16).replace(" ", "T")
    : `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`;

  const p0 = prefill ? META.points.find((x) => x.id === prefill.point_id) : null;
  const stId = p0 ? p0.station_id : META.stations[0].id;
  $("#rep-station").value = String(stId);
  fillPoints(stId, prefill ? prefill.point_id : null);

  if (prefill) {
    $("#rep-level").value = String(prefill.level);
    $("#rep-value").value = prefill.value;
    $("#rep-reporter").value = prefill.reporter || "";
    $("#rep-post").value = prefill.reporter_post || "站务员";
    $("#rep-msg").value = prefill.message || "";
  } else {
    $("#rep-post").value = "站务员";
  }
  updateTip(false);

  $("#rep-station").addEventListener("change", () => fillPoints($("#rep-station").value, null));
  $("#rep-point").addEventListener("change", () => updateTip(false));
  $("#rep-value").addEventListener("input", () => updateTip(true));
  $("#rep-cancel").addEventListener("click", closeReport);
  $("#rep-submit").addEventListener("click", submitReport);

  $("#report-modal").classList.add("show");
  $("#rep-reporter").focus();
}

async function submitReport() {
  const body = {
    point_id: Number($("#rep-point").value),
    level: Number($("#rep-level").value),
    value: $("#rep-value").value,
    created_at: ($("#rep-time").value || "").replace("T", " "),
    reporter: $("#rep-reporter").value.trim(),
    reporter_post: $("#rep-post").value,
    message: $("#rep-msg").value.trim(),
  };
  if (!body.point_id) return alert("请选择监测点");
  if (body.value === "" || isNaN(Number(body.value))) return alert("请填写实测值");
  if (!body.reporter) return alert("请填写上报人（谁发现、谁报的）");

  const editing = editingAlarm;
  const r = editing
    ? await post(`/api/alarms/${editing.id}/update`, body)
    : await post("/api/alarms", body);
  if (r.error) return alert(r.error);

  closeReport();
  if (editing) {
    toast(`已保存 ${editing.alarm_no} 的修改`);
    refreshAll();
    return;
  }
  toast(`上报成功：${r.alarm_no} · ${r.station} ${r.type}，已进入「待派发」等待派单`);
  $$(".tab").forEach((b) => b.classList.remove("active"));
  $$(".view").forEach((v) => v.classList.remove("active"));
  $$(".tab").find((t) => t.dataset.view === "alarms").classList.add("active");
  $("#view-alarms").classList.add("active");
  loadAlarms(1);
}

$("#rep-close").addEventListener("click", closeReport);
$("#report-modal").addEventListener("click", (e) => { if (e.target.id === "report-modal") closeReport(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeReport(); });

// ---------------------------------------------------------------- 统计
async function loadStats() {
  const d = await api("/api/stats");
  renderBars("#stat-station", d.top_station.map((x) => ({ label: x.name, value: x.cnt })));
  renderBars("#stat-dept", d.dept.map((x) => ({ label: x.dept, value: x.cnt })));
  renderBars("#stat-type", d.type_dist.map((x) => ({ label: x.type, value: x.cnt })));
  renderBars("#stat-status", d.status.map((x) => ({ label: x.status, value: x.cnt })));

  $("#stat-times").innerHTML = d.close_by_level.map((x) => `
    <div class="hbar">
      <div class="row"><span>${x.level_name}告警</span><span class="v">${x.hours} 小时 / ${x.cnt} 单</span></div>
      <div class="track"><div class="fill lv${x.level}" style="width:${Math.min(100, x.hours / 20 * 100)}%"></div></div>
    </div>`).join("");

  // 超期率环形图
  const rate = d.overdue_rate, R = 55, C = 2 * Math.PI * R;
  const color = rate > 15 ? "#ff5252" : rate > 5 ? "#ffa726" : "#2fd27b";
  $("#ring-chart").innerHTML = `
    <circle cx="75" cy="75" r="${R}" fill="none" stroke="#17293d" stroke-width="12"/>
    <circle cx="75" cy="75" r="${R}" fill="none" stroke="${color}" stroke-width="12"
      stroke-dasharray="${(C * rate / 100).toFixed(1)} ${C.toFixed(1)}"
      stroke-dashoffset="0" transform="rotate(-90 75 75)" stroke-linecap="round"/>`;
  $("#overdue-num").textContent = rate + "%";
  $("#overdue-num").style.color = color;
}

// ---------------------------------------------------------------- 操作日志
async function loadAudit(page) {
  state.auditPage = page || state.auditPage || 1;
  const q = new URLSearchParams({ page: state.auditPage, size: SET.page_size });
  if ($("#a-act").value) q.set("act", $("#a-act").value);
  const kw = $("#a-kw").value.trim();
  if (kw) q.set("kw", kw);

  const d = await api("/api/audit?" + q);
  if ($("#a-act").dataset.filled !== "1" && d.acts) {
    $("#a-act").innerHTML = '<option value="">全部</option>' +
      d.acts.map((a) => `<option>${esc(a)}</option>`).join("");
    $("#a-act").dataset.filled = "1";
  }
  $("#audit-body").innerHTML = d.items.map((x) => `
    <tr>
      <td class="mono">${esc(x.created_at)}</td>
      <td class="st">${esc(x.actor)}</td>
      <td><span class="act-tag">${esc(x.act)}</span></td>
      <td class="mono">${esc(x.target)}</td>
      <td>${esc(x.detail)}</td>
    </tr>`).join("") ||
    `<tr><td colspan="5" class="hint">没有符合条件的操作记录</td></tr>`;
  $("#audit-total").textContent = "共 " + d.total + " 条";
  renderPager("#audit-pager", d.page, Math.ceil(d.total / d.size) || 1, (n) => loadAudit(n));
}

$("#btn-audit-search").addEventListener("click", () => loadAudit(1));
$("#a-act").addEventListener("change", () => loadAudit(1));
$("#a-kw").addEventListener("keydown", (e) => { if (e.key === "Enter") loadAudit(1); });

// ---------------------------------------------------------------- 导出 CSV
function exportCsv(type) {
  toast("正在生成台账，浏览器会自动下载 CSV");
  window.location.href = "/api/export?type=" + type;
}
$("#btn-export-alarm").addEventListener("click", () => exportCsv("alarms"));
$("#btn-export-order").addEventListener("click", () => exportCsv("orders"));

// ---------------------------------------------------------------- 刷新
function refreshAll() {
  const active = $$(".tab").find((t) => t.classList.contains("active"));
  load(active ? active.dataset.view : "overview");
}
$("#btn-refresh").addEventListener("click", refreshAll);

// ---------------------------------------------------------------- 实时模拟与自动刷新
async function loadSim() {
  const s = await api("/api/sim");
  $("#sim-tag").classList.toggle("off", !s.on);
  $("#sim-text").textContent = s.on ? "实时生成中" : "已暂停生成";
  $("#btn-sim").textContent = s.on ? "暂停生成" : "开始生成";
}

$("#btn-sim").addEventListener("click", async () => {
  if (needLogin("开关实时模拟器需要登录")) return;
  const r = await post("/api/sim/toggle", {});
  if (r.error) return alert(r.error);
  toast(r.on ? "已开始生成数据，每 " + SET.sim_interval + " 秒新增一条" : "已暂停生成");
  loadSim();
});

// 自动刷新：保留当前页码，弹层打开时不打扰
async function autoRefresh() {
  if (document.hidden) return;
  if ($("#modal").classList.contains("show") || $("#report-modal").classList.contains("show")
      || $("#settings-modal").classList.contains("show")
      || $("#login-modal").classList.contains("show")
      || $("#pwd-modal").classList.contains("show")) return;
  try {
    const active = $$(".tab").find((t) => t.classList.contains("active"));
    const view = active ? active.dataset.view : "overview";
    if (view === "alarms") await loadAlarms(state.alarmPage);
    else if (view === "audit") await loadAudit(state.auditPage);
    else if (view === "orders") await loadOrders(state.orderPage);
    else if (view === "stats") await loadStats();
    else await loadOverview();
  } catch (e) { }
}
setInterval(autoRefresh, 12000);

// 启动：支持 #alarms / #orders / #stats / #alarm-12 这类直达链接
(async function init() {
  try { await loadSettings(); } catch (e) { }   // 先拿到全站设置，再渲染第一屏
  try { await loadMe(); } catch (e) { }         // 再确认有没有登录（有就显示账号，没有就是只读）
  const h = (location.hash || "").replace("#", "");
  loadSim();
  if (h === "report") {                      // 直达上报表单：#report
    $('.tab[data-view="alarms"]').click();
    openReport(null);
    return;
  }
  if (h === "settings") {                     // 直达显示设置：#settings
    $("#settings-modal").classList.add("show");
    loadOverview();
    return;
  }
  if (h === "login") {                        // 直达登录框：#login
    openLogin();
    loadOverview();
    return;
  }
  if (h.startsWith("alarm-")) {
    $('.tab[data-view="alarms"]').click();
    openDetail(Number(h.slice(6)));
    return;
  }
  if (VIEWS.includes(h)) {
    $('.tab[data-view="' + h + '"]').click();
    return;
  }
  loadOverview();
})();

import { api } from "./api.js";
import { pickOption, inputText, confirmBox, alertBox } from "./picker.js";
import { inputNumber } from "./picker.js";
import { applyLocal, createFreshness } from "./optimistic.mjs";
import { formatRange, formatRangeOrDash, orDash, contactText, visibleHolidayRows, worksFor } from "./timeutil.mjs";
import { isUhd, shownNoticeRows } from "./timeutil.mjs";
import { setPlaylist, setSeconds, pause as pauseAccident, resume as resumeAccident } from "./accident.js";
import { renderDocButtons, closeDocuments } from "./documents.js";
import { renderLinkButtons, closeLink, initLinks, isLinkOpen } from "./links.js";
import { isEditable, initLock, setLockSeconds, setDefaultEditButton } from "./lock.js";
import { initWhiteboard, isWhiteboardOpen, setWhiteboardIdle } from "./whiteboard.js";
import { initStandby, setStandbyConfig, setBusyCheck } from "./standby.js";
import { initTheme, setDefaultTheme } from "./theme.js";
import { initClock } from "./clock.js";
import { initTelop, updateTelop } from "./telop.js";
import { initAdminSettings } from "./admin-settings.js";
import { initStamp } from "./stamp.js";

const MIN_SCHEDULE_ROWS = 7;
const MIN_HOLIDAY_ROWS = 2;
const POLL_MS = 3000;
const TOAST_MS = 6000;
const ALERT_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>';

const $ = id => document.getElementById(id);

function applyScreenSize() {
  document.documentElement.classList.toggle("uhd", isUhd(screen.width, devicePixelRatio));
}
applyScreenSize();
addEventListener("resize", () => {
  applyScreenSize();
  if (state) renderNotices();
});
const uhd = () => document.documentElement.classList.contains("uhd");
const minEquipmentRows = () => (uhd() ? 3 : 2);
let state = null;
let lastRev = null;
let lastToday = null;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function td(text, { cls = "", onClick = null } = {}) {
  const e = el("td", cls, text);
  if (onClick) {
    e.addEventListener("click", () => {
      if (isEditable()) onClick();
    });
  }
  return e;
}

// 休日出勤予定の表だけ、空の欄を「―」で出す（薄い色。押すと選ぶ画面が開くのは入力済みの欄と同じ）
function holidayTd(value, cls, onClick) {
  return td(orDash(value), { cls: (cls + (value ? "" : " dash")).trim(), onClick });
}

function actBtn(label, onClick, disabled = false, extraCls = "") {
  const b = el("button", "act-btn" + (extraCls ? " " + extraCls : ""), label);
  b.type = "button";
  b.disabled = disabled;
  b.addEventListener("click", onClick);
  return b;
}

// 空白の行を押したら、行を1つ足して、押した欄の選択窓をそのまま開く（責任者の欄は先に所属・会社名が要るので、そちらを開く）
// 空白の行の各欄を押したときに開く選択窓（表の列の順）。責任者の欄は、先に所属・会社名が要るので、所属の窓を開く
const FILLER_FIELDS = ["construction", "company", "company", "workers", "work", "times"];
const HOLIDAY_FILLER_FIELDS = ["date", "construction", "person", "person", "work", "times"];
let fillerBusy = false;
async function addRowAndEdit(field) {
  if (fillerBusy) return;
  fillerBusy = true;
  try {
    const r = await api("POST", "/api/schedule");
    await refresh();
    const row = state.schedule.find(x => x.id === r.id);
    if (!row) return;
    if (field === "times") await editTimes(`/api/schedule/${row.id}`, row);
    else if (field === "workers") await editWorkers(row);
    else await editSchedule(row, field);
  } catch (e) {
    showToast("保存できませんでした: " + e.message);
  } finally {
    fillerBusy = false;
  }
}

function fillerRow(cells = 7, fields = FILLER_FIELDS, add = addRowAndEdit) {
  const tr = el("tr");
  for (let i = 0; i < cells; i++) {
    const field = i < cells - 1 ? fields[i] : undefined;
    tr.appendChild(td("", { cls: i === cells - 1 ? "edit-only" : "", onClick: field ? () => add(field) : null }));
  }
  return tr;
}

function keepScroll(id, fn) {
  const box = $(id);
  const top = box.scrollTop;
  fn();
  box.scrollTop = top;
}

function dateClass(kind) {
  return kind === "saturday" ? "sat" : kind === "holiday" ? "red" : "";
}

function setWarnings(list) {
  const box = $("warnings");
  box.hidden = list.length === 0;
  box.textContent = list.join(" / ");
}

// 保存の失敗などを、操作を止めずに画面の下へ数秒だけ出す
let toastTimer = null;
function showToast(message, ok = false) {
  let box = $("toast");
  if (!box) {
    box = el("div");
    box.id = "toast";
    box.setAttribute("role", "alert");
    document.body.appendChild(box);
  }
  box.classList.toggle("ok", ok);
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    box.hidden = true;
  }, TOAST_MS);
}

// ---- 描画 ----
function renderHeader() {
  const title = $("date-title");
  title.textContent = "";
  const m = state.date_label.match(/^(.*日)(（.）)$/);
  if (m) title.append(m[1], el("span", "wd", m[2]));
  else title.textContent = state.date_label;
  $("company-name").textContent = state.company_name;
  $("manager-name").textContent = [state.manager_title, state.manager_name].filter(Boolean).join("　");
  $("manager-phone").textContent = state.manager_phone ? "電話　" + state.manager_phone : "";
  $("manager").hidden = !$("manager-name").textContent && !state.manager_phone;
}

function renderNotices() {
  // 全部の行を見せる（スクロールしない）。増えた分だけ、本日の作業予定の枠が縮む。
  // 文字を消した行はサーバーが詰め、最後の空欄の行に書くと、次の空欄の行をサーバーが足す
  const box = $("notices");
  box.innerHTML = "";
  for (const n of state.notices.slice(0, shownNoticeRows(state.notices, uhd() ? 3 : 2))) {
    const line = el("div", "notice-line" + (n.red ? " red" : ""));
    if (n.red) line.insertAdjacentHTML("beforeend", ALERT_ICON);
    line.appendChild(el("span", "notice-text", n.text));
    line.appendChild(actBtn("✕", e => {
      e.stopPropagation();
      removeRow(`/api/notices/${n.id}`);
    }, false, "edit-only"));
    line.addEventListener("click", () => {
      if (isEditable()) editNotice(n);
    });
    box.appendChild(line);
  }
}

function renderSchedule() {
  keepScroll("schedule-wrap", () => {
    const body = document.querySelector("#schedule tbody");
    body.innerHTML = "";
    const rows = state.schedule;
    rows.forEach((r, i) => {
      const tr = el("tr");
      tr.appendChild(td(r.construction, { cls: "constr", onClick: () => editSchedule(r, "construction") }));
      tr.appendChild(td(r.company, { cls: "b", onClick: () => editSchedule(r, "company") }));
      const leader = td(r.leader, { cls: "b", onClick: () => editSchedule(r, "leader") });
      const contact = r.leader ? contactText(r.ext, r.outside) : "";
      if (contact) leader.appendChild(el("div", "contact", contact));
      tr.appendChild(leader);
      tr.appendChild(td(r.workers === "" ? "" : r.workers + "名", { cls: "b w", onClick: () => editWorkers(r) }));
      tr.appendChild(td(r.work, { onClick: () => editSchedule(r, "work") }));
      tr.appendChild(td(formatRange(r.start_time, r.end_time), { cls: "b c", onClick: () => editTimes(`/api/schedule/${r.id}`, r) }));
      const act = td("", { cls: "edit-only" });
      act.append(
        actBtn("▲", () => save("POST", `/api/schedule/${r.id}/move`, { direction: "up" }), i === 0),
        actBtn("▼", () => save("POST", `/api/schedule/${r.id}/move`, { direction: "down" }), i === rows.length - 1),
        actBtn("✕", () => removeRow(`/api/schedule/${r.id}`))
      );
      tr.appendChild(act);
      body.appendChild(tr);
    });
    for (let i = rows.length; i < MIN_SCHEDULE_ROWS; i++) body.appendChild(fillerRow());
  });
}

// 機器使用予定の空白の行を押したら、行を1つ足して、押した欄の選択窓を開く（使用者の欄は先に所属が要るので、所属を開く）
const EQUIPMENT_FILLER_FIELDS = ["equipment", "company", "company", "times"];
async function addEquipmentAndEdit(field) {
  if (fillerBusy) return;
  fillerBusy = true;
  try {
    const r = await api("POST", "/api/equipment");
    await refresh();
    const row = state.equipment.find(x => x.id === r.id);
    if (!row) return;
    if (field === "times") await editTimes(`/api/equipment/${row.id}`, row);
    else await editEquipment(row, field);
  } catch (e) {
    showToast("保存できませんでした: " + e.message);
  } finally {
    fillerBusy = false;
  }
}

function renderEquipment() {
  keepScroll("equipment-wrap", () => {
    const body = document.querySelector("#equipment tbody");
    body.innerHTML = "";
    for (const r of state.equipment) {
      const tr = el("tr");
      tr.appendChild(td(r.equipment, { cls: "b", onClick: () => editEquipment(r, "equipment") }));
      tr.appendChild(td(r.company, { cls: "b", onClick: () => editEquipment(r, "company") }));
      tr.appendChild(td(r.user, { cls: "b", onClick: () => editEquipment(r, "user") }));
      tr.appendChild(td(formatRange(r.start_time, r.end_time), { cls: "b c", onClick: () => editTimes(`/api/equipment/${r.id}`, r) }));
      const act = td("", { cls: "edit-only" });
      act.appendChild(actBtn("✕", () => removeRow(`/api/equipment/${r.id}`)));
      tr.appendChild(act);
      body.appendChild(tr);
    }
    for (let i = state.equipment.length; i < minEquipmentRows(); i++) {
      const tr = el("tr");
      for (const field of EQUIPMENT_FILLER_FIELDS) tr.appendChild(td("", { onClick: () => addEquipmentAndEdit(field) }));
      tr.appendChild(td("", { cls: "edit-only" }));
      body.appendChild(tr);
    }
  });
}

function renderHolidays() {
  keepScroll("holiday-wrap", () => {
    const body = document.querySelector("#holidays tbody");
    body.innerHTML = "";
    const holidayRows = visibleHolidayRows(state.holiday_rows);
    for (const r of holidayRows) {
      const tr = el("tr");
      tr.appendChild(td(r.label, { cls: ("b " + dateClass(r.kind)).trim(), onClick: () => editHolidayDate(r) }));
      tr.appendChild(holidayTd(r.construction, "constr", () => editHoliday(r, "construction")));
      tr.appendChild(holidayTd(r.person, "b", () => editHoliday(r, "person")));
      const leader = holidayTd(r.leader, "b", () => editHoliday(r, "leader"));
      const contact = r.leader ? contactText(r.ext, r.outside) : "";
      if (contact) leader.appendChild(el("div", "contact", contact));
      tr.appendChild(leader);
      tr.appendChild(holidayTd(r.work, "", () => editHoliday(r, "work")));
      const range = formatRangeOrDash(r.start_time, r.end_time);
      tr.appendChild(td(range, { cls: "c" + (r.start_time || r.end_time ? "" : " dash"), onClick: () => editTimes(`/api/holiday-rows/${r.id}`, r) }));
      const act = td("", { cls: "edit-only" });
      act.appendChild(actBtn("✕", () => removeRow(`/api/holiday-rows/${r.id}`)));
      tr.appendChild(act);
      body.appendChild(tr);
    }
    for (let i = holidayRows.length; i < MIN_HOLIDAY_ROWS; i++) body.appendChild(fillerRow(7, HOLIDAY_FILLER_FIELDS, addHolidayAndEdit));
  });
}

function renderGenres() {
  keepScroll("genres", () => {
    const box = $("genres");
    box.innerHTML = "";
    for (const g of state.masters.genres) {
      const on = state.checked_genres.includes(g);
      const b = el("button", "genre" + (on ? " on" : ""), g);
      b.type = "button";
      b.addEventListener("click", () => {
        if (isEditable()) save("POST", "/api/genres/toggle", { name: g, checked: !on });
      });
      box.appendChild(b);
    }
  });
}

// 災害事例・文書ボタン・編集ロック・スリープ画面の更新。設定が変わったときも、画面を取り直すたびにここで新しい値が渡る
function renderParts() {
  setSeconds(state.settings.accident_seconds);
  setPlaylist(
    state.accident,
    state.checked_genres.length ? "該当する災害事例がありません" : "作業ジャンルを選ぶと災害事例が表示されます"
  );
  renderDocButtons(state.doc_buttons, state.settings.documents_idle_seconds);
  renderLinkButtons(state.links);
  setWhiteboardIdle(state.settings.whiteboard_idle_seconds);
  setLockSeconds(state.settings.edit_lock_seconds);
  setStandbyConfig(state.settings.standby);
  updateTelop(state.settings.telop);
}

function render() {
  setDefaultTheme(state.settings.default_theme);
  setDefaultEditButton(state.settings.default_edit_button);
  // HTML は最初「閉じた状態」。編集できる状態（lock.js）に合わせて開け閉めする
  document.body.classList.toggle("locked", !isEditable());
  renderHeader();
  renderNotices();
  renderEquipment();
  renderSchedule();
  renderGenres();
  renderHolidays();
  renderParts();
  setWarnings(state.warnings);
}

// ---- 保存と更新 ----
// 取り直した中身が、押したばかりの値より古くないかを見分ける（LAN 越しで、操作前の表示が一瞬戻らないように）
const fresh = createFreshness();

// ifFresh: 3秒ごとの確認と保存のあとの取り直し。届いた中身が押したばかりの値より古ければ出さない。出したら true
// それ以外（行を足した直後など）は必ず出す。呼んだ側がすぐ中身を使うため
async function refresh({ ifFresh = false } = {}) {
  const ok = ifFresh ? fresh.request() : fresh.requestForced();
  const next = await api("GET", "/api/board");
  if (!ok()) return false;
  state = next;
  lastToday = state.today;
  if (state.rev) lastRev = state.rev;
  render();
  return true;
}

// 押した値を先に画面へ出してから保存し、そのあと取り直す（回線が遅くても、押した手応えをすぐ返す）。
// 保存に失敗したら、取り直しで元の内容に戻り、知らせが出る
async function save(method, url, body) {
  fresh.beginSave();
  try {
    if (applyLocal(state, method, url, body)) render();
    try {
      await api(method, url, body);
    } catch (e) {
      showToast("保存できませんでした: " + e.message);
    }
  } finally {
    fresh.endSave();
  }
  try {
    await refresh({ ifFresh: true });
  } catch (_) {}
}

async function removeRow(url) {
  if (await confirmBox("この行を削除しますか？", "削除する")) await save("DELETE", url);
}

// 画面を開いたときのサーバーの版。サーバーが新しい版に替わったら、開き直して新しい画面にする
// （開きっぱなしの PC が、古い画面のまま動き続けないように）
let openedVersion = null;

// 使っている最中は開き直さない（入力・設定・文書・ホワイトボード・リンク先）。閉じたあとの確認で開き直す
function busyForReload() {
  return fresh.saving() > 0 || !$("picker").hidden || !$("settings").hidden || !$("documents").hidden || isWhiteboardOpen() || isLinkOpen();
}

// rev（内容の版）と today（日付）のどちらかが変われば画面を取り直す。0時を過ぎたときも更新される
async function poll() {
  try {
    const r = await api("GET", "/api/rev");
    if (r.version) {
      openedVersion ??= r.version;
      if (r.version !== openedVersion && !busyForReload()) {
        location.reload();
        return;
      }
    }
    // 保存の途中は取り直さない（押したばかりの値が、保存前の古い内容で一瞬戻らないように。保存のあとで取り直す）
    // 取り直しの通信中に押されたときも、届いた古い中身は出さない（refresh の ifFresh）
    if (!fresh.saving() && (r.rev !== lastRev || r.today !== lastToday)) {
      await refresh({ ifFresh: true }); // 出したときは、中身に付いた版を lastRev に覚える
    } else {
      setWarnings(state ? state.warnings : []);
    }
  } catch (_) {
    setWarnings(["サーバーに接続できません。再接続しています…"]);
  }
  setTimeout(poll, POLL_MS);
}

// ---- 入力 ----
const NOTICE_MAX = 500; // サーバー（app.py の NOTICE_MAX）と同じ
async function editNotice(n) {
  const r = await inputText({ title: `連絡事項 ${n.position}行目`, value: n.text, flagLabel: "赤字で表示する", flag: n.red, maxLength: NOTICE_MAX });
  if (!r) return;
  await save("PATCH", `/api/notices/${n.id}`, { text: r.text, red: r.flag });
}

async function editSchedule(row, field) {
  const m = state.masters;
  let options;
  let title;
  if (field === "company") {
    options = m.companies;
    title = "所属・会社名";
  } else if (field === "leader") {
    if (!row.company) {
      await alertBox("先に所属・会社名を選んでください");
      return;
    }
    options = m.leaders.filter(l => l.company === row.company).map(l => l.leader_name);
    title = "責任者";
  } else if (field === "construction") {
    options = m.constructions;
    title = "工事件名";
  } else {
    options = worksFor(row.construction, m);
    title = "作業内容";
  }
  const v = await pickOption({ title, options, current: row[field], allowText: true });
  if (v === undefined) return;
  await save("PATCH", `/api/schedule/${row.id}`, { [field]: v });
}

async function editEquipment(row, field) {
  const m = state.masters;
  let options;
  let title;
  if (field === "equipment") {
    options = m.equipment;
    title = "機器";
  } else if (field === "company") {
    options = m.companies;
    title = "所属";
  } else {
    if (!row.company) {
      await alertBox("先に所属を選んでください");
      return;
    }
    options = m.leaders.filter(l => l.company === row.company).map(l => l.leader_name);
    title = "使用者";
  }
  const v = await pickOption({ title, options, current: row[field], allowText: true });
  if (v === undefined) return;
  await save("PATCH", `/api/equipment/${row.id}`, { [field]: v });
}

async function editHoliday(row, field) {
  if (field === "leader" && !row.person) {
    await alertBox("先に所属・会社名を選んでください");
    return;
  }
  const kinds = {
    person: { title: "所属・会社名", options: state.masters.companies },
    leader: { title: "責任者", options: state.masters.leaders.filter(l => l.company === row.person).map(l => l.leader_name) },
    construction: { title: "工事件名", options: state.masters.constructions },
    work: { title: "作業内容", options: worksFor(row.construction, state.masters) },
  };
  const { title, options } = kinds[field];
  const v = await pickOption({ title, options, current: row[field], allowText: true });
  if (v === undefined) return;
  await save("PATCH", `/api/holiday-rows/${row.id}`, { [field]: v });
}

async function editHolidayDate(row) {
  const options = state.week_holidays.map(w => ({ value: w.date, label: w.label }));
  const v = await pickOption({ title: "日付", options, current: row.date, allowClear: false });
  if (!v) return;
  await save("PATCH", `/api/holiday-rows/${row.id}`, { date: v });
}

async function editWorkers(row) {
  const v = await inputNumber({ title: "作業者数", value: row.workers, maxDigits: 3, unit: "名" });
  if (v === undefined) return;
  await save("PATCH", `/api/schedule/${row.id}`, { workers: v });
}

// 開始時刻、続けて終了時刻を選ぶ。2つの窓は見出しの色と番号を変えて、いまどちらを選んでいるかすぐ分かるようにする
async function editTimes(url, row) {
  const times = state.masters.times;
  const start = await pickOption({ title: "① 開始時刻を選ぶ", titleCls: "title-start", options: times, current: row.start_time });
  if (start === undefined) return;
  if (start === "") {
    await save("PATCH", url, { start_time: "", end_time: "" });
    return;
  }
  const end = await pickOption({ title: `② 終了時刻を選ぶ（開始 ${start}）`, titleCls: "title-end", options: times, current: row.end_time });
  if (end === undefined) return;
  await save("PATCH", url, { start_time: start, end_time: end });
}

async function addHoliday() {
  if (!state.week_holidays.length) {
    await alertBox("今週は休日がありません。会社の休日は data/custom_holidays.csv に登録します。");
    return;
  }
  const options = state.week_holidays.map(w => ({ value: w.date, label: w.label }));
  const date = await pickOption({ title: "休日出勤の日付", options, allowClear: false });
  if (!date) return;
  await save("POST", "/api/holiday-rows", { date });
}

// 休日出勤の空白の行を押したら、日付を選んで休日出勤の行を1つ足し、押した欄の選択窓を開く（今週の休日が1日だけなら日付は聞かない）
async function addHolidayAndEdit(field) {
  if (fillerBusy) return;
  fillerBusy = true;
  try {
    if (!state.week_holidays.length) {
      await alertBox("今週は休日がありません。会社の休日は data/custom_holidays.csv に登録します。");
      return;
    }
    let date = state.week_holidays[0].date;
    if (state.week_holidays.length > 1) {
      const options = state.week_holidays.map(w => ({ value: w.date, label: w.label }));
      date = await pickOption({ title: "休日出勤の日付", options, allowClear: false });
      if (!date) return;
    }
    const r = await api("POST", "/api/holiday-rows", { date });
    await refresh();
    const row = state.holiday_rows.find(x => x.id === r.id);
    if (!row || field === "date") return;
    if (field === "times") await editTimes(`/api/holiday-rows/${row.id}`, row);
    else await editHoliday(row, field);
  } catch (e) {
    showToast("保存できませんでした: " + e.message);
  } finally {
    fillerBusy = false;
  }
}

// 追加ボタンの連打対策: 処理中の押し直しは無視する
function guarded(fn) {
  let busy = false;
  return async () => {
    if (busy) return;
    busy = true;
    try {
      await fn();
    } finally {
      busy = false;
    }
  };
}

initTheme();
initClock();
$("btn-add-equipment").addEventListener("click", guarded(async () => {
  await save("POST", "/api/equipment");
  const box = $("equipment-wrap");
  box.scrollTop = box.scrollHeight;
}));
$("btn-add-schedule").addEventListener("click", guarded(() => save("POST", "/api/schedule")));
$("btn-add-holiday").addEventListener("click", guarded(addHoliday));
initLock();
initTelop();
initAdminSettings({
  notify: showToast,
  onSaved: async () => {
    try {
      await refresh();
    } catch (_) {}
  },
});
initStamp();
// リンク先を開いている間は災害事例を止める（文書の閲覧と同時には開かない）。閉じて掲示板が見えてから再開する
initLinks({
  onOpen: () => {
    closeDocuments();
    pauseAccident();
  },
  onClose: resumeAccident,
});
// ホワイトボードを開いている間は、災害事例を止め、スリープに入らない（閉じて掲示板が見えてから災害事例を再開する）
initWhiteboard({
  onOpen: () => {
    closeDocuments();
    pauseAccident();
  },
  onClose: resumeAccident,
});
setBusyCheck(isWhiteboardOpen);
// スリープに入るとき: 文書の閲覧・リンク先と設定メニューを閉じ、災害事例を止める
initStandby(() => {
  closeDocuments();
  closeLink(false); // 再開はしない（スリープが終わるときに再開される）
  $("settings").hidden = true;
  pauseAccident();
}, resumeAccident);
poll();

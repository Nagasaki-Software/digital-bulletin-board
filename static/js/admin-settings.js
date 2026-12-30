import { api, isAsciiKey } from "./api.js";
import { normalizeHHMM, secondsValue } from "./timeutil.mjs";
import { isSafeUrl, isLinkPagePath, hasControlChar, MAX_LABEL, MAX_URL, MAX_PATH, MIN_STAY, MAX_STAY, DEFAULT_STAY } from "./links.js";

const LINK_ROWS = 2; // リンクボタンの最大数
const ROWS = 5; // 文書ボタンの最大数。入力欄は常に5行出し、ボタン数を超える行は使えない（灰色）状態にする
const MIN_SPEED = 20;
const MAX_SPEED = 500;
const $ = id => document.getElementById(id);
// [送る名前, 入力欄の id, 画面の項目名]
const SECONDS_FIELDS = [
  ["wake", "sleep-wake-idle", "操作なしでスリープに戻る（秒）"],
  ["accident", "accident-seconds", "災害事例の表示秒数"],
  ["idle", "doc-idle-seconds", "文書の操作なし戻り（秒）"],
  ["lock", "edit-lock-seconds", "編集の自動終了（秒）"],
];

const WB_MIN_IDLE = 30;
const WB_MAX_IDLE = 3600;

// 別のPC（localhost 以外の宛先でこの画面を開いている）から保存するときだけ、管理者キーが要る
const isRemote = !["localhost", "127.0.0.1", "[::1]", "::1"].includes(location.hostname);
const KEY_STORE = "admin-key";

// 場所の入力欄。管理者キーを入れるまでは、サーバーが場所を返さないので、灰色にして保存もできなくする
const PLACE_IDS = ["telop-folder", "holidays-file", "wb-save-folder", "wb-pdf-folder", "accident-folder", "companies-folder", "constructions-folder",
  "stamp-users-file", "stamp-backup-folder", "link-url-0", "link-url-1", ...Array.from({ length: ROWS }, (_, i) => `doc-folder-${i}`)];
const NEED_UNLOCK = "管理者キーを入れて［場所を読み込む］を押してください";
let locked = false;

// このタブの間だけ覚える（sessionStorage が使えない環境では、毎回入力になるだけ）
function rememberedKey() {
  try {
    return sessionStorage.getItem(KEY_STORE) || "";
  } catch (_) {
    return "";
  }
}

function rememberKey(key) {
  try {
    sessionStorage.setItem(KEY_STORE, key);
  } catch (_) {}
}

// 管理者キーの欄。別のPCで開いているときは最初から出す。localhost でも、キーを求められた（403）あとは出す
function showKeyRow() {
  $("admin-key-row").hidden = false;
}

// キー欄のすぐ下の知らせ（フォームの下の知らせは、キー欄を見ているときには見えない）
function setKeyMsg(text) {
  $("admin-key-msg").textContent = text ? "⚠ " + text : "";
  $("admin-key-msg").hidden = !text;
  if (text) $("admin-key").focus();
}

function setLocked(on) {
  locked = on;
  setKeyMsg("");
  $("admin-unlock").hidden = !on;
  $("admin-lock-hint").hidden = !on;
  for (const id of PLACE_IDS) {
    const el = $(id);
    el.dataset.placeholder ??= el.placeholder;
    el.placeholder = on ? "管理者キーを入れると表示" : el.dataset.placeholder;
    el.disabled = on;
    if (on) el.value = "";
  }
  applyCount();
}

function typedKey() {
  return $("admin-key-row").hidden ? "" : $("admin-key").value.trim();
}

function fetchSettings(key) {
  return api("GET", "/api/admin-settings", undefined, undefined, key ? { "X-Admin-Key": key } : {});
}

function fillPlaces(s) {
  for (let i = 0; i < ROWS; i++) field("folder", i).value = s.documents.buttons[i] ? s.documents.buttons[i].folder : "";
  $("telop-folder").value = s.telop.folder || "";
  $("holidays-file").value = s.custom_holidays_file || "";
  $("wb-save-folder").value = s.whiteboard_save_folder || "";
  $("wb-pdf-folder").value = s.whiteboard_pdf_folder || "";
  $("accident-folder").value = s.accident_folder || "";
  $("companies-folder").value = s.companies_folder || "";
  $("constructions-folder").value = s.constructions_folder || "";
  $("stamp-users-file").value = s.stamp_users_file || "";
  $("stamp-backup-folder").value = s.stamp_backup_folder || "";
  for (let i = 0; i < LINK_ROWS; i++) $(`link-url-${i}`).value = s.links.items[i] ? s.links.items[i].url : "";
}

// キーを確かめて、場所の欄だけを埋める（ほかの欄に入力した内容は消さない）
async function unlock() {
  const key = typedKey();
  if (!key) return setKeyMsg(NEED_UNLOCK);
  if (!isAsciiKey(key)) return setKeyMsg("管理者キーは半角英数字です");
  setKeyMsg("");
  try {
    const s = await fetchSettings(key);
    rememberKey(key);
    setLocked(false);
    fillPlaces(s);
    setStatus("");
  } catch (e) {
    setKeyMsg(e.status === 403 ? e.message : "場所を読み込めませんでした: " + e.message);
  }
}

// 保存の失敗などを、フォームの下に赤字（⚠）で出す。空文字で消す。error=false は進行中などの通常表示
function setStatus(text, error = true) {
  const box = $("settings-msg");
  box.textContent = text ? (error ? "⚠ " : "") + text : "";
  box.classList.toggle("error", !!text && error);
  box.hidden = !text;
}

function field(kind, i) {
  return $(`doc-${kind}-${i}`);
}

// ボタン数は 1〜5 の整数だけ有効。それ以外は null
function countValue() {
  const raw = $("doc-count").value.trim();
  const n = Number(raw);
  return raw !== "" && Number.isInteger(n) && n >= 1 && n <= ROWS ? n : null;
}

// ボタン数以降の行は、灰色にして入力できなくする（値は消さない。数を増やすとまた使える）
function applyCount() {
  const n = countValue();
  if (n === null) return;
  for (let i = 0; i < ROWS; i++) {
    const off = i >= n;
    field("label", i).disabled = off;
    field("folder", i).disabled = off || locked;
    field("label", i).parentElement.classList.toggle("off", off);
  }
}

// 版数はサーバー（app.py の APP_VERSION）だけが持つ。取れたときだけ表示する（古い値や空の表示を出さない）
async function loadVersion() {
  try {
    const h = await api("GET", "/api/health");
    $("app-version").textContent = String(h.version);
    $("app-version-line").hidden = false;
  } catch (_) {
    $("app-version-line").hidden = true;
  }
}

async function load() {
  setStatus("");
  loadVersion();
  if (isRemote) showKeyRow();
  $("admin-key").value = rememberedKey(); // 設定を開くたびに、このタブで覚えているキーを入れ直す
  try {
    const key = isAsciiKey(rememberedKey()) ? rememberedKey() : "";
    let s;
    try {
      s = await fetchSettings(key);
    } catch (e) {
      if (!key || e.status !== 403) throw e;
      $("admin-key").value = ""; // 覚えていたキーが使えなくなった（作り直されたなど）
      s = await fetchSettings("");
    }
    if (s.locked) showKeyRow();
    setLocked(!!s.locked);
    const labels = s.locked ? s.document_labels : s.documents.buttons.map(b => b.label);
    $("doc-count").value = String(labels.length);
    for (let i = 0; i < ROWS; i++) field("label", i).value = labels[i] ?? "";
    if (!s.locked) fillPlaces(s);
    $("telop-speed").value = String(s.telop.speed);
    $("company-input").value = s.company_name || "";
    $("manager-title-input").value = s.manager_title || "";
    $("manager-name-input").value = s.manager_name || "";
    $("manager-phone-input").value = s.manager_phone || "";
    const sb = s.standby || {};
    $("sleep-start").value = sb.start || "";
    $("sleep-end").value = sb.end || "";
    $("sleep-wake-idle").value = sb.wake_idle_seconds ?? "";
    $("accident-seconds").value = s.accident_seconds ?? "";
    $("doc-idle-seconds").value = (s.locked ? s.document_idle_return_seconds : s.documents.idle_return_seconds) ?? "";
    $("edit-lock-seconds").value = s.edit_lock_seconds ?? "";
    $("wb-idle-seconds").value = s.whiteboard_idle_seconds ?? "";
    const linkLabels = s.locked ? s.links.labels : s.links.items.map(i => i.label);
    for (let i = 0; i < LINK_ROWS; i++) $(`link-label-${i}`).value = linkLabels[i] ?? "";
    $("link-stay").value = String(s.links.max_stay_seconds ?? DEFAULT_STAY);
    applyCount();
  } catch (e) {
    setStatus("全端末共通の設定を読み込めませんでした: " + e.message);
  }
}

// 入力を確かめて送る内容にする。誤りは { error, focus } で返す
function collect() {
  const company = $("company-input").value.trim();
  if (!company) return { error: "会社名を入力してください", focus: $("company-input") };
  const n = countValue();
  if (n === null) return { error: `ボタン数は 1〜${ROWS} の整数で入力してください`, focus: $("doc-count") };
  const buttons = [];
  for (let i = 0; i < n; i++) {
    const label = field("label", i).value.trim();
    const folder = field("folder", i).value.trim();
    if (!label) return { error: `ラベル ${i + 1} を入力してください`, focus: field("label", i) };
    if (hasControlChar(label)) return { error: `ラベル ${i + 1} に使えない文字（改行・タブなど）が含まれています`, focus: field("label", i) };
    if (!folder) return { error: `フォルダパス ${i + 1} を入力してください`, focus: field("folder", i) };
    buttons.push({ label, folder });
  }
  const raw = $("telop-speed").value.trim();
  const speed = Number(raw);
  if (raw === "" || !Number.isInteger(speed) || speed < MIN_SPEED || speed > MAX_SPEED) {
    return { error: `テロップ速度は ${MIN_SPEED}〜${MAX_SPEED} の整数で入力してください`, focus: $("telop-speed") };
  }
  // スリープ・時間: 時刻は HH:MM（文字欄になるブラウザでも "8:00" を受け付ける）、秒数は 1〜86400
  const start = normalizeHHMM($("sleep-start").value);
  if (!start) return { error: "スリープ開始は 18:00 のような時刻で入力してください", focus: $("sleep-start") };
  const end = normalizeHHMM($("sleep-end").value);
  if (!end) return { error: "スリープ終了は 08:00 のような時刻で入力してください", focus: $("sleep-end") };
  const seconds = {};
  for (const [key, id, label] of SECONDS_FIELDS) {
    seconds[key] = secondsValue($(id).value);
    if (seconds[key] === null) return { error: `${label}は 1〜86400 の数で入力してください`, focus: $(id) };
  }
  // リンクボタン: 名前もアドレスも空の行は使わない。片方だけは誤り
  const linkItems = [];
  for (let i = 0; i < LINK_ROWS; i++) {
    const label = $(`link-label-${i}`).value.trim();
    const url = $(`link-url-${i}`).value.trim();
    if (!label && !url) continue;
    if (!label) return { error: `リンクボタン ${i + 1} の名前を入力してください（使わないときは名前もアドレスも空にします）`, focus: $(`link-label-${i}`) };
    if (label.length > MAX_LABEL) return { error: `リンクボタン ${i + 1} の名前は ${MAX_LABEL} 文字以内で入力してください`, focus: $(`link-label-${i}`) };
    if (hasControlChar(label)) return { error: `リンクボタン ${i + 1} の名前に使えない文字（改行・タブなど）が含まれています`, focus: $(`link-label-${i}`) };
    if (!isSafeUrl(url) && !isLinkPagePath(url)) {
      return {
        error: `リンクボタン ${i + 1} のアドレスを、http:// か https:// で始まる正しい形（空白・ユーザー名:パスワード@ なし・${MAX_URL}文字以内）` +
          `か、HTML ファイルの場所（.html・.htm。「..」なし・${MAX_PATH}文字以内）で入力してください`,
        focus: $(`link-url-${i}`),
      };
    }
    linkItems.push({ label, url });
  }
  const stayRaw = $("link-stay").value.trim();
  const stay = Number(stayRaw);
  if (stayRaw === "" || !Number.isInteger(stay) || stay < MIN_STAY || stay > MAX_STAY) {
    return { error: `リンクの最大滞在（秒）は ${MIN_STAY}〜${MAX_STAY} の整数で入力してください`, focus: $("link-stay") };
  }
  const wbRaw = $("wb-idle-seconds").value.trim();
  const wbIdle = Number(wbRaw);
  if (wbRaw === "" || !Number.isInteger(wbIdle) || wbIdle < WB_MIN_IDLE || wbIdle > WB_MAX_IDLE) {
    return { error: `ホワイトボードの操作なし戻り（秒）は ${WB_MIN_IDLE}〜${WB_MAX_IDLE} の整数で入力してください`, focus: $("wb-idle-seconds") };
  }
  // テロップフォルダ・会社の休日ファイルが空欄なら、サーバーが既定の場所にする
  return {
    body: {
      company_name: company,
      manager_title: $("manager-title-input").value.trim(),
      manager_name: $("manager-name-input").value.trim(),
      manager_phone: $("manager-phone-input").value.trim(),
      documents: { buttons, idle_return_seconds: seconds.idle },
      telop: { speed, folder: $("telop-folder").value.trim() },
      standby: { start, end, wake_idle_seconds: seconds.wake },
      accident_seconds: seconds.accident,
      edit_lock_seconds: seconds.lock,
      custom_holidays_file: $("holidays-file").value.trim(),
      whiteboard_save_folder: $("wb-save-folder").value.trim(),
      whiteboard_pdf_folder: $("wb-pdf-folder").value.trim(),
      whiteboard_idle_seconds: wbIdle,
      accident_folder: $("accident-folder").value.trim(),
      companies_folder: $("companies-folder").value.trim(),
      constructions_folder: $("constructions-folder").value.trim(),
      stamp_users_file: $("stamp-users-file").value.trim(),
      stamp_backup_folder: $("stamp-backup-folder").value.trim(),
      links: { items: linkItems, max_stay_seconds: stay },
    },
  };
}

// notify(メッセージ, 成功か)・onSaved() は board.js から受け取る（トースト表示と画面の取り直し）
export function initAdminSettings({ notify, onSaved }) {
  $("btn-gear").addEventListener("click", load);
  if (isRemote) showKeyRow();
  $("doc-count").addEventListener("input", applyCount);
  $("doc-count").addEventListener("change", applyCount);
  $("admin-unlock").addEventListener("click", unlock);
  let busy = false;
  $("settings-save").addEventListener("click", async () => {
    if (busy) return;
    if (locked) {
      setStatus(NEED_UNLOCK);
      setKeyMsg(NEED_UNLOCK);
      return;
    }
    const { body, error, focus } = collect();
    if (error) {
      setStatus(error);
      focus.focus();
      return;
    }
    const key = typedKey();
    if (key && !isAsciiKey(key)) {
      setStatus("管理者キーは半角英数字です");
      $("admin-key").focus();
      return;
    }
    busy = true;
    setStatus("保存しています…", false);
    try {
      const r = await api("POST", "/api/admin-settings", body, undefined, key ? { "X-Admin-Key": key } : {});
      if (key) rememberKey(key);
      setStatus("");
      $("settings").hidden = true;
      const warn = r.warnings && r.warnings.length ? r.warnings.join(" / ") : "";
      notify(warn ? "保存しました。ただし " + warn : "全端末共通の設定を保存しました", !warn);
      await onSaved();
    } catch (e) {
      if (e.status === 403) {
        showKeyRow();
        setStatus(e.message); // 管理者キーが無い・違う。サーバーの文言をそのまま出して、キー欄に戻る
        $("admin-key").focus();
      } else {
        setStatus("保存できませんでした: " + e.message);
      }
      notify("保存できませんでした: " + e.message, false);
    } finally {
      busy = false;
    }
  });
}

// 日付印: カードをかざした人が、文書の PDF に日付印を押す・自分の印を消す（書き込みはサーバー）
import { api } from "./api.js";
import { stampView, canvasTarget, reloadForStamp } from "./documents.js";
import { MASK_PX, STAMP_MM, STAMP_PT, R_MM, BAND_MM, LINE_MM, chordHalf, layoutStamp, hitStamp, toBase64, isChangingId } from "./stamp-core.mjs";

const $ = id => document.getElementById(id);
const POLL_MS = 1500;
const IDLE_MS = 60000;
const FONT = '"Yu Mincho", "游明朝", "MS Mincho", "ＭＳ 明朝", serif'; // 印は明朝（Windows 11 に最初から入っている字体）
const RED = "#FF0000";
const BUTTONS = {
  menu: ["stamp-start", "stamp-erase", "stamp-end"],
  stamp: ["stamp-erase", "stamp-end"],
  erase: ["stamp-start", "stamp-end"],
  "confirm-stamp": ["stamp-ok", "stamp-cancel"],
  "confirm-erase": ["stamp-ok", "stamp-cancel"],
  unknown: ["stamp-end"],
};
const HINTS = {
  menu: "［押す］を選んでください",
  stamp: "押す場所をタッチしてください",
  erase: "消す印をタッチしてください（自分が押した印だけ消せます）",
  "confirm-stamp": "この場所でよければ［ここに押す］",
  "confirm-erase": "この印を消しますか",
  unknown: "",
};

let who = null; // { name, title, date }
let unknown = null; // 未登録のカード番号
let mode = "menu";
let info = {}; // ファイル名 → { version, stamps }
let pending = null; // 確かめ中の { file, page, x, y, version } または { file, nm }
let marks = [];
let idleTimer = null;
let busy = false;
let polling = false;

const docsOpen = () => !$("documents").hidden;

function setMsg(text, error = false) {
  $("stamp-msg").textContent = text;
  $("stamp-msg").classList.toggle("error", error);
}

function showBar() {
  const on = !!(who || unknown) && docsOpen();
  $("stamp-bar").hidden = !on;
  if (!on) return;
  const key = unknown ? "unknown" : mode;
  $("stamp-who").textContent = who
    ? `${who.name}さん（${who.title}）`
    : isChangingId(unknown)
      ? "スマートフォンは使えません。社員証などのカードをかざしてください"
      : `登録されていないカードです（番号: ${unknown}）`;
  for (const id of ["stamp-start", "stamp-erase", "stamp-ok", "stamp-cancel", "stamp-end"]) $(id).hidden = !BUTTONS[key].includes(id);
  $("stamp-ok").textContent = mode === "confirm-erase" ? "消す" : "ここに押す";
  $("stamp-cancel").textContent = mode === "confirm-erase" ? "やめる" : "やり直す";
  $("stamp-end").textContent = unknown ? "閉じる" : "終わる";
  $("stamp-hint").textContent = HINTS[key];
}

function resetIdle() {
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => end(true), IDLE_MS);
}

function clearMarks() {
  for (const m of marks) m.remove();
  marks = [];
}

async function end(tellServer) {
  clearTimeout(idleTimer);
  const had = who || unknown;
  who = null;
  unknown = null;
  mode = "menu";
  pending = null;
  info = {};
  clearMarks();
  setMsg("");
  showBar();
  if (had && tellServer) {
    try {
      await api("POST", "/api/card/end", {});
    } catch (e) {
      console.error("押印の終わりをサーバーに伝えられませんでした", e); // 60秒でサーバー側も終わる
    }
  }
}

async function loadInfo(docIndex, file) {
  const r = await api("GET", `/api/stamps?doc=${docIndex}&file=${encodeURIComponent(file)}`);
  info[file] = r;
  return r;
}

// カードを受け取ったとき・押した／消したあと: 表示中の PDF を最新に読み直し、印の一覧（消すときに使う）を取り直す
async function refresh() {
  info = {};
  if (!stampView()) return;
  await reloadForStamp();
  const v = stampView();
  if (!v) return;
  for (const f of v.files) {
    try {
      await loadInfo(v.docIndex, f);
    } catch (e) {
      setMsg(e.message, true);
    }
  }
}

async function poll() {
  if (polling || !docsOpen()) return;
  polling = true;
  try {
    const r = await api("GET", who || unknown ? "/api/card/me?touch=1" : "/api/card/me"); // 押印中はサーバー側の時間を延ばす
    if (r.user) {
      const same = who && who.name === r.user.name && who.title === r.user.title;
      who = { ...r.user, date: r.date };
      unknown = null;
      if (!same) {
        mode = "menu";
        pending = null;
        clearMarks();
        setMsg("");
        showBar();
        resetIdle();
        await refresh();
      }
    } else if (r.unknown) {
      if (unknown !== r.unknown) {
        who = null;
        unknown = r.unknown;
        clearMarks();
        setMsg("");
        showBar();
        resetIdle();
      }
    } else if (who || unknown) {
      await end(false); // サーバー側で時間切れ
    }
  } catch (e) {
    console.error("カードの確認に失敗しました（次の確認で直ります）", e);
  } finally {
    polling = false;
  }
}

// 印の絵を描く（見本は赤、サーバーへ送る濃さは黒で描いて透明度だけを使う）
function stampCanvas(color) {
  const c = document.createElement("canvas");
  c.width = MASK_PX;
  c.height = MASK_PX;
  const ctx = c.getContext("2d");
  const px = MASK_PX / STAMP_MM;
  const mid = MASK_PX / 2;
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = LINE_MM * px;
  ctx.beginPath();
  ctx.arc(mid, mid, R_MM * px, 0, Math.PI * 2);
  ctx.stroke();
  for (const y of [-BAND_MM, BAND_MM]) {
    const h = chordHalf(y);
    ctx.beginPath();
    ctx.moveTo(mid - h * px, mid + y * px);
    ctx.lineTo(mid + h * px, mid + y * px);
    ctx.stroke();
  }
  const texts = { name: who.name, date: who.date, title: who.title };
  ctx.font = `100px ${FONT}`;
  const w1 = t => (t ? ctx.measureText(t).width / 100 : 0);
  const lay = layoutStamp({ nameW: w1(texts.name), dateW: w1(texts.date), titleW: w1(texts.title) });
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const k of ["name", "date", "title"]) {
    if (!texts[k]) continue;
    const row = lay[k];
    ctx.save();
    ctx.translate(mid, mid + row.y * px);
    ctx.scale(row.squeeze, 1);
    ctx.font = `${row.size * px}px ${FONT}`;
    ctx.fillText(texts[k], 0, 0);
    ctx.restore();
  }
  return c;
}

async function maskBase64() {
  const c = stampCanvas("#000000");
  const d = c.getContext("2d").getImageData(0, 0, MASK_PX, MASK_PX).data;
  c.width = 0;
  c.height = 0;
  const alpha = new Uint8Array(MASK_PX * MASK_PX);
  for (let i = 0; i < alpha.length; i++) alpha[i] = d[i * 4 + 3];
  const stream = new Blob([alpha]).stream().pipeThrough(new CompressionStream("deflate"));
  return toBase64(new Uint8Array(await new Response(stream).arrayBuffer()));
}

function place(el, canvas, left, top, w, h) {
  el.style.left = canvas.offsetLeft + left + "px";
  el.style.top = canvas.offsetTop + top + "px";
  el.style.width = w + "px";
  el.style.height = h + "px";
  canvas.parentElement.appendChild(el);
  marks.push(el);
}

async function onTap(e) {
  if (!who || mode === "menu") return; // ふだんの操作（3×2 のマスを開くなど）はそのまま
  e.preventDefault();
  e.stopPropagation();
  if (busy || mode.startsWith("confirm")) return;
  const canvas = e.target instanceof HTMLCanvasElement ? e.target : null;
  const t = canvas && canvasTarget(canvas);
  if (!t) return;
  resetIdle();
  const r = canvas.getBoundingClientRect();
  const cx = e.clientX - r.left;
  const cy = e.clientY - r.top;
  const [x, y] = t.vp.convertToPdfPoint(cx, cy);
  if (mode === "stamp") {
    if (!t.version) return setMsg("この文書の版を確かめられませんでした。一覧に戻って開き直してください", true);
    pending = { file: t.file, page: t.page, x, y, version: t.version };
    const size = STAMP_PT * t.vp.scale;
    const img = stampCanvas(RED);
    img.className = "stamp-preview" + (canvas.closest("#doc-grid") ? " in-grid" : "");
    place(img, canvas, cx - size / 2, cy - size / 2, size, size);
    mode = "confirm-stamp";
  } else {
    const v = stampView();
    let list;
    try {
      list = (info[t.file] || (await loadInfo(v.docIndex, t.file))).stamps;
    } catch (err) {
      setMsg(err.message, true);
      return;
    }
    const s = hitStamp(list, t.page, x, y);
    if (!s) return setMsg("ここには、掲示板で押した印がありません", true);
    if (!s.mine) return setMsg("この印は消せません（自分が押した印だけ消せます）", true);
    pending = { file: t.file, nm: s.nm };
    const [ax, ay] = t.vp.convertToViewportPoint(s.rect[0], s.rect[3]);
    const [bx, by] = t.vp.convertToViewportPoint(s.rect[2], s.rect[1]);
    const ring = document.createElement("div");
    ring.className = "stamp-erase-mark";
    place(ring, canvas, Math.min(ax, bx), Math.min(ay, by), Math.abs(bx - ax), Math.abs(by - ay));
    mode = "confirm-erase";
  }
  setMsg("");
  showBar();
}

async function confirm() {
  if (busy || !pending) return;
  busy = true;
  resetIdle();
  const erasing = mode === "confirm-erase";
  const p = pending;
  try {
    const v = stampView();
    if (!v) throw new Error("文書が開かれていません");
    if (erasing) {
      await api("POST", "/api/stamps/delete", { doc: v.docIndex, file: p.file, nm: p.nm }, 30000);
    } else {
      const mask = await maskBase64();
      // 版は、いま見ている絵を読み込む前に聞いたもの。その後に差し替えられていれば、サーバーが断る
      await api("POST", "/api/stamps", { doc: v.docIndex, file: p.file, version: p.version, page: p.page, x: p.x, y: p.y, mask }, 30000);
    }
    pending = null;
    clearMarks();
    mode = erasing ? "erase" : "stamp";
    setMsg(erasing ? "消しました" : "押しました。続けて押せます");
    await refresh();
  } catch (e) {
    pending = null;
    clearMarks();
    mode = erasing ? "erase" : "stamp";
    if (e.status === 401) {
      await end(false);
    } else {
      setMsg(e.message, true);
      if (e.status === 409) await refresh();
    }
  } finally {
    busy = false;
    showBar();
  }
}

function cancelPending() {
  if (busy || !mode.startsWith("confirm")) return; // 送っている最中は取り消さない（押す／消すはそのまま終える）
  pending = null;
  clearMarks();
  mode = mode === "confirm-erase" ? "erase" : "stamp";
  setMsg("");
  showBar();
}

function choose(next) {
  pending = null;
  clearMarks();
  mode = next;
  setMsg("");
  showBar();
  resetIdle();
}

// 設定の窓の「カード番号を調べる」（この端末のリーダーで、60秒だけ待つ）
function initCardCheck() {
  const out = $("card-check-result");
  let timer = null;
  let until = 0;
  const stop = () => {
    clearInterval(timer);
    timer = null;
  };
  $("card-reader-address").textContent = window.location.origin;
  $("card-check").addEventListener("click", () => {
    stop();
    until = Date.now() + 60000;
    out.textContent = "この端末のリーダーにカードをかざしてください（60秒）";
    timer = setInterval(async () => {
      if ($("settings").hidden) return stop();
      if (Date.now() > until) {
        stop();
        out.textContent = "時間切れです。もう一度［カード番号を調べる］を押してください";
        return;
      }
      try {
        const r = await api("GET", "/api/card/peek");
        const head = `サーバーから見たこの端末: ${r.ip}`;
        const warn = r.warnings && r.warnings.length ? `\nCSV の注意: ${r.warnings.join(" / ")}` : "";
        if (r.card) {
          stop();
          const state = isChangingId(r.card)
            ? "かざすたびに変わる番号です（スマートフォンなど）。登録しても使えません。カードをかざしてください"
            : r.user
              ? `登録済み: ${r.user.name}（${r.user.title}）`
              : "CSV に未登録です";
          out.textContent = `${head}\nカード番号: ${r.card}　${state}${warn}`;
        } else {
          out.textContent = `${head}\nカードを待っています…${warn}`;
        }
      } catch (e) {
        out.textContent = "確かめられませんでした: " + e.message;
      }
    }, 1000);
  });
}

export function initStamp() {
  setInterval(poll, POLL_MS);
  for (const el of [$("doc-canvas-wrap"), $("doc-grid")]) el.addEventListener("click", onTap, true);
  $("stamp-start").addEventListener("click", () => choose("stamp"));
  $("stamp-erase").addEventListener("click", () => choose("erase"));
  $("stamp-ok").addEventListener("click", confirm);
  $("stamp-cancel").addEventListener("click", cancelPending);
  $("stamp-end").addEventListener("click", () => end(true));
  // 見本を出したまま、ページ送り・拡大・3×2 の切り替えをしたら、見本は取り消す（位置がずれるため）
  $("documents").querySelector(".docs-foot").addEventListener("click", cancelPending, true);
  $("doc-canvas-wrap").addEventListener("wheel", cancelPending, { passive: true });
  $("doc-canvas-wrap").addEventListener("touchstart", e => {
    if (e.touches.length > 1) cancelPending();
  }, { passive: true });
  // 押す場所を探してページ送り・拡大・スクロールしているあいだも、押印を続ける
  for (const ev of ["pointerdown", "wheel", "keydown"]) {
    $("documents").addEventListener(ev, () => {
      if (who || unknown) resetIdle();
    }, { capture: true, passive: true });
  }
  // 文書を閉じたら（操作なしで戻ったときも）、押印も終わる
  new MutationObserver(() => {
    if (!docsOpen()) end(true);
  }).observe($("documents"), { attributes: true, attributeFilter: ["hidden"] });
  initCardCheck();
}

// 日付印の寸法と配置の計算（画面に依存しない部分）。単位は mm、y は印の中心から下向きが正
export const STAMP_MM = 20; // 直径（Acrobat の日付印と同じ）
export const LINE_MM = 0.35; // 線の太さ
export const R_MM = (STAMP_MM - LINE_MM) / 2; // 円の線の中心までの半径
export const BAND_MM = 3; // 横線は中心から上下 3mm（間隔 6mm）
export const MASK_PX = 472; // 20mm を約600dpiで描く
export const STAMP_PT = (STAMP_MM * 72) / 25.4; // PDF 上の長さ
const GAP_MM = 0.4; // 横線と文字のすき間
const SIDE_MM = 0.5; // 円と文字の左右のすき間
const MIN_MM = 1.4; // これより小さくはしない（入らなければ横に詰める）
const STEP_MM = 0.05;
const MIDDLE = (R_MM + BAND_MM) / 2; // 上下の段の真ん中
// 下の段（横線から下の弓形）の重心。所属・役職は長さによらずここに置くと、見た目で段の中央に見える
const LOWER_CENTER = (() => {
  const h = Math.sqrt(R_MM * R_MM - BAND_MM * BAND_MM);
  const area = R_MM * R_MM * Math.acos(BAND_MM / R_MM) - BAND_MM * h;
  return (2 / 3) * h ** 3 / area;
})();

export function chordHalf(y) {
  const v = R_MM * R_MM - y * y;
  return v > 0 ? Math.sqrt(v) : 0;
}

const room = edge => 2 * (chordHalf(edge) - SIDE_MM);

// w1: 文字の大きさ 1 のときの横幅。centers: 大きさ s のときの文字の中心の候補（前ほど優先）
function fitRow(w1, maxMm, centers) {
  for (let s = maxMm; s >= MIN_MM - 1e-9; s = Math.round((s - STEP_MM) * 1000) / 1000) {
    for (const c of centers) {
      const y = c(s);
      if (s * w1 <= room(Math.abs(y) + s / 2) + 1e-9) return { size: s, y, squeeze: 1 };
    }
  }
  const y = centers[centers.length - 1](MIN_MM);
  const fit = room(Math.abs(y) + MIN_MM / 2);
  return { size: MIN_MM, y, squeeze: w1 > 0 ? Math.min(1, fit / (MIN_MM * w1)) : 1 };
}

export function layoutStamp({ nameW, dateW, titleW }) {
  return {
    name: fitRow(nameW, 4.0, [() => -MIDDLE, s => -(BAND_MM + GAP_MM + s / 2)]),
    date: fitRow(dateW, 3.6, [() => 0]),
    title: fitRow(titleW, 3.2, [() => LOWER_CENTER]),
  };
}

// タッチした点（PDF の座標）にある印。重なっていれば後から押したもの
export function hitStamp(stamps, page, x, y) {
  for (let i = stamps.length - 1; i >= 0; i--) {
    const s = stamps[i];
    if (s.page === page && x >= s.rect[0] && x <= s.rect[2] && y >= s.rect[1] && y <= s.rect[3]) return s;
  }
  return null;
}

export function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

// かざすたびに変わる番号か（ISO14443 Type A の使い捨て番号は 08 で始まる4バイト。スマートフォンのタッチ決済などがこれで応える）
export function isChangingId(card) {
  return typeof card === "string" && /^08[0-9A-F]{6}$/.test(card);
}

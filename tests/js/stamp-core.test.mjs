import test from "node:test";
import assert from "node:assert/strict";
import { R_MM, BAND_MM, MASK_PX, STAMP_PT, chordHalf, layoutStamp, hitStamp, toBase64, isChangingId } from "../../static/js/stamp-core.mjs";

const fits = row => row.size * row.w1 * row.squeeze <= 2 * (chordHalf(Math.abs(row.y) + row.size / 2) - 0.5) + 1e-6;

function check(widths) {
  const lay = layoutStamp(widths);
  for (const [k, w1] of [["name", widths.nameW], ["date", widths.dateW], ["title", widths.titleW]]) {
    assert.ok(fits({ ...lay[k], w1 }), `${k} が円からはみ出す`);
    assert.ok(lay[k].size >= 1.4 - 1e-9, `${k} が小さすぎる`);
  }
  assert.ok(lay.name.y < -BAND_MM && lay.title.y > BAND_MM && lay.date.y === 0);
  assert.ok(Math.abs(lay.name.y) - lay.name.size / 2 >= BAND_MM - 1e-9, "苗字が横線にかかる");
  assert.ok(lay.title.y - lay.title.size / 2 >= BAND_MM - 1e-9, "所属が横線にかかる");
  return lay;
}

test("寸法: 直径20mm・PDF では 56.69pt・絵は472画素", () => {
  assert.equal(MASK_PX, 472);
  assert.ok(Math.abs(STAMP_PT - 56.6929) < 1e-3);
  assert.ok(Math.abs(chordHalf(0) - R_MM) < 1e-9);
  assert.equal(chordHalf(R_MM + 1), 0);
});

test("短い苗字は最大の大きさで、上の段の真ん中に入る", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 3 });
  assert.equal(lay.name.size, 4);
  assert.ok(Math.abs(lay.name.y + (R_MM + BAND_MM) / 2) < 1e-9);
  assert.equal(lay.date.size, 3.6);
});

test("所属・役職（7文字）は縮めて、横に詰めずに収める", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 7 });
  assert.ok(lay.title.size < 3.2 && lay.title.size > 1.4 && lay.title.squeeze === 1);
});

test("所属・役職は長さによらず、下の段の見た目の中央（横線のすぐ下ではない）に置く", () => {
  const ys = [3, 7, 10, 30].map(titleW => check({ nameW: 2, dateW: 4.6, titleW }).title.y);
  for (const y of ys) {
    assert.equal(y, ys[0]);
    assert.ok(y > 5.7 && y < 5.95, `所属の位置 ${y}mm`);
  }
});

test("とても長い所属（30文字）は最小の大きさで横に詰める", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 30 });
  assert.equal(lay.title.size, 1.4);
  assert.ok(lay.title.squeeze < 1);
});

test("当たり判定: 同じページで枠の中、重なりは後から押した印", () => {
  const a = { nm: "a", page: 1, rect: [0, 0, 50, 50] };
  const b = { nm: "b", page: 1, rect: [40, 40, 90, 90] };
  assert.equal(hitStamp([a, b], 1, 45, 45), b);
  assert.equal(hitStamp([a, b], 1, 10, 10), a);
  assert.equal(hitStamp([a, b], 2, 10, 10), null);
  assert.equal(hitStamp([a, b], 1, 95, 95), null);
});

test("Base64 は Node の Buffer と同じ（大きいものも）", () => {
  const bytes = new Uint8Array(100000).map((_, i) => (i * 7) % 256);
  assert.equal(toBase64(bytes), Buffer.from(bytes).toString("base64"));
});

test("かざすたびに変わる番号（08 で始まる8桁。スマートフォンなど）を見分ける", () => {
  for (const id of ["088CDA30", "08F09FAD", "0853BCC9"]) assert.equal(isChangingId(id), true, id);
  for (const id of ["011605008E1E5A03", "0123456789ABCDEF", "1234ABCD", "08123456789ABCDE", "", null]) assert.equal(isChangingId(id), false, String(id));
});

/**
 * 浮窗位置恢复的单元测试（E1）：拔掉副屏之后窗口不能"存在但看不见"。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  cascade,
  clampBounds,
  sanitizeBounds,
  type Bounds,
} from '../src/shared/window-bounds.ts';

const main = { x: 0, y: 0, width: 1920, height: 1080 };
const left = { x: -1600, y: 0, width: 1600, height: 900 };

const bounds = (patch: Partial<Bounds> = {}): Bounds => ({ x: 100, y: 100, width: 520, height: 720, ...patch });

test('正常范围内的窗口原样保留', () => {
  const kept = clampBounds(bounds(), [main]);
  assert.deepEqual(kept, bounds());
});

test('副屏被拔掉：居中回主屏，而不是留在屏幕外', () => {
  const onLeft = bounds({ x: -1500, y: 100 });
  const clamped = clampBounds(onLeft, [main]);
  assert.equal(clamped.x, Math.round((1920 - clamped.width) / 2));
  assert.equal(clamped.y, Math.round((1080 - clamped.height) / 2));
  assert.equal(clamped.width, onLeft.width);
});

test('只剩一条边露在屏幕内：整窗平移进来', () => {
  const mostlyOut = bounds({ x: 1900, y: 40 });
  const clamped = clampBounds(mostlyOut, [main]);
  assert.equal(clamped.x + clamped.width, 1920);
  assert.equal(clamped.y, 40);
});

test('副屏还在时，副屏上的窗口不动', () => {
  const onLeft = bounds({ x: -1400, y: 80 });
  const clamped = clampBounds(onLeft, [main, left]);
  assert.deepEqual(clamped, onLeft);
});

test('尺寸超过屏幕：收缩到屏幕大小，且不小于最小尺寸', () => {
  const huge = bounds({ width: 4000, height: 3000 });
  const clamped = clampBounds(huge, [main]);
  assert.equal(clamped.width, main.width);
  assert.equal(clamped.height, main.height);

  const tiny = bounds({ width: 10, height: 10 });
  const min = clampBounds(tiny, [main]);
  assert.equal(min.width, 420);
  assert.equal(min.height, 360);
});

test('没有屏幕信息时不动（避免误伤）', () => {
  const original = bounds({ x: -9999, y: -9999 });
  assert.deepEqual(clampBounds(original, []), original);
});

test('sanitizeBounds 只接受完整的数字坐标', () => {
  assert.equal(sanitizeBounds(null), null);
  assert.equal(sanitizeBounds({ x: 1, y: 2 }), null);
  assert.equal(sanitizeBounds({ x: 1, y: 2, width: 0, height: 100 }), null);
  assert.equal(sanitizeBounds({ x: '1', y: 2, width: 300, height: 400 }), null);
  const ok = sanitizeBounds({ x: 1.4, y: 2.6, width: 300, height: 400 });
  assert.deepEqual(ok, { x: 1, y: 3, width: 300, height: 400 });
  // 比默认值还小也照收（下限由 clampBounds 负责），避免同一规则写两遍
  const small = sanitizeBounds({ x: 0, y: 0, width: 10, height: 10 });
  assert.deepEqual(small, { x: 0, y: 0, width: 10, height: 10 });
  // 恢复出的"针眼窗"会被 clamp 抬到最小尺寸
  assert.deepEqual(clampBounds(small as Bounds, [main]).width >= 420, true);
});

test('级联错开', () => {
  assert.deepEqual(cascade(bounds({ x: 0, y: 0 }), 30), { x: 30, y: 30, width: 520, height: 720 });
});

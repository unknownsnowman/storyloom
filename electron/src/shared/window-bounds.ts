/**
 * 窗口位置恢复（E1，纯逻辑）：拔掉外接屏 / 改分辨率之后，浮窗不能跑到看不到的地方。
 *
 * 为什么这不是"小事"：作者常把资料浮窗放在副屏，拔掉副屏后 Windows 会保留旧坐标，
 * 于是窗口存在、也能 Alt+Tab 到，但**屏幕上什么都看不见**——只能重装/删配置才能救回来。
 * 所以每次开窗、以及显示器变化时，都要把保存的坐标夹回"当前真实存在的屏幕"。
 *
 * 规则（按顺序）：
 * 1. 与某个屏幕的交集面积 ≥ 阈值 → 直接用（允许压边，不折腾用户）
 * 2. 有交集但太小（只露一条边）→ 平移到那块屏幕上，并保证整窗可见
 * 3. 完全不在任何屏幕上（副屏被拔）→ 居中到主屏
 * 4. 尺寸超出屏幕 → 收缩（不能比最小尺寸还小）
 */

export interface Bounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface DisplayRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export const DEFAULT_READER_SIZE = { width: 520, height: 720 };
export const MIN_VISIBLE = 120;

function intersection(a: Bounds, b: DisplayRect): number {
  const left = Math.max(a.x, b.x);
  const top = Math.max(a.y, b.y);
  const right = Math.min(a.x + a.width, b.x + b.width);
  const bottom = Math.min(a.y + a.height, b.y + b.height);
  if (right <= left || bottom <= top) return 0;
  return (right - left) * (bottom - top);
}

function fitSize(bounds: Bounds, display: DisplayRect, minSize: { width: number; height: number }): Bounds {
  const width = Math.min(Math.max(bounds.width, minSize.width), display.width);
  const height = Math.min(Math.max(bounds.height, minSize.height), display.height);
  return { ...bounds, width, height };
}

function centerOn(display: DisplayRect, size: { width: number; height: number }): Bounds {
  return {
    x: Math.round(display.x + (display.width - size.width) / 2),
    y: Math.round(display.y + (display.height - size.height) / 2),
    width: size.width,
    height: size.height,
  };
}

export function sanitizeBounds(raw: unknown): Bounds | null {
  if (!raw || typeof raw !== 'object') return null;
  const data = raw as Record<string, unknown>;
  const nums = ['x', 'y', 'width', 'height'].map((key) => data[key]);
  if (!nums.every((value) => typeof value === 'number' && Number.isFinite(value))) return null;
  const [x, y, width, height] = nums as [number, number, number, number];
  if (width <= 0 || height <= 0) return null;
  // 这里只做"形状校验"，尺寸下限交给 clampBounds：两处规则只留一份
  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) };
}

/**
 * 把保存的窗口位置夹进当前屏幕集合。
 *
 * `displays[0]` 被当作主屏（调用方按 `screen.getPrimaryDisplay()` 排好序）。
 */
export function clampBounds(
  bounds: Bounds,
  displays: DisplayRect[],
  minSize: { width: number; height: number } = { width: 420, height: 360 },
): Bounds {
  const primary = displays[0];
  if (!primary) return bounds;

  let best: { display: DisplayRect; area: number } | null = null;
  for (const display of displays) {
    const area = intersection(bounds, display);
    if (!best || area > best.area) best = { display, area };
  }

  // 完全不在任何屏幕上（外接屏被拔）：居中回主屏
  if (!best || best.area === 0) {
    return centerOn(primary, fitSize(bounds, primary, minSize));
  }

  const target = fitSize(bounds, best.display, minSize);

  // 露出来的部分太小：整窗平移进那块屏幕（保留相对位置感，但不越界）
  if (best.area < MIN_VISIBLE * MIN_VISIBLE) {
    return {
      x: Math.min(Math.max(bounds.x, best.display.x), best.display.x + best.display.width - target.width),
      y: Math.min(Math.max(bounds.y, best.display.y), best.display.y + best.display.height - target.height),
      width: target.width,
      height: target.height,
    };
  }

  // 交集足够：只修"越界的那一边"，别把用户摆好的位置改掉
  const x = Math.min(bounds.x, best.display.x + best.display.width - target.width);
  const y = Math.min(bounds.y, best.display.y + best.display.height - target.height);
  return { x, y, width: target.width, height: target.height };
}

/** 同级浮窗一个接一个打开时错开一点，避免完全重叠。 */
export function cascade(bounds: Bounds, step = 24): Bounds {
  return { ...bounds, x: bounds.x + step, y: bounds.y + step };
}

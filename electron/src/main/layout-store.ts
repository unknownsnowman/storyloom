/**
 * 布局持久化（E1 补齐）：把**版本化布局树**（分割 / 标签组 / 隐藏 / 浮出 / 折叠）存到 `userData` 下的 JSON。
 *
 * 为什么由主进程写：渲染层 CSP 是 `connect-src 'none'` 且没有 Node 权限，
 * 想落盘只能走 IPC。写入用"临时文件 + 重命名"，避免半截文件把下次启动搞坏；
 * 读回来一律过 `normalizeDockLayout`：旧三栏配置会被迁移成树，坏文件回默认。
 */

import { app } from 'electron';
import { readFileSync, renameSync, writeFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';

import { BridgeError } from '../shared/errors.ts';
import { normalizeDockLayout, type DockLayout } from '../shared/dock-model.ts';

export function layoutPath(): string {
  return path.join(app.getPath('userData'), 'wenmo-layout.json');
}

/** 读布局：文件不存在/坏了都回默认（布局坏不该挡住写作）。 */
export function loadLayout(): DockLayout {
  try {
    const raw = readFileSync(layoutPath(), 'utf8');
    return normalizeDockLayout(JSON.parse(raw));
  } catch {
    return normalizeDockLayout(null);
  }
}

export function saveLayout(raw: unknown): DockLayout {
  if (typeof raw !== 'object' || raw === null) {
    throw new BridgeError('INVALID_REQUEST', '布局必须是对象', {});
  }
  const layout = normalizeDockLayout(raw);
  const target = layoutPath();
  mkdirSync(path.dirname(target), { recursive: true });
  const temp = `${target}.tmp`;
  writeFileSync(temp, JSON.stringify(layout, null, 2), 'utf8');
  renameSync(temp, target);
  return layout;
}

export function resetLayout(): DockLayout {
  const layout = normalizeDockLayout(null);
  saveLayout(layout);
  return layout;
}

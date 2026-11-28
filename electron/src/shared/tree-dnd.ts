/**
 * 跨卷拖放的落点计算（E1，纯逻辑）。
 *
 * 拖放的语义只有一句：**"把这一章放进 V 卷第 k 位"**。麻烦都在边界上：
 *
 * 1. 同一卷内拖动时，"第 k 位"是相对于**移走自己之后**的列表算的，
 *    否则往下拖一位会被算成没动
 * 2. 落到卷标题（不是某一章）上 = 放到该卷最后
 * 3. 算完与现状一样就是空操作：不该发请求、也不该动 `global_index`
 *
 * 后端 `chapters.move` 的 `index` 是 1 起算的位置；这里的函数返回 0 起算的
 * `position`（= index - 1 的语义），调用方只加 1。
 */

import type { ProjectTree } from './types.ts';

export interface DropPlan {
  volumeId: string;
  /** 1 起算，直接给后端 `POST /api/chapters/{id}/move` 的 `index` */
  index: number;
  /** 跨卷（true）还是卷内重排（false）——界面文案要用 */
  crossVolume: boolean;
}

export interface DropTarget {
  volumeId: string;
  /** 落点所在的章（0 起算）；`null` = 落在卷标题/空白处 = 该卷末尾 */
  beforeIndex: number | null;
}

export function findVolumeOf(tree: ProjectTree, chapterId: string): string | null {
  for (const volume of tree.volumes) {
    if (volume.chapters.some((chapter) => chapter.id === chapterId)) return volume.id;
  }
  return null;
}

export function planDrop(tree: ProjectTree, chapterId: string, target: DropTarget): DropPlan | null {
  const sourceVolumeId = findVolumeOf(tree, chapterId);
  const targetVolume = tree.volumes.find((volume) => volume.id === target.volumeId);
  if (!sourceVolumeId || !targetVolume) return null;

  const sourceVolume = tree.volumes.find((volume) => volume.id === sourceVolumeId);
  const sourceIndex = sourceVolume ? sourceVolume.chapters.findIndex((chapter) => chapter.id === chapterId) : -1;
  if (sourceIndex < 0) return null;

  // 同卷内先把自己摘掉，再按"落点在剩下的第几章之前"算位置
  const rest = targetVolume.chapters.filter((chapter) => chapter.id !== chapterId);
  const before =
    target.beforeIndex === null ? rest.length : Math.max(0, Math.min(target.beforeIndex, rest.length));

  if (targetVolume.id === sourceVolumeId) {
    // 卷内移动：落点索引是相对"含自己"的列表给的，摘掉自己之后要相应修正
    const sameListIndex = target.beforeIndex === null ? sourceVolume!.chapters.length : target.beforeIndex;
    const adjusted = sameListIndex > sourceIndex ? sameListIndex - 1 : sameListIndex;
    if (adjusted === sourceIndex) return null;
    return { volumeId: targetVolume.id, index: Math.max(0, Math.min(adjusted, rest.length)) + 1, crossVolume: false };
  }

  return { volumeId: targetVolume.id, index: before + 1, crossVolume: true };
}

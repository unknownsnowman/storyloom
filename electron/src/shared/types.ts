/**
 * 与后端 `api/schemas/*` 对齐的响应类型（只放前端真正用到的字段）。
 *
 * 这些类型由真实的契约测试盯着：`tests/contract.test.ts` 拿 Python 端生成的
 * `tests/fixtures/api-contract.json` 逐字段核对，后端改字段名会先在这里炸。
 */

export interface Project {
  id: string;
  title: string;
  description: string;
  local_only: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChapterNode {
  id: string;
  title: string;
  order_index: number;
  global_index: number;
  status: string;
  current_revision: number;
  finalized_revision?: number | null;
  word_count: number;
}

export interface VolumeNode {
  id: string;
  title: string;
  order_index: number;
  chapters: ChapterNode[];
}

export interface ProjectTree {
  project: Project;
  volumes: VolumeNode[];
  chapter_count: number;
  total_word_count: number;
}

/** 样式使用 UTF-16 区间。段落格式的 start 和 end 相同，指向段首。 */
export interface InlineFormat {
  start: number;
  end: number;
  size?: number;
  color?: string;
  bold?: boolean;
  italic?: boolean;
  align?: 'left' | 'center' | 'right';
  indent?: boolean;
}

export type PlanningKind = 'outline' | 'design';

export interface PlanningSummary {
  id: string;
  project_id: string;
  kind: PlanningKind;
  title: string;
  version: number;
}

export interface PlanningDocument extends PlanningSummary {
  content: string;
  formats: InlineFormat[] | null;
}

export interface Chapter {
  formats?: InlineFormat[] | null;
  id: string;
  project_id: string;
  volume_id: string;
  title: string;
  order_index: number;
  global_index: number;
  status: string;
  current_revision: number;
  finalized_revision?: number | null;
  word_count: number;
  content?: string | null;
  content_hash?: string | null;
}

export interface Revision {
  revision: number;
  created_by: string;
  word_count: number;
  content_hash: string;
  created_at: string;
  content?: string | null;
  diff?: Record<string, unknown> | null;
}

export interface Volume {
  id: string;
  project_id: string;
  title: string;
  order_index: number;
  chapter_count: number;
}

/** 后端错误体（所有错误都是这个形状，前端只按 `code` 分支）。 */
export interface ApiErrorBody {
  code: string;
  message: string;
  context: Record<string, unknown>;
}

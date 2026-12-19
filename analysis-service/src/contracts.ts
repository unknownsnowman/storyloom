import { z } from 'zod';

export const uuid = z.uuid();

const angles = ['storyline', 'character', 'relation', 'setting', 'event', 'foreshadow', 'scene'] as const;
export const submission = z.strictObject({
  mode: z.enum(['overview', 'continuous', 'detailed']),
  angles: z.array(z.enum(angles)).max(7).nullish(),
  start_chapter: z.int().positive().nullish(),
  end_chapter: z.int().positive().nullish(),
  request_id: uuid.nullish(),
  character_arcs: z.boolean().optional(),
});
export type Submission = z.infer<typeof submission>;

export const pagination = z.object({
  offset: z.string().regex(/^\d+$/).transform(Number).pipe(z.int().nonnegative()).default(0),
  limit: z.string().regex(/^\d+$/).transform(Number).pipe(z.int().min(1).max(10)).default(5),
});

export class AnalysisError extends Error {
  readonly status: number;
  readonly code: string;
  readonly context: Record<string, unknown>;

  constructor(status: number, code: string, message: string, context: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.context = context;
  }
}

export function notFound(kind: string, id: string): AnalysisError {
  return new AnalysisError(404, 'NOT_FOUND', `${kind} 不存在`, { kind, id });
}

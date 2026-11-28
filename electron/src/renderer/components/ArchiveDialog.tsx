/**
 * 归档消息选择（E4）：跨会话多选，一次登记一个归档批次。
 *
 * 三条与后端一致的硬规则：
 * 1. **来源必须有**：一条都没选会被后端 422（`archive_source_invalid`）拒掉，界面先挡
 * 2. **已结案的线不能再归档**：后端 409 `STORYLINE_CLOSED`，界面提示"先重新开启"
 * 3. **幂等靠 request_key**：每次提交生成一个 key，重复点击不会建出两个批次
 *
 * 为什么跨会话：作者常在 A 会话聊剧情、B 会话推文风，归档要能把两边的结论一起沉淀。
 */

import { useCallback, useEffect, useMemo, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import { call } from '../api/client.ts';

interface SessionRow {
  id: string;
  title: string | null;
  write_target_chapter_id: string | null;
}

interface MessageRow {
  id: string;
  role: string;
  parts: Array<Record<string, unknown>>;
  created_at: string;
}

interface LoadedSession {
  session: SessionRow;
  messages: MessageRow[] | null;
  error: string | null;
}

export interface ArchiveDialogProps {
  projectId: string;
  storylineId: string;
  storylineTitle: string;
  currentSessionId: string | null;
  onClose: () => void;
  onStatus: (text: string) => void;
  onArchived: () => void;
}

function messageText(message: MessageRow): string {
  return message.parts
    .filter((part) => part['type'] === 'text' && typeof part['text'] === 'string')
    .map((part) => String(part['text']))
    .join('\n')
    .trim();
}

/** 只有作者/助手的话能进归档（工具结果、系统提示不是"作者说过的话"）。 */
function archivable(message: MessageRow): boolean {
  return message.role === 'user' || message.role === 'assistant';
}

export function ArchiveDialog(props: ArchiveDialogProps): React.JSX.Element {
  const [sessions, setSessions] = useState<LoadedSession[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [requestKey] = useState(() => `archive-${Date.now().toString(36)}`);

  const patchSession = useCallback((sessionId: string, patch: Partial<LoadedSession>) => {
    setSessions((prev) => prev.map((item) => (item.session.id === sessionId ? { ...item, ...patch } : item)));
  }, []);

  const fetchMessages = useCallback(
    async (sessionId: string): Promise<MessageRow[]> => {
      const result = await call<MessageRow[]>({ action: 'sessions.messages', sessionId });
      if (!result.ok) {
        patchSession(sessionId, { error: errorText(result.code), messages: [] });
        return [];
      }
      const rows = result.data.filter(archivable);
      patchSession(sessionId, { messages: rows, error: null });
      return rows;
    },
    [patchSession],
  );

  // 打开时：拉会话列表，默认勾上当前会话
  useEffect(() => {
    void (async () => {
      const result = await call<SessionRow[]>({ action: 'sessions.list', projectId: props.projectId });
      if (!result.ok) {
        props.onStatus(errorText(result.code));
        return;
      }
      const loaded: LoadedSession[] = result.data.map((session) => ({ session, messages: null, error: null }));
      setSessions(loaded);
      const target = props.currentSessionId && loaded.some((item) => item.session.id === props.currentSessionId)
        ? props.currentSessionId
        : loaded[0]?.session.id;
      if (!target) return;
      const rows = await fetchMessages(target);
      if (rows.length) {
        setSelected(new Set(rows.map((row) => row.id)));
      }
    })();
    // 只在打开时拉一次：切换会话/故事线不是这个对话框的职责
  }, []);

  const toggleSession = async (sessionId: string): Promise<void> => {
    const entry = sessions.find((item) => item.session.id === sessionId);
    if (!entry) return;
    const alreadyOn = entry.messages !== null;
    if (alreadyOn) {
      // 再点一次 = 整段会话移出选择（消息也一起取消）
      setSessions((prev) =>
        prev.map((item) => (item.session.id === sessionId ? { ...item, messages: null } : item)),
      );
      setSelected((prev) => {
        const next = new Set(prev);
        for (const row of entry.messages ?? []) next.delete(row.id);
        return next;
      });
      return;
    }
    const rows = await fetchMessages(sessionId);
    setSelected((prev) => {
      const next = new Set(prev);
      for (const row of rows) next.add(row.id);
      return next;
    });
  };

  const toggleMessage = (messageId: string): void => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(messageId)) next.delete(messageId);
      else next.add(messageId);
      return next;
    });
  };

  const selectedSessions = useMemo(
    () => sessions.filter((item) => (item.messages ?? []).some((row) => selected.has(row.id))).length,
    [selected, sessions],
  );

  const submit = async (): Promise<void> => {
    if (selected.size === 0) {
      props.onStatus('先勾选至少一条消息再归档');
      return;
    }
    setBusy(true);
    const result = await call<{ batch_id: string; status: string }>({
      action: 'storylines.archive',
      storylineId: props.storylineId,
      messageIds: [...selected],
      requestKey,
    });
    setBusy(false);
    if (!result.ok) {
      props.onStatus(
        result.code === 'STORYLINE_CLOSED'
          ? '这条故事线已结案：先「重新开启」再归档（结案后的线不再吸收新材料）'
          : errorText(result.code),
      );
      return;
    }
    props.onStatus(`已登记归档任务：${selected.size} 条消息（${selectedSessions} 个会话），生成候选后在这里审核`);
    props.onArchived();
    props.onClose();
  };

  return (
    <div className="dialog-backdrop" data-testid="archive-dialog">
      <div className="dialog archive-dialog">
        <h3>归档消息 →《{props.storylineTitle}》</h3>
        <p className="hint">
          可以跨会话勾选。归档只是登记来源，候选条目还要在这里审核确认后才进上下文。
        </p>

        <div className="archive-sessions" data-testid="archive-sessions">
          {sessions.map((item) => {
            const checked = item.messages !== null;
            return (
              <div key={item.session.id} className="archive-session">
                <label data-testid={`archive-session-${item.session.id}`}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={busy}
                    onChange={() => void toggleSession(item.session.id)}
                  />
                  {item.session.title || '未命名会话'}
                  {item.error ? <span className="warn-text">（{item.error}）</span> : null}
                </label>
                {item.messages && item.messages.length ? (
                  <ul className="list" data-testid={`archive-messages-${item.session.id}`}>
                    {item.messages.map((row) => (
                      <li key={row.id}>
                        <label data-testid={`archive-message-${row.id}`}>
                          <input
                            type="checkbox"
                            checked={selected.has(row.id)}
                            disabled={busy}
                            onChange={() => toggleMessage(row.id)}
                          />
                          <span className="hint">[{row.role === 'user' ? '作者' : '助手'}]</span>{' '}
                          {messageText(row).slice(0, 80) || '（空消息）'}
                        </label>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {item.messages && item.messages.length === 0 ? (
                  <p className="hint">这个会话没有可归档的消息</p>
                ) : null}
              </div>
            );
          })}
          {sessions.length === 0 ? <p className="hint">这部作品还没有会话</p> : null}
        </div>

        <div className="dialog-foot">
          <span className="hint" data-testid="archive-count">
            已选 {selected.size} 条（{selectedSessions} 个会话）
          </span>
          <span className="grow" />
          <button type="button" onClick={props.onClose} disabled={busy} data-testid="cancel-archive">
            取消
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => void submit()}
            disabled={busy || selected.size === 0}
            data-testid="submit-archive"
          >
            登记归档
          </button>
        </div>
      </div>
    </div>
  );
}

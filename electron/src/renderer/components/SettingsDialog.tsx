/**
 * 设置（E3 收尾）：凭据 / 连接测试 / 默认模型 / 「仅本地模型」/ 向量化状态。
 *
 * 三条与后端一致的硬约束：
 * - **密钥永不回显**：列表里只有 `has_key` + 末 4 位；新增/修改才提交明文
 * - **默认模型必须显式选**：不做"自动挑第一个"的猜测
 * - 「仅本地」在**作品**上：勾上之后后端在发出请求前拦外网调用（界面只是开关）
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import { call } from '../api/client.ts';

export interface CredentialView {
  id: string;
  label: string;
  base_url: string;
  protocol: string;
  status: string;
  has_key: boolean;
  key_hint: string | null;
  verified_at: string | null;
  last_error: string | null;
  models: string[];
}

export interface PresetView {
  id: string;
  label: string;
  base_url: string;
  protocol: string;
  default_models: string[];
  requires_key: boolean;
}

export interface EmbeddingStatusView {
  backend: string;
  model: string;
  signature: string;
  local_only: boolean;
  available: boolean;
  hint: string | null;
}

export interface SettingsDialogProps {
  projectId: string | null;
  projectTitle: string;
  localOnly: boolean;
  onClose: () => void;
  onDefaultChanged?: () => void;
  onProjectPolicyChanged: (localOnly: boolean) => void;
}

export function SettingsDialog({
  projectId,
  projectTitle,
  localOnly,
  onClose,
  onDefaultChanged,
  onProjectPolicyChanged,
}: SettingsDialogProps): React.JSX.Element {
  const [credentials, setCredentials] = useState<CredentialView[]>([]);
  const [presets, setPresets] = useState<PresetView[]>([]);
  const [embedding, setEmbedding] = useState<EmbeddingStatusView | null>(null);
  const [status, setStatus] = useState('正在读取设置…');
  const [busy, setBusy] = useState(false);

  const [label, setLabel] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [protocol, setProtocol] = useState('openai');
  const [apiKey, setApiKey] = useState('');
  const [models, setModels] = useState('');
  const [savedDefault, setSavedDefault] = useState<{ credential_id: string; model_name: string } | null>(null);
  const [preferred, setPreferred] = useState<Record<string, string>>({});

  const reload = useCallback(async () => {
    const [cred, pre, emb, modelOptions] = await Promise.all([
      call<CredentialView[]>({ action: 'settings.credentials' }),
      call<PresetView[]>({ action: 'settings.providerPresets' }),
      call<EmbeddingStatusView>({ action: 'settings.embedding' }),
      call<Array<{ credential_id: string; model_name: string; is_default: boolean }>>({ action: 'models.list' }),
    ]);
    if (cred.ok) setCredentials(cred.data);
    else setStatus(errorText(cred.code));
    if (pre.ok) setPresets(pre.data);
    if (emb.ok) setEmbedding(emb.data);
    if (modelOptions.ok) setSavedDefault(modelOptions.data.find((item) => item.is_default) ?? null);
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const applyPreset = (presetId: string): void => {
    const preset = presets.find((item) => item.id === presetId);
    if (!preset) return;
    setBaseUrl(preset.base_url);
    setProtocol(preset.protocol);
    setModels(preset.default_models.join(', '));
    setLabel(preset.label);
  };

  const createCredential = async (): Promise<void> => {
    const modelList = models
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);
    setBusy(true);
    const result = await call<CredentialView>({
      action: 'settings.createCredential',
      label: label.trim(),
      baseUrl: baseUrl.trim(),
      protocol,
      ...(apiKey.trim() ? { apiKey: apiKey.trim() } : {}),
      ...(modelList.length ? { models: modelList } : {}),
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    setStatus(`已保存凭据「${result.data.label}」（密钥只在后端保存，不会再回显）`);
    setLabel('');
    setBaseUrl('');
    setApiKey('');
    setModels('');
    await reload();
  };

  const testCredential = async (credential: CredentialView): Promise<void> => {
    setBusy(true);
    const result = await call<{ ok: boolean; message: string; latency_ms: number; models: string[] }>({
      action: 'settings.testCredential',
      credentialId: credential.id,
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    setStatus(
      result.data.ok
        ? `连接成功（${result.data.latency_ms}ms${result.data.models.length ? `，可用模型 ${result.data.models.length} 个` : ''}）`
        : `连接失败：${result.data.message}`,
    );
    await reload();
  };

  const setDefault = async (credential: CredentialView): Promise<void> => {
    const modelName = preferred[credential.id] ?? (savedDefault?.credential_id === credential.id ? savedDefault.model_name : credential.models[0]) ?? '';
    if (!modelName) {
      setStatus('这个凭据还没有可用模型：先在连接测试里拿到模型列表，或手工在凭据里填模型名');
      return;
    }
    setBusy(true);
    const result = await call<Record<string, unknown>>({
      action: 'settings.setModelPreference',
      credentialId: credential.id,
      modelName,
    });
    setBusy(false);
    if (result.ok) {
      setSavedDefault({ credential_id: credential.id, model_name: modelName });
      onDefaultChanged?.();
    }
    setStatus(result.ok ? `默认模型已设为 ${credential.label} · ${modelName}` : errorText(result.code));
  };

  const removeCredential = async (credential: CredentialView): Promise<void> => {
    setBusy(true);
    const result = await call<Record<string, unknown>>({ action: 'settings.deleteCredential', credentialId: credential.id });
    setBusy(false);
    setStatus(result.ok ? `已删除凭据「${credential.label}」` : errorText(result.code));
    await reload();
  };

  const toggleLocalOnly = async (next: boolean): Promise<void> => {
    if (!projectId) return;
    setBusy(true);
    const result = await call<Record<string, unknown>>({
      action: 'projects.patch',
      projectId,
      localOnly: next,
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    onProjectPolicyChanged(next);
    setStatus(next ? '这个作品已设为「仅本地模型」：外部调用会在发出前被拦下' : '已取消「仅本地模型」');
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="settings-dialog">
      <div className="modal">
        <h2>模型设置</h2>
        <div className="modal-body">
          <p className="hint">
            密钥只在服务端加密保存，界面只显示末 4 位；切换凭据不影响已产生的修订。
          </p>

          <table className="settings-table" data-testid="credential-list">
            <thead>
              <tr>
                <th>凭据</th>
                <th>端点</th>
                <th>状态</th>
                <th>模型</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {credentials.map((credential) => (
                <tr key={credential.id} data-testid={`credential-${credential.id}`}>
                  <td>
                    {credential.label}
                    <div className="hint">
                      {credential.has_key ? `密钥 ****${credential.key_hint ?? ''}` : '无密钥（本地端点）'}
                    </div>
                  </td>
                  <td className="mono">
                    {credential.protocol} · {credential.base_url}
                  </td>
                  <td>
                    {credential.status}
                    {credential.last_error ? <div className="warn-text">{credential.last_error}</div> : null}
                  </td>
                  <td>
                    <select
                      value={preferred[credential.id] ?? (savedDefault?.credential_id === credential.id ? savedDefault.model_name : credential.models[0]) ?? ''}
                      onChange={(event) =>
                        setPreferred((prev) => ({ ...prev, [credential.id]: event.target.value }))
                      }
                      data-testid={`credential-models-${credential.id}`}
                    >
                      {(credential.models.length ? credential.models : ['']).map((model, index) => (
                        <option key={`${model}-${index}`} value={model}>
                          {model || '（无模型信息）'}{savedDefault?.credential_id === credential.id && savedDefault.model_name === model ? '（默认）' : ''}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="row-actions">
                    <button type="button" onClick={() => void testCredential(credential)} disabled={busy}>
                      测试连接
                    </button>
                    <button type="button" onClick={() => void setDefault(credential)} disabled={busy}>
                      设为默认
                    </button>
                    <button type="button" className="danger" onClick={() => void removeCredential(credential)} disabled={busy}>
                      删除
                    </button>
                  </td>
                </tr>
              ))}
              {credentials.length === 0 ? (
                <tr>
                  <td colSpan={5} className="hint">
                    还没有凭据：下面新增一个（DeepSeek 等 OpenAI 兼容端点都可以）
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>

          <h3>新增凭据</h3>
          <div className="settings-form">
            <label className="field">
              预设
              <select onChange={(event) => applyPreset(event.target.value)} defaultValue="" data-testid="preset-select">
                <option value="">（不使用预设）</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              名称
              <input value={label} onChange={(event) => setLabel(event.target.value)} data-testid="credential-label" />
            </label>
            <label className="field">
              端点
              <input
                value={baseUrl}
                onChange={(event) => setBaseUrl(event.target.value)}
                placeholder="https://api.deepseek.com/v1"
                data-testid="credential-base-url"
              />
            </label>
            <label className="field">
              协议
              <select value={protocol} onChange={(event) => setProtocol(event.target.value)} data-testid="credential-protocol">
                <option value="openai">openai（公网）</option>
                <option value="local">local（本机 / 局域网）</option>
              </select>
            </label>
            <label className="field">
              API Key（本机端点可留空）
              <input
                type="password"
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                data-testid="credential-api-key"
              />
            </label>
            <label className="field">
              模型名（逗号分隔）
              <input
                value={models}
                onChange={(event) => setModels(event.target.value)}
                placeholder="deepseek-chat, deepseek-reasoner"
                data-testid="credential-models"
              />
            </label>
            <button type="button" className="primary" onClick={() => void createCredential()} disabled={busy} data-testid="create-credential">
              保存凭据
            </button>
          </div>

          <h3>作品策略</h3>
          <label className="field checkbox-field">
            <input
              type="checkbox"
              checked={localOnly}
              onChange={(event) => void toggleLocalOnly(event.target.checked)}
              disabled={!projectId || busy}
              data-testid="local-only-toggle"
            />
            这个作品「仅本地模型」（{projectTitle || '未选作品'}）：勾选后外部模型调用会在发出前被拦下
          </label>

          <h3>向量化</h3>
          <p className="hint" data-testid="embedding-status">
            {embedding
              ? `${embedding.backend} · ${embedding.model}（${embedding.signature}）· ${
                  embedding.available ? '可用' : `不可用：${embedding.hint ?? '原因未知'}`
                }${embedding.local_only ? ' · 仅本地' : ''}`
              : '读取中…'}
          </p>
        </div>
        <div className="modal-foot">
          <span className="status-text" data-testid="settings-status">
            {status}
          </span>
          <span className="grow" />
          <button type="button" onClick={onClose} data-testid="close-settings">
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}

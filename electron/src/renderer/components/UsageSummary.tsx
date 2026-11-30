import { useEffect, useState } from 'react';
import { call } from '../api/client.ts';

interface UsageTotals {
  calls: number;
  reported_calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cached_input_tokens: number | null;
  cache_measured_input_tokens: number | null;
  cache_reported_calls: number;
}

interface UsageReport {
  total: UsageTotals;
  by_category: Array<UsageTotals & { category: string }>;
}

const labels: Record<string, string> = {
  conversation: '对话',
  analyze_book: '全书分析',
  archive_storyline: '故事线归档',
  extract_assets: '资产抽取',
  ingest_document: '资料入库',
  reference_search: '资料检索',
};

const number = new Intl.NumberFormat('zh-CN');
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });

function tokens(value: number | null): string {
  return value === null ? '—' : number.format(value);
}

function UsageCounts({ usage }: { usage: UsageTotals }) {
  const measured = usage.cache_measured_input_tokens;
  const cached = usage.cached_input_tokens;
  return (
    <>
      输入 {tokens(usage.input_tokens)} · 输出 {tokens(usage.output_tokens)} · 合计 {tokens(usage.total_tokens)} token
      {' · 缓存 '}{measured && cached !== null
        ? `${percent.format(cached / measured)}（${tokens(cached)} / ${tokens(measured)} 输入 token）`
        : '暂无命中数据'}
      {' · '}{usage.reported_calls}/{usage.calls} 次返回用量
      {usage.cache_reported_calls > 0 && usage.cache_reported_calls < usage.calls &&
        ` · ${usage.cache_reported_calls}/${usage.calls} 次返回缓存数据`}
    </>
  );
}

export function UsageSummary({ projectId, operationId, conversationId, refreshKey, label, breakdown = false }: {
  projectId: string;
  operationId?: string;
  conversationId?: string;
  refreshKey?: string | number;
  label: string;
  breakdown?: boolean;
}) {
  const scope = `${projectId}/${operationId ?? ''}/${conversationId ?? ''}`;
  const [loaded, setLoaded] = useState<{ scope: string; report: UsageReport | null } | null>(null);
  useEffect(() => {
    let current = true;
    void call<UsageReport>({
      action: 'usage.get', projectId,
      ...(operationId ? { operationId } : {}),
      ...(conversationId ? { conversationId } : {}),
    }).then((result) => {
      if (current) setLoaded({ scope, report: result.ok ? result.data : null });
    });
    return () => { current = false; };
  }, [projectId, operationId, conversationId, refreshKey, scope]);

  if (loaded?.scope !== scope) return null;
  const report = loaded.report;
  return (
    <div className="model-usage" data-testid="model-usage">
      <strong>{label}</strong>
      <p className="hint">
        {report === null ? '暂时无法读取用量' : !report.total.calls ? '暂无已记录的模型调用' : <UsageCounts usage={report.total} />}
      </p>
      {breakdown && !!report?.by_category.length && (
        <ul className="list">
          {report.by_category.map((row) => (
            <li key={row.category}><strong>{labels[row.category] ?? row.category}</strong><p className="hint"><UsageCounts usage={row} /></p></li>
          ))}
        </ul>
      )}
    </div>
  );
}

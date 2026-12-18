type Evidence = { id: string; version: number; kind: string; title: string; source: string; time: string; raw: string; relation: string };
export type IssueEvidence = { entries: Evidence[]; reviewed: number; delivered: number };

export function initialEvidence(issueId: string, title: string, service: string, version: number, source: string, hasSession: boolean): IssueEvidence {
  const entries = Array.from({ length: version }, (_, index): Evidence => {
    const v = index + 1;
    return {
      id: `${issueId}-EV-${String(v).padStart(3, '0')}`, version: v,
      kind: v === 1 ? '首次发现' : v === 2 ? '影响扩大' : '补充证据',
      title: v === 1 ? title : v === 2 ? '相同异常扩展到更多实例' : '重启后仍出现相同异常',
      source, time: `14:${String(20 + index * 6).padStart(2, '0')}`,
      raw: v === 1 ? `[ERROR] ${service}: ${title}` : v === 2 ? `[ERROR] ${service}: 相同异常在 instance-02、instance-03 上出现。` : `[ALERT] ${service}: 实例已重启，健康检查后仍检测到同类异常。`,
      relation: v === 1 ? '建立问题，保留原始告警。' : v === 2 ? '补充 v1：影响范围扩大，原告警保持不变。' : `补充 v${v - 1}：重启未消除异常，需要重新评估恢复情况。`,
    };
  });
  return { entries, reviewed: hasSession ? 1 : 0, delivered: hasSession ? Math.min(2, version) : 0 };
}


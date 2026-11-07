/** The node session a platform fact points at, or undefined when it names no node attempt. */
export function platformFactTarget(fact: Record<string, unknown>): string | undefined {
  const { execution_flow_run_id: run, node_run_id: nodeRun, node_attempt_id: attempt } = fact;
  if (typeof run !== 'string' || typeof nodeRun !== 'string' || typeof attempt !== 'string') return undefined;
  if (!run || !nodeRun || !attempt) return undefined;
  return `/flow-runs/${encodeURIComponent(run)}/nodes/${encodeURIComponent(nodeRun)}/attempts/${encodeURIComponent(attempt)}/agent-sessions`;
}

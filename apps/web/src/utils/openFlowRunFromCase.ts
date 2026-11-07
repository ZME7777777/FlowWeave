import { withoutDeploymentBase } from '../deploymentPath';

/** Open a FlowRun page from a Case view and remember where the back button should return. */
export function openFlowRunFromCase(path: string, onNavigate: (path: string, replace?: boolean) => void) {
  const state = { ...(window.history.state ?? {}), flowweavePendingReturn: { path: `${withoutDeploymentBase(window.location.pathname)}${window.location.search}${window.location.hash}`, view: 'cases' } };
  window.history.replaceState(state, '', window.location.href);
  onNavigate(path);
}

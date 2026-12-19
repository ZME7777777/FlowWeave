import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api, responseConfigurationApi } from '../api/client';
import { CapabilityManager } from '../components/agent-session/CapabilityManager';
import { LaunchOptionMenu } from '../components/LaunchOptionMenu';

type Role = 'triage' | 'handler';
export function ResponseAgentConfiguration({ spaceId, role, rowVersion, onSaved }: {
  spaceId: string; role: Role; rowVersion?: number; onSaved: (rowVersion: number) => void;
}) {
  const queryClient = useQueryClient();
  const initialized = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const configuration = useQuery({ queryKey: ['response-configuration', spaceId, role], queryFn: () => responseConfigurationApi.read(spaceId, role) });
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const [providerId, setProviderId] = useState('');
  const [modelName, setModelName] = useState('');
  const [effort, setEffort] = useState('');
  const [instructions, setInstructions] = useState('');
  const [capabilities, setCapabilities] = useState<string[]>([]);
  const [credentials, setCredentials] = useState<string[]>([]);
  const [version, setVersion] = useState(0);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState('');
  const [configOpen, setConfigOpen] = useState(false);
  useEffect(() => {
    if (!configuration.data || initialized.current) return;
    initialized.current = true;
    const value = configuration.data.configuration;
    setProviderId(value.model_provider_id ?? ''); setModelName(value.model_name ?? '');
    setEffort(value.reasoning_effort ?? ''); setInstructions(value.instructions ?? '');
    setCapabilities(value.capability_version_ids ?? []); setCredentials(value.credential_ids ?? []);
    setVersion(configuration.data.row_version);
  }, [configuration.data]);
  const provider = providers.data?.find(item => item.id === providerId);
  const models = provider?.models.filter(item => item.enabled) ?? [];
  const model = models.find(item => item.model_name === modelName);
  if (configuration.isLoading || providers.isLoading) return <p role="status">正在读取配置…</p>;
  if (configuration.error || providers.error) return <p role="alert">无法读取 Agent 配置。<button type="button" onClick={() => { void configuration.refetch(); void providers.refetch(); }}>重试</button></p>;
  return <form className="rs-settings-form" onSubmit={async event => {
    event.preventDefault(); if (pending || !model) return; setPending(true); setNotice('');
    try {
      const value = await responseConfigurationApi.save(spaceId, role, rowVersion ?? version, {
        model_provider_id: providerId, model_name: modelName, reasoning_effort: effort || null,
        instructions, capability_version_ids: capabilities, credential_ids: credentials,
      });
      if (!mounted.current) return;
      setVersion(value.row_version); onSaved(value.row_version); setNotice('配置已保存');
      queryClient.setQueryData(['response-configuration', spaceId, role], {
        configuration: { model_provider_id: providerId, model_name: modelName,
          reasoning_effort: effort || null, instructions, capability_version_ids: capabilities,
          credential_ids: credentials }, row_version: value.row_version,
      });
    } catch (error) { if (mounted.current) setNotice(error instanceof Error ? error.message : '保存失败'); }
    finally { if (mounted.current) setPending(false); }
  }}>
    <div className="rs-form-grid">
      <label>模型供应商<LaunchOptionMenu label="模型供应商" value={providerId} options={(providers.data ?? []).filter(item => item.available_for_nodes).map(item => ({ value: item.id, label: item.name }))} onChange={value => { setProviderId(value); setModelName(''); setEffort(''); }}/></label>
      <label>模型名称<LaunchOptionMenu label="模型名称" value={modelName} options={models.map(item => ({ value: item.model_name, label: item.model_name }))} onChange={value => { setModelName(value); setEffort(''); }}/></label>
      <label>思考程度<LaunchOptionMenu label="思考程度" value={effort} options={[{ value: '', label: '模型默认值' }, ...(model?.supported_reasoning_efforts ?? []).map(value => ({ value, label: value }))]} onChange={setEffort}/></label>
    </div>
    <label>会话配置<button type="button" className="secondary" onClick={() => setConfigOpen(true)}>能力 {capabilities.length} · 认证 {credentials.length}</button></label>
    <label>{role === 'triage' ? '分诊要求' : '处理要求'}<textarea value={instructions} onChange={event => setInstructions(event.target.value)}/></label>
    <footer><span role="status">{notice}</span><button className="primary" disabled={pending || !model || !version}>{pending ? '保存中…' : '保存配置'}</button></footer>
    {configOpen && <CapabilityManager configurationPreset workspaceId="" draftCapabilityIds={capabilities} draftCredentialIds={credentials} onClose={() => setConfigOpen(false)} onCreateEnhancedConversation={setCapabilities} onDraftCredentialIdsChange={setCredentials}/>}
  </form>;
}

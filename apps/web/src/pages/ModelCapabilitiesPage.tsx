import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../api/client';
import { Pagination } from '../components/Pagination';
import { SettingsManagementLayout, SettingsResourceRow } from '../components/SettingsManagementLayout';
import type { ModelCapability } from '../types';

const queryKey = ['model-capabilities'];
const pageSize = 20;
const visionLabel = (supported: boolean) => supported ? '支持图片输入' : '仅支持文本输入';
const visionOptions = [
  { label: '使用默认', value: null },
  { label: '支持', value: true },
  { label: '不支持', value: false },
] as const;

export function ModelCapabilitiesPage() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [selectedName, setSelectedName] = useState<string>();
  const { data: models = [], isLoading, error, refetch } = useQuery({
    queryKey,
    queryFn: api.modelCapabilities,
  });
  const save = useMutation({
    mutationFn: ({ name, value }: { name: string; value: boolean | null }) => api.setModelVision(name, value),
    onMutate: () => queryClient.cancelQueries({ queryKey }),
    onSuccess: updated => {
      queryClient.setQueryData<ModelCapability[]>(queryKey, current =>
        current?.map(model => model.model_name === updated.model_name ? updated : model),
      );
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey }),
  });
  const term = search.trim().toLowerCase();
  const filtered = models.filter(model => model.model_name.toLowerCase().includes(term));
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const selected = visible.find(model => model.model_name === selectedName) ?? visible[0];

  return <SettingsManagementLayout
    title="模型能力" count={models.length} query={search}
    onQueryChange={value => { setSearch(value); setPage(1); }}
    actions={null} listKey={`${search}:${currentPage}`}
    list={isLoading ? <div className="empty compact">加载中…</div>
      : error ? <div className="empty compact error" role="alert"><span>{error.message}</span><button className="secondary" onClick={() => void refetch()}>重试</button></div>
      : visible.length ? visible.map(model => <SettingsResourceRow
        key={model.model_name} name={model.model_name} description={visionLabel(model.supports_vision)}
        active={selected?.model_name === model.model_name} onSelect={() => setSelectedName(model.model_name)}
        meta={<em>{model.customized ? '手动设置' : '默认'}</em>}
      />) : <div className="empty compact">{term ? '没有匹配的模型' : '还没有供应商模型'}</div>}
    pagination={<Pagination page={currentPage} pageSize={pageSize} total={filtered.length} onPageChange={setPage}/>}
  >
    {selected && !error && <>
      <header className="settings-detail-header">
        <div><h2 title={selected.model_name}>{selected.model_name}</h2><small>同名模型在所有供应商中共用此设置</small></div>
        <div className="settings-detail-actions" role="group" aria-label="视觉能力">
          {visionOptions.map(option => {
            const pressed = option.value === (selected.customized ? selected.supports_vision : null);
            return <button
              key={option.label} type="button" className={pressed ? 'primary' : 'secondary'}
              aria-pressed={pressed} disabled={save.isPending}
              onClick={() => { if (!pressed) save.mutate({ name: selected.model_name, value: option.value }); }}
            >{option.label}</button>;
          })}
        </div>
      </header>
      <div className="settings-detail-body" aria-busy={save.isPending}>
        <dl className="settings-detail-facts">
          <dt>当前能力</dt><dd>{visionLabel(selected.supports_vision)}</dd>
          <dt>默认能力</dt><dd>{visionLabel(selected.default_supports_vision)}</dd>
          <dt>图片附件</dt><dd>{selected.supports_vision ? '可直接随消息发送给模型。' : '保留工作区文件，模型可使用工具处理该文件。'}</dd>
        </dl>
        {save.error && save.variables?.name === selected.model_name && <p className="error" role="alert">{save.error.message}</p>}
      </div>
    </>}
  </SettingsManagementLayout>;
}

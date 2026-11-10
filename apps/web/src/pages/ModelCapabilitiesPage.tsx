import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import { api } from '../api/client';
import { LaunchOptionMenu } from '../components/LaunchOptionMenu';
import { Pagination } from '../components/Pagination';
import { Toast } from '../components/Toast';
import type { ModelCapability } from '../types';
import './model-capabilities.css';

const queryKey = ['model-capabilities'];
const pageSize = 20;
const visionLabel = (supported: boolean) => supported ? '支持图片' : '仅文本';
const visionOptions = [
  { label: '支持图片', value: 'enabled' },
  { label: '仅文本', value: 'disabled' },
];

export function ModelCapabilitiesPage() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [saveError, setSaveError] = useState('');
  const { data: models = [], isLoading, error, refetch } = useQuery({
    queryKey,
    queryFn: api.modelCapabilities,
  });
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const providersByModel = useMemo(() => {
    const result = new Map<string, { name: string; enabled: boolean }[]>();
    for (const provider of providers.data ?? []) {
      for (const model of provider.models) {
        const entries = result.get(model.model_name) ?? [];
        entries.push({ name: provider.name, enabled: model.enabled });
        result.set(model.model_name, entries);
      }
    }
    return result;
  }, [providers.data]);
  const save = useMutation({
    mutationFn: ({ name, value }: { name: string; value: boolean | null }) => api.setModelVision(name, value),
    onMutate: () => {
      setSaveError('');
      return queryClient.cancelQueries({ queryKey });
    },
    onSuccess: updated => {
      queryClient.setQueryData<ModelCapability[]>(queryKey, current =>
        current?.map(model => model.model_name === updated.model_name ? updated : model),
      );
    },
    onError: (reason, { name }) => setSaveError(`${name}：${reason.message}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey }),
  });
  const term = search.trim().toLowerCase();
  const filtered = models.filter(model => model.model_name.toLowerCase().includes(term)
    || providersByModel.get(model.model_name)?.some(provider => provider.name.toLowerCase().includes(term)));
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  return <section className="page model-capabilities-page" aria-labelledby="model-capabilities-title">
    <header className="model-capabilities-toolbar">
      <h1 id="model-capabilities-title">模型能力</h1>
      <span>{filtered.length} 个模型</span>
      <label className="model-capabilities-search">
        <Search size={14}/>
        <input aria-label="搜索模型能力" placeholder="搜索模型或供应商…" value={search} onChange={event => { setSearch(event.target.value); setPage(1); }}/>
      </label>
    </header>
    {isLoading ? <div className="empty compact" role="status">加载中…</div>
      : error ? <div className="empty compact error" role="alert"><span>{error.message}</span><button className="secondary" type="button" onClick={() => void refetch()}>重试</button></div>
      : visible.length ? <div className="model-capabilities-scroll" key={`${term}:${currentPage}`}>
        <table className="model-capabilities-table" aria-label="模型能力列表">
          <colgroup><col/><col/><col className="model-capabilities-vision-col"/><col className="model-capabilities-source-col"/></colgroup>
          <thead><tr><th scope="col">模型名称</th><th scope="col">本账号供应商</th><th scope="col">视觉能力</th><th scope="col">配置来源</th></tr></thead>
          <tbody>{visible.map(model => {
            const names = providersByModel.get(model.model_name)?.map(provider => `${provider.name}${provider.enabled ? '' : '（停用）'}`).join('、');
            const mode = model.customized ? model.supports_vision ? 'enabled' : 'disabled' : 'default';
            const effective = visionLabel(model.supports_vision);
            return <tr key={model.model_name} aria-busy={save.isPending && save.variables?.name === model.model_name}>
              <th scope="row"><span title={model.model_name}>{model.model_name}</span></th>
              <td>{names ? <span title={names}>{names}</span>
                : providers.isError ? <button className="secondary" type="button" onClick={() => void providers.refetch()}>重试读取</button>
                : <span className="model-capabilities-muted">{providers.isLoading ? '读取中…' : '—'}</span>}</td>
              <td><LaunchOptionMenu
                label={`${model.model_name} 的视觉能力：${effective}`}
                value={mode}
                displayValue={effective}
                options={[{ value: 'default', label: `使用默认（${visionLabel(model.default_supports_vision)}）` }, ...visionOptions]}
                disabled={save.isPending}
                onChange={next => { if (next !== mode) save.mutate({ name: model.model_name, value: next === 'default' ? null : next === 'enabled' }); }}
              /></td>
              <td><span className={model.customized ? 'model-capabilities-override' : 'model-capabilities-muted'}>{model.customized ? '手动设置' : '默认'}</span></td>
            </tr>;
          })}</tbody>
        </table>
      </div> : <div className="empty compact">{term ? '没有匹配的模型' : '还没有供应商模型'}</div>}
    <Pagination page={currentPage} pageSize={pageSize} total={filtered.length} onPageChange={setPage} variant="arrows"/>
    <Toast kind="error" message={saveError} onDismiss={() => setSaveError('')}/>
  </section>;
}

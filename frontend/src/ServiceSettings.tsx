import { useEffect, useState } from 'react';
import type { FormEvent, MouseEvent } from 'react';
import { api, Icon } from './ui';
import type { TranscriptionStatus } from './types';
import './configuration.css';

type Model = { id: string; label: string; description: string; recommended: boolean };
export type ServiceConfig = { configured: boolean; can_store_key: boolean; model: string; models: Model[]; region?: string; workspace?: string };
type Service = 'gemini' | 'qwen';
type Feedback = { text: string; error: boolean };
const services = {
  gemini: {
    name: 'Gemini', task: '音画精翻与疑难复核', icon: 'sparkles', path: '/studio/gemini/settings', key: 'GEMINI_API_KEY',
    link: 'https://aistudio.google.com/apikey', test: '查询所选模型，无需上传素材或生成内容。',
  },
  qwen: {
    name: '千问 · 阿里云百炼', task: '泰文字幕的简体中文初译', icon: 'subtitle', path: '/studio/draft-settings', key: 'DASHSCOPE_API_KEY',
    link: 'https://www.alibabacloud.com/help/zh/model-studio/get-api-key', test: '翻译一句固定测试文本，可能产生少量费用。',
  },
};

export function ServiceSettings({ service, compact = false, showModel = true, onSaved }: {
  service: Service; compact?: boolean; showModel?: boolean; onSaved?: (config: ServiceConfig) => void;
}) {
  const info = services[service];
  const [config, setConfig] = useState<ServiceConfig | null>(null);
  const [key, setKey] = useState('');
  const [model, setModel] = useState('');
  const [region, setRegion] = useState('beijing');
  const [workspace, setWorkspace] = useState('');
  const [accountModels, setAccountModels] = useState<string[]>([]);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    void api<ServiceConfig>(info.path).then(result => {
      if (!active) return;
      setConfig(result);
      setModel(result.model);
      setRegion(result.region || 'beijing');
      setWorkspace(result.workspace || '');
      onSaved?.(result);
    }).catch(error => {
      if (active) setFeedback({ text: error.message, error: true });
    });
    return () => { active = false; };
  }, [info.path, onSaved, retry]);

  async function act(operation: () => Promise<string>) {
    setBusy(true);
    setFeedback(null);
    try {
      setFeedback({ text: await operation(), error: false });
    } catch (error) {
      setFeedback({ text: error instanceof Error ? error.message : String(error), error: true });
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void act(async () => {
      const body = service === 'gemini'
        ? { model, api_key: key.trim() || null }
        : { ...(showModel ? { model } : {}), region, workspace: workspace.trim(), key: key.trim() };
      const result = await api<ServiceConfig>(info.path, { method: 'PUT', body: JSON.stringify(body) });
      setConfig(result);
      setModel(result.model);
      setKey('');
      onSaved?.(result);
      return '设置已保存。';
    });
  }

  const options = config?.models || [];
  const additional = [...new Set([config?.model || '', ...accountModels])]
    .filter(id => id && !options.some(option => option.id === id));
  const selected = options.find(option => option.id === model);
  const dirty = Boolean(key.trim() || (showModel && model !== config?.model) ||
    (service === 'qwen' && (region !== config?.region || workspace.trim() !== (config?.workspace || ''))));
  const form = <>
    {!config && !feedback && <p role="status" className="muted">正在读取设置…</p>}
    {config && <form className="service-form" onSubmit={save}>
      {config.can_store_key ? <label>API Key<input aria-label={info.name + ' API Key'} type="password" autoComplete="new-password" disabled={busy}
        value={key} onChange={event => { setKey(event.target.value); setFeedback(null); }}
        placeholder={config.configured ? '已保存，可在此替换' : '粘贴 API Key'}/></label>
        : <p className="muted">在工作台运行环境中配置 <code>{info.key}</code>。</p>}
      {showModel && <label>默认模型<select aria-label={info.name + ' 默认模型'} value={model} disabled={busy} onChange={event => { setModel(event.target.value); setFeedback(null); }}>
        {options.map(option => <option key={option.id} value={option.id}>{option.label}{option.recommended ? ' · 推荐' : ''}（{option.id}）</option>)}
        {additional.map(id => <option key={id}>{id}</option>)}
      </select></label>}
      {showModel && selected && <p className="service-model-note">{selected.description}</p>}
      <div className="service-actions">
        <button type="submit" className="primary" disabled={busy || !dirty || (showModel && !model) || (!config.configured && !key.trim() && service === 'qwen')}>保存设置</button>
        <button type="button" disabled={busy || !config.configured || dirty} aria-label={'测试 ' + info.name + ' 连通性'} title={info.test}
          onClick={() => void act(async () => (await api<{ message: string }>(info.path + '/test', { method: 'POST' })).message)}>测试连通性</button>
        {service === 'gemini' && config.configured && <button type="button" className="text-button" disabled={busy || Boolean(key.trim())}
          onClick={() => void act(async () => {
            const result = await api<{ models: string[] }>('/studio/gemini/models');
            setAccountModels(result.models);
            return '已读取账号返回的模型。';
          })}>读取账号模型</button>}
      </div>
      {service === 'qwen' && <details className="service-advanced">
        <summary>高级选项 · {region === 'singapore' ? '新加坡' : '北京'}</summary>
        <div>
          <label>Key 所属地域<select value={region} disabled={busy} onChange={event => { setRegion(event.target.value); setFeedback(null); }}>
            <option value="beijing">北京（默认）</option><option value="singapore">新加坡</option>
          </select></label>
          <label>工作空间 ID（可选）<input value={workspace} disabled={busy} onChange={event => { setWorkspace(event.target.value); setFeedback(null); }}
            placeholder="使用专属域名时填写" maxLength={80}/></label>
        </div>
      </details>}
      {config.configured && <p className="service-model-note">{info.test}</p>}
    </form>}
    {feedback && <p className={'service-feedback' + (feedback.error ? ' error' : '')} role={feedback.error ? 'alert' : 'status'}>{feedback.text}</p>}
    {!config && feedback?.error && <button onClick={() => { setFeedback(null); setRetry(value => value + 1); }}>重新读取</button>}
  </>;

  return compact ? <details className="service-compact">
    <summary>{info.name} API 设置{config?.configured ? ' · Key 已保存' : ''}</summary>
    {form}
  </details> : <section className="service-card panel" aria-label={info.name + ' API 设置'}>
    <header className="service-header">
      <span className="service-icon"><Icon name={info.icon}/></span>
      <div><h2>{info.name}</h2><p>{info.task}</p></div>
      <span className={'service-state' + (config?.configured ? ' configured' : '')}>{config ? config.configured ? 'Key 已保存' : '待填写 Key' : '读取中'}</span>
    </header>
    {form}
    <a className="service-link" href={info.link} target="_blank" rel="noreferrer">获取 API Key <span aria-hidden="true">↗</span></a>
  </section>;
}

export function SettingsPage({ transcription, ai, refreshAI, openTranscriptions, openKnowledge, backup, busy }: {
  transcription?: TranscriptionStatus | null; ai: { provider?: string; model?: string; ready?: boolean; reasons?: string[] } | null;
  refreshAI: () => void; openTranscriptions: () => void; openKnowledge: (event: MouseEvent<HTMLAnchorElement>) => void;
  backup: () => void; busy: boolean;
}) {
  return <section className="configuration-page">
    <header className="configuration-heading"><h1>服务与设置</h1>
      <p>粘贴各服务的 API Key 后保存。默认模型已选好，密钥会加密保存在这台 Windows 电脑上。</p>
    </header>
    <div className="configuration-service-grid">
      <ServiceSettings service="gemini"/>
      <ServiceSettings service="qwen"/>
    </div>
    <div className="configuration-utilities panel">
      <div className="configuration-utility">
        <Icon name="book"/><div><h2>知识与术语</h2><p>查询知识库、管理专用术语和本期写法。</p></div>
        <a className="service-link" href="/knowledge" onClick={openKnowledge}>打开知识与术语 <Icon name="chevron" size={14}/></a>
      </div>
      <div className="configuration-utility">
        <Icon name="sound"/><div><h2>本地语音识别</h2><p>{transcription?.model_label || transcription?.model || '尚未配置识别模型'}</p></div>
        <button onClick={openTranscriptions}>打开语音识别</button>
      </div>
      <div className="configuration-utility">
        <Icon name="folder"/><div><h2>数据备份</h2><p>备份全部项目和修订记录。</p></div>
        <button onClick={backup} disabled={busy}><Icon name="download" size={15}/>备份数据库</button>
      </div>
      <details className="configuration-legacy">
        <summary>其他翻译服务 · {ai?.provider || '旧版翻译入口'}</summary>
        <p>{ai?.ready ? '已配置 · ' + ai.model : '在本地配置文件中设置密钥、模型和费用授权。'}</p>
        {!!ai?.reasons?.length && <ul>{ai.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}
        <button onClick={refreshAI}>刷新状态</button>
      </details>
    </div>
  </section>;
}

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, Icon } from './ui';
import type { Project } from './types';
import { KnowledgeIntake } from './KnowledgeIntake';

const kinds = {person:'人物与小传',term:'译名与昵称',lore:'作品与背景',slang:'口语与民俗'};
type Kind = keyof typeof kinds;
type Card = {id:string; doc:'lenamiu'|'thai-chinese'; section:string; kind:Kind; source:string; target:string;
  tags:string[]; aliases:string[]; subtitle_style:string; voice_traits:string; homophone_alert:string; markdown:string;
  watch_khrap?:boolean; handoff_note?:string; note?:string; links?:{label:string;url:string}[]};
type Catalog = {revision:number; entries:Card[]};
type Props = {project:Project | null; onProject:(project:Project)=>void; openProjects:()=>void};
type Tab = 'knowledge' | 'terms' | 'episode';
type Term = {source:string;target:string;note?:string};
const emptyCard:Card = {id:'',doc:'lenamiu',section:'Studio 维护条目',kind:'term',source:'',target:'',
  tags:['LenaMiu'],aliases:[],subtitle_style:'',voice_traits:'',homophone_alert:'',markdown:''};
const tokens = (value:string) => value.split(/[、,，\n]/).map(s=>s.trim()).filter(Boolean);
const usageSections = new Map([
  ['中文圈的梗与字幕用法', '圈内梗与昵称'],
  ['口癖、互称与亲密表达', '互称与口癖'],
  ['网络用语与粉丝活动', '网络用语与粉丝活动'],
]);
const fixedTerms = '固定译名与术语';

function termGroup(entry: Card) {
  if (entry.kind === 'term' || (entry.kind === 'person' && entry.target)) return fixedTerms;
  return usageSections.get(entry.section);
}

function entryTitle(entry: Card) {
  return entry.section === '口癖、互称与亲密表达' ? entry.source.split('。')[0] : entry.source;
}

export function KnowledgeGlossary({ project, onProject, openProjects }: Props) {
  const [tab, setTab] = useState<Tab>('knowledge');
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [query, setQuery] = useState('');
  const [termFilter, setTermFilter] = useState('');
  const [tag, setTag] = useState('');
  const [selected, setSelected] = useState('');
  const [editor, setEditor] = useState<Card | null>(null);
  const [intakeOpen, setIntakeOpen] = useState(false);
  const [episodeDraft, setEpisodeDraft] = useState<Term | null>(null);
  const closeIntake = useCallback(() => setIntakeOpen(false), []);
  const clearEpisodeDraft = useCallback(() => setEpisodeDraft(null), []);
  const editorPanel = useRef<HTMLFieldSetElement>(null);
  const [editingRevision, setEditingRevision] = useState(0);
  const [removeId, setRemoveId] = useState('');
  const [feedback, setFeedback] = useState<{ text: string; error: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const refresh = async () => setCatalog(await api<Catalog>('/studio/kb/entries'));
  useEffect(() => { void refresh().catch(error => setFeedback({ text: error.message, error: true })); }, []);
  useEffect(() => {
    if (editor) editorPanel.current?.scrollIntoView({ block: 'nearest' });
  }, [Boolean(editor)]);
  const entries = catalog?.entries || [];
  const term = query.trim().toLowerCase();
  const termsTab = tab === 'terms';
  const scopedEntries = entries.filter(entry => Boolean(termGroup(entry)) === termsTab);
  const tags = [...new Set(scopedEntries.flatMap(entry => entry.tags))];
  const groups = new Map<string, { title: string; entries: Card[]; matches: Card[] }>();
  for (const entry of scopedEntries) {
    const title = termsTab ? termGroup(entry)! : entry.section;
    if ((termFilter && title !== termFilter) || (tag && !entry.tags.includes(tag))) continue;
    const key = termsTab ? title : entry.doc + ':' + entry.section;
    const group = groups.get(key) || { title, entries: [], matches: [] };
    group.entries.push(entry);
    if ([entry.section, entry.source, entry.target, entry.markdown, entry.voice_traits, ...entry.aliases].join(' ').toLowerCase().includes(term)) {
      group.matches.push(entry);
    }
    groups.set(key, group);
  }
  const visibleGroups = [...groups.entries()].filter(([, group]) => group.matches.length);
  if (termsTab) {
    const order = [fixedTerms, ...usageSections.values()];
    visibleGroups.sort(([a], [b]) => order.indexOf(a) - order.indexOf(b));
  }
  const activeTopic = visibleGroups.find(([key]) => key === selected) || visibleGroups[0];
  const cards = visibleGroups.flatMap(([, group]) => group.matches);
  const card = cards.find(entry => entry.id === selected) || cards[0];

  function changeTab(next: Tab) {
    if (next === tab) return;
    setTab(next);
    setQuery('');
    setSelected('');
    setTermFilter('');
    setTag('');
    setFeedback(null);
  }

  function openEditor(entry: Card, revision = catalog?.revision || 0) {
    setEditingRevision(revision);
    setEditor({ ...entry });
    setRemoveId('');
    setFeedback(null);
  }

  async function perform(action: () => Promise<void>, message: string) {
    setBusy(true);
    setFeedback(null);
    try {
      await action();
      setFeedback({ text: message, error: false });
    } catch (error) {
      setFeedback({ text: error instanceof Error ? error.message : String(error), error: true });
    } finally {
      setBusy(false);
    }
  }

  function saveCard() {
    if (!editor) return;
    void perform(async () => {
      const result = await api<{ id?: string }>('/studio/kb/entries' + (editor.id ? '/' + editor.id : ''), {
        method: editor.id ? 'PUT' : 'POST', body: JSON.stringify({ ...editor, revision: editingRevision }),
      });
      await refresh();
      const group = termGroup(editor);
      setTab(group ? 'terms' : 'knowledge');
      setTermFilter('');
      setTag('');
      setQuery('');
      setSelected(group ? result.id || editor.id : editor.doc + ':' + editor.section);
      setEditor(null);
    }, '已保存总库条目和 Markdown 文档');
  }

  return <section className="configuration-page knowledge-workspace">
    <header className="configuration-heading knowledge-heading">
      <div><h1>知识与术语</h1><p>{project ? '当前项目 · ' + project.name : '查人物背景、站子统一写法和本期字幕用词。'}</p></div>
      <div className="button-row">
        <button onClick={() => void perform(refresh, '已刷新总库')} disabled={busy}><Icon name="refresh" size={15}/>刷新总库</button>
        <button className="primary" onClick={() => setIntakeOpen(true)} disabled={busy || Boolean(editor)}><Icon name="sparkles" size={16}/>AI 收录</button>
      </div>
    </header>
    <div className="knowledge-tabs">
      <button aria-pressed={tab === 'knowledge'} disabled={Boolean(editor) || busy} onClick={() => changeTab('knowledge')}>知识库</button>
      <button aria-pressed={tab === 'terms'} disabled={Boolean(editor) || busy} onClick={() => changeTab('terms')}>专用术语</button>
      <button aria-pressed={tab === 'episode'} disabled={Boolean(editor) || busy} onClick={() => changeTab('episode')}>本期术语</button>
    </div>
    {feedback && <p className={'service-feedback' + (feedback.error ? ' error' : '')} role={feedback.error ? 'alert' : 'status'}>{feedback.text}</p>}
    {tab === 'episode' ? <>
      <section className="panel knowledge-scope">
        <h2>只在当前项目使用的写法</h2>
        <p>例如本期出现的店名、活动名或节目里的特定称呼。保存后随项目保留，同一原词优先采用本期写法。确认往后也要统一使用时，可手动收入专用术语。</p>
        {!project && <button onClick={openProjects}>从项目库打开项目</button>}
      </section>
      {project && <EpisodeGlossary key={project.project_id} project={project} entries={entries} revision={catalog?.revision || 0}
        busy={busy} perform={perform} onProject={onProject} refresh={refresh} draft={episodeDraft} clearDraft={clearEpisodeDraft}/>}
    </>
      : <div className="knowledge-layout">
        <section className="panel knowledge-index" aria-label={termsTab ? '专用术语列表' : '知识主题列表'}>
          <div className="knowledge-filters">
            <label className="search"><Icon name="search" size={16}/><input type="search" aria-label={termsTab ? '搜索专用术语' : '搜索知识主题'}
              placeholder={termsTab ? '搜索原词、别名或统一写法' : '搜索人物、作品或正文'}
              value={query} disabled={Boolean(editor)} onChange={event => setQuery(event.target.value)}/></label>
            <div className={termsTab ? 'knowledge-selects' : 'knowledge-single-filter'}>
              {termsTab && <select aria-label="术语类别" value={termFilter} disabled={Boolean(editor)} onChange={event => setTermFilter(event.target.value)}>
                <option value="">全部类别</option>{[fixedTerms, ...usageSections.values()].map(label => <option key={label}>{label}</option>)}</select>}
              <select aria-label="知识标签" value={tag} disabled={Boolean(editor)} onChange={event => setTag(event.target.value)}><option value="">全部标签</option>
                {tags.map(label => <option key={label}>{label}</option>)}</select>
            </div>
            <div className="knowledge-index-actions"><span>{catalog ? termsTab ? cards.length + ' 条术语' : visibleGroups.length + ' 个主题' : feedback?.error ? '读取失败' : '读取中…'}</span>
              <button disabled={!catalog?.revision || busy || Boolean(editor)}
                onClick={() => openEditor({ ...emptyCard, kind: termsTab ? 'term' : 'lore' })}><Icon name="plus" size={15}/>{termsTab ? '新增术语' : '新增条目'}</button></div>
          </div>
          <ul>{termsTab ? visibleGroups.map(([key, group]) => <li className="knowledge-term-group" key={key}>
            <h3>{group.title}</h3>
            <ul>{group.matches.map(row => <li key={row.id}><button disabled={Boolean(editor)} aria-pressed={card?.id === row.id}
              onClick={() => setSelected(row.id)}><strong>{entryTitle(row)}</strong>
              {row.target && row.target !== row.source && <span>{row.target}</span>}
            </button></li>)}</ul>
          </li>) : visibleGroups.map(([key, group]) => <li key={key}><button disabled={Boolean(editor)} aria-pressed={activeTopic?.[0] === key}
            onClick={() => setSelected(key)}><strong>{group.title}</strong>
            <span>{term ? group.matches.length + ' 处匹配' : group.entries.length + ' 条资料'}</span>
          </button></li>)}</ul>
          {catalog && !visibleGroups.length && <p className="knowledge-empty">没有匹配结果。</p>}
        </section>
        <section className="panel knowledge-detail" aria-label="知识条目详情">
          {editor ? <fieldset className="knowledge-editor" disabled={busy} ref={editorPanel}>
            <legend>{editor.id ? '编辑条目' : '新增条目'}</legend>
            <div className="knowledge-fields">
              <label>归属文档<select disabled={!!editor.id} value={editor.doc}
                onChange={event => setEditor({ ...editor, doc: event.target.value as Card['doc'] })}>
                <option value="lenamiu">LenaMiu 人物与作品</option><option value="thai-chinese">泰语口语与民俗</option></select></label>
              <label>类别<select value={editor.kind} onChange={event => setEditor({ ...editor, kind: event.target.value as Kind })}>
                {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
              {([['source', '原词或人物'], ['target', '标准译名'], ['subtitle_style', '字幕样式'], ['voice_traits', '人声特色'], ['homophone_alert', '同音提醒']] as const)
                .map(([key, label]) => <label key={key}>{label}<input value={editor[key]} onChange={event => setEditor({ ...editor, [key]: event.target.value })}/></label>)}
              <label>别名（顿号分隔）<input defaultValue={editor.aliases.join('、')} onChange={event => setEditor({ ...editor, aliases: tokens(event.target.value) })}/></label>
              <label>标签（顿号分隔）<input defaultValue={editor.tags.join('、')} onChange={event => setEditor({ ...editor, tags: tokens(event.target.value) })}/></label>
            </div>
            {editor.kind === 'person' && <label className="knowledge-check"><input type="checkbox" checked={editor.watch_khrap ?? false}
              onChange={event => setEditor({ ...editor, watch_khrap: event.target.checked })}/>说 ครับ 时提示复核转述或发言归属</label>}
            <label>交接简注（随首轮精翻发送）<textarea maxLength={600} value={editor.handoff_note || ''}
              onChange={event => setEditor({ ...editor, handoff_note: event.target.value })}/></label>
            <label>原文、用例与出处（Markdown）<textarea rows={8} value={editor.markdown}
              onChange={event => setEditor({ ...editor, markdown: event.target.value })}/></label>
            <div className="button-row"><button className="primary" onClick={saveCard}>保存条目</button><button onClick={() => setEditor(null)}>取消</button>
              {editor.id && <button onClick={() => {
                if (removeId !== editor.id) { setRemoveId(editor.id); return; }
                void perform(async () => {
                  await api('/studio/kb/entries/' + editor.id + '?revision=' + editingRevision, { method: 'DELETE' });
                  await refresh();
                  setEditor(null);
                }, '条目已删除');
              }}>{removeId === editor.id ? '确认删除此条目' : '删除条目'}</button>}
            </div>
          </fieldset> : termsTab && card ? <>
            <header className="knowledge-card-heading">
              <div><p>{termGroup(card)}</p><h2>{entryTitle(card)}</h2>
                {card.target && <p className="knowledge-target">统一写法 · {card.target}</p>}</div>
              <button onClick={() => openEditor(card)} disabled={busy}>编辑此条</button>
            </header>
            {card.tags.length > 0 && <ul className="knowledge-tags">{card.tags.map(tag => <li key={tag}>{tag}</li>)}</ul>}
            {entryTitle(card) !== card.source && <p className="knowledge-body">{card.source.slice(entryTitle(card).length + 1)}</p>}
            <EntryDetails entry={card}/>
          </> : !termsTab && activeTopic ? <>
            <header className="knowledge-card-heading">
              <div><p>{activeTopic[0].startsWith('lenamiu:') ? 'LenaMiu 人物与作品' : '泰语口语与民俗'}</p><h2>{activeTopic[1].title}</h2></div>
            </header>
            <div className="knowledge-topic">
              {activeTopic[1].entries.map((entry, index, rows) => <article className="knowledge-topic-entry" key={entry.id}>
                <div className="knowledge-topic-row">
                  {entry.source !== entry.section && entry.source !== rows[index - 1]?.source && <h3>{entry.source}</h3>}
                  <button className="text-button" aria-label={'编辑资料 · ' + entry.source} onClick={() => openEditor(entry)} disabled={busy}>编辑</button>
                </div>
                <EntryDetails entry={entry}/>
              </article>)}
            </div>
          </> : <p className="knowledge-empty">{catalog ? '选择一条搜索结果查看详情。' : '正在读取知识库。'}</p>}
        </section>
      </div>}
    {intakeOpen && <KnowledgeIntake close={closeIntake}
      useEntry={(entry, revision) => {
        closeIntake();
        const card = { ...emptyCard, ...entry };
        changeTab(termGroup(card) ? 'terms' : 'knowledge');
        openEditor(card, revision);
      }}
      useEpisodeTerm={project ? term => {
        closeIntake();
        changeTab('episode');
        setEpisodeDraft(term);
      } : undefined}/>}
  </section>;
}

function EntryDetails({ entry }: { entry: Card }) {
  const facts = [
    ['别名', entry.aliases.filter(alias => !entry.source.toLowerCase().includes(alias.toLowerCase())).join('、')],
    ['人声特色', entry.voice_traits],
    ['字幕样式', entry.subtitle_style],
    ['同音提醒', entry.homophone_alert],
    ['交接简注', entry.handoff_note],
  ].filter(([, value]) => value);
  const links = entry.links?.filter(link => /^https?:\/\//i.test(link.url));
  return <>
    {entry.markdown && <div className="knowledge-body">{entry.note || entry.markdown}</div>}
    {facts.length > 0 && <dl className="knowledge-facts">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
    {!!links?.length && <div className="button-row">{links.map(link =>
      <a className="service-link" key={link.label + link.url} href={link.url} target="_blank" rel="noreferrer">{link.label} ↗</a>)}</div>}
  </>;
}

function EpisodeGlossary({ project, entries, revision, busy, perform, onProject, refresh, draft, clearDraft }: {
  project: Project; entries: Card[]; revision: number; busy: boolean;
  perform: (action: () => Promise<void>, message: string) => Promise<void>;
  onProject: Props['onProject']; refresh: () => Promise<void>;
  draft: Term | null; clearDraft: () => void;
}) {
  const [terms, setTerms] = useState<Term[]>(project.glossary);
  const [paste, setPaste] = useState('');
  const [pasteError, setPasteError] = useState('');
  const [draftNotice, setDraftNotice] = useState('');
  const [tags, setTags] = useState((project.kb_tags ?? ['LenaMiu', '通用']).join('、'));
  const [note, setNote] = useState(project.episode_note || '');
  useEffect(() => { setTerms(project.glossary); }, [project.glossary_version]);
  useEffect(() => {
    if (!draft) return;
    const duplicate = terms.some(term => term.source === draft.source);
    if (!duplicate) setTerms([...terms, draft]);
    setDraftNotice(duplicate ? '本期已有相同原词，请在对应行核对用法。' : '已填入 AI 建议，请核对后保存本期术语。');
    clearDraft();
  }, [draft, clearDraft, terms]);

  return <fieldset className="panel knowledge-episode" disabled={busy}>
    <legend>本期术语表</legend>
    {draftNotice && <p className="muted" role="status">{draftNotice}</p>}
    <div className="knowledge-table"><table><thead><tr><th>原词</th><th>字幕译名</th><th>使用条件</th><th>操作</th></tr></thead>
      <tbody>{terms.map((term, index) => {
        const recorded = entries.some(entry => entry.source === term.source && entry.target === term.target);
        const saved = project.glossary.some(entry => entry.source === term.source && entry.target === term.target && (entry.note || '') === (term.note || ''));
        return <tr key={index}>{(['source', 'target', 'note'] as const).map((field, column) => <td key={field}><input
          aria-label={['原词', '字幕译名', '使用条件'][column] + ' ' + (index + 1)}
          value={term[field] || ''} onChange={event => {
            const value = event.target.value;
            setTerms(old => old.map((entry, row) => row === index ? { ...entry, [field]: value } : entry));
          }}/></td>)}
          <td><div className="button-row">
            <button disabled={!saved || recorded || !revision} onClick={() => void perform(async () => {
              await api('/studio/projects/' + project.project_id + '/glossary/promote', {
                method: 'POST', body: JSON.stringify({ source: term.source, revision, base_document_revision: project.document_revision,
                  doc: (project.kb_tags ?? []).includes('通用') && !(project.kb_tags ?? []).includes('LenaMiu') ? 'thai-chinese' : 'lenamiu' }),
              });
              await refresh();
            }, '已收入专用术语')}>{recorded ? '已收录' : '收入专用术语'}</button>
            <button onClick={() => setTerms(old => old.filter((_, row) => row !== index))}>移除此行</button>
          </div></td>
        </tr>;
      })}</tbody></table></div>
    <div className="button-row"><button onClick={() => setTerms(old => [...old, { source: '', target: '', note: '' }])}>添加一行</button>
      <button className="primary" onClick={() => void perform(async () => {
        const result = await api<{ project: Project }>('/projects/' + project.project_id + '/glossary', {
          method: 'PUT', body: JSON.stringify({ base_document_revision: project.document_revision, entries: terms }),
        });
        setDraftNotice('');
        onProject(result.project);
      }, '本期术语已保存')}>保存本期术语</button></div>
    <details className="service-advanced"><summary>从表格批量粘贴</summary>
      <textarea aria-label="Tab 分隔的原词、译名、备注" value={paste} onChange={event => { setPaste(event.target.value); setPasteError(''); }}/>
      {pasteError && <p className="service-feedback error" role="alert">{pasteError}</p>}
      <button onClick={() => {
        const rows = paste.split(/\r?\n/).filter(line => line.trim()).map(line => {
          const [source, target, ...rest] = line.split('\t');
          return { source: source.trim(), target: target?.trim(), note: rest.join(' ').trim() };
        });
        if (rows.some(row => !row.source || !row.target)) { setPasteError('请用 Tab 分隔原词和译名。'); return; }
        setTerms(old => [...old, ...rows]);
        setPaste('');
      }}>追加到表格</button>
    </details>
    <details className="service-advanced knowledge-episode-settings">
      <summary>本期翻译背景与引用范围</summary>
      <label>本期启用的知识与术语标签（顿号分隔，留空启用全部）<input value={tags} onChange={event => setTags(event.target.value)}/></label>
      <label>本期场景简注<textarea value={note} maxLength={600} onChange={event => setNote(event.target.value)}/></label>
      <button onClick={() => void perform(async () => {
        const result = await api<{ project: Project }>('/studio/projects/' + project.project_id + '/meta', {
          method: 'PATCH', body: JSON.stringify({ base_document_revision: project.document_revision, kb_tags: tokens(tags), episode_note: note }),
        });
        onProject(result.project);
      }, '本期标签和简注已保存')}>保存本期设置</button>
    </details>
  </fieldset>;
}

export function VoiceTraits({name}:{name:string}) {
  const [card,setCard]=useState<Card|null>(null);
  const [revision,setRevision]=useState(0);
  const [text,setText]=useState('');
  const [message,setMessage]=useState('');
  const [busy,setBusy]=useState(false);
  useEffect(()=>{let active=true;
    api<Catalog>('/studio/kb/entries?kind=person&q='+encodeURIComponent(name)).then(r=>{
      if(!active)return;
      const entry=r.entries.find(c=>c.target===name)||r.entries.find(c=>c.source===name||c.aliases.includes(name))||null;
      setCard(entry);setText(entry?.voice_traits||'');setRevision(r.revision);
    }).catch(e=>{if(active)setMessage(String(e));});return()=>{active=false;};},[name]);
  return <div><label className="form-field">{name} 的人声特色<input value={text} onChange={e=>setText(e.target.value)}/></label>
    <button disabled={busy||!revision} onClick={async()=>{setBusy(true);
      try{const item=card||{...emptyCard,source:name,target:name,kind:'person',markdown:'- **'+name+'**'};
        const r=await api<{revision:number;id?:string}>('/studio/kb/entries'+(card?'/'+card.id:''),{method:card?'PUT':'POST',
          body:JSON.stringify({...item,revision,voice_traits:text})});setRevision(r.revision);setCard({...item,id:card?.id||r.id||'',kind:'person',voice_traits:text});
        setMessage('人声特色已存入总库');}catch(e){setMessage(String(e));}finally{setBusy(false);}}}>保存人声特色</button>
    {message&&<span role="status">{message}</span>}</div>;
}

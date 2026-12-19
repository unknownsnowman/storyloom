import { useLayoutEffect, useRef, useState } from 'react';
import { BookOpen, Pencil, Plus, Trash2 } from 'lucide-react';
import type { Project } from '../../shared/types.ts';
import { call } from '../api/client.ts';
import { BookImporter } from './BookWorkbench.tsx';

interface Props {
  projects: Project[];
  currentId: string | null;
  onCreate: () => void;
  onImport: (project: Project) => void;
  onOpen: (id: string) => void;
  onUpdate: (project: Project) => void;
  onDelete: (id: string) => Promise<string | null>;
}

export function ProjectShelf({ projects, currentId, onCreate, onImport, onOpen, onUpdate, onDelete }: Props) {
  const [search, setSearch] = useState('');
  const [operation, setOperation] = useState<{ mode: 'edit' | 'delete'; project: Project } | null>(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const modal = useRef<HTMLDialogElement>(null);
  const query = search.trim().toLocaleLowerCase();
  const visible = projects.filter((project) =>
    [project.title, project.description].some((value) => value.toLocaleLowerCase().includes(query)));

  useLayoutEffect(() => {
    const dialog = modal.current;
    if (operation && dialog && !dialog.open) dialog.showModal();
  }, [operation]);

  function open(mode: 'edit' | 'delete', project: Project) {
    setOperation({ mode, project });
    setTitle(project.title);
    setDescription(project.description);
    setError('');
  }

  async function confirm() {
    if (!operation || busy) return;
    setBusy(true);
    setError('');
    try {
      if (operation.mode === 'delete') {
        const failure = await onDelete(operation.project.id);
        if (failure) { setError(failure); return; }
      } else {
        const result = await call<Project>({
          action: 'projects.patch', projectId: operation.project.id, title: title.trim(), description: description.trim(),
        });
        if (!result.ok) { setError(result.message); return; }
        onUpdate(result.data);
      }
      modal.current?.close();
    } finally {
      setBusy(false);
    }
  }

  return <section className="book-workbench project-shelf" data-testid="project-shelf">
    <header className="book-workbench-header">
      <div><h1>书架</h1><p>{projects.length} 部作品</p></div>
      <div className="shelf-actions">
        <BookImporter onImported={onImport} />
        <button type="button" className="primary book-action" data-testid="shelf-new-project" onClick={onCreate}>
          <Plus size={17} />新建作品
        </button>
      </div>
    </header>
    <input type="search" aria-label="搜索作品" className="shelf-search" placeholder="搜索作品名称或简介"
      value={search} onChange={(event) => setSearch(event.target.value)} />
    {visible.length === 0 && <div className="book-empty"><BookOpen size={24} />
      <p>{query ? '没有匹配的作品。' : '书架还是空的，可以新建作品或导入小说。'}</p></div>}
    <div className="shelf-grid">
      {visible.map((project) => <article className="shelf-card" key={project.id} data-testid="shelf-project">
        <div className="shelf-card-head"><span className="shelf-icon"><BookOpen size={19} /></span>
          <h2>{project.title}</h2></div>
        <p>{project.description || '暂无简介'}</p>
        <footer>
          <button type="button" onClick={() => onOpen(project.id)}>{project.id === currentId ? '继续创作' : '打开作品'}</button>
          <span className="grow" />
          <button type="button" title="编辑作品信息" aria-label={`编辑《${project.title}》`}
            onClick={() => open('edit', project)}><Pencil size={16} /></button>
          <button type="button" title="删除作品" aria-label={`删除《${project.title}》`}
            onClick={() => open('delete', project)}><Trash2 size={16} /></button>
        </footer>
      </article>)}
    </div>
    <dialog className="modal shelf-dialog" ref={modal} aria-labelledby="shelf-dialog-title"
      onCancel={(event) => { if (busy) event.preventDefault(); }} onClose={() => setOperation(null)}>
      {operation && <form onSubmit={(event) => { event.preventDefault(); void confirm(); }}>
        <h2 id="shelf-dialog-title">{operation.mode === 'edit' ? '编辑作品信息' : `删除《${operation.project.title}》？`}</h2>
        {operation.mode === 'edit' ? <>
          <label className="field">作品名<input required maxLength={200} value={title} autoFocus
            onChange={(event) => setTitle(event.target.value)} /></label>
          <label className="field">简介<textarea value={description} maxLength={2000}
            onChange={(event) => setDescription(event.target.value)} /></label>
        </> : <p>作品的正文、会话和分析结果将被永久删除。此操作无法撤销。</p>}
        {error && <p className="warn-text" role="alert">{error}</p>}
        <div className="shelf-actions">
          <button type="button" autoFocus={operation.mode === 'delete'} disabled={busy}
            onClick={() => modal.current?.close()}>取消</button>
          <button type="submit" className={operation.mode === 'edit' ? 'primary' : 'shelf-delete'}
            disabled={busy || (operation.mode === 'edit' && !title.trim())}>
            {operation.mode === 'edit' ? '保存' : '确认删除'}
          </button>
        </div>
      </form>}
    </dialog>
  </section>;
}

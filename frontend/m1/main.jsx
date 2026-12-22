import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { PaperReader } from "./paper-reader";
import { request } from "./request";
import "./style.css";
import "./paper-reader.css";

function ProjectWorkspace({ project }) {
  const [papers, setPapers] = useState(null);
  const [selection, setSelection] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const path = `/api/projects/${project.id}/papers`;

  useEffect(() => {
    const controller = new AbortController();
    request(path, { signal: controller.signal }).then(setPapers).catch(error => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [path]);

  function openPaper(paper) {
    setSelection(last => ({ paper, key: (last?.key || 0) + 1 }));
  }
  async function upload(event) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      const paper = await request(path, { method: "POST", body: form });
      setPapers(await request(path));
      openPaper(paper);
    } catch (error) { setError(error.message); }
    finally { setUploading(false); }
  }
  return <>
    <header>
      <div><span>课题</span><h2>{project.name}</h2><p>{project.goal || "尚未填写研究目标"}</p></div>
      <label className="upload">{uploading ? "正在上传…" : "上传 PDF"}
        <input type="file" accept="application/pdf,.pdf" disabled={uploading || !papers} onChange={upload}/>
      </label>
    </header>
    {error && <p role="alert" className="error">{error}</p>}
    <div className="workspace">
      <section className="papers">
        <h3>课题资料{papers && ` · ${papers.length}`}</h3>
        {!papers && !error && <p>正在读取论文…</p>}
        {papers?.length === 0 && <p>上传 PDF 后开始阅读。</p>}
        {papers?.map(paper => <button key={paper.id} className={selection?.paper.id === paper.id ? "active" : ""}
          onClick={() => openPaper(paper)}>
          <strong>{paper.filename}</strong><small>{paper.page_count} 页 · {paper.sha256.slice(0, 10)}</small>
        </button>)}
      </section>
      <section className="reader" aria-label="论文阅读器">
        {selection ? <PaperReader key={selection.key} paper={selection.paper} base={`${path}/${selection.paper.id}`}/>
          : <p>选择一篇论文阅读。</p>}
      </section>
    </div>
  </>;
}

function App() {
  const [projects, setProjects] = useState([]);
  const [selected, setSelected] = useState(null);
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    request("/api/projects").then(setProjects).catch(error => setError(error.message));
  }, []);
  async function create(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const project = await request("/api/projects", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, goal }),
      });
      setProjects(list => [...list, project]);
      setSelected(project);
      setName("");
      setGoal("");
    } catch (error) { setError(error.message); }
    finally { setBusy(false); }
  }
  return <div className="layout">
    <aside>
      <h1>ResearchAgent</h1><p>研究课题</p>
      <nav aria-label="研究课题">{projects.map(project =>
        <button key={project.id} className={project.id === selected?.id ? "active" : ""}
          onClick={() => { setError(""); setSelected(project); }}>{project.name}</button>)}</nav>
      <form onSubmit={create}>
        <label>新建课题<input value={name} onChange={e => setName(e.target.value)}
          placeholder="课题名称" required maxLength={200}/></label>
        <label>研究目标<textarea value={goal} onChange={e => setGoal(e.target.value)} placeholder="当前想研究什么？"/></label>
        <button disabled={busy}>创建课题</button>
      </form>
    </aside>
    <main>
      {error && <p role="alert" className="error">{error}</p>}
      {selected ? <ProjectWorkspace key={selected.id} project={selected}/> : <div className="welcome">
        <h2>从一个研究问题开始</h2><p>创建课题，将论文加入资料库，按页或按章节阅读。</p>
      </div>}
    </main>
  </div>;
}

createRoot(document.getElementById("root")).render(<App/>);

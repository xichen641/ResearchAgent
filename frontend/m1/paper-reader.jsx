import React, { useEffect, useState } from "react";
import { request } from "./request";

function useReadingData(path, pollParse = false) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer;
    async function read() {
      try {
        const data = await request(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setResult({ path, revision, data });
        if (pollParse && ["queued", "running"].includes(data.status)) {
          timer = setTimeout(read, 2000);
        }
      } catch (error) {
        if (!controller.signal.aborted) setResult({ path, revision, error: error.message });
      }
    }
    read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, revision, pollParse]);
  const current = result?.path === path && result.revision === revision ? result : null;
  return { data: current?.data, error: current?.error, refresh: () => setRevision(n => n + 1) };
}

function ReadError({ resource }) {
  return <div className="read-error" role="alert">
    <p>{resource.error}</p><button onClick={resource.refresh}>重新加载</button>
  </div>;
}

function pageRange(section) {
  const start = section.start_page;
  const end = section.end_page;
  if (start && end && start !== end) return `第 ${start}–${end} 页`;
  return start || end ? `第 ${start || end} 页` : "页码未知";
}

function ChapterNav({ base, selected, onSelect }) {
  const parse = useReadingData(`${base}/parse`, true);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState("");
  async function retry() {
    setRetrying(true);
    setRetryError("");
    try {
      await request(`${base}/parse/retry`, { method: "POST" });
      parse.refresh();
    } catch (error) { setRetryError(error.message); }
    finally { setRetrying(false); }
  }
  const data = parse.data;
  return <div className="chapter-nav">
    <h4>论文章节</h4>
    {parse.error && <ReadError resource={parse}/>}
    {!parse.error && !data && <p role="status">正在读取章节目录…</p>}
    {data?.status === "queued" && <p role="status">章节解析已排队，可先按页阅读。</p>}
    {data?.status === "running" && <p role="status">正在解析章节，可先按页阅读。</p>}
    {data?.status === "failed" && <div className="read-error">
      <p role="status">章节解析失败。{data.error}</p>
      <button onClick={retry} disabled={retrying}>{retrying ? "正在提交…" : "重试章节解析"}</button>
      {retryError && <p role="alert">{retryError}</p>}
    </div>}
    {data?.status === "ready" && <>
      {!data.sections.length && <p role="status">未识别到可定位的章节标题，可按页阅读。</p>}
      <nav className="chapter-list" aria-label="解析章节">
        {data.sections.map(section => <button key={section.id}
          aria-current={selected?.id === section.id ? "location" : undefined}
          style={{ paddingInlineStart: 8 + 10 * Math.min(4, Math.max(0, section.level - 1)) }}
          onClick={() => onSelect(section)}>
          <span>{section.title}</span><small>{pageRange(section)}</small>
        </button>)}
      </nav>
      <details className="parse-details">
        <summary>解析信息{data.warnings.length > 0 && ` · ${data.warnings.length} 条提示`}</summary>
        <p>Docling {data.parser_version} · {data.ocr_used ? "已启用 OCR" : "未启用 OCR"}</p>
        {data.warnings.map((warning, i) => <p key={i}>{warning}</p>)}
      </details>
    </>}
  </div>;
}

const labels = { table: "表格", picture: "图片", caption: "图表说明", formula: "公式" };

function SectionText({ base, section, onReadPage }) {
  const resource = useReadingData(`${base}/sections/${encodeURIComponent(section.id)}`);
  return <article className="section-text" aria-label="章节正文">
    <div className="section-heading">
      <div><h4>{section.title}</h4><small>{pageRange(section)}</small></div>
      <button onClick={onReadPage}>按页阅读</button>
    </div>
    {resource.error ? <ReadError resource={resource}/> : !resource.data ? <p role="status">正在读取章节…</p> :
      resource.data.blocks.length === 0 ? <p>该标题下没有直接归属的正文块。</p> :
      resource.data.blocks.map((block, index) => <div className="source-block" key={index}>
        {labels[block.kind] && <strong className="kind">{labels[block.kind]}</strong>}
        {block.text && (block.kind === "table" ? <pre className="table-text">{block.text}</pre> : <p>{block.text}</p>)}
        {block.page
          ? <a href={`${base}/pdf#page=${block.page}`} target="_blank" rel="noreferrer">原文第 {block.page} 页 ↗</a>
          : <small>原文页码未知</small>}
      </div>)}
  </article>;
}

function PageText({ base, paper, page, onPage }) {
  const resource = useReadingData(`${base}/pages/${page}`);
  return <div className="text">
    <div className="pagination">
      <button disabled={page === 1} onClick={() => onPage(page - 1)}>上一页</button>
      <label>PDF 物理页 <input type="number" min="1" max={paper.page_count} value={page} onChange={e => {
        const number = e.target.valueAsNumber;
        if (Number.isInteger(number) && number >= 1 && number <= paper.page_count) onPage(number);
      }}/></label>
      <span>/ {paper.page_count}</span>
      <button disabled={page === paper.page_count} onClick={() => onPage(page + 1)}>下一页</button>
    </div>
    {resource.error ? <ReadError resource={resource}/> : !resource.data ? <p role="status">正在读取页面…</p> :
      <pre>{resource.data.empty ? "此页没有可提取文本，请打开 PDF 原文查看。" : resource.data.text}</pre>}
  </div>;
}

export function PaperReader({ base, paper }) {
  const [page, setPage] = useState(1);
  const [section, setSection] = useState(null);
  const bookmarks = useReadingData(`${base}/outline`);
  const sourcePage = section ? section.start_page : page;
  function readPage(number) { setSection(null); setPage(number); }
  return <>
    <div className="reader-head">
      <div><h3>{paper.filename}</h3><small>文件 SHA-256：{paper.sha256}</small></div>
      <a href={`${base}/pdf${sourcePage ? `#page=${sourcePage}` : ""}`} target="_blank" rel="noreferrer">打开 PDF 原文 ↗</a>
    </div>
    <div className="reading">
      <div className="outline">
        <ChapterNav base={base} selected={section} onSelect={setSection}/>
        <details className="bookmarks" open>
          <summary>PDF 书签</summary>
          {bookmarks.error ? <ReadError resource={bookmarks}/> : !bookmarks.data ? <p>正在读取书签…</p> :
            bookmarks.data.items.length === 0 ? <p>此文件没有可用书签。</p> :
              bookmarks.data.items.map((item, index) => <button key={index} disabled={!item.page}
                style={{ paddingLeft: 8 + item.depth * 12 }} onClick={() => readPage(item.page)}>
                {item.title || "未命名"} · {item.page ? `第 ${item.page} 页` : "无页码"}
              </button>)}
        </details>
      </div>
      {section
        ? <SectionText base={base} section={section} onReadPage={() => readPage(section.start_page || page)}/>
        : <PageText base={base} paper={paper} page={page} onPage={readPage}/>}
    </div>
  </>;
}

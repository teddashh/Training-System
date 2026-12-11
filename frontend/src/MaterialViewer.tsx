import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import type {PDFDocumentProxy, PDFDocumentLoadingTask, PDFPageProxy, RenderTask} from 'pdfjs-dist';
import {Modal, ErrorBox} from './ui';
import {t} from './i18n';
import {request} from './api';
import type {Material} from './types';
import {materialViewChecks, materialViewerHeaders} from './materialViewChecks';

function Page({document, number}: {document: PDFDocumentProxy; number: number}) {
  const host = useRef<HTMLDivElement>(null), canvas = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(false), [width, setWidth] = useState(0);
  const [page, setPage] = useState<PDFPageProxy | null>(null), [aspect, setAspect] = useState(0);
  const previousRender = useRef(Promise.resolve());
  const [error, setError] = useState('');
  useEffect(() => {
    const root = host.current!.closest('.modal');
    const margin = root?.clientHeight || window.innerHeight;
    const observer = new IntersectionObserver(entries => {
      setVisible(entries.some(entry => entry.isIntersecting));
    }, {root, rootMargin: `${margin}px 0px`});
    const resize = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    observer.observe(host.current!);
    resize.observe(host.current!);
    return () => { observer.disconnect(); resize.disconnect(); };
  }, []);
  useEffect(() => {
    let active = true;
    void document.getPage(number).then(value => {
      if (!active) { value.cleanup(); return; }
      const size = value.getViewport({scale: 1});
      setAspect(size.width / size.height);
      setPage(value);
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [document, number]);
  useLayoutEffect(() => {
    if (!page || !visible || !width) return;
    let active = true, task: RenderTask | undefined;
    const node = canvas.current!;
    const finished = previousRender.current.then(async () => {
      if (!active) return;
      setError('');
      const size = page.getViewport({scale: 1});
      const scale = Math.min(width / size.width * Math.min(window.devicePixelRatio || 1, 2), 4096 / size.width, 4096 / size.height);
      const viewport = page.getViewport({scale});
      node.width = Math.floor(viewport.width);
      node.height = Math.floor(viewport.height);
      task = page.render({canvas: node, viewport});
      await task.promise;
    }).catch(e => { if (active) setError(e.message); });
    previousRender.current = finished;
    return () => {
      active = false;
      task?.cancel();
      node.width = node.height = 0;
      void finished.then(() => { page.cleanup(); });
    };
  }, [page, visible, width]);
  return <div className={'material-page'+(aspect?' material-page-sized':'')} style={aspect?{aspectRatio:aspect}:undefined} ref={host} onContextMenu={e => e.preventDefault()}>
    <canvas ref={canvas} width={0} height={0} role="img" aria-label={t('Page {number}', {number})}/>
    <ErrorBox message={error}/>
  </div>;
}

export default function MaterialViewer({item, onClose, onUnavailable}: {item: Material; onClose: () => void; onUnavailable?: () => void}) {
  const [document, setDocument] = useState<PDFDocumentProxy | null>(null);
  const [error, setError] = useState('');
  const unavailable = useRef(onUnavailable);
  unavailable.current = onUnavailable;
  useEffect(() => {
    setDocument(null);
    setError('');
    const controller = new AbortController();
    let active = true;
    let task: PDFDocumentLoadingTask | undefined;
    const checks = materialViewChecks(item.view_status_url, {
      remove(message) {
        setDocument(null);
        setError(message);
        const discarded = task;
        task = undefined;
        void discarded?.destroy();
      },
      message: setError, unavailable: () => unavailable.current?.(),
    });
    void (async () => {
      const [pdf, worker, response] = await Promise.all([
        import('pdfjs-dist/legacy/build/pdf.mjs'),
        // Production nginx has no .mjs MIME type and sends nosniff; ?worker&url must emit .js.
        import('pdfjs-dist/legacy/build/pdf.worker.mjs?worker&url'),
        request(item.view_url!, {
          credentials: 'same-origin', signal: controller.signal,
          headers: materialViewerHeaders(),
        }),
      ]);
      if (!response.ok) {
        let message = t('The material could not be opened.');
        try {
          const body = await response.json();
          if (body.detail) message = body.detail;
        } catch { /* Keep the readable fallback for non-JSON errors. */ }
        throw new Error(message);
      }
      const bytes = await response.arrayBuffer();
      if (!active) return;
      pdf.GlobalWorkerOptions.workerSrc = worker.default;
      const base = import.meta.env.BASE_URL + 'pdfjs/';
      task = pdf.getDocument({
        data: bytes, cMapUrl: base + 'cmaps/', cMapPacked: true,
        standardFontDataUrl: base + 'standard_fonts/', wasmUrl: base + 'wasm/',
      });
      const loaded = await task.promise;
      if (active) {
        setDocument(loaded);
        checks.start();
      }
    })().catch(e => { if (active) setError(e.message); });
    return () => { active = false; controller.abort(); checks.dispose(); void task?.destroy(); task = undefined; };
  }, [item.view_url, item.view_status_url]);
  return <Modal title={item.title} onClose={onClose} className="material-viewer" showLanguagePicker={false}>
    <ErrorBox message={error}/>
    {!document && !error && <p role="status">{t('Loading…')}</p>}
    {document && Array.from({length: document.numPages}, (_, i) => <Page key={i} document={document} number={i + 1}/>)}
  </Modal>;
}

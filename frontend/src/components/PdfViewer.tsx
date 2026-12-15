// PDF.js page viewer that draws the cited bounding box (click-to-source).
// bbox is [x0, y0, x1, y1] in PDF points from the top-left; scale = rendered width / citation.page_width.
// Status: done (fits its container; a missing file only affects its own citations)
import { useEffect, useMemo, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/TextLayer.css";
import "react-pdf/dist/Page/AnnotationLayer.css";

import { api } from "@/api/client";
import type { Citation } from "@/api/types";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();

export function PdfViewer({ citation }: { citation: Citation | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [failed, setFailed] = useState<Record<string, string>>({}); // per document
  const docId = citation?.document_id;
  const fileName = citation?.file_name;
  // Memoised: a new object would make react-pdf reload the whole file on every render.
  const file = useMemo(() => (docId && fileName ? api.documentFile({ document_id: docId, file_name: fileName }) : null), [docId, fileName]);

  useEffect(() => {
    if (!box.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.min(Math.floor(entry.contentRect.width) - 2, 760)));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  const scale = citation?.page_width ? width / citation.page_width : 1;
  const [x0, y0, x1, y1] = citation?.bbox ?? [0, 0, 0, 0];
  const isPdf = !!fileName?.toLowerCase().endsWith(".pdf");

  return (
    <div ref={box} className="min-w-0 space-y-2">
      {!citation ? (
        <p className="rounded-md border border-dashed p-6 text-sm text-muted-foreground">Select a value to see its source page.</p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {citation.file_name} · {citation.page_label ? `page ${citation.page_label}` : "unnumbered page"} (PDF index {citation.page_index})
            {citation.section ? ` · ${citation.section}` : ""}
          </p>
          {!isPdf ? (
            <p className="rounded-md border border-dashed p-6 text-sm text-muted-foreground">This source is not a PDF, so there is no page to show.</p>
          ) : failed[citation.document_id] ? (
            <p className="rounded-md border border-dashed p-6 text-sm text-muted-foreground">
              Source file not available ({failed[citation.document_id]}). In mock mode, copy the PDF to <code>public/local/{citation.file_name}</code>.
            </p>
          ) : width > 0 && (
            <div className="relative inline-block border bg-white shadow-sm" style={{ width }}>
              <Document key={citation.document_id} file={file} suspense={false} loading={<div className="p-6 text-sm">Loading page…</div>}
                onLoadError={(e) => setFailed((f) => ({ ...f, [citation.document_id]: e.message }))}>
                <Page pageNumber={citation.page_index + 1} width={width} renderAnnotationLayer={false} suspense={false} />
              </Document>
              {citation.bbox && (
                <div
                  className="pointer-events-none absolute rounded-sm border-2 border-brand-accent bg-brand-accent/15"
                  style={{ left: x0 * scale - 2, top: y0 * scale - 2, width: (x1 - x0) * scale + 4, height: (y1 - y0) * scale + 4 }}
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// PDF.js page viewer that draws the cited bounding box (click-to-source).
// bbox is [x0, y0, x1, y1] in PDF points from the top-left; scale = rendered width / citation.page_width.
// Status: done (basic; see docs/file-ownership.md)
import { useMemo, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/TextLayer.css";
import "react-pdf/dist/Page/AnnotationLayer.css";

import { api } from "@/api/client";
import type { Citation } from "@/api/types";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();

export function PdfViewer({ citation, width = 520 }: { citation: Citation | null; width?: number }) {
  const [failed, setFailed] = useState<string | null>(null);
  const docId = citation?.document_id;
  const fileName = citation?.file_name;
  // Memoised: a new object would make react-pdf reload the whole file on every render.
  const file = useMemo(() => (docId && fileName ? api.documentFile({ document_id: docId, file_name: fileName }) : null), [docId, fileName]);
  if (!citation) {
    return <p className="p-6 text-sm text-muted-foreground">Select a value to see its source page.</p>;
  }
  const scale = width / citation.page_width;
  const [x0, y0, x1, y1] = citation.bbox ?? [0, 0, 0, 0];
  const caption = `${citation.file_name} · ${citation.page_label ? `page ${citation.page_label}` : "unnumbered page"} (PDF index ${citation.page_index})${citation.section ? ` · ${citation.section}` : ""}`;

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">{caption}</p>
      {failed ? (
        <div className="rounded-md border border-dashed p-6 text-sm text-muted-foreground">
          Source file not available ({failed}). In mock mode, copy the PDF to <code>public/local/{citation.file_name}</code>.
        </div>
      ) : (
        <div className="relative inline-block border bg-white shadow-sm" style={{ width }}>
          <Document file={file} onLoadError={(e) => setFailed(e.message)} loading={<div className="p-6 text-sm">Loading page…</div>}>
            <Page pageNumber={citation.page_index + 1} width={width} renderAnnotationLayer={false} />
          </Document>
          {citation.bbox && (
            <div
              className="pointer-events-none absolute rounded-sm border-2 border-brand-accent bg-brand-accent/15"
              style={{ left: x0 * scale - 2, top: y0 * scale - 2, width: (x1 - x0) * scale + 4, height: (y1 - y0) * scale + 4 }}
            />
          )}
        </div>
      )}
    </div>
  );
}

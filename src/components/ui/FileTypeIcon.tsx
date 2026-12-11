import React from "react";
import type { DocumentFileType } from "@/types";

export function FileTypeIcon({ type }: { type: DocumentFileType }) {
  switch (type) {
    case "PDF":
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#E11D48] text-[9px] font-bold tracking-tight text-white shadow-sm"
          title="PDF Document"
        >
          PDF
        </span>
      );
    case "DOCX":
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#2563EB] text-[11px] font-bold text-white shadow-sm"
          title="Word Document"
        >
          W
        </span>
      );
    case "CSV":
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#16A34A] text-[10px] font-bold text-white shadow-sm"
          title="CSV Spreadsheet"
        >
          CSV
        </span>
      );
    case "FIGMA":
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-sm"
          title="Figma Design"
        >
          <svg width="14" height="14" viewBox="0 0 18 26" fill="none">
            <path d="M4.5 26C6.98 26 9 23.98 9 21.5V17H4.5C2.02 17 0 19.02 0 21.5C0 23.98 2.02 26 4.5 26Z" fill="#0ACF83" />
            <path d="M0 12.5C0 10.02 2.02 8 4.5 8H9V17H4.5C2.02 17 0 14.98 0 12.5Z" fill="#A259FF" />
            <path d="M0 4.5C0 2.02 2.02 0 4.5 0H9V9H4.5C2.02 9 0 6.98 0 4.5Z" fill="#F24E1E" />
            <path d="M9 0H13.5C15.98 0 18 2.02 18 4.5C18 6.98 15.98 9 13.5 9H9V0Z" fill="#FF7262" />
            <path d="M18 12.5C18 14.98 15.98 17 13.5 17C11.02 17 9 14.98 9 12.5C9 10.02 11.02 8 13.5 8C15.98 8 18 10.02 18 12.5Z" fill="#1ABCFE" />
          </svg>
        </span>
      );
    case "TXT":
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#475569] text-[9px] font-bold text-white shadow-sm"
          title="Plain Text"
        >
          TXT
        </span>
      );
    case "CODE":
    default:
      return (
        <span
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#4F46E5] text-[10px] font-bold text-white shadow-sm"
          title="Source Code"
        >
          {"</>"}
        </span>
      );
  }
}

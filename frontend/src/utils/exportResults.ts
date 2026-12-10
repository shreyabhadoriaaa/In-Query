import type { ChatResponse } from '../types';

export type ExportMetadata = {
  title: string;
  question: string;
  generatedAt: string;
  sql?: string | null;
};

function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export function csvCell(value: unknown): string {
  let text = cellText(value);
  // Excel and similar spreadsheet tools may interpret leading formula markers.
  if (typeof value === 'string' && /^[\u0000-\u0020]*[=+@-]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

export function resultCsv(response: ChatResponse, metadata: ExportMetadata): string {
  const preamble = [
    ['# In-Query result export', ''],
    ['# Question', metadata.question],
    ['# Generated at', metadata.generatedAt],
    ['# Truncated', response.truncated ? 'true (only returned rows are included)' : 'false'],
    ...(metadata.sql ? [['# SQL', metadata.sql]] : []),
  ].map((row) => row.map(csvCell).join(',')).join('\r\n');
  const table = [response.columns, ...response.rows].map((row) => row.map(csvCell).join(',')).join('\r\n');
  return `${preamble}\r\n\r\n${table}\r\n`;
}

export function resultJson(response: ChatResponse, metadata: ExportMetadata): string {
  return JSON.stringify({
    format: 'in-query-result-v1',
    title: metadata.title,
    question: metadata.question,
    generated_at: metadata.generatedAt,
    sql: metadata.sql ?? response.sql,
    result: {
      columns: response.columns,
      rows: response.rows,
      row_count: response.rows.length,
      truncated: response.truncated,
      completeness: response.truncated ? 'partial; server row limit reached' : 'complete for this query response',
    },
  }, null, 2);
}

export function safeFileName(title: string, extension: 'csv' | 'json', truncated = false): string {
  let safe = title.normalize('NFKD').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '').trim()
    .replace(/\s+/g, '-').replace(/-+/g, '-').replace(/^\.+/, '').slice(0, 72).replace(/[.-]+$/g, '') || 'in-query-export';
  if (/^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$/i.test(safe)) safe += '-export';
  return `${safe}${truncated ? '-partial' : ''}.${extension}`;
}

export function downloadText(content: string, filename: string, mimeType: string): void {
  const blob = new Blob([content], { type: `${mimeType};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function exportResponse(response: ChatResponse, metadata: ExportMetadata, format: 'csv' | 'json'): void {
  const content = format === 'csv' ? resultCsv(response, metadata) : resultJson(response, metadata);
  downloadText(content, safeFileName(metadata.title, format, response.truncated), format === 'csv' ? 'text/csv' : 'application/json');
}

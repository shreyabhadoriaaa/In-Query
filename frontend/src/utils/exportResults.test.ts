import { describe, expect, it } from 'vitest';
import type { ChatResponse } from '../types';
import { csvCell, resultCsv, resultJson, safeFileName } from './exportResults';

const answer: ChatResponse = {
  type: 'answer', message: 'Two rows.', options: [], sql: 'SELECT amount FROM totals',
  columns: ['amount', 'label'], rows: [[12.5, '=HYPERLINK("x")'], [null, 'a,b']], truncated: true,
};

describe('result exports', () => {
  it('escapes CSV quotes and protects spreadsheet formulas in text cells', () => {
    expect(csvCell('=1+1')).toBe('"\'=1+1"');
    expect(csvCell('  @SUM(A1:A2)')).toBe('"\'  @SUM(A1:A2)"');
    expect(csvCell('say "hi", now')).toBe('"say ""hi"", now"');
    expect(csvCell(-12)).toBe('"-12"');
  });

  it('exports only returned rows and labels truncated output and query metadata', () => {
    const csv = resultCsv(answer, { title: 'Monthly totals', question: 'Show totals', generatedAt: '2026-12-09T10:00:00Z', sql: answer.sql });
    expect(csv).toContain('"# Truncated","true (only returned rows are included)"');
    expect(csv).toContain('"\'=HYPERLINK(""x"")"');
    expect(csv).toContain('"# SQL","SELECT amount FROM totals"');
    expect(csv).toContain('"amount","label"\r\n"12.5","\'=HYPERLINK');
  });

  it('writes machine-readable result completeness metadata and safe filenames', () => {
    const parsed = JSON.parse(resultJson(answer, { title: 'Monthly totals', question: 'Show totals', generatedAt: 'now' })) as { result: { row_count: number; truncated: boolean; completeness: string } };
    expect(parsed.result).toEqual({ columns: answer.columns, rows: answer.rows, row_count: 2, truncated: true, completeness: 'partial; server row limit reached' });
    expect(safeFileName('../../Revenue: Q4?', 'csv', true)).toBe('Revenue-Q4-partial.csv');
    expect(safeFileName('CON', 'json')).toBe('CON-export.json');
  });
});

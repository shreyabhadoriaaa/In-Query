import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CssBaseline, ThemeProvider } from '@mui/material';
import SavedItemsPage from './SavedItemsPage';
import { makeTheme } from '../theme';

const query = {
  id: '11111111-1111-4111-8111-111111111111', kind: 'query', title: 'Monthly revenue', description: null,
  question: 'Show revenue', resolved_question: 'Show monthly revenue', conversation_id: null, sql: 'SELECT month, revenue', snapshot: null,
  snapshot_generated_at: null, created_at: '2026-12-09T10:00:00Z', updated_at: '2026-12-09T10:00:00Z',
};
const insight = {
  ...query, id: '22222222-2222-4222-8222-222222222222', kind: 'insight', title: 'December result',
  snapshot: { type: 'answer', message: 'Revenue was 42.', options: [], sql: 'SELECT 42', columns: ['revenue'], rows: [[42]], truncated: false },
  snapshot_generated_at: '2026-12-09T10:00:00Z',
};

function setup() {
  const saved = [query, insight];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const id = url.pathname.split('/').pop();
    if (url.pathname === '/saved-items' && !init?.method) return Response.json(saved.map(({ snapshot: _snapshot, ...summary }) => summary));
    if (url.pathname === `/saved-items/${insight.id}` && !init?.method) return Response.json(insight);
    if (url.pathname === `/saved-items/${query.id}` && !init?.method) return Response.json(query);
    if (url.pathname === `/saved-items/${query.id}` && init?.method === 'PATCH') return Response.json({ ...query, ...JSON.parse(String(init.body)) });
    if (url.pathname.startsWith('/saved-items/') && init?.method === 'DELETE') return new Response(null, { status: 204 });
    return Response.json({ detail: `Unexpected ${init?.method ?? 'GET'} ${id}` }, { status: 500 });
  });
  vi.stubGlobal('fetch', fetchMock);
  const runQuery = vi.fn(async () => undefined);
  render(<ThemeProvider theme={makeTheme('dark')}><CssBaseline /><SavedItemsPage onRunQuery={runQuery} /></ThemeProvider>);
  return { fetchMock, runQuery };
}

describe('saved items page', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('loads saved queries and reruns the resolved question through the provided fresh-query action', async () => {
    const { runQuery } = setup();
    const user = userEvent.setup();
    const runButton = await screen.findByRole('button', { name: 'Run again in a new conversation' });
    await waitFor(() => expect((runButton as HTMLButtonElement).disabled).toBe(false));
    await user.click(runButton);
    await waitFor(() => expect(runQuery).toHaveBeenCalledWith('Show monthly revenue'));
    expect(screen.getByText(/generates and validates a fresh query against current data/i)).toBeTruthy();
  });

  it('opens saved result snapshots with their stored rows and timestamp', async () => {
    setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /December result/ }));
    expect(await screen.findByText('Revenue was 42.')).toBeTruthy();
    expect(screen.getByText(/Snapshot saved/)).toBeTruthy();
    expect(screen.getByRole('table', { name: 'Query results' })).toBeTruthy();
  });

  it('renames and confirms deletion of saved items', async () => {
    const { fetchMock } = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Monthly revenue/ }));
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    const dialog = screen.getByRole('dialog');
    const title = within(dialog).getByRole('textbox', { name: 'Title' });
    await user.clear(title); await user.type(title, 'Revenue by month');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining(query.id), expect.objectContaining({ method: 'PATCH' })));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    await user.click(screen.getByRole('button', { name: 'Delete saved item' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining(query.id), expect.objectContaining({ method: 'DELETE' })));
  }, 15000);
});

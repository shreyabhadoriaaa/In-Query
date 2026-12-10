import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { CssBaseline, ThemeProvider } from '@mui/material';
import App from './App';
import { makeTheme } from './theme';

const first = { id: '11111111-1111-4111-8111-111111111111', title: 'First conversation', created_at: '2026-12-09T10:00:00Z', updated_at: '2026-12-09T10:00:00Z', last_activity_at: '2026-12-09T10:00:00Z' };
const second = { id: '22222222-2222-4222-8222-222222222222', title: 'Second conversation', created_at: '2026-12-09T11:00:00Z', updated_at: '2026-12-09T11:00:00Z', last_activity_at: '2026-12-09T11:00:00Z' };
const answer = { type: 'answer', message: 'Revenue was 42.', options: [], sql: 'SELECT 42', columns: ['revenue'], rows: [[42]], truncated: false, resolved_question: 'Show monthly revenue' };
type TestRecord = typeof first & { messages: unknown[] };

function json(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }); }

function setupApi(initial = [first, second], chatHandler?: (body: { session_id: string; message: string; request_id: string }) => Response | Promise<Response>, savedItems: Array<Record<string, unknown>> = []) {
  let summaries = [...initial];
  const records = new Map<string, TestRecord>([
    [first.id, { ...first, messages: [{ id: 'm-1', role: 'user', content: 'Show revenue', response: null, created_at: first.created_at }, { id: 'm-2', role: 'assistant', content: answer.message, response: answer, created_at: first.updated_at }] }],
    [second.id, { ...second, messages: [] }],
  ]);
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const id = url.pathname.split('/').pop() ?? '';
    const method = init?.method ?? 'GET';
    if (url.pathname === '/conversations' && method === 'GET') {
      const cursor = url.searchParams.get('cursor');
      const page = cursor ? summaries.slice(30) : summaries.slice(0, 30);
      const hasMore = cursor ? false : summaries.length > 30;
      return new Response(JSON.stringify(page), { status: 200, headers: {
        'Content-Type': 'application/json', 'X-Has-More': String(hasMore),
        ...(hasMore ? { 'X-Next-Cursor': 'page-2' } : {}),
      } });
    }
    if (url.pathname === '/chat' && method === 'POST') {
      const body = JSON.parse(String(init?.body)) as { session_id: string; message: string; request_id: string };
      return chatHandler ? chatHandler(body) : json(answer);
    }
    if (url.pathname === '/saved-items' && method === 'GET') return json(savedItems.map(({ snapshot: _snapshot, sql: _sql, snapshot_generated_at: _generated, ...summary }) => summary));
    if (url.pathname.startsWith('/saved-items/') && method === 'GET') return json(savedItems.find((item) => item.id === id) ?? { detail: 'Not found' }, savedItems.some((item) => item.id === id) ? 200 : 404);
    if (url.pathname === '/saved-items' && method === 'POST') {
      const body = JSON.parse(String(init?.body));
      return json({ id: '44444444-4444-4444-8444-444444444444', ...body, snapshot_generated_at: body.snapshot_generated_at ?? null, created_at: first.created_at, updated_at: first.updated_at }, 201);
    }
    if (url.pathname === '/conversations' && method === 'POST') {
      const created = { id: '33333333-3333-4333-8333-333333333333', title: 'New conversation', created_at: first.created_at, updated_at: first.created_at, last_activity_at: first.created_at };
      records.set(created.id, { ...created, messages: [] });
      summaries = [created, ...summaries];
      return json(created, 201);
    }
    if (url.pathname.startsWith('/conversations/') && method === 'GET') return records.has(id) ? json(records.get(id)) : json({ detail: 'Not found' }, 404);
    if (url.pathname.startsWith('/conversations/') && method === 'PATCH') {
      const updated = { ...records.get(id), title: JSON.parse(String(init?.body)).title };
      records.set(id, updated as TestRecord);
      summaries = summaries.map((item) => item.id === id ? { ...item, title: String((updated as TestRecord).title) } : item);
      return json(updated);
    }
    if (url.pathname.startsWith('/conversations/') && method === 'DELETE') { records.delete(id); summaries = summaries.filter((item) => item.id !== id); return new Response(null, { status: 204 }); }
    return json({ detail: `Unexpected test request ${method} ${url.pathname}` }, 500);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<ThemeProvider theme={makeTheme('dark')}><CssBaseline /><BrowserRouter><QueryClientProvider client={client}><App mode="dark" onModeChange={() => undefined} /></QueryClientProvider></BrowserRouter></ThemeProvider>);
}

describe('persistent conversation UI', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/'); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('loads the server history and restores the selected transcript from the URL after remount', async () => {
    setupApi();
    window.history.replaceState({}, '', `/?conversation=${first.id}`);
    const firstMount = mount();
    expect(await screen.findByText('Revenue was 42.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'First conversation' }).classList.contains('Mui-selected')).toBe(true);
    firstMount.unmount();
    mount();
    expect(await screen.findByText('Revenue was 42.')).toBeTruthy();
  });

  it('shows many server conversations in an independently scrollable list with reachable row actions', async () => {
    const entries = Array.from({ length: 14 }, (_, index) => ({
      ...first,
      id: `11111111-1111-4111-8111-${String(index + 10).padStart(12, '0')}`,
      title: `Conversation ${index + 1}`,
    }));
    setupApi(entries);
    mount();
    const list = await screen.findByRole('list', { name: 'Recent conversations' });
    expect(list.classList.contains('sidebar-conversation-list')).toBe(true);
    expect(within(list).getAllByRole('button', { name: /^Conversation \d+$/ })).toHaveLength(14);
    expect(within(list).getByRole('button', { name: 'Rename conversation: Conversation 1' })).toBeTruthy();
    expect(within(list).getByRole('button', { name: 'Delete conversation: Conversation 1' })).toBeTruthy();
  });

  it('loads another server page without duplicating conversation rows', async () => {
    const entries = Array.from({ length: 31 }, (_, index) => ({
      ...first,
      id: `11111111-1111-4111-8111-${String(index + 10).padStart(12, '0')}`,
      title: `Conversation ${index + 1}`,
      last_activity_at: `2026-12-09T10:${String(index).padStart(2, '0')}:00Z`,
    }));
    setupApi(entries);
    const user = userEvent.setup();
    mount();
    const list = await screen.findByRole('list', { name: 'Recent conversations' });
    await waitFor(() => expect(within(list).getAllByRole('button', { name: /^Conversation \d+$/ })).toHaveLength(30));
    await user.click(within(list).getByRole('button', { name: 'Load more conversations' }));
    await waitFor(() => expect(within(list).getAllByRole('button', { name: /^Conversation \d+$/ })).toHaveLength(31));
  }, 20000);

  it('creates one server conversation and restores that empty conversation after refresh', async () => {
    const fetchMock = setupApi();
    const user = userEvent.setup();
    mount();
    await screen.findByText('Revenue was 42.');
    await user.click(screen.getAllByRole('button', { name: 'New conversation' })[0]);
    await waitFor(() => expect(window.location.search).toContain('33333333-3333-4333-8333-333333333333'));
    expect(fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith('/conversations') && init?.method === 'POST')).toHaveLength(1);
    cleanup();
    mount();
    await screen.findByText(/Ask a question in plain English/);
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes('33333333-3333-4333-8333-333333333333'))).toBe(true));
    expect(window.location.search).toContain('33333333-3333-4333-8333-333333333333');
  });

  it('selects, renames, and confirms deletion of server conversations', async () => {
    const fetchMock = setupApi();
    const user = userEvent.setup();
    mount();
    await screen.findByText('Revenue was 42.');
    await user.click(screen.getByRole('button', { name: 'Second conversation' }));
    await waitFor(() => expect(screen.getByText('Second conversation')).toBeTruthy());
    await user.click(screen.getByRole('button', { name: 'Rename conversation: Second conversation' }));
    const dialog = screen.getByRole('dialog');
    const titleInput = within(dialog).getByRole('textbox', { name: 'Conversation title' });
    await user.clear(titleInput);
    await user.type(titleInput, 'Renamed conversation');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('button', { name: 'Renamed conversation' })).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Delete conversation: Renamed conversation' }));
    const confirm = screen.getByRole('dialog');
    await user.click(within(confirm).getByRole('button', { name: 'Delete conversation' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining(second.id), expect.objectContaining({ method: 'DELETE' })));
  }, 15000);

  it('shows history loading errors without inventing a local conversation', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('offline'); }));
    mount();
    expect(await screen.findByText(/Could not reach the In-Query API/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Start a conversation' })).toBeTruthy();
  });

  it('preserves a failed question and reuses its request ID for safe retry', async () => {
    const attempts: Array<{ session_id: string; message: string; request_id: string }> = [];
    setupApi([first, second], (body) => {
      attempts.push(body);
      return attempts.length === 1 ? json({ detail: 'temporary failure' }, 502) : json(answer);
    });
    window.history.replaceState({}, '', `/?conversation=${first.id}`);
    const user = userEvent.setup();
    mount();
    const textbox = await screen.findByPlaceholderText(/Ask a question about your data/);
    await user.type(textbox, 'Show revenue');
    await user.click(screen.getByRole('button', { name: 'Send question' }));
    expect(await screen.findByRole('button', { name: 'Retry question' })).toBeTruthy();
    expect((textbox as HTMLTextAreaElement).value).toBe('Show revenue');
    await user.click(screen.getByRole('button', { name: 'Retry question' }));
    await waitFor(() => expect(attempts).toHaveLength(2));
    expect(attempts[0].message).toBe('Show revenue');
    expect(attempts[1].message).toBe(attempts[0].message);
    expect(attempts[1].request_id).toBe(attempts[0].request_id);
    expect(attempts[0].request_id).toMatch(/^[0-9a-f-]{36}$/i);
  });

  it('saves a query separately from an insight snapshot with the originating question', async () => {
    const fetchMock = setupApi();
    window.history.replaceState({}, '', `/?conversation=${first.id}`);
    const user = userEvent.setup();
    mount();
    await screen.findByText('Revenue was 42.');
    await user.click(screen.getByRole('button', { name: 'Save query' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining('/saved-items'), expect.objectContaining({ method: 'POST' })));
    const savedRequest = JSON.parse(String(fetchMock.mock.calls.find(([url, init]) => String(url).endsWith('/saved-items') && init?.method === 'POST')?.[1]?.body));
    expect(savedRequest.kind).toBe('query');
    expect(savedRequest.question).toBe('Show revenue');
    expect(savedRequest.snapshot).toBeUndefined();
  });

  it('reruns a saved question in a new conversation through the existing chat endpoint', async () => {
    const savedQuery = { id: '55555555-5555-4555-8555-555555555555', kind: 'query', title: 'Monthly revenue', description: null, question: 'Show revenue', resolved_question: 'Show monthly revenue', conversation_id: first.id, sql: 'SELECT stale_sql', snapshot: null, snapshot_generated_at: null, created_at: first.created_at, updated_at: first.updated_at };
    const attempts: Array<{ session_id: string; message: string; request_id: string }> = [];
    const fetchMock = setupApi([first, second], (body) => { attempts.push(body); return json(answer); }, [savedQuery]);
    window.history.replaceState({}, '', '/insights');
    const user = userEvent.setup();
    mount();
    const runButton = await screen.findByRole('button', { name: 'Run again in a new conversation' });
    await waitFor(() => expect((runButton as HTMLButtonElement).disabled).toBe(false));
    await user.click(runButton);
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith('/conversations') && init?.method === 'POST')).toBe(true));
    await waitFor(() => expect(attempts).toHaveLength(1));
    expect(attempts[0].message).toBe(savedQuery.resolved_question);
    expect(attempts[0].session_id).not.toBe(first.id);
    expect(attempts[0].request_id).toMatch(/^[0-9a-f-]{36}$/i);
    expect(fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith('/conversations') && init?.method === 'POST')).toHaveLength(1);
    expect(window.location.search).toContain(attempts[0].session_id);
  }, 15000);
});

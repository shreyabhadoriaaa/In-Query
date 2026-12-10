import type { ChatResponse, Conversation, ConversationPage, ConversationSummary, Message, SavedItem, SavedItemKind } from '../types';

const baseUrl = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

async function requestResponse(path: string, init?: RequestInit, timeoutMs = 20_000): Promise<{ response: Response; bodyText: string }> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, { ...init, signal: controller.signal });
    const bodyText = response.status === 204 ? '' : await response.text();
    if (!response.ok) {
      let detail = '';
      try {
        const body: unknown = JSON.parse(bodyText);
        if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') detail = body.detail;
      } catch { /* Use the status when the response has no JSON detail. */ }
      throw new ApiResponseError(`The API returned ${response.status} ${response.statusText || 'error'}${detail ? `: ${detail}` : '.'}`);
    }
    return { response, bodyText };
  } catch (error) {
    if (error instanceof ApiResponseError) throw error;
    if (controller.signal.aborted) throw new Error('The request timed out. Check the connection, then retry.');
    throw new Error(`Could not reach the In-Query API at ${baseUrl}. Check that FastAPI is running.`);
  } finally {
    window.clearTimeout(timeout);
  }
}

class ApiResponseError extends Error {}

async function request<T>(path: string, init?: RequestInit, timeoutMs?: number): Promise<T> {
  const { response, bodyText } = await requestResponse(path, init, timeoutMs);
  if (response.status === 204) return undefined as T;
  try { return JSON.parse(bodyText) as T; }
  catch { throw new Error('The API response was not valid JSON.'); }
}

const json = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export async function listConversations(cursor?: string | null): Promise<ConversationPage> {
  const query = new URLSearchParams({ limit: '30' });
  if (cursor) query.set('cursor', cursor);
  const { response, bodyText } = await requestResponse(`/conversations?${query.toString()}`);
  let data: unknown;
  try { data = JSON.parse(bodyText); }
  catch { throw new Error('The API response was not valid JSON.'); }
  if (!Array.isArray(data) || !data.every(isConversationSummary)) throw new Error('The API returned an unexpected conversation list.');
  return {
    items: data.map(mapSummary),
    nextCursor: response.headers.get('X-Next-Cursor'),
    hasMore: response.headers.get('X-Has-More') === 'true',
  };
}

export async function getConversation(id: string): Promise<Conversation> {
  const data: unknown = await request(`/conversations/${encodeURIComponent(id)}`);
  if (!isConversation(data) || !data.messages.every(isStoredMessage)) throw new Error('The API returned an unexpected conversation.');
  return { ...mapSummary(data), messages: data.messages.map(mapStoredMessage) };
}

export async function createConversation(): Promise<ConversationSummary> {
  const data: unknown = await request('/conversations', json({}));
  if (!isConversationSummary(data)) throw new Error('The API returned an unexpected conversation.');
  return mapSummary(data);
}

export async function renameConversation(id: string, title: string): Promise<ConversationSummary> {
  const data: unknown = await request(`/conversations/${encodeURIComponent(id)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
  });
  if (!isConversationSummary(data)) throw new Error('The API returned an unexpected conversation.');
  return mapSummary(data);
}

export function deleteConversation(id: string): Promise<void> {
  return request(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

export async function sendChatMessage(sessionId: string, message: string, requestId: string): Promise<ChatResponse> {
  const data: unknown = await request('/chat', json({ session_id: sessionId, message, request_id: requestId }), 300_000);
  if (!isChatResponse(data)) throw new Error('The API returned an unexpected chat response.');
  return data;
}

export async function listSavedItems(kind?: SavedItemKind): Promise<SavedItem[]> {
  const query = kind ? `?kind=${kind}` : '';
  const data: unknown = await request(`/saved-items${query}`);
  if (!Array.isArray(data) || !data.every(isSavedItemSummary)) throw new Error('The API returned an unexpected saved item list.');
  return data.map((item) => mapSavedItem({ ...item, resolved_question: null, sql: null, snapshot: null, snapshot_generated_at: null }));
}

export async function getSavedItem(id: string): Promise<SavedItem> {
  const data: unknown = await request(`/saved-items/${encodeURIComponent(id)}`);
  if (!isSavedItem(data)) throw new Error('The API returned an unexpected saved item.');
  return mapSavedItem(data);
}

export async function createSavedItem(input: {
  kind: SavedItemKind; title: string; description?: string; question: string; conversation_id?: string;
  resolved_question?: string | null; sql?: string | null; snapshot?: ChatResponse; snapshot_generated_at?: string;
}): Promise<SavedItem> {
  const data: unknown = await request('/saved-items', json(input));
  if (!isSavedItem(data)) throw new Error('The API returned an unexpected saved item.');
  return mapSavedItem(data);
}

export async function updateSavedItem(id: string, title: string, description?: string): Promise<SavedItem> {
  const data: unknown = await request(`/saved-items/${encodeURIComponent(id)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, description: description || null }),
  });
  if (!isSavedItem(data)) throw new Error('The API returned an unexpected saved item.');
  return mapSavedItem(data);
}

export function deleteSavedItem(id: string): Promise<void> {
  return request(`/saved-items/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

type ApiSummary = { id: string; title: string; created_at: string; updated_at: string; last_activity_at: string };

function isConversationSummary(value: unknown): value is ApiSummary {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return typeof item.id === 'string' && typeof item.title === 'string'
    && typeof item.created_at === 'string' && typeof item.updated_at === 'string'
    && typeof item.last_activity_at === 'string';
}

function isConversation(value: unknown): value is ApiSummary & { messages: unknown[] } {
  return isConversationSummary(value) && 'messages' in value && Array.isArray(value.messages);
}

function mapSummary(value: ApiSummary): ConversationSummary {
  return { id: value.id, title: value.title, createdAt: value.created_at, updatedAt: value.updated_at, lastActivityAt: value.last_activity_at };
}

function isStoredMessage(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return typeof item.id === 'string' && (item.role === 'user' || item.role === 'assistant')
    && typeof item.content === 'string' && typeof item.created_at === 'string'
    && (item.role === 'user'
      ? item.response === null || item.response === undefined
      : isChatResponse(item.response));
}

function mapStoredMessage(value: unknown): Message {
  const item = value as { id: string; role: 'user' | 'assistant'; content: string; response?: ChatResponse | null; created_at: string };
  if (item.role === 'user') return { id: item.id, role: 'user', content: item.content, createdAt: item.created_at };
  if (!item.response) throw new Error('The API returned an assistant message without its stored response data.');
  return { id: item.id, role: 'assistant', content: item.content, response: item.response, createdAt: item.created_at };
}

function isChatResponse(value: unknown): value is ChatResponse {
  if (!value || typeof value !== 'object') return false;
  const data = value as Record<string, unknown>;
  return ['clarification', 'answer', 'error'].includes(String(data.type))
    && typeof data.message === 'string'
    && Array.isArray(data.options) && data.options.every((option) => typeof option === 'string')
    && (typeof data.sql === 'string' || data.sql === null)
    && Array.isArray(data.columns) && data.columns.every((column) => typeof column === 'string')
    && Array.isArray(data.rows) && data.rows.every(Array.isArray)
    && typeof data.truncated === 'boolean'
    && (data.resolved_question === undefined || typeof data.resolved_question === 'string' || data.resolved_question === null);
}

type ApiSavedItem = {
  id: string; kind: SavedItemKind; title: string; description: string | null; question: string;
  resolved_question?: string | null;
  conversation_id: string | null; sql: string | null; snapshot: ChatResponse | null; snapshot_generated_at: string | null;
  created_at: string; updated_at: string;
};

type ApiSavedItemSummary = Omit<ApiSavedItem, 'snapshot' | 'sql' | 'snapshot_generated_at' | 'resolved_question'>;

function isSavedItemSummary(value: unknown): value is ApiSavedItemSummary {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return typeof item.id === 'string' && (item.kind === 'query' || item.kind === 'insight')
    && typeof item.title === 'string' && (typeof item.description === 'string' || item.description === null)
    && typeof item.question === 'string' && (typeof item.conversation_id === 'string' || item.conversation_id === null)
    && typeof item.created_at === 'string' && typeof item.updated_at === 'string';
}

function isSavedItem(value: unknown): value is ApiSavedItem {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return typeof item.id === 'string' && (item.kind === 'query' || item.kind === 'insight')
    && typeof item.title === 'string' && (typeof item.description === 'string' || item.description === null)
    && typeof item.question === 'string' && (typeof item.conversation_id === 'string' || item.conversation_id === null)
    && (item.resolved_question === undefined || typeof item.resolved_question === 'string' || item.resolved_question === null)
    && (typeof item.sql === 'string' || item.sql === null)
    && (item.snapshot === null || isChatResponse(item.snapshot))
    && (typeof item.snapshot_generated_at === 'string' || item.snapshot_generated_at === null)
    && typeof item.created_at === 'string' && typeof item.updated_at === 'string';
}

function mapSavedItem(item: ApiSavedItem): SavedItem {
  return { id: item.id, kind: item.kind, title: item.title, description: item.description, question: item.question,
    resolvedQuestion: item.resolved_question ?? null,
    conversationId: item.conversation_id, sql: item.sql, snapshot: item.snapshot,
    snapshotGeneratedAt: item.snapshot_generated_at,
    createdAt: item.created_at, updatedAt: item.updated_at };
}

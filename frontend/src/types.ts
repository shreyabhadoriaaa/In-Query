export type ChatResponse = {
  type: 'clarification' | 'answer' | 'error';
  message: string;
  options: string[];
  sql: string | null;
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
  resolved_question?: string | null;
};

export type Message =
  | { role: 'user'; content: string; id: string; createdAt?: string }
  | { role: 'assistant'; content: string; response: ChatResponse; id: string; createdAt?: string; retryText?: string; retryRequestId?: string };

export type Conversation = {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  lastActivityAt: string;
  messages: Message[];
};

export type ConversationSummary = Omit<Conversation, 'messages'>;

export type ConversationPage = {
  items: ConversationSummary[];
  nextCursor: string | null;
  hasMore: boolean;
};

export type SavedItemKind = 'query' | 'insight';
export type SavedItem = {
  id: string;
  kind: SavedItemKind;
  title: string;
  description: string | null;
  question: string;
  resolvedQuestion: string | null;
  conversationId: string | null;
  sql: string | null;
  snapshot: ChatResponse | null;
  snapshotGeneratedAt: string | null;
  createdAt: string;
  updatedAt: string;
};

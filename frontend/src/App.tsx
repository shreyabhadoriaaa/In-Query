import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, AppBar, Avatar, Box, Button, Chip, CircularProgress, Dialog, DialogActions,
  DialogContent, DialogContentText, DialogTitle, Divider, Drawer, IconButton,
  List, ListItemButton, ListItemIcon, ListItemText, Paper, Stack,
  Snackbar, TextField, Toolbar, Tooltip, Typography, useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { Link, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import AddRoundedIcon from '@mui/icons-material/AddRounded';
import AutoAwesomeOutlinedIcon from '@mui/icons-material/AutoAwesomeOutlined';
import ChevronRightRoundedIcon from '@mui/icons-material/ChevronRightRounded';
import DataObjectRoundedIcon from '@mui/icons-material/DataObjectRounded';
import DeleteOutlineRoundedIcon from '@mui/icons-material/DeleteOutlineRounded';
import DarkModeOutlinedIcon from '@mui/icons-material/DarkModeOutlined';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import InsightsOutlinedIcon from '@mui/icons-material/InsightsOutlined';
import LightModeOutlinedIcon from '@mui/icons-material/LightModeOutlined';
import MenuRoundedIcon from '@mui/icons-material/MenuRounded';
import QueryStatsRoundedIcon from '@mui/icons-material/QueryStatsRounded';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import StorageRoundedIcon from '@mui/icons-material/StorageRounded';
import { useChat } from './api/useChat';
import { createConversation, createSavedItem, deleteConversation as deleteConversationRequest, getConversation, listConversations, renameConversation } from './api/client';
import type { ChatResponse, Conversation, ConversationSummary, Message, SavedItemKind } from './types';
import ConversationMessage from './components/ConversationMessage';
import QuestionComposer from './components/QuestionComposer';
import SavedItemsPage from './components/SavedItemsPage';

const SIDEBAR_WIDTH = 264;
const examples = [
  'How many completed orders were placed in the last 30 days?',
  'Show completed revenue by payment method this month.',
  'Show product names and their current stock quantities.',
];

function mergeConversations(current: ConversationSummary[], incoming: ConversationSummary[]): ConversationSummary[] {
  const byId = new Map(current.map((item) => [item.id, item]));
  for (const item of incoming) byId.set(item.id, item);
  return [...byId.values()].sort((left, right) =>
    right.lastActivityAt.localeCompare(left.lastActivityAt) || right.id.localeCompare(left.id));
}

type Props = { mode: 'dark' | 'light'; onModeChange: (mode: 'dark' | 'light') => void };

export default function App({ mode, onModeChange }: Props) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversation, setActiveConversation] = useState<Conversation | null>(null);
  const [activeId, setActiveId] = useState('');
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyRetry, setHistoryRetry] = useState(0);
  const [conversationLoading, setConversationLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyCursor, setHistoryCursor] = useState<string | null>(null);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [historyMoreLoading, setHistoryMoreLoading] = useState(false);
  const [historyMoreError, setHistoryMoreError] = useState('');
  const [mobileOpen, setMobileOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<ConversationSummary | null>(null);
  const [renameTarget, setRenameTarget] = useState<ConversationSummary | null>(null);
  const [titleDraft, setTitleDraft] = useState('');
  const [notice, setNotice] = useState('');
  const [actionBusy, setActionBusy] = useState(false);
  const [saveTarget, setSaveTarget] = useState<{ kind: SavedItemKind; question: string; response: ChatResponse; conversationId: string; generatedAt?: string } | null>(null);
  const [pendingSavedQuestion, setPendingSavedQuestion] = useState<{ conversationId: string; question: string } | null>(null);
  const [noticeSeverity, setNoticeSeverity] = useState<'success' | 'error'>('error');
  const creatingRef = useRef(false);
  const location = useLocation();
  const navigate = useNavigate();
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));
  const loadList = async () => {
    const page = await listConversations();
    setConversations((items) => mergeConversations(items, page.items));
    setHistoryCursor(page.nextCursor);
    setHistoryHasMore(page.hasMore);
    return page.items;
  };

  const loadMoreConversations = async () => {
    if (!historyCursor || historyMoreLoading) return;
    setHistoryMoreLoading(true);
    setHistoryMoreError('');
    try {
      const page = await listConversations(historyCursor);
      setConversations((items) => mergeConversations(items, page.items));
      setHistoryCursor(page.nextCursor);
      setHistoryHasMore(page.hasMore);
    } catch (error) {
      setHistoryMoreError(error instanceof Error ? error.message : 'Could not load more conversations.');
    } finally { setHistoryMoreLoading(false); }
  };

  const retryHistory = () => {
    setHistoryError('');
    setHistoryLoading(true);
    setHistoryRetry((attempt) => attempt + 1);
  };

  useEffect(() => {
    let cancelled = false;
    const loadInitial = async () => {
      try {
        const page = await listConversations();
        if (cancelled) return;
        setConversations(page.items);
        setHistoryCursor(page.nextCursor);
        setHistoryHasMore(page.hasMore);
        const requested = new URLSearchParams(location.search).get('conversation');
        const selected = page.items.find((item) => item.id === requested) ?? (location.pathname === '/' && !requested ? page.items[0] : undefined);
        if (selected) {
          setActiveId(selected.id);
          if (location.pathname === '/' && selected.id !== requested) navigate(`/?conversation=${encodeURIComponent(selected.id)}`, { replace: true });
        } else if (!requested && location.pathname === '/') {
          setActiveId('');
          setActiveConversation(null);
        }
      } catch (error) {
        if (!cancelled) setHistoryError(error instanceof Error ? error.message : 'Could not load conversation history.');
      } finally {
        if (!cancelled) { setHistoryLoading(false); setConversationLoading(false); }
      }
    };
    void loadInitial();
    return () => { cancelled = true; };
  }, [historyRetry, location.search, navigate]);

  useEffect(() => {
    if (historyLoading) return;
    const requestedId = new URLSearchParams(location.search).get('conversation');
    if (!requestedId) {
      if (!historyLoading) { setActiveId(''); setActiveConversation(null); setConversationLoading(false); }
      return;
    }
    let cancelled = false;
    setActiveId(requestedId);
    setConversationLoading(true);
    void getConversation(requestedId).then((detail) => {
      if (!cancelled) {
        setActiveConversation(detail);
        const summary: ConversationSummary = {
          id: detail.id, title: detail.title, createdAt: detail.createdAt,
          updatedAt: detail.updatedAt, lastActivityAt: detail.lastActivityAt,
        };
        setConversations((items) => mergeConversations(items, [summary]));
        setHistoryError('');
      }
    }).catch((error) => {
      if (!cancelled) { setActiveConversation(null); setHistoryError(error instanceof Error ? error.message : 'Could not load this conversation.'); }
    }).finally(() => { if (!cancelled) setConversationLoading(false); });
    return () => { cancelled = true; };
  }, [location.search, historyLoading]);

  const selectConversation = async (id: string) => {
    if (id === activeId) { setMobileOpen(false); return; }
    setActiveId(id);
    setActiveConversation(null);
    setConversationLoading(true);
    setHistoryError('');
    navigate(`/?conversation=${encodeURIComponent(id)}`);
    setMobileOpen(false);
  };

  const startNew = async () => {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setActionBusy(true);
    setHistoryError('');
    try {
      const next = await createConversation();
      setConversations((items) => [next, ...items.filter((item) => item.id !== next.id)]);
      setActiveId(next.id);
      setActiveConversation({ ...next, messages: [] });
      navigate(`/?conversation=${encodeURIComponent(next.id)}`);
      setMobileOpen(false);
    } catch (error) { setNotice(error instanceof Error ? error.message : 'Could not create a conversation.'); }
    finally { creatingRef.current = false; setActionBusy(false); }
  };

  const refreshConversation = async (id: string) => {
    const [detail, items] = await Promise.all([getConversation(id), loadList()]);
    if (id === activeId) setActiveConversation(detail);
    return items;
  };

  const saveRename = async () => {
    if (!renameTarget || actionBusy || !titleDraft.trim()) return;
    setActionBusy(true);
    try {
      const updated = await renameConversation(renameTarget.id, titleDraft.trim());
      setConversations((items) => items.map((item) => item.id === updated.id ? updated : item));
      setActiveConversation((current) => current?.id === updated.id ? { ...current, title: updated.title, updatedAt: updated.updatedAt } : current);
      setRenameTarget(null);
    } catch (error) { setNotice(error instanceof Error ? error.message : 'Could not rename this conversation.'); }
    finally { setActionBusy(false); }
  };

  const deleteConversation = async () => {
    if (!deleteTarget || actionBusy) return;
    const deletedId = deleteTarget.id;
    setActionBusy(true);
    try {
      await deleteConversationRequest(deletedId);
      setConversations((items) => items.filter((item) => item.id !== deletedId));
      setDeleteTarget(null);
      if (activeId === deletedId) {
        const remaining = conversations.filter((item) => item.id !== deletedId);
        if (remaining[0]) await selectConversation(remaining[0].id);
        else { setActiveId(''); setActiveConversation(null); navigate('/'); }
      }
      try { await loadList(); }
      catch (error) { setNotice(`Conversation deleted, but history could not refresh: ${error instanceof Error ? error.message : 'network error'}`); }
    } catch (error) { setNotice(error instanceof Error ? error.message : 'Could not delete this conversation.'); }
    finally { setActionBusy(false); }
  };
  const runSavedQuery = async (question: string) => {
    const next = await createConversation();
    setConversations((items) => mergeConversations([next], items));
    setActiveId(next.id);
    setActiveConversation({ ...next, messages: [] });
    setPendingSavedQuestion({ conversationId: next.id, question });
    navigate(`/?conversation=${encodeURIComponent(next.id)}`);
  };
  const saveItem = async (title: string, description: string) => {
    if (!saveTarget) return;
    await createSavedItem({
      kind: saveTarget.kind, title, description, question: saveTarget.question,
      conversation_id: saveTarget.conversationId, sql: saveTarget.response.sql,
      ...(saveTarget.kind === 'query' ? { resolved_question: saveTarget.response.resolved_question ?? saveTarget.question } : {}),
      ...(saveTarget.kind === 'insight' ? { snapshot: saveTarget.response, snapshot_generated_at: saveTarget.generatedAt } : {}),
    });
    setSaveTarget(null);
    setNoticeSeverity('success');
    setNotice(saveTarget.kind === 'query' ? 'Query saved for reuse.' : 'Insight snapshot saved.');
  };
  const active = activeConversation;
  const sidebar = (
    <Sidebar
      mode={mode}
      activeId={activeId}
      conversations={conversations}
      hasMore={historyHasMore}
      loadingMore={historyMoreLoading}
      moreError={historyMoreError}
      path={location.pathname}
      onNew={startNew}
      onSelect={selectConversation}
      onRename={(conversation) => { setRenameTarget(conversation); setTitleDraft(conversation.title); }}
      onDelete={(conversation) => setDeleteTarget(conversation)}
      onNavigate={() => setMobileOpen(false)}
      onModeChange={onModeChange}
      onLoadMore={() => void loadMoreConversations()}
    />
  );

  return (
    <Box className="app-shell">
      {isMobile ? <Drawer open={mobileOpen} onClose={() => setMobileOpen(false)}>{sidebar}</Drawer>
        : <Box sx={{ width: SIDEBAR_WIDTH, flexShrink: 0 }}>{sidebar}</Box>}
      <Box className="workspace-scroll">
        {isMobile && <AppBar position="sticky" color="transparent" elevation={0} sx={{ borderBottom: 1, borderColor: 'divider', backdropFilter: 'blur(12px)' }}>
          <Toolbar><IconButton aria-label="Open navigation" onClick={() => setMobileOpen(true)} edge="start"><MenuRoundedIcon /></IconButton><Typography sx={{ ml: 1, fontWeight: 700, letterSpacing: '.08em' }}>IN-QUERY</Typography></Toolbar>
        </AppBar>}
        <Routes>
          <Route path="/" element={<Workspace key={active?.id ?? 'empty'} conversation={active ?? undefined} loading={historyLoading || conversationLoading} error={historyError} onRetryLoad={retryHistory} onUpdated={refreshConversation} onNew={() => void startNew()} onSaveResult={(kind, question, response, generatedAt) => active && setSaveTarget({ kind, question, response, conversationId: active.id, generatedAt })} pendingSavedQuestion={pendingSavedQuestion} onSavedQuestionConsumed={() => setPendingSavedQuestion(null)} />} />
          <Route path="/sources" element={<Placeholder icon={<StorageRoundedIcon />} title="Data sources" description="Database connection management is not available in this frontend phase. The current backend connects to the PostgreSQL database configured on the server." />} />
          <Route path="/insights" element={<SavedItemsPage onRunQuery={runSavedQuery} />} />
          <Route path="/schema" element={<Placeholder icon={<DataObjectRoundedIcon />} title="Schema explorer" description="A schema browsing endpoint is not currently provided by the backend, so this section is a placeholder." />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<Placeholder icon={<QueryStatsRoundedIcon />} title="Page not found" description="This page is not available." />} />
        </Routes>
      </Box>
      <Dialog open={Boolean(renameTarget)} onClose={() => !actionBusy && setRenameTarget(null)} aria-labelledby="rename-conversation-title">
        <DialogTitle id="rename-conversation-title">Rename conversation</DialogTitle>
        <DialogContent><TextField autoFocus fullWidth margin="dense" label="Conversation title" value={titleDraft} onChange={(event) => setTitleDraft(event.target.value)} inputProps={{ maxLength: 120 }} /></DialogContent>
        <DialogActions><Button onClick={() => setRenameTarget(null)} disabled={actionBusy}>Cancel</Button><Button onClick={() => void saveRename()} disabled={actionBusy || !titleDraft.trim()}>Save</Button></DialogActions>
      </Dialog>
      <SaveItemDialog target={saveTarget} onClose={() => !actionBusy && setSaveTarget(null)} onSave={saveItem} />
      <Dialog open={Boolean(deleteTarget)} onClose={() => !actionBusy && setDeleteTarget(null)} aria-labelledby="delete-conversation-title">
        <DialogTitle id="delete-conversation-title">Delete this conversation?</DialogTitle>
        <DialogContent>
          <DialogContentText>This permanently deletes this conversation and its messages from the configured PostgreSQL database.</DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteTarget(null)} disabled={actionBusy}>Cancel</Button>
          <Button onClick={() => void deleteConversation()} color="error" disabled={actionBusy} startIcon={actionBusy ? <CircularProgress size={16} /> : <DeleteOutlineRoundedIcon />}>
            {actionBusy ? 'Deleting…' : 'Delete conversation'}
          </Button>
        </DialogActions>
      </Dialog>
      <Snackbar open={Boolean(notice)} autoHideDuration={7000} onClose={() => setNotice('')}>
        <Alert severity={noticeSeverity} onClose={() => setNotice('')}>{notice}</Alert>
      </Snackbar>
    </Box>
  );
}

function Sidebar(props: {
  mode: 'dark' | 'light'; activeId: string; conversations: ConversationSummary[]; path: string;
  hasMore: boolean; loadingMore: boolean; moreError: string; onLoadMore: () => void;
  onNew: () => void; onSelect: (id: string) => void; onRename: (conversation: ConversationSummary) => void; onDelete: (conversation: ConversationSummary) => void; onNavigate: () => void;
  onModeChange: (mode: 'dark' | 'light') => void;
}) {
  const nav = useNavigate();
  const routeItems = [
    { label: 'Saved insights', path: '/insights', icon: <InsightsOutlinedIcon /> },
    { label: 'Data sources', path: '/sources', icon: <StorageRoundedIcon /> },
    { label: 'Schema explorer', path: '/schema', icon: <DataObjectRoundedIcon />, hint: 'Planned' },
  ];
  return (
    <Box component="aside" className={`sidebar-panel sidebar-panel--${props.mode}`} sx={{ width: SIDEBAR_WIDTH, height: '100vh', minHeight: 0, boxSizing: 'border-box', position: 'sticky', top: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden', p: 1.75, borderRight: 1, borderColor: 'divider', bgcolor: 'background.paper' }}>
      <Box component={Link} to="/" onClick={props.onNavigate} sx={{ display: 'block', mx: .5, mb: 2, flexShrink: 0, textDecoration: 'none', ...(props.mode === 'dark' ? { color: '#F3EBDD' } : {}) }} aria-label="In-Query home">
        <Box sx={{ width: 192, maxWidth: '100%', height: 46, display: 'flex', alignItems: 'center', gap: 1 }}>
          <Box component="img" src="/brand/in-query-logo.png" alt="" sx={{ width: 46, height: 46, flexShrink: 0, display: 'block', objectFit: 'contain' }} />
          <Typography sx={{ fontSize: 17, fontWeight: 650, letterSpacing: '.12em', lineHeight: 1, whiteSpace: 'nowrap' }}>IN-QUERY</Typography>
        </Box>
      </Box>
      <Button onClick={props.onNew} fullWidth variant="contained" startIcon={<AddRoundedIcon />} sx={{ minHeight: 42, justifyContent: 'flex-start', px: 1.5, mb: 1.5, borderRadius: 2.5, flexShrink: 0, boxShadow: 'none', '&:hover': { boxShadow: 'none', bgcolor: 'primary.dark' } }}>New conversation</Button>
      <Typography variant="overline" color="text.secondary" sx={{ px: 1.25, mb: .5, letterSpacing: '.12em', lineHeight: 1.8, flexShrink: 0 }}>Workspace</Typography>
      <List disablePadding sx={{ flexShrink: 0 }}>
        {routeItems.map((item) => <ListItemButton key={item.path} selected={props.path === item.path} onClick={() => { nav(item.path); props.onNavigate(); }} sx={{ minHeight: 37, borderRadius: 2, mb: .2, px: 1.25, '&.Mui-selected': { bgcolor: 'action.selected', color: 'primary.main' }, '&.Mui-selected:hover': { bgcolor: 'action.selected' } }}>
          <ListItemIcon sx={{ minWidth: 34, color: 'inherit', '& .MuiSvgIcon-root': { fontSize: 20 } }}>{item.icon}</ListItemIcon><ListItemText primary={item.label} primaryTypographyProps={{ fontSize: 13.5, fontWeight: props.path === item.path ? 600 : 500 }} />{item.hint && <Chip size="small" label={item.hint} variant="outlined" sx={{ fontSize: 9.5, height: 19, borderColor: 'divider', color: 'text.secondary' }} />}
        </ListItemButton>)}
      </List>
      <Divider sx={{ my: 1.25, flexShrink: 0 }} />
      <Stack className="sidebar-recent-heading" direction="row" alignItems="center" justifyContent="space-between" sx={{ px: 1, mb: .35, flexShrink: 0 }}>
        <Typography variant="overline" color="text.secondary" sx={{ letterSpacing: '.12em' }}>Recent conversations</Typography>
        <Tooltip title="New conversation"><IconButton size="small" aria-label="New conversation" onClick={props.onNew} sx={{ width: 32, height: 32 }}><AddRoundedIcon fontSize="small" /></IconButton></Tooltip>
      </Stack>
      <List aria-label="Recent conversations" className="sidebar-conversation-list" disablePadding sx={{ minHeight: 0, flex: 1, overflowY: 'auto', overflowX: 'hidden', overscrollBehaviorY: 'contain', pr: .25 }}>
        {props.conversations.map((item) => <Box key={item.id} className="conversation-row" sx={{ position: 'relative', mb: .2 }}>
          <ListItemButton className="conversation-title-button" title={item.title} selected={item.id === props.activeId} onClick={() => props.onSelect(item.id)} sx={{ minWidth: 0, minHeight: 38, borderRadius: 2, py: .45, px: 1, borderLeft: '2px solid transparent', transition: 'padding-right 140ms ease, background-color 140ms ease', '&.Mui-selected': { bgcolor: 'action.selected', borderLeftColor: 'primary.main' }, '&.Mui-selected:hover': { bgcolor: 'action.selected' } }}>
            <ListItemIcon sx={{ minWidth: 31, color: item.id === props.activeId ? 'primary.main' : 'text.secondary', '& .MuiSvgIcon-root': { fontSize: 18 } }}><QueryStatsRoundedIcon fontSize="small" /></ListItemIcon><ListItemText primary={item.title} primaryTypographyProps={{ noWrap: true, fontSize: 13, color: item.id === props.activeId ? 'text.primary' : 'text.secondary', fontWeight: item.id === props.activeId ? 600 : 400 }} />
          </ListItemButton>
          <Stack className="conversation-actions" direction="row" alignItems="center" spacing={0} sx={{ position: 'absolute', top: 3, right: 3, opacity: 0, transition: 'opacity 120ms ease', borderRadius: 1.5, bgcolor: 'background.paper' }}>
            <Tooltip title={`Rename ${item.title}`}><IconButton size="small" aria-label={`Rename conversation: ${item.title}`} onClick={() => props.onRename(item)} sx={{ width: 31, height: 32 }}><EditOutlinedIcon sx={{ fontSize: 16 }} /></IconButton></Tooltip>
            <Tooltip title={`Delete ${item.title}`}><IconButton size="small" aria-label={`Delete conversation: ${item.title}`} onClick={() => props.onDelete(item)} sx={{ width: 31, height: 32 }}><DeleteOutlineRoundedIcon sx={{ fontSize: 16 }} /></IconButton></Tooltip>
          </Stack>
        </Box>)}
        {!props.conversations.length && <Typography variant="caption" color="text.secondary" sx={{ px: 1.25, py: 1.25, display: 'block', lineHeight: 1.5 }}>Your conversations will appear here.</Typography>}
        {props.hasMore && <Box sx={{ px: 1, py: .75 }}><Button size="small" fullWidth disabled={props.loadingMore} onClick={props.onLoadMore} startIcon={props.loadingMore ? <CircularProgress size={14} /> : undefined}>Load more conversations</Button></Box>}
        {props.moreError && <Alert severity="error" action={<Button color="inherit" size="small" onClick={props.onLoadMore}>Retry</Button>} sx={{ mx: .5, my: .5 }}>{props.moreError}</Alert>}
      </List>
      <Box className="sidebar-footer" sx={{ flexShrink: 0, pt: .75, mt: .75, borderTop: 1, borderColor: 'divider' }}>
      <ListItemButton onClick={() => { nav('/settings'); props.onNavigate(); }} selected={props.path === '/settings'} sx={{ minHeight: 40, borderRadius: 2, px: 1.25, '&.Mui-selected': { bgcolor: 'action.selected', color: 'primary.main' } }}>
        <ListItemIcon sx={{ minWidth: 34, color: 'inherit', '& .MuiSvgIcon-root': { fontSize: 20 } }}><SettingsOutlinedIcon /></ListItemIcon><ListItemText primary="Settings" primaryTypographyProps={{ fontSize: 13.5, fontWeight: 500 }} /><ChevronRightRoundedIcon sx={{ fontSize: 18 }} />
      </ListItemButton>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ px: 1.25, pt: 1, mt: .25 }}>
        <Avatar sx={{ width: 29, height: 29, bgcolor: 'action.selected', color: 'primary.light', fontSize: 12 }}>IQ</Avatar><Box sx={{ flex: 1 }}><Typography variant="caption" display="block" fontWeight={600}>Local workspace</Typography><Typography variant="caption" color="text.secondary">Self-hosted</Typography></Box>
        <IconButton size="small" aria-label="Toggle color theme" onClick={() => props.onModeChange(props.mode === 'dark' ? 'light' : 'dark')} sx={{ width: 36, height: 36, border: '1px solid var(--mui-palette-divider)', '&:hover': { borderColor: 'var(--mui-palette-divider)' }, '&:focus-visible': { outline: '1px solid var(--mui-palette-divider)', outlineOffset: 2 } }}>{props.mode === 'dark' ? <LightModeOutlinedIcon fontSize="small" /> : <DarkModeOutlinedIcon fontSize="small" />}</IconButton>
      </Stack>
      </Box>
    </Box>
  );
}

function Workspace({ conversation, loading, error, onRetryLoad, onUpdated, onNew, onSaveResult, pendingSavedQuestion, onSavedQuestionConsumed }: {
  conversation?: Conversation; loading: boolean; error: string;
  onRetryLoad: () => void;
  onUpdated: (id: string) => Promise<ConversationSummary[]>; onNew: () => void;
  onSaveResult: (kind: SavedItemKind, question: string, response: ChatResponse, generatedAt?: string) => void;
  pendingSavedQuestion: { conversationId: string; question: string } | null;
  onSavedQuestionConsumed: () => void;
}) {
  const [draft, setDraft] = useState('');
  const [transientError, setTransientError] = useState<Message | null>(null);
  const sendingRef = useRef(false);
  const rerunStartedFor = useRef('');
  const chat = useChat();
  const messages = conversation?.messages ?? [];
  const busy = chat.isPending || sendingRef.current;
  const send = async (value = draft, appendUser = true, retryRequestId?: string) => {
    const clean = value.trim();
    if (!clean || sendingRef.current || !conversation) return;
    sendingRef.current = true;
    setTransientError(null);
    if (appendUser) setDraft('');
    const requestId = retryRequestId ?? crypto.randomUUID();
    try {
      await chat.mutateAsync({ sessionId: conversation.id, message: clean, requestId });
      setDraft('');
    } catch (error) {
      const response: ChatResponse = { type: 'error', message: error instanceof Error ? error.message : 'Something went wrong.', options: [], sql: null, columns: [], rows: [], truncated: false };
      if (appendUser) setDraft(clean);
      setTransientError({ role: 'assistant', content: response.message, response, id: crypto.randomUUID(), retryText: clean, retryRequestId: requestId });
      sendingRef.current = false;
      return;
    }
    try {
      await onUpdated(conversation.id);
    } catch {
      const response: ChatResponse = { type: 'error', message: 'Your response was saved, but this conversation could not be refreshed. Reload it to see the saved result.', options: [], sql: null, columns: [], rows: [], truncated: false };
      setTransientError({ role: 'assistant', content: response.message, response, id: crypto.randomUUID() });
    } finally {
      sendingRef.current = false;
    }
  };

  useEffect(() => {
    if (!pendingSavedQuestion || !conversation || loading || conversation.messages.length || pendingSavedQuestion.conversationId !== conversation.id || rerunStartedFor.current === conversation.id) return;
    rerunStartedFor.current = conversation.id;
    onSavedQuestionConsumed();
    void send(pendingSavedQuestion.question);
  }, [pendingSavedQuestion, conversation, loading]);

  return (
    <Box sx={{ maxWidth: 1040, px: { xs: 2, sm: 4, lg: 7 }, pt: { xs: 4, md: 7 }, pb: 5, mx: 'auto' }}>
      {loading ? <Stack direction="row" spacing={1.5} alignItems="center" justifyContent="center" role="status" sx={{ py: 12 }}><CircularProgress size={20} /><Typography color="text.secondary">Loading conversation history…</Typography></Stack> : <>
      {error && <Alert severity="error" sx={{ mb: 3 }} action={<Button color="inherit" size="small" onClick={onRetryLoad}>Retry</Button>}>{error}</Alert>}
      {!conversation ? <Stack spacing={2} alignItems="flex-start" sx={{ py: { xs: 3, md: 8 } }}>
        <Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.16em' }}>Conversational analytics</Typography>
        <Typography variant="h1">Your data has <Box component="span" sx={{ color: 'primary.light' }}>answers.</Box></Typography>
        <Typography color="text.secondary">Create a conversation to ask questions about your PostgreSQL data.</Typography>
        <Button variant="contained" startIcon={<AddRoundedIcon />} onClick={onNew}>Start a conversation</Button>
      </Stack> : messages.length === 0 ? <>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2 }}><Box sx={{ width: 30, height: 1, bgcolor: 'primary.main' }} /><Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.16em' }}>Conversational analytics</Typography></Stack>
        <Typography variant="h1" sx={{ maxWidth: 730, mb: 1.5 }}>Your data has <Box component="span" sx={{ color: 'primary.light' }}>answers.</Box></Typography>
        <Typography color="text.secondary" sx={{ maxWidth: 570, mb: 5 }}>Ask a question in plain English. In-Query translates it into a safe database query and explains what it finds.</Typography>
        <QuestionComposer value={draft} onChange={setDraft} onSubmit={() => void send()} loading={busy} />
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 3, mb: 1.5 }}><AutoAwesomeOutlinedIcon sx={{ fontSize: 17, color: 'secondary.main' }} /><Typography variant="caption" color="text.secondary">A few questions to get started</Typography></Stack>
        <Stack direction="row" useFlexGap flexWrap="wrap" gap={1}>
          {examples.map((example) => <Chip key={example} clickable disabled={busy} label={example} onClick={() => void send(example)} variant="outlined" sx={{ height: 'auto', py: .7, '& .MuiChip-label': { whiteSpace: 'normal', px: 1.4 } }} />)}
        </Stack>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 5, color: 'text.secondary' }}><StorageRoundedIcon sx={{ fontSize: 17 }} /><Typography variant="caption">Questions run against PostgreSQL configured on your backend.</Typography></Stack>
      </> : <>
        <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 4 }}><Box><Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.15em' }}>Conversation</Typography><Typography variant="h2" sx={{ mt: .5 }}>{conversation?.title}</Typography></Box><Tooltip title="Start new"><IconButton aria-label="Start new conversation" onClick={onNew}><AddRoundedIcon /></IconButton></Tooltip></Stack>
        <Stack spacing={3} sx={{ mb: 4 }}>
          {messages.map((message, index) => <ConversationMessage key={message.id} message={message} question={message.role === 'assistant' ? [...messages.slice(0, index)].reverse().find((item) => item.role === 'user')?.content ?? '' : ''} onSave={onSaveResult} onOption={(option) => void send(option)} onRetry={(question, requestId) => void send(question, false, requestId)} loading={busy} />)}
          {transientError && <ConversationMessage message={transientError} onOption={() => undefined} onRetry={(question, requestId) => void send(question, false, requestId)} loading={busy} />}
          {busy && <Stack direction="row" spacing={1.5} alignItems="center" role="status" aria-live="polite"><CircularProgress size={19} /><Typography color="text.secondary">In-Query is working through your question…</Typography></Stack>}
        </Stack>
        <QuestionComposer value={draft} onChange={setDraft} onSubmit={() => void send()} loading={busy} compact />
      </>}
      </>}
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', textAlign: 'center', mt: 2 }}>Queries are generated and executed by your configured backend. Always review results before making decisions.</Typography>
    </Box>
  );
}

function Placeholder({ icon, title, description }: { icon: React.ReactNode; title: string; description: string }) {
  return <Box sx={{ maxWidth: 720, mx: 'auto', px: { xs: 2, sm: 5 }, pt: { xs: 6, md: 12 } }}><Avatar sx={{ width: 48, height: 48, bgcolor: 'action.selected', color: 'primary.light', mb: 2 }}>{icon}</Avatar><Typography variant="h2" sx={{ mb: 1 }}>{title}</Typography><Typography color="text.secondary" sx={{ maxWidth: 550 }}>{description}</Typography><Chip label="Not implemented yet" size="small" variant="outlined" sx={{ mt: 3 }} /></Box>;
}

function SaveItemDialog({ target, onClose, onSave }: {
  target: { kind: SavedItemKind; question: string } | null;
  onClose: () => void;
  onSave: (title: string, description: string) => Promise<void>;
}) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!target) return;
    setTitle(target.question.replace(/\s+/g, ' ').trim().slice(0, 120));
    setDescription(''); setError('');
  }, [target?.kind, target?.question]);
  const save = async () => {
    if (!title.trim() || busy) return;
    setBusy(true); setError('');
    try { await onSave(title.trim(), description.trim()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not save this item.'); }
    finally { setBusy(false); }
  };
  return <Dialog open={Boolean(target)} onClose={() => !busy && onClose()} aria-labelledby="save-item-title">
    <DialogTitle id="save-item-title">Save {target?.kind === 'query' ? 'query' : 'insight snapshot'}</DialogTitle>
    <DialogContent>
      {target?.kind === 'insight' && <DialogContentText sx={{ mb: 1 }}>This stores the result rows returned by this query. It remains a snapshot and will not refresh automatically.</DialogContentText>}
      {error && <Alert severity="error" role="alert" sx={{ mb: 1 }}>{error}</Alert>}
      <TextField autoFocus fullWidth margin="dense" label="Title" value={title} onChange={(event) => setTitle(event.target.value)} inputProps={{ maxLength: 120 }} />
      <TextField fullWidth margin="dense" label="Notes (optional)" multiline minRows={2} value={description} onChange={(event) => setDescription(event.target.value)} inputProps={{ maxLength: 2000 }} />
    </DialogContent>
    <DialogActions><Button disabled={busy} onClick={onClose}>Cancel</Button><Button disabled={busy || !title.trim()} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</Button></DialogActions>
  </Dialog>;
}

function SettingsPage() {
  const items = useMemo(() => [
    { title: 'Appearance', detail: 'The interface follows your operating system light/dark preference.' },
    { title: 'API endpoint', detail: import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000 (default)' },
    { title: 'Conversation storage', detail: 'Conversation messages and query results are stored in the configured PostgreSQL database. Prompt context is bounded to the latest 10 messages.' },
  ], []);
  return <Box sx={{ maxWidth: 760, mx: 'auto', px: { xs: 2, sm: 5 }, pt: { xs: 5, md: 9 } }}><Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.15em' }}>Preferences</Typography><Typography variant="h2" sx={{ mt: .5, mb: 4 }}>Settings</Typography><Stack spacing={2}>
    {items.map((item) => <Paper key={item.title} variant="outlined" sx={{ p: 2.5 }}><Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between"><Box><Typography fontWeight={600}>{item.title}</Typography><Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>{item.detail}</Typography></Box></Stack></Paper>)}
  </Stack></Box>;
}

import { useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent,
  DialogContentText, DialogTitle, Divider, List, ListItemButton, ListItemText, Paper,
  Stack, TextField, Typography,
} from '@mui/material';
import PlayArrowRoundedIcon from '@mui/icons-material/PlayArrowRounded';
import { deleteSavedItem, getSavedItem, listSavedItems, updateSavedItem } from '../api/client';
import type { SavedItem, SavedItemKind } from '../types';
import { ExecutionStatus, ResultsTable, SqlPanel } from './Results';
import { exportResponse } from '../utils/exportResults';

type Props = { onRunQuery: (question: string) => Promise<void> };

export default function SavedItemsPage({ onRunQuery }: Props) {
  const [items, setItems] = useState<SavedItem[]>([]);
  const [openedItem, setOpenedItem] = useState<SavedItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [detailRetry, setDetailRetry] = useState(0);
  const [filter, setFilter] = useState<'all' | SavedItemKind>('all');
  const [selectedId, setSelectedId] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [retryAction, setRetryAction] = useState<(() => void) | null>(null);
  const [notice, setNotice] = useState('');
  const [renameTarget, setRenameTarget] = useState<SavedItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<SavedItem | null>(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [rerunning, setRerunning] = useState(false);

  const load = async () => {
    setLoading(true); setError('');
    try { setItems(await listSavedItems()); setRetryAction(null); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load saved items.'); setRetryAction(() => () => void load()); }
    finally { setLoading(false); }
  };
  useEffect(() => { void load(); }, []);

  const visible = useMemo(() => items.filter((item) => filter === 'all' || item.kind === filter), [filter, items]);
  const selected = visible.find((item) => item.id === selectedId) ?? visible[0];
  const selectedDetail = openedItem?.id === selected?.id ? openedItem : null;

  useEffect(() => {
    if (!selected) { setOpenedItem(null); setDetailError(''); return; }
    let cancelled = false;
    setDetailLoading(true); setDetailError('');
    void getSavedItem(selected.id).then((item) => { if (!cancelled) setOpenedItem(item); })
      .catch((cause) => { if (!cancelled) setDetailError(cause instanceof Error ? cause.message : 'Could not open this saved snapshot.'); })
      .finally(() => { if (!cancelled) setDetailLoading(false); });
    return () => { cancelled = true; };
  }, [selected?.id, detailRetry]);

  const saveUpdate = async () => {
    if (!renameTarget || !title.trim() || busy) return;
    setBusy(true);
    setError(''); setRetryAction(null);
    try {
      const updated = await updateSavedItem(renameTarget.id, title.trim(), description.trim());
      setItems((current) => current.map((item) => item.id === updated.id ? updated : item));
      setRenameTarget(null); setNotice('Saved item updated.');
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not update this saved item.'); setRetryAction(() => () => void saveUpdate()); }
    finally { setBusy(false); }
  };

  const remove = async () => {
    if (!deleteTarget || busy) return;
    setBusy(true);
    setError(''); setRetryAction(null);
    try {
      await deleteSavedItem(deleteTarget.id);
      setItems((current) => current.filter((item) => item.id !== deleteTarget.id));
      setDeleteTarget(null); setNotice('Saved item deleted.');
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not delete this saved item.'); setRetryAction(() => () => void remove()); }
    finally { setBusy(false); }
  };

  const run = async (item: SavedItem) => {
    setRerunning(true); setError(''); setRetryAction(null);
    try { await onRunQuery(item.resolvedQuestion || item.question); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not rerun this query.'); setRetryAction(() => () => void run(item)); }
    finally { setRerunning(false); }
  };

  return <Box sx={{ maxWidth: 1160, mx: 'auto', px: { xs: 2, sm: 4, lg: 6 }, pt: { xs: 4, md: 8 }, pb: 6 }}>
    <Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.15em' }}>Library</Typography>
    <Typography variant="h2" sx={{ mt: .5, mb: 1 }}>Saved queries & insights</Typography>
    <Typography color="text.secondary" sx={{ mb: 3 }}>Queries rerun against current data. Insights preserve the result snapshot you saved.</Typography>
    {error && <Alert severity="error" sx={{ mb: 2 }} action={retryAction ? <Button color="inherit" size="small" onClick={retryAction}>Retry</Button> : undefined}>{error}</Alert>}
    {notice && <Alert severity="success" onClose={() => setNotice('')} sx={{ mb: 2 }}>{notice}</Alert>}
    <Stack direction="row" spacing={1} sx={{ mb: 2 }}>
      {(['all', 'query', 'insight'] as const).map((value) => <Button key={value} size="small" variant={filter === value ? 'contained' : 'outlined'} onClick={() => setFilter(value)}>{value === 'all' ? 'All items' : value === 'query' ? 'Saved queries' : 'Saved insights'}</Button>)}
    </Stack>
    {loading ? <Stack direction="row" spacing={1} role="status" alignItems="center" sx={{ py: 6 }}><CircularProgress size={18} /><Typography color="text.secondary">Loading saved items…</Typography></Stack>
      : visible.length === 0 ? <Paper variant="outlined" sx={{ p: { xs: 2.5, md: 4 } }}><Typography fontWeight={600}>{filter === 'query' ? 'No saved queries yet' : filter === 'insight' ? 'No saved insights yet' : 'Nothing saved yet'}</Typography><Typography color="text.secondary" sx={{ mt: .5 }}>Save a query to reuse its question, or save an insight to preserve the returned result.</Typography></Paper>
        : <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(260px, .75fr) minmax(0, 1.5fr)' }, gap: 2, alignItems: 'start' }}>
          <Paper variant="outlined" sx={{ overflow: 'hidden' }}><List disablePadding aria-label="Saved queries and insights">
            {visible.map((item, index) => <Box key={item.id}><ListItemButton selected={selected?.id === item.id} onClick={() => setSelectedId(item.id)} sx={{ alignItems: 'flex-start', py: 1.5 }}>
              <ListItemText primary={<Stack direction="row" spacing={1} alignItems="center"><Typography component="span" fontWeight={600} noWrap>{item.title}</Typography><Chip label={item.kind === 'query' ? 'Query' : 'Snapshot'} size="small" variant="outlined" /></Stack>} secondary={item.question} secondaryTypographyProps={{ sx: { mt: .5, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' } }} />
            </ListItemButton>{index < visible.length - 1 && <Divider />}</Box>)}
          </List></Paper>
          {selected && <Paper variant="outlined" sx={{ p: { xs: 2, sm: 2.5 }, minWidth: 0 }}>
            <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" alignItems={{ sm: 'flex-start' }} spacing={1}>
              <Box sx={{ minWidth: 0 }}><Chip label={selected.kind === 'query' ? 'Reusable query' : 'Saved snapshot'} size="small" color="primary" variant="outlined" /><Typography variant="h3" sx={{ mt: 1 }}>{selected.title}</Typography>{selected.description && <Typography color="text.secondary" sx={{ mt: .5 }}>{selected.description}</Typography>}</Box>
              <Stack direction="row" spacing={.5}><Button size="small" onClick={() => { setRenameTarget(selected); setTitle(selected.title); setDescription(selected.description ?? ''); }}>Rename</Button><Button size="small" color="error" onClick={() => setDeleteTarget(selected)}>Delete</Button></Stack>
            </Stack>
            <Typography variant="overline" color="text.secondary" sx={{ display: 'block', mt: 2 }}>Original question</Typography>
            <Typography sx={{ whiteSpace: 'pre-wrap' }}>{selected.question}</Typography>
            {selected.kind === 'query' ? <>
              {selectedDetail?.resolvedQuestion && selectedDetail.resolvedQuestion !== selected.question && <><Typography variant="overline" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>Clarified request used for a fresh run</Typography><Typography sx={{ whiteSpace: 'pre-wrap' }}>{selectedDetail.resolvedQuestion}</Typography></>}
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>Stored SQL is retained for reference only. Running this query generates and validates a fresh query against current data.</Typography>
              {detailLoading && <Typography variant="caption" color="text.secondary">Opening saved query…</Typography>}
              {detailError && <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => setDetailRetry((n) => n + 1)}>Retry</Button>} sx={{ mt: 1 }}>{detailError}</Alert>}
              {selectedDetail?.sql && <SqlPanel sql={selectedDetail.sql} />}
              <Button sx={{ mt: 2 }} variant="contained" startIcon={rerunning ? <CircularProgress size={16} color="inherit" /> : <PlayArrowRoundedIcon />} disabled={rerunning || detailLoading || !selectedDetail} onClick={() => selectedDetail && void run(selectedDetail)}>{rerunning ? 'Starting fresh query…' : 'Run again in a new conversation'}</Button>
            </> : detailLoading ? <Stack direction="row" spacing={1} role="status" alignItems="center" sx={{ py: 2 }}><CircularProgress size={16} /><Typography variant="body2" color="text.secondary">Opening saved snapshot…</Typography></Stack> : detailError ? <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => setDetailRetry((n) => n + 1)}>Retry</Button>} sx={{ mt: 2 }}>{detailError}</Alert> : selectedDetail?.snapshot ? <>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>Snapshot saved {selectedDetail.snapshotGeneratedAt ? new Date(selectedDetail.snapshotGeneratedAt).toLocaleString() : 'without a generation timestamp'}. It is not live data.</Typography>
              <Typography sx={{ mt: 1, whiteSpace: 'pre-wrap' }}>{selectedDetail.snapshot.message}</Typography>
              <ExecutionStatus rowCount={selectedDetail.snapshot.rows.length} columnCount={selectedDetail.snapshot.columns.length} truncated={selectedDetail.snapshot.truncated} />
              {selectedDetail.snapshot.truncated && <Alert severity="warning" sx={{ mt: 1 }}>This snapshot contains only the rows returned by the server limit.</Alert>}
              <Stack direction="row" spacing={.5} sx={{ my: 1 }}>
                <Button size="small" onClick={() => exportResponse(selectedDetail.snapshot!, { title: selected.title, question: selected.question, generatedAt: selectedDetail.snapshotGeneratedAt ?? selected.createdAt, sql: selected.sql }, 'csv')}>Export CSV{selectedDetail.snapshot.truncated ? ' (partial)' : ''}</Button>
                <Button size="small" onClick={() => exportResponse(selectedDetail.snapshot!, { title: selected.title, question: selected.question, generatedAt: selectedDetail.snapshotGeneratedAt ?? selected.createdAt, sql: selected.sql }, 'json')}>Export JSON</Button>
              </Stack>
              {selectedDetail.snapshot.rows.length ? <ResultsTable columns={selectedDetail.snapshot.columns} rows={selectedDetail.snapshot.rows} /> : <Typography color="text.secondary" sx={{ mt: 1 }}>The saved query returned no rows.</Typography>}
              {selected.sql && <SqlPanel sql={selected.sql} />}
            </> : null}
          </Paper>}
        </Box>}
    <Dialog open={Boolean(renameTarget)} onClose={() => !busy && setRenameTarget(null)} aria-labelledby="rename-saved-item-title">
      <DialogTitle id="rename-saved-item-title">Edit saved item</DialogTitle><DialogContent><TextField autoFocus fullWidth margin="dense" label="Title" value={title} onChange={(event) => setTitle(event.target.value)} inputProps={{ maxLength: 120 }} /><TextField fullWidth margin="dense" label="Notes (optional)" multiline minRows={2} value={description} onChange={(event) => setDescription(event.target.value)} inputProps={{ maxLength: 2000 }} /></DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setRenameTarget(null)}>Cancel</Button><Button disabled={busy || !title.trim()} onClick={() => void saveUpdate()}>Save</Button></DialogActions>
    </Dialog>
    <Dialog open={Boolean(deleteTarget)} onClose={() => !busy && setDeleteTarget(null)} aria-labelledby="delete-saved-item-title">
      <DialogTitle id="delete-saved-item-title">Delete saved item?</DialogTitle><DialogContent><DialogContentText>This removes the saved query or snapshot. It does not affect its conversation.</DialogContentText></DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setDeleteTarget(null)}>Cancel</Button><Button color="error" disabled={busy} onClick={() => void remove()}>Delete saved item</Button></DialogActions>
    </Dialog>
  </Box>;
}

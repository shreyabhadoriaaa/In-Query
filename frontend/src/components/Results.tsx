import { useState } from 'react';
import {
  Box, Button, Chip, Divider, ListItemButton, ListItemIcon, ListItemText, Paper, Stack, Table,
  TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import CodeRoundedIcon from '@mui/icons-material/CodeRounded';
import ChevronRightRoundedIcon from '@mui/icons-material/ChevronRightRounded';

export function ExecutionStatus({ rowCount, columnCount, truncated }: { rowCount: number; columnCount: number; truncated: boolean }) {
  return (
    <Stack direction="row" useFlexGap flexWrap="wrap" gap={1} alignItems="center">
      <Chip size="small" label="Query executed" color="success" variant="outlined" sx={{ height: 24 }} />
      <Typography variant="caption" color="text.secondary">
        {rowCount} returned {rowCount === 1 ? 'row' : 'rows'} · {columnCount} {columnCount === 1 ? 'column' : 'columns'}
      </Typography>
      {truncated && <Typography variant="caption" color="warning.main">Server row cap reached; these results may be incomplete.</Typography>}
    </Stack>
  );
}

export function ResultsTable({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: .75 }}>Tabular results</Typography>
      <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 380, maxWidth: '100%' }}>
        <Table size="small" stickyHeader aria-label="Query results">
          <TableHead><TableRow>{columns.map((column, index) => <TableCell key={`${column}-${index}`} sx={{ bgcolor: 'background.paper', fontWeight: 700, whiteSpace: 'nowrap' }}>{column}</TableCell>)}</TableRow></TableHead>
          <TableBody>{rows.map((row, rowIndex) => <TableRow hover key={rowIndex}>{columns.map((_, colIndex) => <TableCell key={colIndex} sx={{ whiteSpace: 'nowrap', maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis' }}>{formatCell(row[colIndex])}</TableCell>)}</TableRow>)}</TableBody>
        </Table>
      </TableContainer>
    </Box>
  );
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export function SqlPanel({ sql }: { sql: string }) {
  const [open, setOpen] = useState(false);
  const [copyMessage, setCopyMessage] = useState('');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(sql);
      setCopyMessage('SQL copied to clipboard.');
    } catch {
      setCopyMessage('Clipboard access was unavailable. Select and copy the SQL instead.');
    }
  };

  return (
    <Paper variant="outlined" sx={{ overflow: 'hidden' }}>
      <ListItemButton onClick={() => setOpen((value) => !value)} aria-expanded={open} sx={{ py: 1.2 }}>
        <ListItemIcon sx={{ minWidth: 36 }}><CodeRoundedIcon fontSize="small" /></ListItemIcon>
        <ListItemText primary="Inspect SQL" primaryTypographyProps={{ fontSize: 13, fontWeight: 600 }} />
        <Typography variant="caption" color="text.secondary" sx={{ mr: 1 }}>Read-only query</Typography>
        <ChevronRightRoundedIcon sx={{ transform: open ? 'rotate(90deg)' : 'none', transition: 'transform .15s' }} />
      </ListItemButton>
      {open && <><Divider /><Box sx={{ position: 'relative', p: 2, bgcolor: 'background.default' }}>
        <Button size="small" onClick={() => void copy()} sx={{ position: 'absolute', right: 8, top: 8 }}>Copy SQL</Button>
        <Box component="pre" className="sql-block" tabIndex={0} aria-label="Generated SQL" sx={{ m: 0, pt: 2, color: 'text.secondary', fontFamily: '"SFMono-Regular", Consolas, monospace', fontSize: 12.5, lineHeight: 1.7, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{sql}</Box>
        <Typography variant="caption" role="status" aria-live="polite" color="text.secondary">{copyMessage}</Typography>
      </Box></>}
    </Paper>
  );
}


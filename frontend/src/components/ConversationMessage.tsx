import { lazy, Suspense } from 'react';
import { Alert, Avatar, Box, Button, Chip, Stack, Typography } from '@mui/material';
import ReplayRoundedIcon from '@mui/icons-material/ReplayRounded';
import type { ChatResponse, Message } from '../types';
import { analyzeResults } from '../utils/resultAnalysis';
import { ExecutionStatus, ResultsTable, SqlPanel } from './Results';
import { exportResponse } from '../utils/exportResults';

const ResultsVisualization = lazy(() => import('./ResultsVisualization'));

type Props = {
  message: Message;
  onOption: (option: string) => void;
  onRetry: (question: string, requestId?: string) => void;
  loading: boolean;
  question?: string;
  onSave?: (kind: 'query' | 'insight', question: string, response: ChatResponse, generatedAt?: string) => void;
};

export default function ConversationMessage({ message, onOption, onRetry, loading, question = '', onSave }: Props) {
  if (message.role === 'user') {
    return (
      <Box sx={{ alignSelf: 'flex-end', maxWidth: '85%', px: 2, py: 1.4, bgcolor: 'action.selected', borderRadius: '16px 16px 4px 16px' }}>
        <Typography className="message-content" whiteSpace="pre-wrap">{message.content}</Typography>
      </Box>
    );
  }

  const { response } = message;
  return (
    <Stack direction="row" spacing={1.5} sx={{ maxWidth: '100%' }}>
      <Avatar aria-hidden="true" sx={{ width: 31, height: 31, mt: .2, bgcolor: 'primary.main', color: '#fff', fontSize: 13 }}>IQ</Avatar>
      <Stack spacing={1.5} sx={{ flex: 1, minWidth: 0 }}>
        {response.type === 'error' ? (
          <Stack spacing={1}>
            <Alert severity="error" variant="outlined" role="alert">{response.message}</Alert>
            {message.retryText && (
              <Button
                startIcon={<ReplayRoundedIcon />}
                variant="outlined"
                size="small"
                disabled={loading}
                onClick={() => onRetry(message.retryText!, message.retryRequestId)}
                sx={{ alignSelf: 'flex-start' }}
              >Retry question</Button>
            )}
          </Stack>
        ) : response.type === 'clarification' ? (
          <PaperClarification message={response.message} options={response.options} onOption={onOption} disabled={loading} />
        ) : (
          <>
            <Typography className="message-content" aria-live="polite" sx={{ pt: .5, whiteSpace: 'pre-wrap' }}>{response.message}</Typography>
            <ExecutionStatus rowCount={response.rows.length} columnCount={response.columns.length} truncated={response.truncated} />
            <Stack direction="row" useFlexGap flexWrap="wrap" gap={.75}>
              <Button size="small" variant="outlined" disabled={!question || loading} onClick={() => onSave?.('query', question, response, message.createdAt)}>Save query</Button>
              <Button size="small" variant="outlined" disabled={!question || loading} onClick={() => onSave?.('insight', question, response, message.createdAt)}>Save insight</Button>
              <Button size="small" onClick={() => exportResponse(response, { title: question || 'In-Query result', question, generatedAt: message.createdAt ?? new Date().toISOString(), sql: response.sql }, 'csv')}>Export CSV{response.truncated ? ' (partial)' : ''}</Button>
              <Button size="small" onClick={() => exportResponse(response, { title: question || 'In-Query result', question, generatedAt: message.createdAt ?? new Date().toISOString(), sql: response.sql }, 'json')}>Export JSON</Button>
            </Stack>
            {response.rows.length === 0
              ? <Typography variant="body2" color="text.secondary">The query returned no rows.</Typography>
              : <>
                  {hasChartData(response.columns, response.rows, response.truncated) && <Suspense fallback={null}><ResultsVisualization columns={response.columns} rows={response.rows} truncated={response.truncated} /></Suspense>}
                  <ResultsTable columns={response.columns} rows={response.rows} />
                </>}
            {response.sql && <SqlPanel sql={response.sql} />}
          </>
        )}
      </Stack>
    </Stack>
  );
}

function hasChartData(columns: string[], rows: unknown[][], truncated: boolean): boolean {
  if (truncated) return false;
  const { dimensions, measures } = analyzeResults(columns, rows);
  return dimensions.length > 0 && measures.length > 0;
}

function PaperClarification({ message, options, onOption, disabled }: {
  message: string; options: string[]; onOption: (option: string) => void; disabled: boolean;
}) {
  return (
    <Box role="group" aria-label="Clarification question" aria-live="polite" sx={{ p: 2, border: 1, borderColor: 'primary.main', borderRadius: 2, bgcolor: 'action.hover' }}>
      <Typography variant="overline" color="primary.light" sx={{ letterSpacing: '.1em' }}>One clarification</Typography>
      <Typography sx={{ mt: .25, mb: options.length ? 1.5 : 0 }}>{message}</Typography>
      {options.length > 0 && (
        <Stack direction="row" useFlexGap flexWrap="wrap" gap={1} aria-label="Suggested clarification answers">
          {options.map((option) => <Chip key={option} clickable label={option} variant="outlined" color="primary" disabled={disabled} onClick={() => onOption(option)} />)}
        </Stack>
      )}
    </Box>
  );
}

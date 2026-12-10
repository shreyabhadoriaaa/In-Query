import { useMemo, useState } from 'react';
import {
  Box, FormControl, InputLabel, MenuItem, Paper, Select, Stack, Typography,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import ReactEChartsCore from 'echarts-for-react/lib/core';
import * as echarts from 'echarts/core';
import { BarChart, LineChart } from 'echarts/charts';
import { AriaComponent, GridComponent, TooltipComponent } from 'echarts/components';
import { SVGRenderer } from 'echarts/renderers';
import type { DataDimension, DataMeasure } from '../utils/resultAnalysis';
import { analyzeResults, chartModel } from '../utils/resultAnalysis';

echarts.use([BarChart, LineChart, AriaComponent, GridComponent, TooltipComponent, SVGRenderer]);

export default function ResultsVisualization({ columns, rows, truncated }: { columns: string[]; rows: unknown[][]; truncated: boolean }) {
  const analysis = useMemo(() => analyzeResults(columns, rows), [columns, rows]);
  const theme = useTheme();
  const [dimensionId, setDimensionId] = useState('');
  const [measureId, setMeasureId] = useState('');

  if (truncated || rows.length < 2 || analysis.dimensions.length === 0 || analysis.measures.length === 0) return null;
  const dimension = analysis.dimensions.find((item) => item.id === dimensionId) ?? analysis.dimensions[0];
  const measure = analysis.measures.find((item) => item.id === measureId) ?? analysis.measures[0];
  const model = chartModel(dimension, measure, rows, {
    accent: theme.palette.primary.light,
    text: theme.palette.text.secondary,
    grid: theme.palette.divider,
    surface: theme.palette.background.paper,
  });
  if (!model) return null;

  return (
    <Paper variant="outlined" sx={{ p: { xs: 1.5, sm: 2 }, minWidth: 0 }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" alignItems={{ xs: 'stretch', sm: 'center' }} spacing={1.5} sx={{ mb: 1 }}>
        <Box><Typography variant="subtitle2">Visualization</Typography><Typography variant="caption" color="text.secondary">{model.description}</Typography></Box>
        <Stack direction="row" spacing={1}>
          {analysis.dimensions.length > 1 && <FieldSelect id="chart-dimension" label="Category" value={dimension.id} items={analysis.dimensions} onChange={setDimensionId} />}
          {analysis.measures.length > 1 && <FieldSelect id="chart-measure" label="Value" value={measure.id} items={analysis.measures} onChange={setMeasureId} />}
        </Stack>
      </Stack>
      <ReactEChartsCore echarts={echarts} option={model.option} notMerge lazyUpdate opts={{ renderer: 'svg' }} style={{ width: '100%', height: 280 }} />
    </Paper>
  );
}

function FieldSelect({ id, label, value, items, onChange }: { id: string; label: string; value: string; items: Array<DataDimension | DataMeasure>; onChange: (value: string) => void }) {
  return (
    <FormControl size="small" sx={{ minWidth: 130 }}>
      <InputLabel id={`${id}-label`}>{label}</InputLabel>
      <Select labelId={`${id}-label`} id={id} value={value} label={label} onChange={(event) => onChange(event.target.value)}>
        {items.map((item) => <MenuItem key={item.id} value={item.id}>{item.label}</MenuItem>)}
      </Select>
    </FormControl>
  );
}

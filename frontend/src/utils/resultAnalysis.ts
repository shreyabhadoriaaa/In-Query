import type { EChartsOption } from 'echarts';

export type DataDimension = { id: string; label: string; index: number; kind: 'date' | 'category' };
export type DataMeasure = { id: string; label: string; index: number };
export type ResultChartModel = { description: string; option: EChartsOption };
export type ChartColors = { accent: string; text: string; grid: string; surface: string };

export function analyzeResults(columns: string[], rows: unknown[]): { dimensions: DataDimension[]; measures: DataMeasure[] } {
  const records = rows.filter((row): row is unknown[] => Array.isArray(row));
  if (records.length < 2 || columns.length < 2) return { dimensions: [], measures: [] };

  const measures: DataMeasure[] = [];
  const dimensions: DataDimension[] = [];
  columns.forEach((label, index) => {
    const values = records.map((row) => row[index]);
    if (values.every((value): value is number => typeof value === 'number' && Number.isFinite(value))) {
      measures.push({ id: String(index), label, index });
      return;
    }

    if (!values.every((value): value is string => typeof value === 'string')) return;
    const uniqueValues = new Set(values);
    if (uniqueValues.size !== values.length) return;

    if (values.every(isIsoDate)) {
      dimensions.push({ id: String(index), label, index, kind: 'date' });
    } else if (uniqueValues.size <= 20) {
      dimensions.push({ id: String(index), label, index, kind: 'category' });
    }
  });
  return { dimensions, measures };
}

export function chartModel(dimension: DataDimension, measure: DataMeasure, rows: unknown[][], colors: ChartColors): ResultChartModel | null {
  const points = rows
    .filter((row): row is unknown[] => Array.isArray(row))
    .map((row) => ({ label: row[dimension.index], value: row[measure.index] }))
    .filter((point): point is { label: string; value: number } =>
      typeof point.label === 'string' && typeof point.value === 'number' && Number.isFinite(point.value));

  if (points.length < 2 || points.length !== rows.length) return null;
  if (dimension.kind === 'date') points.sort((left, right) => Date.parse(left.label) - Date.parse(right.label));

  const seriesName = measure.label;
  const axisStyle = { color: colors.grid };
  const option: EChartsOption = {
    aria: { enabled: true, description: `${dimension.kind === 'date' ? 'Line' : 'Bar'} chart of ${seriesName} by ${dimension.label}. The table below contains the same returned rows.` },
    animation: false,
    textStyle: { color: colors.text },
    grid: { top: 16, right: 20, bottom: 48, left: 56, containLabel: true },
    tooltip: { trigger: 'axis', confine: true, backgroundColor: colors.surface, borderColor: colors.grid, textStyle: { color: colors.text } },
    xAxis: {
      type: 'category',
      name: dimension.label,
      nameLocation: 'middle',
      nameGap: 32,
      data: points.map((point) => point.label),
      axisLabel: { hideOverlap: true, color: colors.text },
      axisLine: { lineStyle: axisStyle },
      axisTick: { lineStyle: axisStyle },
    },
    yAxis: { type: 'value', name: seriesName, scale: dimension.kind === 'date', axisLabel: { color: colors.text }, axisLine: { lineStyle: axisStyle }, splitLine: { lineStyle: { color: colors.grid, opacity: .45 } } },
    series: [{
      type: dimension.kind === 'date' ? 'line' : 'bar',
      name: seriesName,
      data: points.map((point) => point.value),
      ...(dimension.kind === 'date' ? { showSymbol: points.length <= 30, smooth: false } : { barMaxWidth: 42 }),
      itemStyle: { color: colors.accent },
      lineStyle: { color: colors.accent, width: 2 },
    }],
  };
  return { description: `${dimension.kind === 'date' ? 'Time series' : 'Categories'} · one point per returned row, no aggregation`, option };
}

function isIsoDate(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}(?:[Tt ].*)?$/.test(value) && Number.isFinite(Date.parse(value));
}

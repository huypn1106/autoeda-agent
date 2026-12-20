import type Highcharts from "highcharts";
import type { ChartSpec } from "../types";

/**
 * Isolated adapter: ChartSpec (AutoEDA MVP subset) -> Highcharts.Options.
 * When integrating into StatsCenter, swap only this adapter to match the real ChartSpec.
 */
export function toHighchartsOptions(spec: ChartSpec): Highcharts.Options {
  const categories = spec.data.map((row) => String(row[spec.x] ?? ""));
  const series: Highcharts.SeriesOptionsType[] = spec.series.map((s) => {
    const data = spec.data.map((row) => {
      const v = row[s.field];
      return typeof v === "number" ? v : Number(v ?? 0);
    });
    return {
      type: (s.type || spec.type) as "column",
      name: s.name,
      data,
    };
  });

  const plotLines: Highcharts.XAxisPlotLinesOptions[] = (spec.annotations ?? [])
    .map((ann) => {
      const idx = categories.indexOf(String(ann.x));
      if (idx === -1) return null;
      return {
        value: idx,
        color: ann.kind === "spike" ? "#dc2626" : "#d97706",
        dashStyle: "Dash" as const,
        width: 2,
        label: {
          text: ann.label,
          style: { color: ann.kind === "spike" ? "#b91c1c" : "#b45309", fontSize: "11px" },
        },
      };
    })
    .filter((x): x is NonNullable<typeof x> => x !== null);

  return {
    chart: {
      type: spec.type,
      height: 240,
      backgroundColor: "transparent",
    },
    title: {
      text: spec.title,
      style: { fontSize: "14px", fontWeight: "600", color: "#0f172a" },
    },
    credits: { enabled: false },
    xAxis: {
      categories,
      plotLines,
      labels: {
        style: { fontSize: "11px", color: "#475569" },
      },
    },
    yAxis: {
      title: { text: spec.y, style: { fontSize: "11px", color: "#475569" } },
    },
    legend: { enabled: spec.series.length > 1 },
    tooltip: { shared: true },
    series,
  };
}

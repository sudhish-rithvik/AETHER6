import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";
import { useTheme } from "../stores/theme";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, SVGRenderer]);

export type ChartOption = Parameters<ReturnType<typeof echarts.init>["setOption"]>[0];
export type Ink = (name: string) => string;

interface Props {
  label: string;
  height: number;
  option: (ink: Ink) => ChartOption;
}

/** Thin ECharts wrapper. `option` receives a function that resolves theme variables. */
export default function Chart({ label, height, option }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const theme = useTheme((s) => s.theme);

  useEffect(() => {
    const instance = echarts.init(box.current, null, { renderer: "svg" });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(box.current!);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const style = getComputedStyle(document.documentElement);
    chart.current?.setOption(
      { animation: false, ...option((name) => style.getPropertyValue(name).trim()) },
      { notMerge: true },
    );
  }, [option, theme]);

  return <div ref={box} role="img" aria-label={label} style={{ height }} />;
}

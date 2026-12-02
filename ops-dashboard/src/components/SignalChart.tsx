import { CartesianGrid, Legend, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { SignalPoint } from "../format";
import ui from "./ui.module.css";

/** Canary (pilot) vs baseline (master) for one signal across rounds; breached rounds marked. */
export function SignalChart({ name, points }: { name: string; points: SignalPoint[] }) {
  return (
    <div className={ui.panel}>
      <strong>{name}</strong>
      <ResponsiveContainer width="100%" height={180}>
        <LineChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
          <XAxis dataKey="n" tickFormatter={(n) => `r${n}`} stroke="var(--muted)" />
          <YAxis width={56} stroke="var(--muted)" tickFormatter={(v: number) => String(Number(v.toPrecision(2)))} />
          <Tooltip />
          <Legend />
          <Line type="monotone" dataKey="master" stroke="var(--master)" dot={false} isAnimationActive={false} />
          <Line type="monotone" dataKey="pilot" stroke="var(--pilot)" isAnimationActive={false} />
          {points
            .filter((p) => p.breached && p.pilot !== null)
            .map((p) => (
              <ReferenceDot key={p.n} x={p.n} y={p.pilot as number} r={5} fill="var(--fail)" stroke="none" />
            ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

import { formatCurrency } from "../../utils/formatters";

function formatShortTick(value) {
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 10_000_000) return `${sign}₹${(abs / 10_000_000).toFixed(1)}Cr`;
  if (abs >= 100_000) return `${sign}₹${(abs / 100_000).toFixed(1)}L`;
  if (abs >= 1_000) return `${sign}₹${(abs / 1_000).toFixed(1)}k`;
  return `${sign}₹${Math.round(abs)}`;
}

export default function VerticalBarChart({
  data = [],
  series = [{ key: "value", label: "Amount", color: "#2867A5" }],
  labelKey = "label",
  height = 240,
  emptyMessage = "No posted transactions in the selected period.",
  valueFormatter = formatCurrency,
}) {
  if (!data || data.length === 0) {
    return <div className="empty-state">{emptyMessage}</div>;
  }

  let maxVal = 0;
  let minVal = 0;
  data.forEach((row) => {
    series.forEach((s) => {
      const v = Number(row[s.key] ?? 0);
      if (v > maxVal) maxVal = v;
      if (v < minVal) minVal = v;
    });
  });

  if (maxVal === 0 && minVal === 0) {
    maxVal = 100;
  } else if (maxVal === minVal) {
    maxVal = maxVal > 0 ? maxVal * 1.15 : 100;
  } else {
    maxVal = maxVal > 0 ? maxVal * 1.12 : 0;
    minVal = minVal < 0 ? minVal * 1.12 : 0;
  }

  const totalSpan = Math.max(maxVal - minVal, 1);
  const svgW = Math.max(580, data.length * Math.max(46, series.length * 26 + 22) + 84);
  const svgH = height;
  const padLeft = 64;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 48;
  const plotW = svgW - padLeft - padRight;
  const plotH = svgH - padTop - padBottom;

  const yFor = (val) => padTop + ((maxVal - val) / totalSpan) * plotH;
  const zeroY = yFor(0);

  const ticks = [maxVal, maxVal - totalSpan * 0.25, maxVal - totalSpan * 0.5, maxVal - totalSpan * 0.75, minVal];
  const groupW = plotW / data.length;
  const innerGroupW = Math.min(groupW * 0.74, series.length * 30 + (series.length - 1) * 4);
  const barW = Math.max(8, Math.min(28, (innerGroupW - (series.length - 1) * 4) / series.length));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {series.length > 1 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 14, fontSize: "0.78rem", color: "var(--text-secondary)" }}>
          {series.map((s) => (
            <span key={s.key} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 600 }}>
              <span
                style={{
                  width: 11,
                  height: 11,
                  borderRadius: 3,
                  background: s.color,
                  display: "inline-block",
                }}
              />
              {s.label}
            </span>
          ))}
        </div>
      )}

      <div style={{ width: "100%", overflowX: "auto" }}>
        <svg
          viewBox={`0 0 ${svgW} ${svgH}`}
          style={{ width: "100%", minWidth: Math.min(svgW, 560), height: svgH, display: "block" }}
          role="img"
          aria-label="Vertical bar chart"
        >
          {ticks.map((tickVal, idx) => {
            const ty = yFor(tickVal);
            const isZero = Math.abs(tickVal) < 0.01;
            return (
              <g key={idx}>
                <line
                  x1={padLeft}
                  y1={ty}
                  x2={svgW - padRight}
                  y2={ty}
                  stroke={isZero ? "#94A3B8" : "#E2E8F0"}
                  strokeWidth={isZero ? 1.25 : 1}
                  strokeDasharray={isZero ? undefined : "3 3"}
                />
                <text
                  x={padLeft - 8}
                  y={ty + 4}
                  textAnchor="end"
                  fill="#718096"
                  fontSize="10.5"
                >
                  {formatShortTick(tickVal)}
                </text>
              </g>
            );
          })}

          {data.map((row, idx) => {
            const centerX = padLeft + idx * groupW + groupW / 2;
            const totalBarsW = series.length * barW + (series.length - 1) * 4;
            const startX = centerX - totalBarsW / 2;
            const rawLabel = String(row[labelKey] ?? "");
            const shortLabel = rawLabel.length > 13 ? `${rawLabel.slice(0, 12)}…` : rawLabel;

            return (
              <g key={`${rawLabel}-${idx}`}>
                {series.map((s, sIdx) => {
                  const val = Number(row[s.key] ?? 0);
                  const valY = yFor(val);
                  const barTop = Math.min(valY, zeroY);
                  const barH = Math.max(Math.abs(zeroY - valY), val === 0 ? 1.5 : 2);
                  const bx = startX + sIdx * (barW + 4);
                  return (
                    <rect
                      key={s.key}
                      x={bx}
                      y={barTop}
                      width={barW}
                      height={barH}
                      rx={3}
                      fill={s.color}
                      opacity={0.92}
                    >
                      <title>{`${rawLabel} — ${s.label}: ${valueFormatter(val)}`}</title>
                    </rect>
                  );
                })}
                <text
                  x={centerX}
                  y={svgH - 22}
                  textAnchor="middle"
                  fill="#4A5A6D"
                  fontSize="10.5"
                >
                  {shortLabel}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

import React from "react";

interface SourceChipProps {
  sourceIds: string[];
  sourceLabels?: Record<string, string>;
}

const DEFAULT_LABELS: Record<string, string> = {
  amfi_nav: "AMFI NAV history",
  mospi_cpi: "MoSPI CPI (Combined)",
  rbi_rates: "RBI DBIE",
};

export const SourceChip: React.FC<SourceChipProps> = ({ sourceIds, sourceLabels }) => {
  const unique = Array.from(new Set(sourceIds));
  if (unique.length === 0) return null;

  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
      {unique.map((id) => {
        const label = (sourceLabels && sourceLabels[id]) || DEFAULT_LABELS[id] || id;
        return (
          <span
            key={id}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 8,
              padding: "10px 20px",
              borderRadius: 999,
              backgroundColor: "#E8F0FE",
              border: "2px solid #4285F4",
              color: "#174EA6",
              fontSize: 24,
              fontWeight: 600,
            }}
          >
            Source: {label}
          </span>
        );
      })}
    </div>
  );
};

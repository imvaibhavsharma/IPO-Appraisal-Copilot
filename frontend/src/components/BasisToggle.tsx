// Consolidated / Standalone switch for every financial view. A metric never mixes the two bases.
// Status: done (see docs/file-ownership.md)
import type { FinancialBasis } from "@/api/types";
import { Segmented } from "@/components/common";

export function BasisToggle({ value, onChange }: { value: FinancialBasis; onChange: (b: FinancialBasis) => void }) {
  return (
    <Segmented value={value} onChange={onChange}
      options={[{ value: "Consolidated", label: "Consolidated" }, { value: "Standalone", label: "Standalone" }]} />
  );
}

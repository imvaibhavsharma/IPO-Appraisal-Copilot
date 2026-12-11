// Consolidated / Standalone switch for every financial view. A metric never mixes the two bases.
// Status: done (see docs/file-ownership.md)
import type { FinancialBasis } from "@/api/types";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

export function BasisToggle({ value, onChange }: { value: FinancialBasis; onChange: (b: FinancialBasis) => void }) {
  return (
    <Tabs value={value} onValueChange={(v) => onChange(v as FinancialBasis)}>
      <TabsList>
        <TabsTrigger value="Consolidated">Consolidated</TabsTrigger>
        <TabsTrigger value="Standalone">Standalone</TabsTrigger>
      </TabsList>
    </Tabs>
  );
}
